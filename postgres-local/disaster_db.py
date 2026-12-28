"""PostgreSQL 16 only. Exports a consistent snapshot and restores into a fresh cluster."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import subprocess

import psycopg
from psycopg import sql

BIN = Path('/opt/homebrew/opt/postgresql@16/bin')
USER = pwd.getpwuid(os.getuid()).pw_name
DB = 'zr_workbench'
PROJECT = re.compile(r'zr_project_[a-f0-9]{12}')
PORT = 55439
ROLES = ('zr_reader', 'zr_operator', 'zr_owner', 'zr_web', 'zr_extract', 'zr_sync')


class Failure(Exception):
    """Safe diagnostic codes only."""


def require(test, code):
    if not test:
        raise Failure(code)


def pg(home, tool, *args, output=subprocess.DEVNULL):
    # Never inherit PGHOSTADDR, PGOPTIONS, PGSERVICE or password variables.
    env = dict(PATH='/usr/bin:/bin', HOME=str(home), PGUSER=USER, PGDATABASE=DB,
               PGHOST=str(home/'socket'), PGPORT=str(PORT), PGPASSFILE=str(home/'.peer-only'), LC_ALL='C')
    result = subprocess.run([BIN/tool, *args], env=env, stdout=output, stdin=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=900, check=False)
    require(result.returncode == 0, 'failed_' + tool)


@contextmanager
def connection(home, name=DB):
    with psycopg.connect(dbname=name, host=str(home/'socket'), hostaddr='', user=USER,
                         port=PORT, passfile=str(home/'.peer-only'), connect_timeout=8, autocommit=True) as db:
        # Confirm the socket points at our own cluster before issuing even administrative SQL.
        path, version, local = db.execute("""
          select current_setting('data_directory'),current_setting('server_version_num')::int,
                 inet_server_addr() is null""").fetchone()
        require(local and Path(path).resolve() == (home/'data').resolve()
                and 160000 <= version < 170000, 'wrong_cluster')
        yield db


def project_names(home):
    with connection(home, 'postgres') as db, db.transaction():
        db.execute('set transaction isolation level repeatable read read only')
        return tuple(row[0] for row in db.execute(
            "select datname from pg_database where datname ~ %s order by datname",
            ('^' + PROJECT.pattern + '$',)) if PROJECT.fullmatch(row[0]))


def permissions(db):
    roles = db.execute("""
      select rolname,rolcanlogin,has_database_privilege(rolname,current_database(),'connect'),
             rolsuper or rolbypassrls or rolcreatedb or rolcreaterole or rolreplication
             or not rolinherit or rolconfig is not null or rolconnlimit <> -1 or rolvaliduntil is not null
      from pg_roles where left(rolname,3)='zr_' order by 1""").fetchall()
    require({row[0] for row in roles} == set(ROLES) and not any(row[3] for row in roles),
            'review_role_changes')
    members = db.execute("""
      select g.rolname,m.rolname,admin_option or not inherit_option or not set_option
      from pg_auth_members a join pg_roles g on a.roleid=g.oid join pg_roles m on a.member=m.oid
      where left(g.rolname,3)='zr_' or left(m.rolname,3)='zr_' order by 1,2""").fetchall()
    require(all(g in ROLES and m in ROLES and not extra for g,m,extra in members),
            'review_memberships')
    grants = db.execute("""
      select case when grantee=0 then 'PUBLIC' else pg_get_userbyid(grantee)::text end,
             privilege_type,is_grantable
        from pg_database, lateral aclexplode(coalesce(datacl,acldefault('d',datdba)))
        where datname=current_database() and grantee<>datdba order by 1,2""").fetchall()
    # local_project.create revokes PUBLIC CONNECT only. Never relax the primary's ACL.
    child = PROJECT.fullmatch(db.info.dbname)
    temporary = ('PUBLIC', 'TEMPORARY', False)
    require(all((role in ROLES and privilege == 'CONNECT' and not opt)
                or (child and (role, privilege, opt) == temporary)
                for role, privilege, opt in grants), 'review_database_grants')
    result = dict(roles=[[role,login,connect] for role,login,connect,_ in roles],
                  members=[[g,m] for g,m,_ in members],
                  connect=[r[0] for r in grants if r[1] == 'CONNECT'])
    if child:
        result['public_temp'] = temporary in grants
    return result


def binding_policy(row):
    """Canonicalize only pg_dump's associative AND flattening of this row predicate."""
    if row[:3] != ('desk','asset_binding','binding_add') or not row[-1]:
        return row
    match='(a.project_id = asset_binding.project_id) AND (a.id = asset_binding.subject)'
    next_term=" AND (a.kind = '调查记录'::text)"
    return (*row[:-1],row[-1].replace(match+next_term,'('+match+')'+next_term))


