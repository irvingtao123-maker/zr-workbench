"""Synthetic ZR-03/16/19/20/21 cases. No live database, deployment, or model."""
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID,uuid4
import os,subprocess,sys
from flask import Flask,g,request
from psycopg.rows import dict_row,tuple_row
from psycopg.types.json import Jsonb
import case_store,disaster_db as db,minutes_ai,origin_lifecycle,origins,meeting_flow
from cloud7.smoke import Inconsistent,verify_database
from test_origin_register import documents
from werkzeug.exceptions import Conflict

PID=UUID(int=1)
CHILD='zr_project_012345abcde0'
ROOT=Path(__file__).resolve().parent
APP=Flask(__name__)

def schema(c):
    c.execute("""create schema zr; create schema desk;
    create function zr.allowed(uuid) returns boolean language sql as $$select true$$;
    create function desk.identity() returns table(project_id uuid,login text,level text)
      language sql as $$select '00000000-0000-0000-0000-000000000001'::uuid,'handler','operator'$$;
    create table zr.project(id uuid primary key,status text,lead uuid,debtor uuid);
    create table zr.party(id uuid,project_id uuid,name text);
    create table zr.object(id uuid primary key,project_id uuid,kind text,created_at timestamptz default now(),archived_at timestamptz,source_key text,source_batch uuid);
    create table zr.document(id uuid primary key,project_id uuid,title text);
    create table zr.version(id uuid primary key,project_id uuid,doc uuid,prior uuid,edition int,legacy_id int,sha256 text,size_bytes bigint,classification jsonb);
    create table desk.auto_filing(file uuid,sha text,decision jsonb);
    create table desk.category(file uuid,code text);
    create table zr.location(file uuid,project_id uuid,filename text,path text,space text);
    create table desk.delivery(project_id uuid,file uuid,path text,actor text,created timestamptz default now(),state text default '已同步');
    create table desk.removal(project_id uuid,file uuid,path text,desired text);
    create table desk.member(project_id uuid,parent uuid,path text,file uuid);
    create table desk.cloud_archive(project_id uuid,file uuid,actor text,created timestamptz default now());
    create table desk.account(project_id uuid,login text,level text,enabled bool);
    create table desk.extraction(file uuid,sha text,engine text,fragments jsonb,state text);
    create table desk.amount_candidate(file uuid);
    create table desk.content(file uuid);
    create table desk.register_hold(file uuid,reason text,locator text);
    create table desk.refresh_event(tx bigint);
    create table desk.origin_review(project_id uuid,number text,rev int,state text,fields jsonb);
    create table zr.line(id uuid,project_id uuid,sheet_id uuid,amount numeric,principal numeric,interest numeric,fee numeric,origin text);
    create table zr.sheet(id uuid,project_id uuid,file uuid,declared numeric);
    create table zr.task(id uuid primary key,project_id uuid,title text,owner uuid,step text,status text);
    create table desk.task_plan(project_id uuid,task uuid,rev int,assignee text,reason text,actor text);
    create table desk.task_node(project_id uuid,task uuid,node text,actor text);
    create table desk.project_catalog(id text,ready boolean);
    grant usage on schema zr,desk to zr_web,zr_extract,zr_builder;
    grant select on zr.version to zr_web;
    alter table zr.version enable row level security;
    create policy readable on zr.version for select to zr_web,zr_extract,zr_builder using(true)""")
    c.execute("insert into zr.project values(%s,'本地独立项目',gen_random_uuid())",(PID,))
    c.execute("insert into desk.account values(%s,'handler','operator',true)",(PID,))
    signed=(ROOT/'lifecycle.sql').read_text()
    c.execute(signed[signed.index('CREATE FUNCTION desk.bin_ids'):signed.index('CREATE FUNCTION desk.bin_action')])
    origins.prepare(c)
    for _ in range(2):
        minutes_ai.prepare(c)
        origin_lifecycle.prepare_visibility(c)
    c.execute("""grant select on all tables in schema zr,desk to zr_builder,zr_extract;
       create policy builder_read on desk.origin_record to zr_builder using(true);
       create policy builder_read on desk.origin_claim_draft to zr_builder using(true)""")

