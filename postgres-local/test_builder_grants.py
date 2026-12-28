"""Synthetic-only test. No production hosts or secrets; use the project's ephemeral PG16 fixture."""
from pathlib import Path
import tempfile,unittest
from contextlib import contextmanager
from decimal import Decimal
S=Path(__file__).resolve().parent
BASE=Path('/private/tmp')
import disaster_db as db
from psycopg import errors
import origins,origin_register as register
import phase7,uuid
from test_origin_register import documents,proposal,PROJECT,key,with_award
from flask import Flask,g
app=Flask(__name__)
def code(name):return (S/name).read_text()
NAME='zr_project_123456abcdef'
@contextmanager
def isolated_user(path,name,who):
    assert path.parent==BASE and name in (NAME,db.DB)
    assert who in ('zr_builder','zr_web')
    with db.connection(path,name) as c:
        c.execute('set session authorization '+who)
        assert c.execute("select session_user,current_user").fetchone()==(who,who)
        assert c.execute("select rolsuper or rolbypassrls from pg_roles where rolname=current_user").fetchone()==(False,)
        yield c

def schema(c):
    c.execute(code('setup.sql').split('\\ir')[0])
    c.execute("create role zr_web login; create role zr_builder login nosuperuser nobypassrls; grant connect on database zr_workbench to zr_builder")
    for name in ('schema.sql','v2.sql','service.sql'):c.execute(code(name))
    c.execute(code('claims.sql').splitlines()[1])
    # Unrelated desk schema stand-ins are needed only for grants.sql to apply all grants.
    for name in ('delivery','removal','extraction','case_step','case_action','task_plan','task_node','project_progress','progress_basis','refresh_tick','refresh_event','minute_jobs','minutes_ai','register_hold','project_catalog','project_pool','research_archive','asset_path','asset_link','research_source'):
        c.execute(f"create table desk.{name}(id integer)")
    c.execute("create table desk.research_run(id bigint,status text,result jsonb)")
    origins.prepare(c)
    register.prepare(c)

def seed(c):
    with c.transaction():
        c.execute("set constraints all deferred")
        for i in [2,3,4]:
            c.execute("insert into zr.object(id,project_id,kind) values(%s,%s,'party')",(key(i),PROJECT))
            c.execute("insert into zr.party(id,project_id,name,kind,status) values(%s,%s,%s,'test','test')",(key(i),PROJECT,'相对方待核' if i==3 else 'synthetic'))
        c.execute("insert into zr.object(id,project_id,kind) values(%s,%s,'project')",(PROJECT,PROJECT))
        c.execute("insert into zr.project(id,project_id,name,client,debtor,lead,phase,stage,status) values(%s,%s,'synthetic',%s,%s,%s,'s1','preparation','本地独立项目')",(PROJECT,PROJECT,key(2),key(3),key(4)))
        for i in (10,11,12,13,14,15,16,17,18):
            c.execute("insert into zr.object(id,project_id,kind) values(%s,%s,'document'),(%s,%s,'version')",(key(i+20),PROJECT,key(i),PROJECT))
            c.execute("insert into zr.document(id,project_id,title,kind,batch,access) values(%s,%s,'synthetic','synthetic','synthetic','synthetic')",(key(i+20),PROJECT))
            c.execute("insert into zr.version(id,project_id,doc,edition,sha256,signed,readable) values(%s,%s,%s,1,%s,'test','test')",(key(i),PROJECT,key(i+20),str(i)*32))
        for user,role in [('handler','operator'),('reviewer','lawyer'),('viewer','reader')]:
            c.execute("insert into desk.account(login,secret,project_id,level) values(%s,'!',%s,%s)",(user,PROJECT,role))
            c.execute("insert into desk.session(digest,login,expires) values(%s,%s,now()+interval '5 min')",('synthetic-'+user,user))