def fingerprint(db, version=3, *, prior_controls=None):
    db.execute("set local timezone = 'UTC'")
    db.execute("set local search_path = pg_catalog")
    db.execute("set local row_security = off")
    tables = {}
    for schema, table, owner, rls, forced in db.execute("""
        select nspname,relname,pg_get_userbyid(relowner),relrowsecurity,relforcerowsecurity
        from pg_class c join pg_namespace n on n.oid=c.relnamespace
        where nspname !~ '^pg_' and nspname<>'information_schema' and relkind in ('r','p','m')
        order by 1,2"""):
        name = schema + '.' + table
        require(name not in tables, 'ambiguous_table')
        h = hashlib.sha256()
        count = 0
        if name != 'desk.session':
            hashes = sql.SQL("select sha256(convert_to(to_jsonb(t)::text,'UTF8')) as digest "
                             "from {} as t order by digest").format(sql.Identifier(schema, table))
            # Keep multiplicities. Sorted row hashes avoid ordering and locale dependence.
            for (digest,) in db.execute(hashes):
                h.update(digest)
                count += 1
        tables[name] = [count, h.hexdigest(), owner, rls, forced]
    # PostgreSQL reparses a BETWEEN followed by AND as a flattened boolean
    # expression on restore. Canonical pretty-print removes only redundant
    # parentheses, retaining names, validation state and expression semantics.
    # pg_dump may replace an explicit owner-only default ACL with a NULL ACL.
    # Expand both to their effective grants. Preserve explicit empty ACLs.
    acl = """select nspname,relname,case when grantee=0 then 'PUBLIC' else pg_get_userbyid(grantee)::text end,
                  privilege_type,is_grantable from pg_class c join pg_namespace n on n.oid=c.relnamespace,
                  lateral aclexplode(c.relacl)
           where nspname !~ '^pg_' and nspname<>'information_schema' order by 1,2,3,4,5"""
    if version>=3:
        acl=acl.replace("aclexplode(c.relacl)", """aclexplode(coalesce(c.relacl,
            acldefault(case when c.relkind='S' then 'S'::"char" else 'r'::"char" end,c.relowner)))""").replace(
            'where nspname', "where c.relkind in ('r','p','m','v','f','S') and nspname")
    controls = []
    for query in (
        """select schemaname,tablename,policyname,permissive,roles,cmd,qual,with_check
           from pg_policies order by 1,2,3""",
        acl,
        """select nspname,relname,conname,convalidated,pg_get_constraintdef(k.oid,true)
           from pg_constraint k join pg_class c on c.oid=k.conrelid join pg_namespace n on n.oid=c.relnamespace
           where nspname !~ '^pg_' and nspname<>'information_schema' order by 1,2,3""",
    ):
        records=db.execute(query).fetchall()
        if not controls:
            # pg_dump flattens the three-column tuple equality in the intake policy.
            # Match only that clause, including the following legacy predicate.
            plain='((v.id = auto_filing.file) AND (v.project_id = auto_filing.project_id) AND (v.sha256 = auto_filing.sha))'
            flat=plain[1:-1]+' AND (v.legacy_id IS NULL)'
            records=[(*row[:-1],row[-1].replace(flat,plain+' AND (v.legacy_id IS NULL)'))
                     if row[:3]==('desk','auto_filing','intake') and row[-1] else row for row in records]
            # A pre-fix snapshot may already contain the flattened spelling.
            # Retain that exact digest if it matches. Never ignore a difference.
            if not prior_controls or hashlib.sha256(json.dumps(records).encode()).hexdigest()!=prior_controls[0]:
                records=[binding_policy(row) for row in records]
        controls.append(hashlib.sha256(json.dumps(records).encode()).hexdigest())
    if version>=3:
        procedures=db.execute("""select n.nspname,p.proname,pg_get_function_identity_arguments(p.oid),
            pg_get_userbyid(p.proowner),p.prosecdef,pg_get_functiondef(p.oid),
            case when grantee=0 then 'PUBLIC' else pg_get_userbyid(grantee)::text end,privilege_type,is_grantable
            from pg_proc p join pg_namespace n on n.oid=p.pronamespace
            left join lateral aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) on true
            where n.nspname in ('zr','desk','hub','vault') and p.prokind in ('f','p')
            order by 1,2,3,7,8,9""").fetchall()
        controls.append(hashlib.sha256(json.dumps(procedures).encode()).hexdigest())
    return dict(tables=tables, controls=controls, permissions=permissions(db))


