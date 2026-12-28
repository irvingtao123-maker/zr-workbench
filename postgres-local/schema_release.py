"""Additive release 6. One transaction and one advisory lock across all migrations."""
from pathlib import Path
import hashlib, sys, subprocess, re, json
import psycopg
from psycopg.rows import tuple_row

ROOT = Path(__file__).resolve().parent
MIGRATIONS = ((6001, 'cloud_archive.sql'), (6002, 'filing.sql'), (6003, 'delivery.sql'), (7001, 'lifecycle.sql'), (7002, 'move.sql'))
# Local team permissions require the provisioned identity directory. Cloud and
# independent project bootstraps keep their own deployment manifest.
if not (ROOT/'deployment.py').exists() and (ROOT/'team_write.sql').is_file():
    MIGRATIONS += ((8001,'team_write.sql'),(8002,'team_visibility.sql'),(8003,'team_reader_scope.sql'),(8004,'team_roles.sql'),(8005,'team_admin.sql'),(8006,'team_labels.sql'),(8007,'team_handlers.sql'),(8008,'team_owner.sql'))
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
    base=repr(cur.fetchall())
    cur.execute("select to_regclass('desk.auto_filing')")
    if cur.fetchone()[0] is None:return checksum(base)
    cur.execute("""select x from (
      select pg_get_functiondef(oid)||proowner::regrole::text x from pg_proc
       where pronamespace='hub'::regnamespace and proname in ('auto_candidate','auto_register')
      union all select pg_get_constraintdef(oid) from pg_constraint where conrelid='desk.auto_filing'::regclass
      union all select pg_get_triggerdef(oid)||tgenabled::text from pg_trigger where tgrelid='desk.auto_filing'::regclass and not tgisinternal
      union all select row_to_json(p)::text from pg_policies p where schemaname='desk' and tablename='auto_filing'
      union all select relrowsecurity::text||relowner::regrole::text from pg_class where oid='desk.auto_filing'::regclass
      union all select concat_ws('|',attname,atttypid::regtype::text,attnotnull,attnum)
       from pg_attribute where attrelid='desk.auto_filing'::regclass and attnum>0 and not attisdropped
      ) t order by x collate "C" """)
    # pg_dump expands the three-column equality into three AND predicates.
    # Normalize just that equivalent spelling, retaining every other ACL detail.
    plain='((v.id = auto_filing.file) AND (v.project_id = auto_filing.project_id) AND (v.sha256 = auto_filing.sha))'
    flat=plain[1:-1]+' AND (v.legacy_id IS NULL)'
    previous=checksum(base+repr([(x.replace(flat,plain+' AND (v.legacy_id IS NULL)'),) for x, in cur.fetchall()]))

    cur.execute("select to_regclass('desk.delivery')")
    if cur.fetchone()[0] is None:return previous
    cur.execute("""select pg_get_functiondef(oid) from pg_proc where pronamespace='desk'::regnamespace
       and proname in ('queue_delivery','delivery_work','delivery_result','retry_delivery')
       union all select polname||pg_get_expr(polqual,polrelid) from pg_policy where polrelid='desk.delivery'::regclass
       union all select pg_get_constraintdef(oid) from pg_constraint where conrelid='desk.delivery'::regclass
       union all select attname||format_type(atttypid,atttypmod)||attnotnull::text from pg_attribute
         where attrelid='desk.delivery'::regclass and attnum>0 and not attisdropped""")
    prior=checksum(previous+repr(sorted(cur.fetchall())))
    cur.execute("select to_regclass('desk.removal')")
    if cur.fetchone()[0] is None:return prior
    cur.execute("""select pg_get_functiondef(oid) from pg_proc where pronamespace='desk'::regnamespace
        and proname in ('bin_ids','bin_action','open_pack','add_member')
        union all select tablename||policyname||coalesce(qual,'') from pg_policies where
         (schemaname='desk' and tablename in ('removal','member','unpack','page_run')) or policyname like 'active_%'
        union all select relname||attname||format_type(atttypid,atttypmod) from pg_attribute join pg_class on attrelid=oid
        where relnamespace='desk'::regnamespace and relname in ('removal','member','unpack','page_run') and attnum>0""")
    last=checksum(prior+repr(sorted(cur.fetchall())))
    cur.execute("select pg_get_functiondef(to_regprocedure('desk.move_work()'))")
    move=cur.fetchone()[0]
    base=checksum(last+move) if move else last
    cur.execute("select pg_get_functiondef(to_regprocedure('hub.can_submit()'))")
    grant=cur.fetchone()[0]
    if not grant:return base
    cur.execute("""select schemaname,tablename,policyname,with_check from pg_policies
        where (schemaname='zr' and tablename in ('object','version','document','location')
        and policyname in ('new_object','writer')) or (schemaname='desk' and tablename='note'
        and policyname='team_append')""")
    result=checksum(base+grant+repr(sorted(cur.fetchall())))
    cur.execute("select pg_get_functiondef(to_regprocedure('hub.reader_files()'))")
    listing=cur.fetchone()[0]
    result=checksum(result+listing) if listing else result
    cur.execute("select pg_get_functiondef(to_regprocedure('hub.project_member()'))")
    member=cur.fetchone()[0]
    if not member:return result
    cur.execute("""select pg_get_functiondef(oid) from pg_proc where
         (pronamespace='desk'::regnamespace and proname in ('check_team_review','retry_intake'))
         or (pronamespace='hub'::regnamespace and proname in ('handlers','retry'))
         union all select row_to_json(p)::text from pg_policies p
         where policyname like 'team_%' or policyname in ('task_rev','new_task','edit_task',
         'activity_add','source_add','task_node_add','case_material_add','task_plan_write')
         union all select pg_get_triggerdef(oid)||tgenabled::text from pg_trigger where tgname='independent_vote'""")
    return checksum(result+member+repr(sorted(cur.fetchall())))

