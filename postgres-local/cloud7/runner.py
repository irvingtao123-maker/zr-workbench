"""No external network. Read active evidence; keep existing declarations intact."""
import os,sys,uuid,logging,time,json,threading,socketserver,traceback
import psycopg
from psycopg.rows import dict_row
from psycopg import sql
import origins,origin_register,desk_refresh,minutes_ai,project_build,upload_tasks,local_project,phase7
from deployment import PROJECT
main=os.environ['PGDATABASE']
if main not in ('zr_parity7','zr_workbench'):raise ValueError('工作台主库不匹配')
def connect(name):
 return psycopg.connect(dbname=name)
def prepare(c):
 import project_access
 project_access.prepare(c)
 origins.prepare(c)
 import investigation
 investigation.prepare(c)
 desk_refresh.prepare(c)
 c.execute("""create table if not exists desk.project_catalog(id text primary key,owner text not null,cloud boolean not null,title text unique not null,ready bool default false,created timestamptz default now());
 grant select on desk.project_catalog to zr_web""")
def refresh(name):
 with connect(name) as c:
    [(pid,status)]=c.execute('select id,status from zr.project').fetchall()
    if str(pid)!=str(PROJECT) or (name!=main and status!='本地独立项目'):
        raise ValueError('工作台项目范围不匹配')
    c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(pid),))
    # Reuse the web/extraction visibility policy, including deleted archive members
    # and files still reachable through another source. The builder owns the project lock.
    with psycopg.connect(dbname=name,user='zr_extract') as reader:
        reader.read_only=True
        visible=[r[0] for r in reader.execute("""select v.id from zr.version v where v.project_id=%s
            and not exists(select from zr.version n where n.prior=v.id)""",(pid,))]
    book=origins.sync(c,pid,visible)
    origin_register.sync(c,pid,book)
    desk_refresh.sync(c,pid,visible)
    project_build.reconcile(c,pid,visible,book)
    if name!=main and visible:
        phase7.run(c,set(visible))
        project_build.dispatch(c,pid)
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
 with connect(main) as c:
    c.execute('set transaction isolation level repeatable read read only')
    children=[r[0] for r in c.execute("select id from desk.project_catalog where ready order by id")]
 if (children and main=='zr_parity7') or len(set(children))!=len(children):
    raise ValueError('项目目录异常或验收库引用了其他项目')
 for name in children:local_project.check(name)
 return [main]+children
def refresh_all():
 # Each call is atomic per project. A failure stops the release before smoke
 # checks; retry replays completed projections safely and skips unused slots.
 for name in projects():refresh(name)
def minutes():
 while True:
    try:
        for db in projects():
            try:minutes_ai.tick(db)
            except Exception as exc:print('project minutes',type(exc).__name__,flush=True)
    except Exception as e:print('minutes',type(e).__name__,flush=True)
    time.sleep(6)
def project_research():
 # Independent databases have no public-network credentials. Query the read-only public cache.
 import investigation
 while True:
    try:
        for db in projects():
            if db==main:continue
            try:
                local_project.check(db)
                investigation.tick(db,cache_only=True)
            except Exception as exc:logging.warning('independent research %s',type(exc).__name__)
    except Exception as exc:logging.warning('research registry %s',type(exc).__name__)
    time.sleep(20)

def watch():
 import center_worker
 threading.Thread(target=create_server,daemon=True).start()
 threading.Thread(target=minutes,daemon=True).start()
 threading.Thread(target=project_research,daemon=True).start()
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
                  union all select file::text,day::text||facts::text from desk.minutes_ai
                  union all select 'hidden:'||file::text,'' from desk.inactive_sources() as x(file)
                  union all select 'source:'||file::text,channel||actor from desk.minute_sources()
                  union all select 'step:'||subject::text,rev::text||decision from desk.case_step
                  union all select 'action:'||id::text,coalesce(parent::text,'')||file::text from desk.case_action
                  union all select 'operator:'||login,level from desk.account where enabled and level='operator'
                  union all select 'approval:'||number,rev::text||state from desk.origin_review
                  union all select id::text,amount::text from zr.line
                ) t""").fetchone()[0]
            if db not in seen or n!=seen[db]:refresh(db);seen[db]=n
        except Exception as e:print('refresh',type(e).__name__,traceback.extract_tb(e.__traceback__)[-1].lineno,flush=True)
    time.sleep(4)
if __name__=='__main__':
 if sys.argv[1]=='init':
    with connect(main) as c:
        prepare(c)
        c.execute('create table if not exists desk.project_pool(id text primary key,used boolean default false)')
    refresh(main)
 elif sys.argv[1]=='once':refresh_all()
 elif sys.argv[1]=='watch':watch()
