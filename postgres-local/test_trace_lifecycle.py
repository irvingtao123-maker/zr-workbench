"""Real RLS, trace review routes and source retirement in a disposable local cluster."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from flask import Flask, g, request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from werkzeug.exceptions import Conflict

import disaster_db as db
import origin_lifecycle
import trace_api
import trace_data


class TraceLifecycle(TestCase):
    def test_packet_retirement_and_archived_lot(self):
        import service
        home=Path(self.enterContext(TemporaryDirectory(dir='/private/tmp')))
        self.enterContext(db.isolated(home))
        c=self.enterContext(db.connection(home))
        c.execute("""create role zr_web;create role zr_owner;create role zr_extract;
          create schema zr;create schema desk;
          create table zr.project(id uuid primary key);
          create table zr.product(project_id uuid,id uuid,unique(project_id,id));
          create table zr.lot(project_id uuid,id uuid,agreement uuid,status text,unique(project_id,id));
          create table zr.contract(project_id uuid,id uuid,series uuid,file uuid,number text);
          create table zr.object(id uuid primary key,source_key text,archived_at timestamptz);
          create table zr.document(id uuid primary key,title text);
          create table zr.version(id uuid primary key,project_id uuid,doc uuid,prior uuid,
             edition int default 1,legacy_id int,sha256 text,unique(project_id,id));
          create table desk.account(login text primary key,project_id uuid,level text,enabled boolean default true);
          create table desk.log(actor text,action text,target text,project_id uuid,principal_login text);
          create table desk.member(project_id uuid,parent uuid,file uuid);
          create table desk.delivery(project_id uuid,file uuid,path text,actor text,created timestamptz default now());
          create table desk.removal(project_id uuid,file uuid,path text,desired text);
          create table desk.cloud_archive(project_id uuid,file uuid,actor text,created timestamptz);
          create table desk.amount_candidate(file uuid);create table desk.extraction(file uuid);
          create table desk.content(file uuid);create table desk.origin_record(file uuid);
          create table desk.origin_claim_draft(evidence uuid);
          create table desk.origin_review(project_id uuid,number text,state text,created timestamptz,rev int,fields jsonb);
          create table desk.case_action(project_id uuid,id uuid,kind text,ref text,file uuid,locator text);
          create table desk.case_step(project_id uuid,subject uuid,rev int,decision text);
          create function desk.identity() returns table(login text,project_id uuid,level text)
            language sql stable as $$select login,project_id,level from desk.account
              where enabled and login=current_setting('desk.actor',true)$$;
          create function zr.allowed(uuid) returns boolean language sql stable as
            $$select exists(select from desk.identity() where project_id=$1)$$;
          create function zr.immutable() returns trigger language plpgsql as $$begin raise exception 'immutable';end$$;
          alter table zr.version enable row level security;
          create policy visible on zr.version for select to zr_web using(zr.allowed(project_id));
          alter table zr.lot enable row level security;
          create policy visible on zr.lot for select to zr_web using(zr.allowed(project_id)
             and not exists(select from zr.object o where o.id=lot.id and o.archived_at is not null));
          grant usage,create on schema desk to zr_owner;
          grant usage on schema zr to zr_owner;
          grant references on all tables in schema zr,desk to zr_owner;
          grant usage on schema zr,desk to zr_web;
          grant select on all tables in schema zr,desk to zr_web;
          grant insert on desk.log to zr_web""")
        c.execute(Path(__file__).with_name('trace.sql').read_text())
        origin_lifecycle.prepare_sources(c)
        origin_lifecycle.prepare_visibility(c)
        pid,plan,lot,contract,packet,member,wire,source,proof,root,child=(uuid4() for _ in range(11))
        c.execute('insert into zr.project values(%s)',(pid,))
        c.execute('insert into zr.product values(%s,%s)',(pid,plan))
        c.execute("insert into zr.lot values(%s,%s,%s,'已确认')",(pid,lot,contract))
        c.execute("insert into zr.contract values(%s,%s,%s,%s,'合成合同')",(pid,contract,uuid4(),source))
        c.execute("insert into zr.object values(%s,'origin:lot'),(%s,'origin:contract')",(lot,contract))
        for login,role,project in [('经办','operator',pid),('律师','lawyer',pid),('管理','admin',pid),('外部','lawyer',uuid4())]:
            c.execute('insert into desk.account values(%s,%s,%s)',(login,project,role))
        for f in (packet,member,wire,source,proof):
            c.execute("insert into zr.document values(%s,'合成附件')",(f,))
            c.execute("insert into zr.version values(%s,%s,%s)",(f,pid,f))
        c.execute("insert into desk.delivery values(%s,%s,'合成包','经办')",(pid,packet))
        c.execute('insert into desk.member values(%s,%s,%s)',(pid,packet,member))
        c.execute("insert into desk.origin_review values(%s,'合成合同','通过',now(),1,%s)",
                  (pid,Jsonb(dict(versions=[str(source),str(proof)]))))
        for node,kind,parent,f,ref in [(root,'专户入账',None,member,'R1'),(child,'下游划付',root,wire,'R2')]:
            c.execute("""insert into desk.trace_node(id,project_id,plan,lot,parent,kind,label,day,amount,
                         ref,file,locator,reason,author) values(%s,%s,%s,%s,%s,%s,'合成登记',current_date,
                         100,%s,%s,'首行','合成依据','经办')""",(node,pid,plan,lot,parent,kind,ref,f))
        c.execute("insert into desk.trace_review values(%s,%s,1,'律师','认可','初次复核')",(pid,root))
        web=self.enterContext(db.connection(home))
        web.row_factory=dict_row
        web.execute("set session authorization zr_web;set search_path=pg_catalog,zr;set desk.actor='律师'")
        web.autocommit=False
        app=Flask(__name__)
        app.testing=True
        @app.before_request
        def user():
            g.c=web
            g.name=request.headers.get('Actor','律师')
            web.execute("select set_config('desk.actor',%s,true)",(g.name,))
            g.user=service.one('select * from desk.identity()')
            g.p=g.user['project_id']
            g.body=request.get_json(silent=True) or {}
        @app.after_request
        def finish(response):
            if response.status_code==200:web.commit()
            else:web.rollback()
            return response
        trace_api.install_trace(app,service.rows,service.one,service.guard,service.field,service.audit,
                                lambda f:self.fail('失效记录不能读取原件'))
        client=app.test_client()
        def inbox(actor='律师'):
            result=client.get('/api/trace?view=review',headers={'Actor':actor})
            self.assertEqual(result.status_code,200)
            return {n['id']:n for n in result.json['nodes']}
        def decide(node,state,status,actor='律师',**kwargs):
            result=client.post('/api/trace/'+str(node),headers={'Actor':actor},
                               json=dict(state=state,reason='复核合成记录',**kwargs))
            self.assertEqual(result.status_code,status,result.data)
        def rows(sql,args):return web.execute(sql,args).fetchall()
        record=dict(id=uuid4(),file=wire,ref='R1',locator='另一行')
        self.assertEqual(trace_data.current_trace_ids(rows,pid),{str(root)})
        # A rebuild in another transaction must not time out the read-only inbox.
        with c.transaction():
            c.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',('claims'+str(pid),))
            web.execute("set local lock_timeout='350ms'")
            self.assertEqual(inbox()[str(root)]['state'],'认可')
        c.execute('insert into zr.version values(%s,%s,%s,%s)',(uuid4(),pid,proof,proof))
        self.assertTrue(all(n['stale'] for n in inbox().values()))
        c.execute('delete from zr.version where prior=%s',(proof,))
        c.execute('insert into zr.version values(%s,%s,%s,%s)',(uuid4(),pid,packet,packet))
        self.assertFalse(web.execute('select id from zr.version where id=%s',(member,)).fetchone())
        self.assertEqual(trace_data.current_trace_ids(rows,pid),set())
        self.assertTrue(all(n['stale'] for n in inbox().values()))
        decide(child,'认可',409)
        c.execute("insert into desk.delivery values(%s,%s,'独立副本','经办')",(pid,member))
        decide(child,'退回',409,staleOnly=True)
        self.assertEqual(trace_data.current_trace_ids(rows,pid),{str(root)})
        c.execute('update zr.object set archived_at=now() where id=%s',(lot,))
        items=inbox()
        self.assertTrue(items[str(root)]['closeout']['hasChildren'])
        self.assertTrue(items[str(child)]['closeout']['canAct'])
        self.assertNotIn('file',items[str(child)]['closeout'])
        self.assertFalse(inbox('经办'))
        self.assertFalse(inbox('外部'))
        decide(child,'退回',403,'经办')
        decide(child,'退回',403,'管理')
        decide(child,'退回',404,'外部')
        decide(child,'认可',409)
        decide(root,'撤销',409)
        with self.assertRaises(Conflict):trace_data.ensure_new_transfer(rows,pid,record,'case')
        decide(child,'退回',200,staleOnly=True)
        decide(root,'撤销',200,staleOnly=True)
        decide(root,'撤销',409)
        trace_data.ensure_new_transfer(rows,pid,record,'case')
        c.execute("insert into desk.case_action values(%s,%s,'冲正','R1',%s,'另一行')",(pid,uuid4(),wire))
        c.execute('update zr.object set archived_at=null where id=%s',(lot,))
        with self.assertRaises(Conflict):trace_data.ensure_new_transfer(rows,pid,record,'trace')
        self.assertEqual(trace_data.current_trace_ids(rows,pid),set())
        leg=dict(lot=lot,paid=100)
        trace_data.downstream(rows,dict(plan=plan),[leg])
        self.assertEqual((leg['received'],leg['sent']),(0,0))
        self.assertEqual(c.execute('select rev,state from desk.trace_review where node=%s order by rev',(root,)).fetchall(),
                         [(1,'认可'),(2,'撤销')])
        self.assertEqual(c.execute('select count(*) from desk.log').fetchone()[0],2)
