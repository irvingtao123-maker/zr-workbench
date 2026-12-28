"""Dedicated PKCE callback for the loopback workbench. No access or refresh tokens on disk."""
import base64,hashlib,hmac,http.client,json,re,secrets,ssl,threading,time
from uuid import UUID
from pathlib import Path
from urllib.parse import urlencode
from cryptography.hazmat.primitives.asymmetric import padding,rsa
from cryptography.hazmat.primitives import hashes
from flask import request,redirect,g,abort,jsonify
from werkzeug.exceptions import HTTPException

ORIGIN='https://localhost:19200'
CLIENT='zr-local-pg'
RETURN=ORIGIN+'/project-desk/oidc/callback'
try:
    from deployment import CLOUD_HOME
except ModuleNotFoundError as e:
    if e.name!='deployment':raise
    CLOUD_HOME=Path(__file__).resolve().parents[1]/'OpenCloud联调/.local'
CERT=CLOUD_HOME/'tls/localhost-leaf.crt'
LOCK=threading.Lock()
PENDING={}
LOGIN_WINDOW=300
LOGIN_LIMIT=8*3600
TICKETS={}
ACTIVE={}
BROWSERS={}
LOGOUTS={}
BROWSER='zr_local_pg_auth'
TICKET='zr_local_pg_ticket'
SSO_BROWSER='zr_pg_browser'
REAUTH='zr_pg_reauth'
WORKBENCH=RETURN.rsplit('/oidc/callback',1)[0]
SECURE=RETURN.startswith('https://')
PREFIX='/project-desk'

def check(ok):
    if not ok:raise ValueError('invalid grant')
def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()
def decode(s):
    check(re.fullmatch('[0-9a-zA-Z_-]+',s))
    return base64.b64decode(s+'='*(-len(s)%4),altchars=b'-_',validate=True)
def unique(pairs):
    d=dict(pairs)
    check(len(pairs)==len(d))
    return d
def cloud(path,*,form=None,access=None):
    # No proxies, discovery redirects, or certificate exceptions.
    ctx=ssl.create_default_context(cafile=str(CERT))
    ctx.verify_flags|=getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    c=http.client.HTTPSConnection('localhost',19200,timeout=6,context=ctx)
    headers={'Accept':'application/json'}
    if access:headers['Authorization']='Bearer '+access
    if form:headers['Content-Type']='application/x-www-form-urlencoded'
    try:
        c.request('POST' if form else 'GET',path,urlencode(form) if form else None,headers)
        r=c.getresponse()
        check(r.status==200)
        data=r.read(131073)
        check(len(data)<=131072)
        return json.loads(data,object_pairs_hook=unique)
    finally:c.close()