def verify_permissions(cur):
    cur.execute("""select has_table_privilege('zr_web','desk.schema_release','select')
      and not has_table_privilege('zr_web','desk.schema_release','insert,update,delete,truncate')
      and has_table_privilege('zr_web','desk.auto_filing','select')
      and not has_table_privilege('zr_web','desk.auto_filing','insert,update,delete,truncate')
      and has_table_privilege('zr_extract','desk.auto_filing','insert')
      and not has_function_privilege('zr_web','hub.auto_candidate()','execute')
      and not has_function_privilege('zr_web','hub.auto_register(uuid,bigint,text,text,text,bytea)','execute')
      and has_function_privilege('zr_sync','hub.auto_register(uuid,bigint,text,text,text,bytea)','execute')
      and not has_table_privilege('zr_web','desk.cloud_archive','select,insert,update,delete,truncate')
      and (select relrowsecurity from pg_class where oid='desk.delivery'::regclass)
      and not has_function_privilege('zr_web','desk.delivery_work()','execute')
      and has_function_privilege('zr_sync','desk.delivery_work()','execute')
      and not has_table_privilege('zr_web','desk.delivery','insert,update,delete,truncate')
      and has_function_privilege('zr_web','desk.bin_action(jsonb,text,uuid)','execute')
      and not has_function_privilege('zr_web','desk.add_member(uuid,text,text,bigint)','execute')
      and not has_table_privilege('zr_web','desk.removal','insert,update,delete')
      and has_function_privilege('zr_web','hub.archive_info(uuid)','execute')
      and has_function_privilege('zr_web','hub.archive_record(uuid,bigint,uuid,text,uuid)','execute')""")
    if cur.fetchone() != (True,):
        raise RuntimeError('归档或版本表授权异常')

def script(name):
    if not (ROOT/'deployment.py').exists():return (ROOT/name).read_text()
    from deployment import migration
    raw=(ROOT/name).read_text()
    return migration(raw) if name in ('cloud_archive.sql','filing.sql') else raw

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
