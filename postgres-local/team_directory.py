"""Local OpenCloud Graph client. No saved access tokens, no redirects or proxy."""
import http.client
import json
import secrets
import ssl
from urllib.parse import urlencode, urlsplit, parse_qs
from http.cookies import SimpleCookie
from uuid import UUID
import cloud_oidc as oc


class DirectoryError(Exception):
    pass


def call(method, path, body=None, *, access=None, jar=None):
    if oc.ORIGIN != 'https://localhost:19200' or not path.startswith('/') or path.startswith('//'):
        raise DirectoryError('not loopback')
    ctx = ssl.create_default_context(cafile=str(oc.CERT))
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    c = http.client.HTTPSConnection('localhost', 19200, timeout=7, context=ctx)
    headers = {'Origin': oc.ORIGIN, 'Accept':'application/json'}
    if jar is not None:
        headers['Cookie'] = '; '.join(k+'='+v.coded_value for k,v in jar.items())
        headers['Kopano-Konnect-XSRF'] = '1'
    if access:
        headers['Authorization'] = 'Bearer '+access
    if body is not None:
        headers['Content-Type'] = 'application/json'
    try:
        c.request(method, path, json.dumps(body).encode() if body is not None else None, headers)
        r = c.getresponse()
        if jar is not None:
            for k,v in r.getheaders():
                if k.lower()=='set-cookie':
                    jar.load(v)
        data = r.read(131073)
        if len(data)>131072:
            raise DirectoryError('response length')
        if r.status in (302,303) and jar is not None:
            return r.getheader('Location')
        if r.status not in (200,201,204):
            raise DirectoryError('HTTP '+str(r.status))
        return json.loads(data) if data else {}
    finally:
        c.close()


def login(name, password):
    jar = SimpleCookie()
    result = call('POST','/signin/v1/identifier/_/logon',
                  {'params':[name,password,'1'],'hello':{}},jar=jar)
    if result.get('success') is not True:
        raise DirectoryError('sign in')
    state,nonce,verifier = (secrets.token_urlsafe(32) for _ in range(3))
    args = dict(response_type='code',client_id=oc.CLIENT,redirect_uri=oc.RETURN,
        scope='openid profile',state=state,nonce=nonce,code_challenge_method='S256',
        code_challenge=oc.encode(oc.hashlib.sha256(verifier.encode()).digest()))
    loc = call('GET','/signin/v1/identifier/_/authorize?'+urlencode(args),jar=jar)
    if not isinstance(loc,str) or loc.split('?')[0]!=oc.RETURN:
        raise DirectoryError('callback')
    params = parse_qs(urlsplit(loc).query)
    if params.get('state')!=[state] or 'error' in params:
        raise DirectoryError('state')
    code, = params['code']
    uid,access,_,_ = oc.exchange(code,verifier,nonce)
    return uid,access


def local_owner():
    cfg = oc.CERT.parent.parent
    uid, = [line.partition('=')[2] for line in (cfg/'bootstrap.env').read_text().splitlines()
            if line.startswith('WORKBENCH_BOOTSTRAP_ID=')]
    admin = cfg/'accounts.json'
    if admin.is_symlink() or admin.stat().st_mode & 0o077:
        raise DirectoryError('unsafe config')
    actual,access = login('admin',json.loads(admin.read_bytes())['admin'])
    if actual!=str(UUID(uid)):
        raise DirectoryError('identity mismatch')
    return actual,access


def update_member(subject, login_name, *, display=None, reset=None):
    """Restrict directory writes to a bound UUID with only the normal User app role."""
    uid=str(UUID(str(subject)))
    owner,access=local_owner()
    if uid==owner or (display is None)==(reset is None):
        raise DirectoryError('scope')
    path='/graph/v1.0/users/'+uid
    profile=call('GET',path,access=access)
    roles=call('GET',path+'/appRoleAssignments',access=access)
    if not (profile.get('id')==uid and profile.get('accountEnabled') is True
            and profile.get('onPremisesSamAccountName')==login_name
            and not roles.get('@odata.nextLink')
            and [v['appRoleId'] for v in roles['value']]==['d7beeea8-8ff4-406b-8fb6-ab2dd81e6b11']):
        raise DirectoryError('directory mismatch')
    data={'displayName':display} if reset is None else {'passwordProfile':{'password':reset}}
    call('PATCH',path,data,access=access)
    if display is not None and call('GET',path,access=access).get('displayName')!=display:
        raise DirectoryError('display not confirmed')

