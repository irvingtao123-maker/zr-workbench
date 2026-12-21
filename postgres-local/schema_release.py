"""Additive release 6. One transaction and one advisory lock across all migrations."""
from pathlib import Path
import hashlib, sys, subprocess, re, json
import psycopg
from psycopg.rows import tuple_row

ROOT = Path(__file__).resolve().parent
MIGRATIONS = ((6001, 'cloud_archive.sql'),)
LEDGER = """
CREATE TABLE IF NOT EXISTS desk.schema_release (
 version integer PRIMARY KEY,
 script text NOT NULL UNIQUE,
 digest text NOT NULL CHECK(length(digest)=64),
 structure text NOT NULL CHECK(length(structure)=64),
 applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON desk.schema_release FROM PUBLIC,zr_web;
GRANT SELECT ON desk.schema_release TO zr_web;
"""
def checksum(content):
    return hashlib.sha256(content.encode()).hexdigest()

def structure(cur):
    cur.execute("""
    select kind, descr from (
      select 'column' kind,concat_ws('|',attname,atttypid::regtype::text,attnotnull,attnum) descr
       from pg_attribute where attrelid='desk.cloud_archive'::regclass and attnum>0 and not attisdropped
      union all select 'key',pg_get_constraintdef(oid) from pg_constraint where conrelid='desk.cloud_archive'::regclass
      union all select 'trigger',pg_get_triggerdef(oid)||tgenabled::text from pg_trigger
         where tgrelid='desk.cloud_archive'::regclass and not tgisinternal
      union all select 'index',pg_get_indexdef(indexrelid)||indisvalid::text from pg_index where indrelid='desk.cloud_archive'::regclass
      union all select 'rls',relrowsecurity::text||relowner::regrole::text from pg_class where oid='desk.cloud_archive'::regclass
      union all select 'function',pg_get_functiondef(oid)||proowner::regrole::text from pg_proc
         where pronamespace='hub'::regnamespace and proname in ('archive_info','archive_record')
    ) t order by kind collate "C",descr collate "C" """)
    return checksum(repr(cur.fetchall()))

def verify_permissions(cur):
    cur.execute("""select has_table_privilege('zr_web','desk.schema_release','select')
      and not has_table_privilege('zr_web','desk.schema_release','insert,update,delete,truncate')
      and not has_table_privilege('zr_web','desk.cloud_archive','select,insert,update,delete,truncate')
      and has_function_privilege('zr_web','hub.archive_info(uuid)','execute')
      and has_function_privilege('zr_web','hub.archive_record(uuid,bigint,uuid,text,uuid)','execute')""")
    if cur.fetchone() != (True,):
        raise RuntimeError('归档或版本表授权异常')

def script(name):
    from deployment import migration
    raw=(ROOT/name).read_text()
    return migration(raw) if name=='cloud_archive.sql' else raw

def expected():
    return [(v,name,checksum(script(name))) for v,name in MIGRATIONS]

def ensure_schema(c, *, live=False, check=False):
    if not (re.fullmatch(r'zr_desk_test_[a-z0-9_]+',c.info.dbname) or
            (c.info.dbname=='zr_workbench' and (live or check))):
        raise ValueError('目标数据库不符合发布条件')
    with c.transaction(), c.cursor(row_factory=tuple_row) as cur:
        cur.execute("set local lock_timeout='3s'; set local statement_timeout='20s'; set local search_path=pg_catalog")
        if not check:
            cur.execute("select pg_advisory_xact_lock(6781296031)")
            cur.execute('set local role zr_owner')
            cur.execute(LEDGER)
        cur.execute('select version,script,digest,structure from desk.schema_release order by version')
        rows=cur.fetchall()
        plan=expected()
        if [row[:3] for row in rows]!=plan[:len(rows)] or (check and len(rows)!=len(plan)):
            raise RuntimeError('数据库版本与本地发布包不一致')
        if rows and rows[-1][3]!=structure(cur):
            raise RuntimeError('数据库结构与发布记录不一致')
        for version,name,digest in plan[len(rows):]:
            sql=script(name)
            if checksum(sql)!=digest or not re.search(r'^BEGIN;\s',sql,re.M) or not sql.endswith('COMMIT;\n'):
                raise RuntimeError('迁移脚本格式或校验异常')
            cur.execute(sql.split('BEGIN;',1)[1].rsplit('COMMIT;',1)[0])
            cur.execute('insert into desk.schema_release(version,script,digest,structure) values (%s,%s,%s,%s)',
                        (version,name,digest,structure(cur)))
        verify_permissions(cur)
        if not check:
            cur.execute('reset role')
        return len(plan)-len(rows)

if __name__=='__main__':
    if sys.argv[1:] not in (['--apply'],['--check']):
        raise SystemExit('schema_release.py --check | --apply')
    apply=sys.argv[1]=='--apply'
    with psycopg.connect() as c:
        if apply:
            from release_manifest import ensure_release
            ensure_release()
            if c.info.dbname!='zr_workbench' or c.execute(
                 "select count(*) from pg_stat_activity where datname=current_database() and pid<>pg_backend_pid() and backend_type='client backend'").fetchone()[0]:
                raise SystemExit('请先停止工作台及写入进程')
            tool=[sys.executable,'-B',str(ROOT/'disaster.py')]
            pre=json.loads(subprocess.check_output(tool+['backup'],text=True))
            subprocess.run(tool+['verify',pre['id'],pre['sha256']],check=True)
            c.execute("select pg_stat_clear_snapshot()")
            ensure_release()
            if c.execute("select count(*) from pg_stat_activity where datname=current_database() and pid<>pg_backend_pid() and backend_type='client backend'").fetchone()[0]:
                raise SystemExit('迁移前发现业务连接，请先停止工作台')
        print('应用迁移数',ensure_schema(c,live=apply,check=not apply))