def evidence(db):
    name = db.info.dbname
    require(name == DB or PROJECT.fullmatch(name), 'unexpected_project')
    versions = db.execute("""
      select v.id::text,v.sha256,v.size_bytes,l.space,l.path,
             case when c.file is null then null else
             octet_length(c.body)=v.size_bytes and encode(sha256(c.body),'hex')=v.sha256 end
        from zr.version v left join zr.location l on (l.project_id,l.file)=(v.project_id,v.id)
        left join desk.content c on (c.project_id,c.file)=(v.project_id,v.id)
        order by v.id,l.space,l.path""").fetchall()
    originals, uploads = [], 0
    for key, digest, size, space, path, body_ok in versions:
        require(bool(re.fullmatch('[a-f0-9]{64}', digest)) and size >= 0 and path, 'version_invalid')
        if space == '原件库':
            require(path==digest and body_ok is None,'blob_invalid')
            originals.append(dict(id=key,path=f'case-files/{name}/{digest}',sha=digest,size=size))
        elif space == '上传库':
            require(body_ok, 'upload_mismatch')
            uploads += 1
        else:
            require(space == '本地案卷' and body_ok is None, 'location_invalid')
            originals.append(dict(id=key, path=path, sha=digest, size=size))
    require(uploads == db.execute("select count(*) from desk.content").fetchone()[0], 'upload_count')
    unlinked = db.execute("select count(*) from hub.file where state='正常' and local_id is null").fetchone()[0]
    return dict(originals=originals, uploads=uploads, cloud_unlinked=unlinked)


def authorization(db):
    """Account changes, revocations and re-grants all invalidate a backup.

    Bindings heartbeat continuously. Include their permission payload, not the
    heartbeat timestamp. Project grants are append-only and include history.
    """
    h = hashlib.sha256()
    for table in ('desk.account', 'desk.project_reviewer', 'hub.binding', 'hub.principal', 'hub.signin', 'hub.team', 'hub.protected'):
        if not db.execute('select to_regclass(%s) is not null', (table,)).fetchone()[0]:
            continue
        h.update(table.encode())
        payload = sql.SQL("to_jsonb(t) - 'checked'") if table == 'hub.binding' else sql.SQL("to_jsonb(t)")
        query = sql.SQL("select sha256(convert_to(({})::text,'UTF8')) as d from {} t order by d").format(
            payload, sql.Identifier(*table.split('.')))
        for digest, in db.execute(query):
            h.update(digest)
    return h.hexdigest()


def authorization_version(home):
    with connection(home) as db, db.transaction():
        db.execute('set transaction isolation level repeatable read read only')
        db.execute("set local timezone='UTC'")
        return authorization(db)