class Grants(unittest.TestCase):
    def test_a04(self):
        print(origins.REV,flush=True)
        with tempfile.TemporaryDirectory(dir=BASE,prefix='a') as tmp:
            self.home=Path(tmp)
            with db.isolated(self.home),db.connection(self.home,'postgres') as ctl:
                with db.connection(self.home) as main:
                    schema(main)
                    seed(main)
                    with isolated_user(self.home,db.DB,'zr_builder') as worker:
                        with self.assertRaises(errors.InsufficientPrivilege):origins.persist_drafts(worker,PROJECT,{'rows':[]})
                    with main.transaction():
                        main.execute(code('cloud7/grants.sql'))
                        main.execute(code('cloud7/grants.sql'))
                ctl.execute("create database "+NAME+" template template0")
                ctl.execute("revoke all on database "+NAME+" from public;grant connect on database "+NAME+" to zr_web,zr_builder")
                archive=self.home/'child.schema'
                db.pg(self.home,'pg_dump','-Fc','--schema-only','-f',archive,db.DB)
                db.pg(self.home,'pg_restore','--exit-on-error','-d',NAME,archive)
                with db.connection(self.home,NAME) as child:
                    # Child-only grants from the shipped isolated pool provisioning step.
                    s=code('cloud7/pool.sh').split('grant update(rev) on zr.object',1)[1].split('\nSQL\n',1)[0]
                    child.execute('grant update(rev) on zr.object'+s)
                    seed(child)
                    self.task_titles(NAME,'fresh')
                    # Simulate the previous release's permissive title policy,
                    # missing parent revision grant, and pre-existing case data.
                    child.execute("""drop policy builder_child_task_rev on zr.object;
                        drop policy builder_child_title on zr.task;
                        create policy builder_child_title on zr.task for update to zr_builder
                          using(step='filing-reconcile' and status='待办理');
                        revoke update(title) on zr.task from zr_builder""")
                    child.execute(code('cloud7/grants.sql'))
                    child.execute(code('cloud7/grants.sql'))
                    self.task_titles(NAME,'upgraded')
                with isolated_user(self.home,db.DB,'zr_builder') as main:
                    self.assertFalse(main.execute("select has_column_privilege('zr.task','title','update')").fetchone()[0])
                for name in [db.DB,NAME]:
                    with self.subTest(name=name):
                        self.check(name)
    def task_titles(self,name,stage):
        with isolated_user(self.home,name,'zr_builder') as conn:
            with conn.transaction(),conn.cursor() as cur:
                for suffix,step,status,source in (
                    ('candidate','filing-reconcile','待办理','p7:'),
                    ('manual','filing-reconcile','待办理','manual:'),
                    ('different','其他事项','待办理','p7:'),
                    ('finished','filing-reconcile','已完成','p7:')):
                    topic=stage+suffix
                    task=uuid.uuid5(PROJECT,'task:p7:'+topic)
                    cur.execute("insert into zr.object(id,project_id,kind,source_key) values(%s,%s,'task',%s)",
                                (task,PROJECT,source+topic))
                    cur.execute("insert into zr.task(id,project_id,step,title,owner,status) values(%s,%s,%s,'原始',%s,%s)",
                                (task,PROJECT,step,key(4),status))
                    cur.execute("update zr.object set rev=rev+1 where id=%s",(task,))
                    self.assertEqual(cur.rowcount,0)
                    self.assertEqual(phase7.refresh_title(cur,PROJECT,topic,'原始','自动修订'),suffix=='candidate')
                    cur.execute("update zr.task set title='不应覆盖' where id=%s",(task,))
                    self.assertEqual(cur.rowcount,0)
                    cur.execute("select t.title,o.rev from zr.task t join zr.object o using(id) where t.id=%s",(task,))
                    self.assertEqual(cur.fetchone(),('自动修订',2) if suffix=='candidate' else ('原始',1))

    def check(self,name):
        with isolated_user(self.home,name,'zr_builder') as c,isolated_user(self.home,name,'zr_web') as w:
            def web(login): w.execute("select set_config('desk.session',%s,false)",('synthetic-'+login,))
            def drafts(conn):return conn.execute('select principal,interest from desk.origin_claim_draft').fetchall()
            web('handler')
            self.assertEqual([],drafts(w))
            for login in ('handler','reviewer','viewer'):
                web(login)
                for q in ('delete from desk.origin_claim_draft','update desk.origin_claim_draft set interest=0','insert into desk.origin_claim_draft default values'):
                    with self.assertRaises(errors.InsufficientPrivilege):w.execute(q)
            self.assertFalse(c.execute("select has_column_privilege(current_user,'desk.account','secret','SELECT')").fetchone()[0])
            book=origins.ledger(with_award(documents()))
            smaller=origins.ledger(with_award(documents()),'2024-02-01')
            for b in [book,smaller,smaller,dict(rows=[]),book]:
                with c.transaction():origins.persist_drafts(c,PROJECT,b)
                want=[(Decimal(x['principal']),Decimal(x['interest'])) for x in b['rows']]
                self.assertEqual(drafts(c),want)
                for login in ['handler','reviewer','viewer']:
                    web(login); self.assertEqual(drafts(w),want if login!='viewer' else [])
            print(name,'PASS draft create/reprice/idempotence/clear/restored, web direct writes denied, role reads and restricted account columns',flush=True)
            with c.transaction():register.sync(c,PROJECT,book)
            self.assertEqual(c.execute('select status from zr.match_record').fetchall(),[('candidate',)])
            self.assertEqual(c.execute('select count(*) from zr.line').fetchone(),(0,))
            row=book['rows'][0]
            for who,role,vote in [('handler','operator','待律师复核'),('reviewer','lawyer','通过')]:
                web(who)
                with app.test_request_context('/api/origins',method='POST'):
                    g.p=PROJECT;g.c=w;g.user=dict(level=role);g.name=who;g.principal_login=who
                    old=register.reviews(w,PROJECT).get('A1')
                    row['review']=review=register.status(row,old)
                    g.body=dict(proposal(row),decision=vote,reason='synthetic',rev=review['rev'],fingerprint=review['fingerprint'])
                    self.assertEqual(register.decide(row)['state'],vote)
                with c.transaction():register.sync(c,PROJECT,book)
            self.assertEqual(c.execute('select status from zr.match_record').fetchall(),[('已确认',)])
            self.assertEqual(c.execute('select amount from zr.line').fetchall(),[(Decimal('106009.01'),)])
            with c.transaction():register.sync(c,PROJECT,book)
            self.assertEqual(c.execute('select count(*) from zr.line').fetchone(),(1,))
            print(name,'PASS derived ledger and countersigned amount, no duplicates',flush=True)
            self.payment_splits(c,w,web,name)

    def payment_splits(self,c,w,web,name):
        from werkzeug.exceptions import Conflict
        from test_payment_allocation import allocation
        a,b,p=documents('A2',first=13)
        d,e,q=documents('A3',first=16)
        docs=[a,b,d,e,dict(p,value='140000'),dict(q,value='60000',days=['2023-12-31'])]
        book=origins.ledger(docs)
        with c.transaction():register.sync(c,PROJECT,book)
        def act(i,decision,*amounts):
            user,role=('handler','operator') if decision=='待律师复核' else ('reviewer','lawyer')
            web(user)
            with w.transaction(), app.test_request_context('/api/origins',method='POST'):
                g.p=PROJECT;g.c=w;g.user=dict(level=role);g.name=user;g.principal_login=user
                w.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(PROJECT),))
                rows=origins.ledger(docs)['rows']
                latest=register.reviews(w,PROJECT)
                legacy=origins.legacy_scope(w,PROJECT,rows)
                self.assertEqual(legacy,{})
                register.annotate_allocations(rows,latest,legacy)
                r=rows[i]
                r['review']=v=register.status(r,latest.get(r['number']))
                g.body=dict(allocation(r,*amounts),decision=decision,reason='测试付款分配',rev=v['rev'],fingerprint=v['fingerprint'])
                g.body.update(displayUntil=r['until'],displayInterest=r['interest'])
                self.assertEqual(register.decide(r)['state'],decision)
        act(0,'待律师复核','60000','40000')
        with self.assertRaisesRegex(Conflict,'可用余额'):act(1,'待律师复核','100000')
        act(0,'退回')
        act(1,'待律师复核','100000')
        act(0,'待律师复核','40000','60000')
        for i in [1,0]:
            act(i,'通过')
            with c.transaction():register.sync(c,PROJECT,book)
        def amounts():
            return c.execute("""select t.amount,sum(r.portion) from zr.payment t
                join zr.match_record r on t.id=r.tx and r.status='已确认' group by t.id order by t.amount""").fetchall()
        self.assertEqual(amounts(),[(60000,60000),(140000,140000)])
        self.assertEqual(w.execute("select count(*),sum(principal) from zr.line").fetchone(),(2,200000))
        from psycopg.rows import dict_row
        rows=origins.ledger(docs)['rows']
        signed=register.reviews(w,PROJECT)
        for r in rows:r['review']=register.status(r,signed[r['number']])
        with w.cursor(row_factory=dict_row) as cursor:
            self.assertEqual(origins.posted_rows(cursor,PROJECT,rows),2)
            rows[0]['review']['fields']['allocations'][0]['id']='other'
            self.assertEqual(origins.posted_rows(cursor,PROJECT,rows),1)
            self.assertNotIn('postedSeq',rows[0])
        # Only a still-current source may hold a portion. A repeat sync cannot double it.
        for subset,expected in [(docs[2:],[(140000,100000)]),(docs,[(60000,60000),(140000,140000)]),([],[])]:
            for _ in range(2):
                with c.transaction():register.sync(c,PROJECT,origins.ledger(subset))
                self.assertEqual(amounts(),expected)
        print(name,'PASS pending reservation, release, split, allocation cap, two signatures and retirement',flush=True)
if __name__=='__main__':unittest.main(verbosity=2)