def verify_id(token,nonce,access,code):
    header,body,sig=token.split('.')
    meta=json.loads(decode(header),object_pairs_hook=unique)
    alg=meta['alg']
    check(alg in ('PS256','PS384','PS512','RS256','RS384','RS512') and not meta.get('crit'))
    digest={'256':hashes.SHA256,'384':hashes.SHA384,'512':hashes.SHA512}[alg[2:]]()
    keys=cloud('/konnect/v1/jwks.json')['keys']
    k,=[k for k in keys if k.get('kid')==meta['kid'] and k.get('kty')=='RSA'
        and k.get('use')=='sig' and k.get('alg',alg)==alg]
    pub=rsa.RSAPublicNumbers(int.from_bytes(decode(k['e']),'big'),int.from_bytes(decode(k['n']),'big')).public_key()
    check(pub.key_size>=2048)
    pad=padding.PKCS1v15() if alg.startswith('RS') else padding.PSS(mgf=padding.MGF1(digest),salt_length=digest.digest_size)
    pub.verify(decode(sig),(header+'.'+body).encode('ascii'),pad,digest)
    d=json.loads(decode(body),object_pairs_hook=unique)
    now=time.time()
    check(d['iss']==ORIGIN and d.get('azp',CLIENT)==CLIENT and d['aud'] in (CLIENT,[CLIENT]))
    check(isinstance(d['sub'],str) and d['sub'] and hmac.compare_digest(d['nonce'],nonce))
    check(type(d['iat']) is int and type(d['exp']) is int and d['exp']>now and now-360<=d['iat']<=now+30 and d.get('nbf',0)<=now+30)
    for tag,value in (('at_hash',access),('c_hash',code)):
        if tag in d:
            computed=hashlib.new(digest.name,value.encode('ascii')).digest()
            check(hmac.compare_digest(d[tag],encode(computed[:len(computed)//2])))
    return d

def graph(access):
    result=cloud('/graph/v1.0/me',access=access)
    check(result.get('accountEnabled',True) is True)
    return str(UUID(result['id']))

class AuthError(Exception):pass
def exchange(code,verifier,nonce):
    phase='grant'
    try:
        data=cloud('/konnect/v1/token',form=dict(grant_type='authorization_code',client_id=CLIENT,
            code=code,code_verifier=verifier,redirect_uri=RETURN))
        access=data['access_token']
        check(data['token_type'].lower()=='bearer' and access and 'refresh_token' not in data)
        phase='signature'
        d=verify_id(data['id_token'],nonce,access,code)
        phase='userinfo'
        user=cloud('/konnect/v1/userinfo',access=access)
        check(user['sub']==d['sub'])
        phase='graph'
        uid=graph(access)
        ttl=int(min(8*3600,d['exp']-time.time(),int(data['expires_in'])))
        check(ttl>=15)
        return uid,access,time.monotonic()+ttl,data['id_token']
    except Exception as e:
        raise AuthError(phase+' '+type(e).__name__) from None

def prune():
    now=time.monotonic()
    for pool in (PENDING,TICKETS,ACTIVE,BROWSERS,LOGOUTS):
        for k in [k for k,v in pool.items() if v[0]<=now]:pool.pop(k,None)
def fresh(pool,seconds,*values):
    with LOCK:
        prune()
        if len(pool)>=128:abort(429)
        key=secrets.token_urlsafe(32)
        pool[key]=(time.monotonic()+seconds,*values)
        return key
def consume(pool,cookie):
    with LOCK:
        prune()
        return pool.pop(request.cookies.get(cookie),None)
def take_login(uid,one):
    return one("select * from hub.cloud_account(%s)",(uid,))
def browser_id():
    value=request.cookies.get(SSO_BROWSER,'')
    return value if re.fullmatch('[A-Za-z0-9_-]{43}',value) else None

def browser_start():
    with LOCK:
        prune()
        key=browser_id()
        if key not in BROWSERS:
            if len(BROWSERS)>=128:abort(429)
            key=secrets.token_urlsafe(32)
        BROWSERS[key]=(time.monotonic()+8*3600,*BROWSERS.get(key,())[1:])
        return key

def invalidate_browser(key):
    if not key:return
    with LOCK:
        BROWSERS.pop(key,None)
        for pool in (PENDING,TICKETS,ACTIVE):
            for item,entry in list(pool.items()):
                if entry[-1]==key:pool.pop(item,None)

def require_logout_browser(digest):
    with LOCK:
        entry=ACTIVE.get(digest)
    if entry and entry[-1]!=browser_id():abort(401)

def begin_logout(digest):
    with LOCK:
        entry=ACTIVE.get(digest)
    if not entry or entry[-1]!=browser_id():return None
    _,_,_,id_token,key=entry
    invalidate_browser(key)
    if not id_token:return None
    ticket=fresh(LOGOUTS,60,id_token,key)
    return WORKBENCH+'/oidc/logout?'+urlencode({'ticket':ticket})

def require_current(one):
    with LOCK:
        prune()
        entry=ACTIVE.get(g.digest)
    if not entry:abort(401)
    _,uid,access,_,key=entry
    if key!=browser_id():abort(401)
    if take_login(uid,one)!=g.user:
        discard(g.digest)
        abort(401,'访问权限已变化，请重新登录')
    try:
        me=cloud('/graph/v1.0/me',access=access)
        check(me.get('accountEnabled',True) is True and str(UUID(me['id']))==uid)
        g.cloud_profile=me
    except Exception:
        discard(g.digest)
        abort(401,'登录已失效，请重新登录')
    with LOCK:
        if ACTIVE.get(g.digest)!=entry or key not in BROWSERS:abort(401)
def discard(digest):
    with LOCK:ACTIVE.pop(digest,None)
def install(app,one,audit):
    @app.get('/oidc/start')
    def oc_start():
        if request.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):abort(403)
        if request.host=='127.0.0.1:19312':
            return redirect(WORKBENCH+'/',303)
        state,nonce,verifier=(secrets.token_urlsafe(32) for _ in range(3))
        # A public flow id only selects the HttpOnly cookie. Never transport the ticket in a URL.
        flow=secrets.token_hex(12) if request.args.get('parallel')=='1' else ''
        if flow:state=flow+'.'+state
        browser=browser_start()
        with LOCK:
            challenge=bool(BROWSERS.get(browser,())[1:])
        prompt=challenge or request.cookies.get(REAUTH)=='1' or request.args.get('reauth')=='1'
        # Only parallel native forms support renewal. The callback still needs a
        # fresh five-minute window. Dormant forms are evicted first under load.
        with LOCK:
            prune()
            now=time.monotonic()
            if len(PENDING)>=128:
                dormant=next((k for k,v in PENDING.items() if v[1]<=now),None)
                if not dormant:abort(429)
                PENDING.pop(dormant)
            key=secrets.token_urlsafe(32)
            lifetime=LOGIN_LIMIT if flow else LOGIN_WINDOW
            PENDING[key]=(now+lifetime,now+LOGIN_WINDOW,state,nonce,verifier,prompt,browser)
        params=dict(response_type='code',client_id=CLIENT,redirect_uri=RETURN,scope='openid profile',
            state=state,nonce=nonce,code_challenge_method='S256',code_challenge=encode(hashlib.sha256(verifier.encode()).digest()))
        if prompt:params['prompt']='login'
        res=redirect(ORIGIN+'/signin/v1/identifier/_/authorize?'+urlencode(params),303)
        res.set_cookie(BROWSER+flow,key,path=PREFIX+'/oidc',httponly=True,secure=SECURE,samesite='Lax',max_age=lifetime)
        res.set_cookie(SSO_BROWSER,browser,path='/',httponly=True,secure=SECURE,samesite='Lax',max_age=8*3600)
        return res
    @app.post('/oidc/renew')
    def oc_renew():
        # No password, grant or session is issued here. Only the originating
        # browser can renew an unconsumed form within its absolute lifetime.
        if (request.headers.get('Origin')!=ORIGIN or
            request.headers.get('Sec-Fetch-Site') not in (None,'same-origin')):abort(403)
        state=request.headers.get('X-Desk-Login','')
        if not re.fullmatch(r'[a-f0-9]{24}\.[A-Za-z0-9_-]{43}',state):abort(400)
        key=request.cookies.get(BROWSER+state[:24])
        with LOCK:
            prune()
            item=PENDING.get(key)
            if (not item or not hmac.compare_digest(item[2],state)
                    or item[-1]!=browser_id() or item[-1] not in BROWSERS):abort(409)
            PENDING[key]=(item[0],min(item[0],time.monotonic()+LOGIN_WINDOW),*item[2:])
        return '',204,{'Cache-Control':'no-store'}

    @app.get('/oidc/callback')
    def oc_callback():
        marker=request.args.get('state','').partition('.')[0]
        flow=marker if re.fullmatch('[a-f0-9]{24}',marker) else ''
        entry=consume(PENDING,BROWSER+flow)
        ticket=None
        try:
            check(entry and 'error' not in request.args and len(request.args.getlist('state'))==1)
            _,deadline,state,nonce,verifier,prompt,browser=entry
            check(time.monotonic()<deadline)
            check(browser_id()==browser)
            check(hmac.compare_digest(state,request.args['state']))
            check(request.args.getlist('iss') in ([],[ORIGIN]))
            code,=request.args.getlist('code')
            check(1<=len(code)<=8192)
            grant=exchange(code,verifier,nonce)
            with LOCK:
                prune()
                check(browser in BROWSERS and len(TICKETS)<128)
                check(prompt or not BROWSERS[browser][1:])
                if prompt:BROWSERS[browser]=BROWSERS[browser][:1]
                ticket=secrets.token_urlsafe(32)
                TICKETS[ticket]=(time.monotonic()+35,*grant,browser)
        except AuthError as e:app.logger.warning('local OpenCloud verification: %s',str(e))
        except (ValueError,TypeError,KeyError):pass
        res=redirect(PREFIX+'/#cloud-login'+('.'+flow if flow else '') if ticket else PREFIX+'/#cloud-failed',303)
        res.delete_cookie(BROWSER+flow,path=PREFIX+'/oidc')
        res.set_cookie(TICKET+flow,ticket or '',path=PREFIX+'/api/opencloud/session',httponly=True,secure=SECURE,samesite='Strict',max_age=35 if ticket else 0)
        return res
    @app.post('/api/opencloud/session')
    def oc_session():
        flow=g.body.get('flow','')
        if not isinstance(flow,str) or (flow and not re.fullmatch('[a-f0-9]{24}',flow)):abort(400)
        entry=consume(TICKETS,TICKET+flow)
        if not entry:abort(401,'登录已失效')
        _,uid,access,until,id_token,browser=entry
        if browser_id()!=browser:abort(401)
        ttl=int(until-time.monotonic())
        if ttl<1:abort(401)
        g.user=take_login(uid,one)
        if not g.user:abort(403,'当前账号暂时无法访问项目，请联系管理员核对权限')
        name=g.user['login']
        if app.config.get('TEAM_ACCOUNTS') and g.user['level'] in ('reader','lawyer'):
            one("select pg_advisory_xact_lock(hashtextextended('team:'||%s,0))",(name,))
            with LOCK:
                if browser not in BROWSERS or BROWSERS[browser][1:]:abort(401)
        one("select login from desk.account where login=%s for share",(name,))
        if take_login(uid,one)!=g.user:abort(403)
        token=secrets.token_urlsafe(32)
        digest=hashlib.sha256(token.encode()).hexdigest()
        g.c.execute("delete from desk.session where expires<=now() or touched<=now()-interval '30 min'")
        g.c.execute("insert into desk.session(digest,login,expires) values(%s,%s,now()+%s*interval '1 second')",(digest,name,ttl))
        audit('OpenCloud 登录')
        with LOCK:
            prune()
            if browser not in BROWSERS:abort(401)
            if len(ACTIVE)>=128:abort(429)
            ACTIVE[digest]=(until,uid,access,id_token,browser)
        res=jsonify(token=token)
        res.delete_cookie(TICKET+flow,path=PREFIX+'/api/opencloud/session')
        res.delete_cookie(REAUTH,path='/')
        return res

    @app.get('/oidc/logout')
    def oc_logout():
        key=request.args.get('ticket','')
        with LOCK:
            prune()
            entry=LOGOUTS.get(key)
            if not entry or entry[-1]!=browser_id():abort(403)
            LOGOUTS.pop(key,None)
        res=redirect(ORIGIN+'/signin/v1/identifier/_/endsession?'+urlencode({'id_token_hint':entry[1],
            'post_logout_redirect_uri':WORKBENCH+'/signed-out'}),303)
        res.set_cookie(REAUTH,'1',path='/',httponly=True,secure=SECURE,samesite='Lax',max_age=8*3600)
        return res

    @app.get('/oidc/cloud-ended')
    def oc_cloud_ended():
        # Used by the same-origin reverse proxy before OpenCloud's native logout.
        if request.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):abort(403)
        invalidate_browser(browser_id())
        return '',204