def snapshot(home, dump, name=DB):
    require(name == DB or PROJECT.fullmatch(name), 'unexpected_project')
    with connection(home, name) as db, db.transaction():
        db.execute('set transaction isolation level repeatable read read only')
        snapshot_id, size = db.execute("select pg_export_snapshot(),pg_database_size(current_database())").fetchone()
        data = dict(**fingerprint(db), **evidence(db), db_size=size)
        if name == DB:
            db.execute("set local timezone='UTC'")
            data['auth_version'] = authorization(db)
        pg(home, 'pg_dump', '-w', '-Fc', '--snapshot', snapshot_id,
           '--exclude-table-data=desk.session', '-d', name, output=dump)
        return data


@contextmanager
def isolated(home):
    """home must be a newly created, empty and private staging directory."""
    require(not any(home.iterdir()) and not re.search(r"['\n\r]", str(home)), 'unsafe_stage')
    data = home/'data'
    sock = home/'socket'
    sock.mkdir(mode=0o700)
    require(len(os.fsencode(sock)) < 88, 'socket_too_long')
    pg(home, 'initdb', '-D', data, '--auth-local=peer', '--auth-host=reject', '--locale=C',
       '-E', 'UTF8', '--data-checksums', '-N')
    with (data/'postgresql.conf').open('a') as f:
        f.write(f"\nlisten_addresses = ''\nunix_socket_directories = '{sock}'\n"
                f"unix_socket_permissions = 0700\nport = {PORT}\nshared_buffers = '32MB'\n"
                "log_min_error_statement = 'panic'\nlog_parameter_max_length_on_error = 0\n")
    try:
        pg(home, 'pg_ctl', '-D', data, '-l', home/'recovery.log', '-w', 'start')
        with connection(home, 'postgres') as admin:
            admin.execute('create database zr_workbench template template0')
            admin.execute('revoke all on database zr_workbench from public')
        yield home
    finally:
        if (data/'postmaster.pid').exists():
            pg(home, 'pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop')


def restore(home, data, dump, projects=None):
    projects = projects or {}
    require(set(projects) == set(data.get('projects', {}))
            and all(PROJECT.fullmatch(name) for name in projects), 'unexpected_project')
    with isolated(home):
        perms = data['permissions']
        with connection(home) as db:
            for role, login, _ in perms['roles']:
                require(role in ROLES, 'unexpected_role')
                db.execute(sql.SQL('create role {} ' + ('login' if login else 'nologin')).format(sql.Identifier(role)))
            for group, member in perms['members']:
                db.execute(sql.SQL('grant {} to {}').format(sql.Identifier(group), sql.Identifier(member)))
            for name, part in [(DB, data), *data.get('projects', {}).items()]:
                database = sql.Identifier(name)
                if name != DB:
                    db.execute(sql.SQL('create database {} template template0').format(database))
                    db.execute(sql.SQL('revoke all on database {} from public').format(database))
                    if part['permissions']['public_temp']:
                        db.execute(sql.SQL('grant temporary on database {} to public').format(database))
                for role in part['permissions']['connect']:
                    require(role in ROLES, 'unexpected_role')
                    db.execute(sql.SQL('grant connect on database {} to {}').format(database, sql.Identifier(role)))
        for name, path in [(DB, dump), *projects.items()]:
            part = data if name == DB else data['projects'][name]
            pg(home, 'pg_restore', '-w', '--exit-on-error', '--single-transaction', '-d', name, path)
            with connection(home, name) as db, db.transaction():
                db.execute("set transaction isolation level repeatable read read only")
                require(db.execute("select count(*) from desk.session").fetchone()[0] == 0, 'active_session')
                for key, value in {**fingerprint(db, data['format'], prior_controls=part.get('controls')), **evidence(db)}.items():
                    require(value == part[key], 'restore_mismatch_' + key)

                if name==DB and data.get('platform'):
                    require(authorization(db)==data['auth_version'],'restored_authorization_mismatch')
                    require(not db.execute("select has_table_privilege('zr_web','hub.team','select')").fetchone()[0],
                            'team_hashes_exposed')
                    require(db.execute('select count(*) from hub.team').fetchone()[0]==data['tables']['hub.team'][0],
                            'team_members_missing')
