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
RETURN='http://127.0.0.1:19312/oidc/callback'
CERT=__import__('deployment').CLOUD_HOME/'tls/localhost-leaf.crt'
LOCK=threading.Lock()
PENDING={}
TICKETS={}
ACTIVE={}
BROWSER='zr_local_pg_auth'
TICKET='zr_local_pg_ticket'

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
        return uid,access,time.monotonic()+ttl
    except Exception as e:
        raise AuthError(phase+' '+type(e).__name__) from None

def prune():
    now=time.monotonic()
    for pool in (PENDING,TICKETS,ACTIVE):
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
def require_current(one):
    with LOCK:
        prune()
        entry=ACTIVE.get(g.digest)
    if not entry:abort(401)
    _,uid,access=entry
    if take_login(uid,one)!=g.user:
        discard(g.digest)
        abort(401,'云盘授权已变化或同步暂停，请核对后重新登录')
    try:check(graph(access)==uid)
    except Exception:
        discard(g.digest)
        abort(401,'云盘会话已失效，请重新登录')
def discard(digest):
    with LOCK:ACTIVE.pop(digest,None)
def install(app,one,audit):
    @app.get('/oidc/start')
    def oc_start():
        if request.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):abort(403)
        state,nonce,verifier=(secrets.token_urlsafe(32) for _ in range(3))
        # A public flow id only selects the HttpOnly cookie. Never transport the ticket in a URL.
        flow=secrets.token_hex(12) if request.args.get('parallel')=='1' else ''
        if flow:state=flow+'.'+state
        key=fresh(PENDING,300,state,nonce,verifier)
        params=dict(response_type='code',client_id=CLIENT,redirect_uri=RETURN,scope='openid profile',
            state=state,nonce=nonce,code_challenge_method='S256',code_challenge=encode(hashlib.sha256(verifier.encode()).digest()))
        res=redirect(ORIGIN+'/signin/v1/identifier/_/authorize?'+urlencode(params),303)
        res.set_cookie(BROWSER+flow,key,path='/oidc',httponly=True,samesite='Lax',max_age=300)
        return res
    @app.get('/oidc/callback')
    def oc_callback():
        marker=request.args.get('state','').partition('.')[0]
        flow=marker if re.fullmatch('[a-f0-9]{24}',marker) else ''
        entry=consume(PENDING,BROWSER+flow)
        ticket=None
        try:
            check(entry and 'error' not in request.args and len(request.args.getlist('state'))==1)
            _,state,nonce,verifier=entry
            check(hmac.compare_digest(state,request.args['state']))
            check(request.args.getlist('iss') in ([],[ORIGIN]))
            code,=request.args.getlist('code')
            check(1<=len(code)<=8192)
            ticket=fresh(TICKETS,35,*exchange(code,verifier,nonce))
        except AuthError as e:app.logger.warning('local OpenCloud verification: %s',str(e))
        except (ValueError,TypeError,KeyError):pass
        res=redirect('/#cloud-login'+('.'+flow if flow else '') if ticket else '/#cloud-failed',303)
        res.delete_cookie(BROWSER+flow,path='/oidc')
        res.set_cookie(TICKET+flow,ticket or '',path='/api/opencloud/session',httponly=True,samesite='Strict',max_age=35 if ticket else 0)
        return res
    @app.post('/api/opencloud/session')
    def oc_session():
        flow=g.body.get('flow','')
        if not isinstance(flow,str) or (flow and not re.fullmatch('[a-f0-9]{24}',flow)):abort(400)
        entry=consume(TICKETS,TICKET+flow)
        if not entry:abort(401,'云盘登录凭据无效或已使用')
        _,uid,access,until=entry
        ttl=int(until-time.monotonic())
        if ttl<1:abort(401)
        g.user=take_login(uid,one)
        if not g.user:abort(403,'该云盘账号尚未绑定、无有效授权，或同步状态需要核对')
        name=g.user['login']
        one("select login from desk.account where login=%s for share",(name,))
        if take_login(uid,one)!=g.user:abort(403)
        token=secrets.token_urlsafe(32)
        digest=hashlib.sha256(token.encode()).hexdigest()
        g.c.execute("delete from desk.session where expires<=now() or touched<=now()-interval '30 min'")
        g.c.execute("insert into desk.session(digest,login,expires) values(%s,%s,now()+%s*interval '1 second')",(digest,name,ttl))
        audit('OpenCloud 登录')
        with LOCK:
            prune()
            if len(ACTIVE)>=128:abort(429)
            ACTIVE[digest]=(until,uid,access)
        res=jsonify(token=token)
        res.delete_cookie(TICKET+flow,path='/api/opencloud/session')
        return res