def version(c,n,prior=None,title='合成资料.txt',digest=None,size=1):
    file=UUID(int=n)
    if prior:
        doc,edition=c.execute('select doc,edition+1 from zr.version where id=%s',(prior,)).fetchone()
    else:
        doc,edition=uuid4(),1
        c.execute('insert into zr.document values(%s,%s,%s)',(doc,PID,title))
    c.execute('insert into zr.object(id,project_id) values(%s,%s)',(file,PID))
    c.execute('insert into zr.version values(%s,%s,%s,%s,%s,null,%s,%s)',
              (file,PID,doc,prior,edition,digest or str(n),size))
    c.execute("insert into zr.location values(%s,%s,%s,%s,'原件库')",(file,PID,title,str(file)))
    return file

def deliver(c,file,path):
    c.execute("insert into desk.delivery values(%s,%s,%s,'handler')",(PID,file,path))

def member(c,parent,file):
    c.execute("insert into desk.member values(%s,%s,%s,%s)",(PID,parent,str(file),file))

def contract(c,n,value):
    item=documents('A'+str(n),first=n)[0]
    item['principal']=str(value)
    k=version(c,n)
    c.execute('insert into desk.origin_record values(%s,%s,%s,%s)',(k,PID,origins.REV,Jsonb(item)))
    return k

def visible(c):
    with c.transaction():
        c.execute('set local session authorization zr_extract')
        files=[r[0] for r in c.execute('select id from zr.version v where not exists(select from zr.version n where n.prior=v.id)')]
        c.execute('reset session authorization')
        return files

