"""HTTP boundary for the loopback-only desk. Do not log request content."""
import gzip, os, re, secrets, time, hashlib, zlib
import psycopg
from flask import g,request,abort,jsonify
from werkzeug.exceptions import HTTPException
from psycopg.rows import tuple_row
import cloud_oidc
from schema_release import expected, verify_permissions


# Only fixed, read-only JSON projections. No free text, authentication
# responses or downloads. Review any schema change
# here before adding another route; the key check is a secondary safeguard.
_GZIP_VIEWS = {
    '/api/investigation': ('product_investigation', 'investigation'),
    '/api/center': ('center',),
    '/api/govern': ('overview_fact',),
    '/api/list/files': ('listing',),
}
# Match ASCII field names in one pass without parsing large JSON objects again.
_PRIVATE_FIELD = re.compile(
    rb'"(?:a(?:ccess[_-]?token|pi[_-]?key|uthorization|uth[_-]?token|ctor|ccount)|'
    rb'c(?:lient[_-]?secret|redentials?|ookie|srf(?:[_-]?token)?)|'
    rb's(?:ecret|ession(?:[_-]?(?:token|id))?|igning[_-]?key)|'
    rb'p(?:assword(?:[_-]?hash)?|rivate[_-]?key)|i(?:dentity|d[_-]?token)|'
    rb'user(?:name|[_-]?id)?|token|bearer[_-]?token|login|errors?|refresh[_-]?token)"\s*:')


def _compact_query():
    # Only canonical, server-listed views. The product key is matched to
    # the currently authorised catalog before any 200 response is produced.
    if not request.query_string:
        return True
    if request.path == '/api/investigation':
        return request.query_string==b'view=products' or bool(re.fullmatch(
            rb'view=product&key=[a-f0-9]{64}', request.query_string))
    return request.path == '/api/govern' and bool(re.fullmatch(
        rb'view=(?:core|candidates&page=(?:0|[1-9][0-9]{0,7}))', request.query_string))


def _compress_view(res):
    if (request.method != 'GET' or request.endpoint not in _GZIP_VIEWS.get(request.path, ())
            or not _compact_query() or request.content_length or not g.get('touch_session')
            or 'Range' in request.headers or 'Transfer-Encoding' in request.headers
            or request.cache_control.no_transform or res.status_code != 200
            or res.mimetype != 'application/json' or res.direct_passthrough or res.is_streamed
            or not 4096 <= (res.content_length or 0) <= 32 * 1024**2
            or any(h in res.headers for h in ('Content-Encoding', 'Content-Disposition', 'Content-Range',
                'Set-Cookie', 'Authorization', 'Authentication-Info', 'WWW-Authenticate',
                'X-Auth-Token', 'X-Session-ID', 'X-API-Key', 'X-CSRF-Token',
                'ETag', 'Content-MD5', 'Digest', 'Content-Digest', 'Repr-Digest'))):
        return
    if '*' not in res.vary:
        res.vary.add('Accept-Encoding')
    accepted = request.accept_encodings
    # Require explicit support. Do not opt wildcard-only or ambiguous clients in.
    if (sum(name.lower() == 'gzip' for name, _ in accepted) != 1
            or accepted.best_match(['gzip', 'identity']) != 'gzip'):
        return
    raw = res.get_data()
    if _PRIVATE_FIELD.search(raw.lower()):
        return
    try:
        encoded = gzip.compress(raw, compresslevel=1, mtime=0)
    except (OSError, zlib.error):
        return
    if len(encoded) < len(raw):
        res.set_data(encoded)
        res.content_length = len(encoded)
        res.headers['Content-Encoding'] = 'gzip'


def team_member(app,one):
    return bool(app.config.get('TEAM_ACCOUNTS') and g.cloud and not g.get('shadow')
                and g.user['level'] in ('lawyer','operator') and request.endpoint!='logout'
                and g.c.info.dbname=='zr_workbench' and one('select hub.project_member() ok')['ok'])


