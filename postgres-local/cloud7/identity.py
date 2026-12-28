"""Linux identity adapter for the existing pinned gateway. No credentials in the package."""
HOST='8.160.173.196'
ORIGIN='https://'+HOST
TEAM=('access','write','visibility','reader_scope','roles','admin','labels','handlers','owner')

def adapt_identity(name,s,once):
    if name=='cloud_oidc.py':
        s=s[:s.index('ORIGIN=')]+"""ORIGIN='https://8.160.173.196'
CLIENT='zr-phase6-pg'
RETURN=ORIGIN+'/workbench/oidc/callback'
CERT=__import__('deployment').CLOUD_HOME/'public-ip.crt'

class PortalConnection(http.client.HTTPSConnection):
    def connect(self):
        import socket
        sock=socket.create_connection(('zr-wulanchabu-portal-1',19436),self.timeout)
        self.sock=self._context.wrap_socket(sock,server_hostname='8.160.173.196')
"""+s[s.index('LOCK='):]
        s=once(s,"PREFIX='/project-desk'","PREFIX='/workbench'")
        return once(s,"http.client.HTTPSConnection('localhost',19200","PortalConnection('8.160.173.196',443")
    if name=='team_directory.py':
        s=once(s,"'https://localhost:19200'",repr(ORIGIN))
        s=once(s,"http.client.HTTPSConnection('localhost', 19200","oc.PortalConnection('8.160.173.196', 443")
        return s.replace('oc.CERT.parent.parent',"oc.CERT.parent/'directory'")
    if name=='team_accounts.py':
        return once(s,"request.host!='localhost:19200'","request.host!='8.160.173.196'")
    if name=='hub_sync.py':
        return s[:s.index('def fetch')]+"""def fetch(scope,known):
    from cloud_bridge_linux import request
    return json.loads(request({'op':'scan','scope':scope,'known':known},440))

"""+s[s.index('def apply'):]
    raise ValueError(name)

def team_sql(get):
    parts=["""do $$begin
    if current_database()<>'zr_workbench' or exists(select from desk.account where level='admin' and enabled)
    or not hub.ready() then raise exception 'check existing owner';end if;
    end$$;"""]
    for step in TEAM:
        sql=get('team_'+step+'.sql')
        if step=='owner':
            # Preserve the credentials and audit identities of every existing cloud account.
            assert sql.count('UPDATE desk.account SET enabled=false,secret=')==1
            sql='\n'.join(line for line in sql.splitlines() if not line.startswith('UPDATE desk.account SET enabled=false,secret='))
            sql=sql.replace('合并经办与团队管理，停用独立管理登录','授权现有经办人管理团队，保留云端账号')
        parts.append('\n'.join(line for line in sql.splitlines() if line not in ('BEGIN;','COMMIT;')))
        parts.append('RESET ROLE;')
    parts.append("""SET LOCAL ROLE zr_owner;
CREATE FUNCTION desk.active_lawyers(pid uuid) RETURNS SETOF text LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog AS $$
 SELECT a.login FROM hub.team t JOIN LATERAL hub.cloud_account(t.subject) a USING(project_id,login,level)
 WHERE t.project_id=pid AND a.level='lawyer'
$$;
REVOKE ALL ON FUNCTION desk.active_lawyers(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.active_lawyers(uuid) TO zr_builder;
RESET ROLE;""")
    return '\n'.join(parts)+'\n'