class ArchiveIntake(TestCase):
    @classmethod
    def setUpClass(cls):
        stack=ExitStack()
        cls.addClassCleanup(stack.close)
        cls.home=Path(stack.enter_context(TemporaryDirectory(dir='/private/tmp',prefix='intake')))
        stack.enter_context(db.isolated(cls.home))
        with db.connection(cls.home) as c:
            c.execute('create role zr_web;create role zr_extract;create role zr_builder;create role zr_sync')

    def setUp(self):
        # A fresh DB per case, always inside disaster_db's socket-only cluster.
        name='zr_project_'+uuid4().hex[:12]
        with db.connection(self.home) as ctl:ctl.execute('create database '+name+' template template0')
        self.c=self.enterContext(db.connection(self.home,name))
        schema(self.c)

    def smoke(self):
        with self.c.transaction():
            self.c.execute('set local session authorization zr_builder')
            return verify_database(self.c)['drafts']

    def test_batched_live_evidence_limits_counts_to_current_visible_sources(self):
        import live_evidence as live
        c=self.c
        c.execute("""create table zr.anchor(id uuid,project_id uuid,file uuid);
            create table zr.citation(id uuid,anchor_id uuid);
            create table zr.relation(src uuid,dst uuid);
            create table desk.current_extraction(project_id uuid,file uuid,sha text,engine text,state text,fragments jsonb);
            create table desk.current_amount(project_id uuid,file uuid,engine text);
            grant select on all tables in schema desk,zr to zr_web""")
        packet=version(c,900)
        deliver(c,packet,'包.zip')
        member(c,packet,version(c,901))
        version(c,902,packet)
        for i in range(2,272):
            file=version(c,i)
            if i==2:version(c,905,file)
            if i!=4:
                c.execute("insert into desk.current_extraction values(%s,%s,%s,%s,'已解析',%s)",
                          (PID,file,str(i),live.ENGINE,Jsonb([['1','信托合同','页']])))
            c.execute("insert into desk.current_amount select %s,%s,%s from generate_series(1,20)",
                      (PID,file,live.ENGINE))
        c.execute('insert into desk.current_amount values(%s,%s,%s),(%s,%s,%s)',
                  (uuid4(),UUID(int=3),live.ENGINE,PID,UUID(int=3),'expired'))
        with c.transaction():
            c.execute('set local session authorization zr_web')
            rows={r[0]:r[-1] for r in c.execute(live.SOURCES,(PID,live.ENGINE))}
        self.assertNotIn(packet,rows)
        self.assertNotIn(UUID(int=901),rows)
        self.assertNotIn(UUID(int=2),rows)
        self.assertEqual(rows[UUID(int=3)],20)
        self.assertEqual(rows[UUID(int=4)],0)
        self.assertEqual(sum(rows.values()),268*20)

    def test_zr03_replace_and_zr20_recycle_restore_shared(self):
        c=self.c
        old=version(c,2)
        deliver(c,old,'旧包.zip')
        first=contract(c,10,100000)
        member(c,old,first)
        def amount():
            book=origins.sync(c,PID,visible(c))
            self.assertEqual(self.smoke(),len(book['rows']))
            return int(float(book['total']))
        with self.assertRaisesRegex(Inconsistent,'missing_draft'):self.smoke()
        self.assertEqual(amount(),100000)
        new=version(c,3,prior=old)
        deliver(c,new,'新包.zip')
        second=contract(c,20,50000)
        member(c,new,second)
        with self.assertRaisesRegex(Inconsistent,'draft_sources'):self.smoke()
        # Before any projector runs, do not show an orphan via the overview
        # or schedule it under the builder's wider history grant.
        def overview():
            with c.transaction():
                c.execute('set local session authorization zr_web')
                return c.execute("""select (select sum(principal) from desk.origin_claim_draft),
                                      (select count(*) from desk.origin_record)""").fetchone()
        self.assertEqual(overview(),(None,1))
        with patch.object(sys,'path',[str(ROOT/'cloud7'),*sys.path]):
            from cloud7 import build
        adapted=build.adapt('upload_tasks.py')
        compile(adapted,'upload_tasks.py','exec')
        ids=adapted.split('ids=[r',1)[1].split('"""')[1]
        with c.transaction():
            c.execute('set local session authorization zr_builder')
            self.assertEqual({r[0] for r in c.execute(ids,('1970-01-01',))},{new,second})
        self.assertEqual(amount(),50000)
        self.assertEqual(overview(),(50000,1))
        c.execute("update desk.origin_record set rev='obsolete' where file=%s",(second,))
        with self.assertRaisesRegex(Inconsistent,'draft_sources'):self.smoke()
        c.execute("update desk.origin_record set rev=%s where file=%s",(origins.REV,second))
        self.assertEqual(origins.retired_reviews([{'number':'A20'}],{'A10':{'state':'通过'}}),['A10'])
        self.assertEqual(c.execute('select count(*) from desk.member').fetchone()[0],2)
        extra=version(c,4)
        deliver(c,extra,'独立包.zip')
        member(c,extra,first)
        self.assertEqual(amount(),150000)
        c.execute("insert into desk.removal values(%s,%s,'独立包.zip','回收')",(PID,extra))
        self.assertEqual(amount(),50000)
        c.execute("insert into desk.removal values(%s,%s,'新包.zip','回收')",(PID,new))
        self.assertEqual(amount(),0)
        c.execute("update desk.removal set desired='恢复' where file=%s",(new,))
        self.assertEqual(amount(),50000)
        deliver(c,first,'直接来源.txt')
        self.assertEqual(amount(),150000)
        c.execute("insert into desk.removal values(%s,%s,'直接来源.txt','回收')",(PID,first))
        self.assertEqual(amount(),50000)
        c.execute("insert into desk.cloud_archive values(%s,%s,'handler')",(PID,first))
        self.assertEqual(amount(),150000)

    def test_repeat_keeps_disclosure_boundary_and_complete_prior_until_commit(self):
        c=self.c
        body='会议记录：本周律师向管理人核实申请。经办团队尚未收到本案正式申报回执。'
        with c.transaction():
            public=version(c,10,title='沟通记录2025-05-13.txt')
            deliver(c,public,'沟通记录.txt')
            c.execute("set local desk.skip_minutes='1'")
            private=version(c,11,title='办结反馈2025-05-13.txt')
            deliver(c,private,'办结反馈.txt')
        for i in [10,11]:
            c.execute("insert into desk.extraction values(%s,%s,%s,%s,'已解析')",
              (UUID(int=i),str(i),minutes_ai.ENGINE,Jsonb([['页',body]])))
        c.row_factory=dict_row
        with APP.test_request_context(),patch.object(minutes_ai,'extract_events',return_value={'events':[]}) as answer:
            g.p=PID
            def run(f,status):
                self.assertEqual(minutes_ai.process(c,f),status)
                if status in minutes_ai.COMMITTED:
                    ack=c.execute('select status,recheck from desk.minute_jobs where file=%s',(f,)).fetchone()
                    self.assertEqual(ack,dict(status=status,recheck=False))
                else:c.execute('update desk.minute_jobs set status=%s where file=%s',(status,f))
            run(public,'done')
            run(private,'private_done')
            answer.reset_mock()
            def retry(f):
                return c.execute('select desk.retry_minutes(%s) ok',(f,)).fetchone()['ok']
            for f in (public,private):
                self.assertTrue(retry(f))
                self.assertFalse(retry(f))
            run(private,'private_done')
            answer.assert_not_called()
            run(public,'done')
            answer.assert_called()
            self.assertEqual(c.execute('select count(*) n from zr.task').fetchone()['n'],1)
            self.assertEqual(c.execute('select min(revision) r from desk.minutes_ai').fetchone()['r'],2)
            self.assertTrue(retry(public))
            with patch.object(minutes_ai,'checked_events',return_value=[]):
                run(public,'failed')
            self.assertEqual(c.execute('select revision r from desk.minutes_ai where file=%s',(public,)).fetchone()['r'],2)
            c.execute("insert into desk.removal values(%s,%s,'沟通记录.txt','回收')",(PID,public))
            self.assertFalse(retry(public))

    def test_zr16_direct_packet_archive_only_local(self):
        c=self.c
        parent=version(c,2)
        deliver(c,parent,'第一包.zip')
        with c.transaction():
            c.execute("set local desk.skip_minutes='1'")
            d,p,a=[version(c,n,title='律师反馈2025-02-01.txt') for n in (10,11,12)]
            deliver(c,d,'跟进.txt')
            member(c,parent,p)
            c.execute("insert into desk.cloud_archive values(%s,%s,'handler')",(PID,a))
        for n in (10,11,12):
            c.execute("insert into desk.extraction values(%s,%s,%s,%s,'已解析')",
              (UUID(int=n),str(n),minutes_ai.ENGINE,Jsonb([['页','经办团队对项目的事实情况进行核对。甲产品尚未收到正式申报回执。']])))
        c.row_factory=dict_row
        def rows(sql,args):return c.execute(sql,args).fetchall()
        with APP.test_request_context(),patch.object(minutes_ai,'extract_events',side_effect=AssertionError('external call')):
            g.p=PID
            minutes_ai.enqueue_missing(c)
            minutes_ai.enqueue_missing(c)
            for f,channel in [(d,'direct'),(p,'packet'),(a,'cloud')]:
                src=minutes_ai.source(c,f)
                self.assertEqual((src['channel'],src['policy']),(channel,'private_pending'))
                self.assertEqual(minutes_ai.process(c,f),'private_done')
            self.assertEqual(len(minutes_ai.records(rows)),3)
            self.assertEqual(len([x for x in meeting_flow.outcomes(rows) if x['actionable']]),3)
            g.user={'level':'operator'}
            missing=dict(status='unclassified',code=None,candidates=[],reason='现有目录未能明确匹配，请按证明用途核对')
            c.execute("insert into desk.auto_filing values(%s,'10',%s),(%s,'11',%s),(%s,'12',%s)",
                      (d,Jsonb(missing),p,Jsonb(dict(missing,reason='含多种文书，请按页段核对')),a,Jsonb(missing)))
            c.execute("insert into desk.category values(%s,'0403')",(a,))
            items=[dict(file=f,state='未分类') for f in (d,p,a)]
            meeting_flow.annotate(rows,items)
            self.assertEqual([x.get('automatic') for x in items],['0503',None,None])
            self.assertEqual(meeting_flow.analysis_detail(rows,d)['archive'],items[0]['followCategory'])
            self.assertIsNone(meeting_flow.analysis_detail(rows,a)['archive'])
            self.assertEqual(len(c.execute('select id from zr.task').fetchall()),1)
            c.execute("update desk.account set enabled=false")
            self.assertEqual(minutes_ai.records(rows),[])
            self.assertIsNone(minutes_ai.source(c,a))
            c.execute("update desk.account set enabled=true")
            c.execute("insert into desk.removal values(%s,%s,'第一包.zip','回收')",(PID,parent))
            self.assertEqual({x['file'] for x in minutes_ai.records(rows)},{d,a})
            c.execute("update desk.removal set desired='恢复'")
            self.assertEqual(len(minutes_ai.records(rows)),3)
            c.row_factory=tuple_row
            version(c,3,prior=parent)
            c.row_factory=dict_row
            self.assertEqual({x['file'] for x in minutes_ai.records(rows)},{d,a})
            c.execute('set session authorization zr_web')
            self.assertTrue(all(x['actor'] is None for x in c.execute('select * from desk.minute_sources()')))
            self.assertFalse(c.execute("select has_function_privilege('desk.eligible_minutes()','execute') ok").fetchone()['ok'])
            c.execute('reset session authorization')

    def test_zr21_concurrent_removal_waits_then_rechecks(self):
        c=self.c
        file=version(c,111,digest='synthetic')
        deliver(c,file,'A.txt')
        deliver(c,file,'B.txt')
        started=Event()
        def cached():
            with db.connection(self.home,c.info.dbname) as caller,caller.transaction():
                def one(sql,args):
                    started.set()
                    with caller.cursor(row_factory=dict_row) as cur:return cur.execute(sql,args).fetchone()
                return case_store.cached_receipt(one,PID,dict(prior='',path='A.txt',n=1,sha='synthetic',receipt=dict(file=str(file))))
        with ThreadPoolExecutor(max_workers=1) as pool:
            with c.transaction():
                c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(PID),))
                c.execute("insert into desk.removal values(%s,%s,'A.txt','回收')",(PID,file))
                result=pool.submit(cached)
                self.assertTrue(started.wait(5))
                self.assertRaises(TimeoutError,result.result,0.1)
            with self.assertRaisesRegex(Conflict,'先恢复'):result.result(5)

    def test_zr23_reader_status_withdrawal_and_reactivation(self):
        c=self.c
        c.execute("""create or replace function desk.identity() returns table(project_id uuid,login text,level text)
            language sql as $$select '00000000-0000-0000-0000-000000000001'::uuid,'viewer',current_setting('desk.role',true)$$""")
        c.execute("insert into desk.account values(%s,'viewer','reader',true)",(PID,))
        c.row_factory=dict_row
        # Use the same job path for two source documents. Only owner-session fixtures
        # create the documents, each read is through the restricted web role.
        def read(role,expected):
            with c.transaction():
                c.execute('set local session authorization zr_web')
                c.execute("select set_config('desk.role',%s,true)",(role,))
                self.assertFalse(c.execute('select * from desk.minutes_ai').fetchall())
                self.assertFalse(c.execute('select * from desk.minute_sources()').fetchall())
                records=c.execute('select * from desk.reader_minutes()').fetchall()
                self.assertNotIn('回执',str(records))
                if role=='reader':
                    tasks=[dict(id=records[0]['auto'][0],title='跟进',step='手工登记',rev=1,status='待办理',node='claim-filing')]
                    nodes=[dict(id='claim-filing')]
                    minutes_ai.apply_reader(lambda *_:records,tasks,nodes)
                    self.assertEqual([t['status'] for t in nodes[0]['tasks']],expected)
                else:self.assertEqual(records,[])
                c.execute('reset session authorization')
        with APP.test_request_context(),patch.object(minutes_ai,'extract_events',side_effect=AssertionError):
            g.p=PID
            for i,state in [(10,'尚未收到'),(11,'已收到')]:
                with c.transaction():
                    f=version(c,i,title='律师反馈2025-02-'+str(i)+'.txt')
                    c.execute("select set_config('desk.skip_minutes','1',true)")
                    deliver(c,f,str(i))
                c.execute("insert into desk.extraction values(%s,%s,%s,%s,'已解析')",
                    (f,str(i),minutes_ai.ENGINE,Jsonb([['页','本周项目经办人员向律师核对申报材料的实际情况。甲产品'+state+'正式申报回执。']])))
                self.assertEqual(minutes_ai.process(c,f),'private_done')
                read('reader',['办理中' if i==10 else '已完成'])
            read('guest',[])
            c.execute("insert into desk.removal values(%s,%s,'11','回收')",(PID,f))
            read('reader',['办理中'])
            c.execute("update desk.account set enabled=false where login='handler'")
            read('reader',[])
        c.row_factory=tuple_row

    def test_zr16_unsubmitted_upgrade_local_only_and_retry(self):
        c=self.c
        samples=['queued','failed','inactive','private_failed','private','done','blocked','date','empty','cached','local']
        ids={}
        for i,label in enumerate(samples,100):
            f=ids[label]=version(c,i,title='律师反馈2025-02-01.txt')
            deliver(c,f,label)
            c.execute("""insert into desk.minute_jobs(file,submitted,status,tries) values(%s,false,%s,3)
                on conflict(file) do update set submitted=false,status=excluded.status,tries=3""",(f,label))
            c.execute("insert into desk.extraction values(%s,%s,%s,%s,'已解析')",
              (f,str(i),minutes_ai.ENGINE,Jsonb([['页','经办团队对项目的事实情况进行核对。甲产品尚未收到正式申报回执。']])))
        c.execute("insert into desk.removal values(%s,%s,'inactive','回收')",(PID,ids['inactive']))
        c.execute("update desk.account set enabled=false")
        minutes_ai.enqueue_missing(c)
        self.assertEqual(c.execute('select count(*) from desk.minute_jobs where submitted').fetchone()[0],0)
        c.execute("update desk.account set enabled=true")
        minutes_ai.enqueue_missing(c)
        minutes_ai.enqueue_missing(c)
        def state():
            return {f:(s,n) for f,s,n in c.execute('select file,status,tries from desk.minute_jobs where submitted')}
        self.assertEqual(state(),{ids['queued']:('private_pending',0),ids['local']:('private_pending',0),
                        ids['failed']:('private_failed',3),ids['private_failed']:('private_failed',3)})
        c.execute("update desk.removal set desired='恢复'")
        minutes_ai.enqueue_missing(c)
        self.assertEqual(state()[ids['inactive']],('private_pending',0))
        for result in (True,False):
            self.assertEqual(c.execute('select desk.retry_minutes(%s)',(ids['failed'],)).fetchone()[0],result)
        self.assertEqual(state()[ids['failed']],('private_pending',0))
        c.row_factory=dict_row
        with patch.object(minutes_ai,'extract_events',side_effect=AssertionError('model call')):
            self.assertEqual(minutes_ai.process(c,ids['failed']),'private_done')
        c.execute("update desk.minute_jobs set submitted=false,status='queued' where file=%s",(ids['failed'],))
        minutes_ai.enqueue_missing(c)
        self.assertFalse(c.execute('select submitted from desk.minute_jobs where file=%s',(ids['failed'],)).fetchone()['submitted'])

    def test_zr19_upgrade_registered_only_retry_restore(self):
        with patch.dict(os.environ,PGDATABASE=db.DB):
            from cloud7 import runner
        c=self.c
        child=c.info.dbname
        contract(c,10,100000)
        with db.connection(self.home) as main:
            main.execute('create schema desk;create table desk.project_catalog(id text,ready boolean)')
            main.execute('insert into desk.project_catalog values(%s,true),(%s,false)',(child,CHILD))
        def connect(name):
            self.assertIn(name,(child,db.DB))
            return db.connection(self.home,name)
        calls=[]
        def project_refresh(name):
            calls.append(name)
            if name==child:origins.sync(c,PID,visible(c))
        with patch.object(runner,'connect',side_effect=connect),patch.object(runner,'refresh',side_effect=project_refresh):
            with self.assertRaisesRegex(Inconsistent,'missing_draft'):self.smoke()
            with c.transaction(force_rollback=True):
                runner.refresh_all()
                self.assertEqual(c.execute('select count(*) from desk.origin_claim_draft').fetchone()[0],1)
            with self.assertRaisesRegex(Inconsistent,'missing_draft'):self.smoke()
            runner.refresh_all()
            runner.refresh_all()
            self.assertEqual(self.smoke(),1)
            self.assertEqual(calls,[db.DB,child]*3)
            with db.connection(self.home) as main:
                main.execute("insert into desk.project_catalog values('invalid',true)")
            with self.assertRaises(ValueError):runner.refresh_all()
            self.assertEqual(calls,[db.DB,child]*3)

    def test_zr21_transfer_resume_removed_alias_and_replaced(self):
        c=self.c
        app=Flask('intake')
        app.testing=True
        def one(sql,args):
            with c.cursor(row_factory=dict_row) as cur:return cur.execute(sql,args).fetchone()
        chunks=[b'abc',b'def']
        sha=sha256(b''.join(chunks)).hexdigest()
        file=version(c,101,digest=sha,size=6)
        def accept(_,path,prior,stored):
            self.assertEqual(stored.sha,sha)
            deliver(c,file,path)
            return dict(file=file,sync='待同步',status='已收录')
        @app.before_request
        def context():
            g.user={'level':'admin'}
            g.p,g.c,g.name=PID,c,'handler'
            g.body=request.get_json(silent=True) or {}
        case_store.install(app,one,None,lambda *args:None,None,accept,lambda *args:None)
        client=app.test_client()
        def start(path):
            return client.post('/api/transfers',json=dict(path=path,size=6,hashes=[sha256(x).hexdigest() for x in chunks]))
        with patch.object(case_store,'BASE',self.home),patch.object(case_store,'CHUNK',3),patch.object(case_store,'capacity'):
            for p in ['A/资料.txt','B/资料.txt']:
                url='/api/transfers/'+start(p).json['token']
                self.assertTrue(client.post(url+'/0',data=chunks[0]).json['ok'])
                self.assertEqual(start(p).json['done'],[0])
                self.assertTrue(client.post(url+'/1',data=chunks[1]).json['ok'])
                self.assertEqual(client.post(url+'/finish').status_code,200)
                self.assertEqual(start(p).json['receipt']['sync'],'已同步')
                if p.startswith('A'):a=url
            c.execute("insert into desk.removal values(%s,%s,'A/资料.txt','回收')",(PID,file))
            for response in (start('A/资料.txt'),client.post(a+'/finish')):
                self.assertEqual(response.status_code,409)
                self.assertIn('先恢复',response.get_data(as_text=True))
            self.assertEqual(start('B/资料.txt').json['receipt']['file'],str(file))
            with self.assertRaises(Conflict):
                case_store.cached_receipt(one,PID,dict(prior='',sha='wrong',n=6,path='B/资料.txt',receipt=dict(file=str(file))))
            c.execute("update desk.removal set desired='恢复'")
            self.assertEqual(client.post(a+'/finish').status_code,200)
            version(c,102,prior=file)
            self.assertEqual(start('B/资料.txt').status_code,409)
            self.assertEqual(client.post(a+'/finish').status_code,409)

