"""No external network. Read active evidence; keep existing declarations intact."""
import os,sys,uuid,logging,time,json,threading,socketserver,traceback
import psycopg
from psycopg.rows import dict_row
from psycopg import sql
import origins,desk_refresh,minutes_ai,project_build,upload_tasks,local_project,phase7
from deployment import PROJECT
main=os.environ['PGDATABASE']
assert main in ('zr_parity7','zr_workbench')
def connect(name):
 return psycopg.connect(dbname=name)
def prepare(c):
 origins.prepare(c)
 desk_refresh.prepare(c)
 c.execute("""create table if not exists desk.project_catalog(id text primary key,owner text not null,cloud boolean not null,title text unique not null,ready bool default false,created timestamptz default now());
 grant select on desk.project_catalog to zr_web;
 insert into desk.minute_jobs(file) select file from desk.delivery on conflict do nothing""")
def refresh(name):
 with connect(name) as c:
    pid,status=c.execute('select id,status from zr.project').fetchone()
    assert str(pid)==str(PROJECT)
    if name!=main:assert status=='本地独立项目'
    c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(pid),))
    visible=[r[0] for r in c.execute("""select v.id from zr.version v where not exists(select from zr.version n where n.prior=v.id)
      and (v.legacy_id is not null or not exists(select from desk.delivery y where y.file=v.id)
        or exists(select from desk.delivery y where y.file=v.id and not exists(select from desk.removal z where (z.project_id,z.path)=(y.project_id,y.path) and z.desired<>'恢复')))""")]
    if not visible:return
    book=origins.sync(c,pid,visible)
    print('ledger',len(book['rows']),book['total'],sum(bool(x.get('shares')) for x in book['rows']),sum(bool(x.get('payment')) for x in book['rows']),flush=True)
    desk_refresh.sync(c,pid,visible)
    if name!=main:
        project_build.progress(c,pid,'s2','已收到案卷，自动开始资料建档。')
        phase7.run(c,set(visible))
        project_build.dispatch(c,pid)
    if any(x.get('shares') for x in book['rows']):
        project_build.progress(c,pid,'s3','已关联份额凭证，进入逐笔核对。尚未确认递交。')
 upload_tasks.sync(name,'1970-01-01')
def new(title,login,cloud):
 with connect(main) as c:
    if not c.execute("select 1 from desk.account where enabled and login=%s and level in ('operator','admin')",(login,)).fetchone():return
    name=c.execute("select id from desk.project_pool where not used order by id limit 1 for update").fetchone()
    if not name:return
    name=name[0];local_project.check(name)
    c.execute("insert into desk.project_catalog(id,owner,cloud,title) values(%s,%s,%s,%s)",(name,login,cloud,title))
    with connect(name) as db:
        assert db.execute("select status from zr.project").fetchall()==[('本地独立项目',)]
        db.execute("update zr.project set name=%s",(title,))
    c.execute("update desk.project_pool set used=true where id=%s",(name,))
    c.execute("update desk.project_catalog set ready=true where id=%s",(name,))
 return name
class Create(socketserver.StreamRequestHandler):
 def handle(self):
    self.request.settimeout(5)
    title,login,cloud=json.loads(self.rfile.readline(2048))
    if type(title)!=str or not 0<len(title)<=80 or type(cloud)!=bool:return
    self.wfile.write((new(title,login,cloud) or 'error').encode())
def create_server():
 path='/state/desk-create.sock'
 if os.path.exists(path):os.unlink(path)
 server=socketserver.UnixStreamServer(path,Create)
 os.chmod(path,0o600)
 server.serve_forever()
def projects():
 with connect(main) as c:return [main]+[r[0] for r in c.execute("select id from desk.project_catalog where ready")]
def minutes():
 while True:
    try:
        for db in projects():
            try:minutes_ai.tick(db)
            except Exception as exc:print('project minutes',type(exc).__name__,flush=True)
    except Exception as e:print('minutes',type(e).__name__,flush=True)
    time.sleep(6)
def watch():
 import center_worker
 threading.Thread(target=create_server,daemon=True).start()
 threading.Thread(target=minutes,daemon=True).start()
 seen={}
 while True:
    for db in projects():
        try:
            if db!=main:
                with psycopg.connect(dbname=db,user='zr_extract',row_factory=dict_row,autocommit=True) as c:center_worker.ingest(c)
            with connect(db) as c:
                # Ignore output-only statement triggers emitted by the builder itself.
                n=c.execute("""select md5(string_agg(t::text,'|' order by t::text)) from (
                  select id::text as k,prior::text as v from zr.version
                  union all select file::text,sha::text||engine from desk.extraction
                  union all select path,desired from desk.removal
                  union all select file::text,path from desk.delivery
                  union all select file::text,facts::text from desk.minutes_ai
                  union all select id::text,amount::text from zr.line
                ) t""").fetchone()[0]
            if n!=seen.get(db):refresh(db);seen[db]=n
        except Exception as e:print('refresh',type(e).__name__,traceback.extract_tb(e.__traceback__)[-1].lineno,flush=True)
    time.sleep(4)
if __name__=='__main__':
 if sys.argv[1]=='init':
    with connect(main) as c:
        prepare(c)
        c.execute('create table if not exists desk.project_pool(id text primary key,used boolean default false)')
    refresh(main)
 elif sys.argv[1]=='once':refresh(main)
 elif sys.argv[1]=='watch':watch()