def manager_session():
    """Use the project's existing membership API and its normal audit trail."""
    jar = SimpleCookie()
    auth = call('GET','/workbench-api/login',jar=jar)
    if not auth.startswith(oc.ORIGIN+'/signin/v1/identifier/_/authorize?'):
        raise DirectoryError('issuer')
    password = json.loads((oc.CERT.parent.parent/'accounts.json').read_bytes())['admin']
    if not call('POST','/signin/v1/identifier/_/logon',
                {'params':['admin',password,'1'],'hello':{}},jar=jar).get('success'):
        raise DirectoryError('manager')
    args = parse_qs(urlsplit(auth).query)
    args.pop('prompt',None)
    redirect = call('GET','/signin/v1/identifier/_/authorize?'+urlencode(args,doseq=True),jar=jar)
    if not redirect.startswith(oc.ORIGIN+'/workbench-api/callback?'):
        raise DirectoryError('membership callback')
    call('GET',redirect[len(oc.ORIGIN):],jar=jar)
    return jar


def manage_project(name, uid, level, action, *, title=None, password=None, email=None):
    """Manage only the local bound space. Never change a directory administrator."""
    from contextlib import suppress
    owner, token = local_owner()
    jar = manager_session()
    def api(route, payload=None):
        return call('POST' if payload else 'GET','/workbench-api/'+route,payload,jar=jar)
    project='ZR-TRUST'
    try:
        actor=api('session')['user']
        if actor['id']!=owner or actor['role']!='admin' or not any(
                p['id']==project and p['access']=='manager' and p['managedFiles'] and not p['archived']
                for p in api('projects')['projects']):
            raise DirectoryError('project')
        if action=='create':
            row=api('directory-users',dict(username=name,name=title,password=password,email=email))['user']
            if row['username']!=name or row['status']!='pending':
                raise DirectoryError('new member')
            uid=row['id']
        uid=str(UUID(str(uid)))
        if uid==owner:
            raise DirectoryError('owner')
        path='/graph/v1.0/users/'+uid
        profile=call('GET',path,access=token)
        roles=call('GET',path+'/appRoleAssignments',access=token)
        if (profile.get('onPremisesSamAccountName')!=name or profile.get('id')!=uid
                or roles.get('@odata.nextLink') or [x['appRoleId'] for x in roles['value']]!=['d7beeea8-8ff4-406b-8fb6-ab2dd81e6b11']):
            raise DirectoryError('identity')
        member=next((x for x in api('users')['users'] if x['id']==uid),None)
        if not member or member['role'] not in ('lawyer','case_reader','client') or member['username']!=name:
            raise DirectoryError('member')
        role,access=('lawyer','editor') if level=='lawyer' else ('case_reader','viewer')
        def grant(value,version):
            return api('members',dict(projectId=project,userId=uid,access=value,version=version))['members']
        current=next((x for x in api('members?projectId='+project)['members'] if x['userId']==uid),None)
        if current and current['access']!='remove' and (action=='disable' or member['role']!=role or current['access']!=access):
            grant('remove',current['version'])
            current=None
        if action!='disable':
            if member['status'] not in ('active','pending') or not profile['accountEnabled']:
                raise DirectoryError('disabled directory account')
            if member['role']!=role or member['status']!='active':
                api('users',dict(id=uid,role=role,status='active',version=member['version']))
            if not current or current['access']=='remove':
                if not any(x['userId']==uid and x['access']==access for x in grant(access,0)):
                    raise DirectoryError('grant')
        return uid
    finally:
        with suppress(Exception):
            api('logout',{'all':False})