class BuilderHandoff(TestCase):
    def test_zr19_no_overlapping_writers_in_retry_and_rollback(self):
        # Shadow Docker with a local state machine in a temporary directory.
        ops=(ROOT/'cloud7/ops.sh').read_text()
        functions=ops[ops.index('builder=zr-phase7-builder'):ops.index('build(){')]
        script="""set -euo pipefail
db=zr_workbench
base=$PWD
docker(){
 case $1 in
   ps) for f in zr-phase*; do [[ -f $f ]] && echo "$f"; done; return 0;;
   inspect) cat "$4";;
   stop) echo false >"$2";;
   start) echo true >"$2";;
   rename) [[ $(cat "$2") == false && ! -f $3 ]] && mv "$2" "$3";;
   *) exit 29;;
 esac
}
"""+functions+"""
echo true >"$builder"
pause_builder
[[ ! -f $builder && $(cat "$previous_builder") == false ]]
pause_builder
echo true >"$builder"
if pause_builder; then exit 30; fi
docker stop "$builder"
restore_builder
[[ $(cat "$builder") == true && ! -f $previous_builder ]]
db=zr_parity7
if pause_builder; then exit 31; fi
"""
        with TemporaryDirectory() as home:
            subprocess.run(['bash','-c',script],cwd=home,env=dict(PATH='/usr/bin:/bin:/sbin'),timeout=10,check=True)
        for hook in ['release.sh','activate.sh']:
            source=(ROOT/'cloud7'/hook).read_text()
            self.assertLess(source.index('pause_builder'),source.index('run cloud_smoke.py'))