def install(app,db,one,get_host):
    gzip_enabled = os.environ.get('ZR_HTTP_GZIP') == '1'

    @app.before_request
    def before():
        g.req_id=secrets.token_hex(12)
        g.req_start=time.monotonic()
        host=get_host()
        if request.host not in (host,'localhost:19200') or request.headers.get('Sec-Fetch-Site')=='cross-site' and request.path.startswith('/api/'):
            abort(403)
        if not request.path.startswith('/api/'):return
        if request.method=='POST':
            origin=cloud_oidc.ORIGIN if request.host=='localhost:19200' else 'http://'+host
            if request.headers.get('Origin')!=origin:abort(403)
            if request.endpoint=='put_chunk':
                if request.mimetype!='application/octet-stream':abort(400)
                request.max_content_length=16*1024**2
                g.body={}
            elif request.path=='/api/upload':
                if request.mimetype!='multipart/form-data':abort(400)
                request.max_content_length=53*1024**2
                request.max_form_parts=4
                g.body={}
            else:
                if not request.is_json:abort(403)
                if request.endpoint=='begin_transfer':request.max_content_length=100000
                if request.endpoint=='recycle':request.max_content_length=16*1024**2
                if request.path.endswith('/share'):request.max_content_length=512000
                g.body=request.get_json()
            if not isinstance(g.body,dict):abort(400)
        if request.endpoint=='health':return
        g.c=db()
        if request.endpoint=='team_recover' and app.config.get('TEAM_ACCOUNTS'):return
        if request.path in ['/api/login','/api/admin/login','/api/setup','/api/opencloud/session','/api/opencloud/ready']:return
        token=request.headers.get('Authorization','')
        if not re.fullmatch('Bearer [A-Za-z0-9_-]{43}',token):abort(401)
        g.digest=hashlib.sha256(token[7:].encode()).hexdigest()
        one("select set_config('desk.session',%s,true)",(g.digest,))
        g.user=one("select * from desk.identity()")
        if not g.user:abort(401)
        # Lock account before session, including against concurrent revocation.
        one("select login from desk.account where login=%s for share",(g.user['login'],))
        if one("select * from desk.identity()")!=g.user:abort(401)
        g.cloud=one('select hub.is_cloud(%s) as value',(g.user['login'],))['value']
        if g.cloud and request.endpoint!='logout':cloud_oidc.require_current(one)
        if (g.cloud and g.user['level']=='reader' and request.method not in ('GET','HEAD')
                and request.endpoint not in ('logout','team_display','team_password')):abort(403)
        # Concurrent read requests hold compatible locks. A logout or revocation
        # must still wait for the in-flight request to finish, and vice versa.
        if not one('select login from desk.session where digest=%s for key share',(g.digest,)):abort(401)
        if one('select * from desk.identity()')!=g.user:abort(401)
        g.touch_session=True
        g.p=g.user['project_id']
        g.name=g.user['login']
        # SSO and the current OpenCloud grant were checked above. Never accept
        # capability flags from the browser or inherit them across databases.
        g.team_work=team_member(app,one)
        g.team_owner=bool(g.team_work and g.user['level']=='operator' and request.host=='localhost:19200'
                          and one('select hub.is_team_owner() ok')['ok'])
        if app.config.get('UNIFIED_LOCAL'):
            import unified
            unified.route(db,one)
            g.directory_admin=bool(app.config.get('TEAM_ACCOUNTS') and not g.get('shadow') and g.user['level']=='admin')
        if request.endpoint in ('upload','finish_transfer') and request.headers.get('X-Desk-Local-Minutes')=='1':
            one("select set_config('desk.skip_minutes','1',true)")
        if g.user['level']=='guest' and request.endpoint not in {'home','logout','change_password','shares','read_share'}:abort(403)

    @app.after_request
    def finish(res):
        no_transform = res.cache_control.no_transform
        res.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
            'Referrer-Policy':'no-referrer','Cross-Origin-Resource-Policy':'same-origin',
            'Content-Security-Policy':"default-src 'self'; img-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        if g.get('c') and (res.status_code<400 or g.get('failed_login')):
            try:
                if g.get('touch_session'):
                    conn=g.get('primary') or g.c
                    # One heartbeat per session is enough. Keep the authorization
                    # locks above, but don't queue 11 readers on the same write.
                    conn.execute("""update desk.session set touched=greatest(touched,clock_timestamp())
                        where digest in (select digest from desk.session where digest=%s
                        and touched < clock_timestamp()-interval '10 seconds'
                        for no key update skip locked)""",(g.digest,))
                if g.get('shadow'):
                    g.c.execute("delete from desk.session where digest=%s",(g.shadow,))
                # Keep primary account/session/grant locks until child writes are durable.
                g.c.commit()
                if g.get('shadow'):g.primary.commit()
            except psycopg.Error:
                g.error_class='CommitFailed'
                try:g.c.rollback()
                except psycopg.Error:pass
                res.set_data(jsonify(error='数据未能提交，请刷新核对').get_data())
                res.mimetype='application/json'
                res.status_code=503
                res.headers['Cache-Control']='no-store'
        # Release DB locks first, and never transform a failed commit's error.
        if no_transform:
            res.cache_control.no_transform = True
        elif gzip_enabled:
            _compress_view(res)
        res.headers['X-Request-ID']=g.req_id
        ms=int((time.monotonic()-g.req_start)*1000)
        if res.status_code>=500 or ms>=2000:
            app.logger.warning('request=%s handler=%s status=%d ms=%d reason=%s',
                g.req_id,request.endpoint or 'unknown',res.status_code,ms,g.get('error_class','-'))
        return res
    @app.teardown_request
    def close(_):
        if g.get('primary'):g.primary.close()
        if g.get('c'):g.c.close()
    @app.errorhandler(Exception)
    def error(e):
        if isinstance(e,HTTPException) and e.code==507:return jsonify(error=e.description),507
        code=e.code if isinstance(e,HTTPException) else 503
        if code==503:g.error_class=type(e).__name__
        msg={400:'请检查输入',401:'登录失效，请重新登录',403:'没有操作权限',404:'未找到记录',409:'记录已变更，请刷新再试',429:'尝试过多，请 5 分钟后再试'}
        if isinstance(e,(psycopg.errors.LockNotAvailable,psycopg.errors.QueryCanceled)) and request.method=='GET':
            return jsonify(error='项目正在更新，请稍后刷新'),503,{'Retry-After':'1'}
        if isinstance(e,psycopg.errors.LockNotAvailable):
            if request.path in ('/api/upload','/api/login','/api/admin/login') and not g.get('failed_login'):
                # No retries on a lost reply, uncertain commit, or invalid password.
                for conn in (g.get('c'),g.get('primary')):
                    if conn is not None:conn.rollback()
                return jsonify(error='项目忙，请稍后重试'),503,{'Retry-After':'1','X-Desk-Retry':'lock-rollback'}
        return jsonify(error=e.description if isinstance(e,HTTPException) and any('\u4e00'<=c<='\u9fff' for c in str(e.description)) else msg.get(code,'请求未完成，请稍后重试')),code


    @app.get('/api/healthz')
    def health():
        try:
            with db() as c:
                with c.cursor(row_factory=tuple_row) as cur:
                    cur.execute("select version,script,digest from desk.schema_release order by version")
                    if cur.fetchall()!=expected():return dict(ready=False),503
                    cur.execute("select 'desk.cloud_archive'::regclass, 'hub.job'::regclass, 'desk.case_material'::regclass, 'desk.task_node'::regclass")
                    verify_permissions(cur)
            return dict(ready=True)
        except (psycopg.Error,RuntimeError,OSError) as e:
            g.error_class=type(e).__name__
            return dict(ready=False),503
