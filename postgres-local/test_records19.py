"""ZR-10/12/14/25 synthetic, offline regressions. See also test_disaster."""
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

from flask import Flask, g
from werkzeug.exceptions import Conflict, Forbidden

import disaster
import practice
import project_access
import project_build


class TwoReviewerPG(TestCase):
    """Exercise production HTTP hooks and grants against two temporary schemas."""
    def test_zr10_individual_handover_then_revocation(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb
        from center_parse import ENGINE
        import disaster_db as db
        import desk_http, service, unified

        home=Path(self.enterContext(TemporaryDirectory(dir='/private/tmp')))
        self.enterContext(db.isolated(home))
        child='zr_project_000000000012'
        pid=uuid4()
        files={str(uuid4()):kind for kind in ('委托授权','内部移交','去账','调查记录','权属登记',
               '评估 120000元','处置成交 110000元',
               '银行回单 入账 流水号 SYN06 付款人 处置方 收款人 客户A 交易金额 100000.00元 余额 900000.00元',
               '收件回执','补正通知','实际递交',
               '银行回单 入账 流水号 SYN07 付款人 处置方 收款人 客户A 交易金额 5000元')}
        mandate,handover,outgoing,investigate,estate,valuation,deal,credit,received,reminder,filed,legacy_file=files
        with db.connection(home) as c:
            c.execute("""create role zr_web;create role zr_owner;create role zr_extract;
                create schema zr;create schema desk;create schema hub;
                create table zr.project(id uuid primary key,status text,phase text,stage text);
                create table desk.project_progress(project_id uuid,rev int,phase text,stage text,note text,actor text,
                    primary key(project_id,rev));
                create table desk.progress_basis(project_id uuid,rev int,files uuid[],primary key(project_id,rev));
                create table desk.minutes_ai(project_id uuid,file uuid,facts jsonb);
                create function desk.minute_sources() returns table(file uuid) language sql as $$select null::uuid where false$$;
                create table zr.document(id uuid primary key, title text);
                create table zr.version(id uuid primary key,project_id uuid,doc uuid,prior uuid,
                    sha256 text,edition int,unique(project_id,id));
                create function zr.allowed(uuid) returns boolean language sql as $$select true$$;
                create function zr.immutable() returns trigger language plpgsql as $$begin raise exception 'immutable';end$$;
                create function hub.is_cloud(text) returns boolean language sql as $$select false$$;
                create table hub.binding(project_id uuid,scope jsonb,members jsonb,healthy boolean,checked timestamptz);
                create table hub.principal(project_id uuid,login text,subject text);
                create table desk.log(actor text, action text,target text,project_id uuid);
                create table desk.account(login text primary key,project_id uuid,level text,enabled boolean default true,
                    secret text, failures int,blocked_until timestamptz);
                create table desk.session(login text,digest text,expires timestamptz,touched timestamptz default now());
                create function desk.identity() returns table(login text,project_id uuid,level text)
                    language sql stable as $$select a.login,a.project_id,a.level from desk.account a
                      join desk.session s using(login) where a.enabled and s.expires>now()
                      and s.digest=current_setting('desk.session',true)$$;
                create table desk.current_extraction(project_id uuid,file uuid,sha text,engine text,state text,fragments jsonb);
                create view desk.extraction as select * from desk.current_extraction;
                create view desk.current_amount as select null::uuid id,null::uuid file where false;
                create table zr.line(seq int,series uuid,origin text);
                create table zr.tranche(id uuid,plan uuid);
                create table zr.product(id uuid,name text);
                create table desk.task_plan(assignee text,task uuid,project_id uuid,rev int);
                create table desk.amount_candidate(project_id uuid,id uuid,primary key(project_id,id));
                create table zr.object(id uuid,source_key text);
                create table desk.asset_binding(project_id uuid,subject uuid,caption text,product text,file uuid,
                    run_id int,trace_node uuid,lot uuid);
                create table desk.origin_claim_draft(evidence uuid);
                create table desk.trace_node(id uuid,file uuid,lot uuid,created timestamptz,
                    project_id uuid,ref text,kind text,locator text);
                create table desk.trace_review(node uuid,state text,rev int,project_id uuid);
                create table desk.origin_review(number text,project_id uuid,state text,created timestamptz,rev int);
                create table zr.lot(id uuid,status text,agreement uuid);
                create table zr.contract(id uuid,file uuid,number text,project_id uuid);
                grant usage,create on schema desk to zr_owner;
                grant usage on schema zr to zr_owner;
                grant references on all tables in schema zr,desk to zr_owner;
                grant usage on schema zr,desk,hub to zr_web;
                grant select on all tables in schema zr,desk to zr_web;
                grant update on desk.account to zr_web;
                grant insert,delete,update on desk.session to zr_web;
                grant insert on desk.log to zr_web""")
            c.execute(Path(__file__).with_name('practice.sql').read_text())
            c.execute('insert into zr.project values (%s)',(pid,))
        with db.connection(home,'postgres') as c:c.execute('create database '+child+' template zr_workbench')
        pw=uuid4().hex
        with db.connection(home) as c:
            project_access.prepare(c)
            for who in ['operator','lawyer_a','lawyer_b']:
                c.execute('insert into desk.account(login,project_id,level,secret) values(%s,%s,%s,%s)',
                          (who,pid,who.split('_')[0],service.ph.hash(pw)))
        with db.connection(home,child) as c:
            for who,level in [('handler','operator'),('reviewer','lawyer')]:
                c.execute('insert into desk.account(login,project_id,level) values(%s,%s,%s)',(who,pid,level))
            for f,kind in files.items():
                c.execute('insert into zr.document values(%s,%s)',(f,kind))
                c.execute("insert into zr.version values(%s,%s,%s,null,'test',1)",(f,pid,f))
                c.execute("insert into desk.current_extraction values(%s,%s,'test',%s,'已解析',%s)",
                          (pid,f,ENGINE,Jsonb([['文本 · 行1',kind+' 2025-01-01','正文']])))
            # Legacy fixture uses the original signed schema, before any additions.
            legacy=str(uuid4())
            c.execute("""insert into desk.case_action(project_id,id,kind,title,day,amount,ref,file,locator,note,author)
               values(%s,%s,'处置回款','历史回款','2025-01-01',5000,'SYN07',%s,'第1行','旧记录','handler')""",
                      (pid,legacy,legacy_file))
            c.execute("""insert into desk.case_step(project_id,subject,rev,decision,reason,actor)
               values(%s,%s,1,'通过','旧版已复核','reviewer')""",(pid,legacy))
            project_access.prepare(c)
            project_access.prepare(c)
        app=Flask(__name__)
        app.config.update(UNIFIED_LOCAL=True)
        self.enterContext(patch.dict(unified.registry,{child:dict(owner='operator',cloud=False)},clear=True))
        def connect(name=db.DB):
            conn=self.enterContext(db.connection(home,name))
            conn.autocommit=False
            conn.row_factory=dict_row
            conn.execute('set local session authorization zr_web')
            conn.execute('set local search_path=pg_catalog,zr')
            return conn
        desk_http.install(app,connect,service.one,lambda:'localhost')
        app.add_url_rule('/api/login','login',service.login,methods=['POST'])
        project_access.install(app,lambda:unified.registry,unified.authorized)
        practice.install(app,service.one,service.rows,service.guard,service.field,service.audit,
                         lambda k:({},BytesIO(b'synthetic')))
        client=app.test_client()
        headers={'Origin':'http://localhost'}
        def login(who):
            result=client.post('/api/login',headers=headers,json=dict(login=who,password=pw))
            self.assertEqual(result.status_code,200,result.get_json())
            return {**headers,'Authorization':'Bearer '+result.json['token'],'X-Desk-Project':child}
        op,first,second=map(login,('operator','lawyer_a','lawyer_b'))
        def send(who,path,status=200,**data):
            result=client.post('/api/'+path,headers=who,json=data)
            self.assertEqual(result.status_code,status,result.get_json())
            return result.json
        for account in ('lawyer_a','lawyer_b'):
            send(op,'project-reviewers',login=account,enabled=True)
        def action(f,kind,**kw):
            return send(op,'procedure',kind=kind,ref=kw.pop('ref',kind),day='2025-01-01',title=kind,
                        note='合成测试',file=f,locator='第1行',**kw)
        action(outgoing,'委托授权',status=409)
        root=action(mandate,'委托授权')['id']
        send(first,'procedure/'+root,rev=0,decision='通过',reason='已核对')
        key=action(handover,'内部移交',owner='lawyer_a',parent=root)['id']
        send(second,'procedure/'+key,rev=0,decision='通过',reason='已核对')
        send(second,'procedure/'+key,403,rev=1,decision='接收',reason='误收')
        send(first,'procedure/'+key,rev=1,decision='接收',reason='本人签收')
        def confirmed(f,kind,**kw):
            saved=action(f,kind,**kw)['id']
            send(second,'procedure/'+saved,rev=0,decision='通过',reason='核查合成样本')
            return saved
        investigation=confirmed(investigate,'调查记录')
        property_id=confirmed(estate,'权属登记',parent=investigation)
        value_id=confirmed(valuation,'评估',parent=property_id,amount='120000')
        deal_id=confirmed(deal,'处置成交',parent=value_id,amount='110000')
        details=dict(parent=deal_id,ref='SYN06',payer='处置方',payee='客户A')
        action(outgoing,'处置回款',amount='100000',status=409,**details)
        action(credit,'处置回款',amount='50000',status=409,**details)
        confirmed(credit,'处置回款',amount='100000',**details)
        inbox=confirmed(received,'收件回执',parent=root,unknown_day='on')
        supplement=confirmed(reminder,'补正通知',parent=inbox,owner='operator',due='2025-02-01')
        confirmed(filed,'实际递交',parent=supplement)
        # ZR-14. Visibility is the same explicit worker input used for removed or
        # superseded versions, with no edits to the procedure's signed events.
        from uuid import UUID
        with db.connection(home,child) as c:
            visible=set(map(UUID,files))
            for active,stage in [(visible,'followup'),(visible-{UUID(mandate)},'preparation'),(visible,'followup')]:
                project_build.reconcile(c,pid,active,dict(rows=[]))
                result=c.execute("""select stage,files from desk.project_progress
                    join desk.progress_basis using(project_id,rev) order by rev desc limit 1""").fetchone()
                self.assertEqual(result[0],stage)
                if stage=='followup':
                    self.assertEqual(set(result[1]),set(map(UUID,[mandate,received,reminder,filed])))
            self.assertEqual(c.execute('select count(*) from desk.project_progress').fetchone()[0],3)
        # Replay a migrated project with a historical automatic downgrade.
        with db.connection(home,child) as c:
            from meeting_flow import PENDING_STAGE_SQL
            c.execute("begin")
            c.execute(PENDING_STAGE_SQL)
            c.execute("insert into desk.account(login,project_id,level) values ('viewer',%s,'reader')",(pid,))
            c.execute("insert into desk.session values ('viewer','stage-test',now()+interval '1 hour')")
            c.execute("set local desk.session='stage-test'")
            self.assertEqual(c.execute("select level from desk.identity()").fetchone(),("reader",))
            c.execute("update zr.project set status='迁移待复核',phase='s3',stage='followup'")
            c.execute("insert into desk.project_progress values (%s,4,'s2','preparation','旧自动记录','system_auto')",(pid,))
            for _ in range(2):
                project_build.reconcile(c,pid,visible-{UUID(mandate)},dict(rows=[]))
            self.assertEqual(c.execute("select rev,phase,stage from desk.project_progress order by rev desc limit 1").fetchone(),(5,'s3','followup'))
            self.assertTrue(c.execute('select desk.pending_stage()').fetchone()[0])
            self.assertIn('待核实',c.execute("select note from desk.project_progress where rev=5").fetchone()[0])
            c.execute("insert into desk.project_progress values (%s,6,'s2','preparation','人工调整','operator')",(pid,))
            project_build.reconcile(c,pid,visible,dict(rows=[]))
            self.assertFalse(c.execute('select desk.pending_stage()').fetchone()[0])
            self.assertEqual(c.execute('select max(rev) from desk.project_progress').fetchone()[0],6)
            c.rollback()
        # This fixture has no claims. Only the separate claims calculator is stubbed.
        with patch.object(practice,'build',return_value=dict(approvedOrigins=[],facts=[],metrics=[])):
            board=client.get('/api/board',headers=second)
            self.assertEqual(board.status_code,200,board.json)
            self.assertEqual(Decimal(board.json['body']['collections']['处置回款']),100000)
            send(second,'board',status=409,digest=board.json['digest'])
            retry=dict(details,ref='SYN07',amount='5000',supersedes=legacy,priorRev=1)
            action(legacy_file,'处置回款',status=409,**retry)
            send(second,'procedure/'+legacy,rev=1,decision='撤回',reason='历史凭证未记录收付双方')
            action(legacy_file,'处置回款',status=409,**retry)
            retry['priorRev']=2
            action(outgoing,'处置回款',status=409,**retry)
            next_id=action(legacy_file,'处置回款',**retry)['id']
            action(legacy_file,'处置回款',status=409,**retry)
            pending=client.get('/api/board',headers=second).json
            self.assertEqual(Decimal(pending['body']['collections']['处置回款']),100000)
            send(second,'procedure/'+next_id,rev=0,decision='退回',reason='再核对一次')
            action(legacy_file,'处置回款',status=409,**retry)
            retry.update(supersedes=next_id,priorRev=1)
            new_id=confirmed(legacy_file,'处置回款',**retry)
            action(legacy_file,'处置回款',status=409,**retry)
            board=client.get('/api/board',headers=second)
            stamp=send(second,'board',digest=board.json['digest'])
            result=client.get('/api/board/'+stamp['id']+'?export=1',headers=second)
            self.assertEqual(result.status_code,200,result.json)
            self.assertEqual(Decimal(result.json['body']['collections']['处置回款']),105000)
            basis=result.json['body']['basis']
            changes=[r for r in basis if r['ref']=='SYN07']
            self.assertEqual([r['id'] for r in changes],[legacy,next_id,new_id])
            self.assertEqual([r['supersedes'] for r in changes],[None,legacy,next_id])
            self.assertEqual([r['state'] for r in changes],['撤回','退回','通过'])
            self.assertEqual([h['decision'] for h in changes[0]['history']],['撤回','通过'])
            self.assertNotIn(outgoing,[x['file'] for x in basis])
            self.assertEqual(next(x['proof_payer'] for x in basis if x['file']==credit),'处置方')
        send(op,'project-reviewers',login='lawyer_a',enabled=False)
        for session in (first,login('lawyer_a')):
            send(session,'procedure/'+key,403,rev=2,decision='撤回',reason='已撤权')
        with db.connection(home,child) as c:
            self.assertEqual(c.execute('select count(*) from desk.session').fetchone()[0],0)
            self.assertEqual(c.execute('select owner,principal_owner,principal_author from desk.case_action where id=%s',
                                       (key,)).fetchone(),('reviewer','lawyer_a','operator'))
            self.assertEqual(c.execute('select principal_login from desk.case_step where subject=%s order by rev',
                                       (key,)).fetchall(),[('lawyer_b',),('lawyer_a',)])
            self.assertEqual(c.execute('select principal_login from desk.log where target=%s order by principal_login',
                                       (key,)).fetchall(),[('lawyer_a',),('lawyer_b',),('operator',)])


class RecordReview(TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.ctx = self.app.test_request_context('/')
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        g.c = MagicMock()
        g.user = dict(login='reviewer',level='lawyer')
        g.name = 'reviewer'
        g.p = uuid4()
        g.primary = MagicMock()
        g.primary_pid = uuid4()
        g.project_name = 'zr_project_0123456789ab'
        g.project_owner = 'operator'
        g.shadow = 'synthetic'
        g.principal_login = 'lawyer_a'

    def test_zr10_two_reviewers_cannot_accept_for_each_other(self):
        ident, previous = uuid4(), uuid4()
        item = dict(id=ident,kind='内部移交',state='通过',owner='reviewer',
                    principal_owner='lawyer_a',author='operator',file=uuid4(),
                    parent=previous,rev=1,day='2025-03-01',locator='第1行')
        start = dict(id=previous,kind='委托授权',file=uuid4(),parent=None,state='通过',
                     day='2025-02-01',locator='第1行')
        by = {ident:item,previous:start}
        def one(sql,args):
            if 'desk.current_extraction' in sql:
                k = '内部移交' if args[1]==item['file'] else '委托授权'
                return {'fragments':[['文本 · 行1',k,'正文']]}
        g.body = dict(decision='接收',rev=1,reason='合成移交核对')
        practice.install(self.app,one,None,MagicMock(),lambda k,*_:g.body[k],MagicMock(),MagicMock(return_value=(None,MagicMock())))
        receive = self.app.view_functions['case_review']
        with patch.object(practice,'register',return_value=by):
            g.principal_login='lawyer_b'
            with self.assertRaises(Forbidden):receive(ident)
            self.assertFalse(g.c.execute.called)
            g.principal_login='lawyer_a'
            self.assertTrue(receive(ident)['ok'])
            self.assertEqual(g.c.execute.call_args.args[1][-1],'lawyer_a')
        g.principal_login='reviewer'
        self.assertFalse(practice.can_receive(dict(item,principal_owner=None)))

    def test_zr10_revoke_and_assignment(self):
        cursor=g.primary.execute.return_value
        cursor.fetchall.return_value=[dict(level='lawyer',login='lawyer_a'),dict(level='lawyer',login='lawyer_b')]
        self.assertEqual(practice.local_owner('lawyer_b'),'reviewer')
        cursor.fetchall.return_value=[dict(level='lawyer',login='lawyer_a')]
        with self.assertRaises(Forbidden):practice.local_owner('lawyer_b')
        g.name='lawyer_b'
        g.c.execute.return_value.fetchone.side_effect=[dict(enabled=True),dict(enabled=False)]
        self.assertTrue(project_access.granted(g.project_name))
        self.assertFalse(project_access.granted(g.project_name))

    def test_zr12_does_not_keep_retrying_when_churn_persists(self):
        repo=disaster.Repository()
        with patch.object(repo,'_backup',side_effect=disaster.Failure('authorization_changed_during_backup')) as attempt:
            with self.assertRaises(disaster.Failure):repo.backup(24)
            self.assertEqual(attempt.call_count,2)

    def test_zr14_each_ancestor_must_be_active_and_approved(self):
        chain=[(1,None,'a','委托授权','通过'),(2,1,'b','收件回执','通过'),
               (3,2,'c','补正通知','通过'),(4,3,'d','实际递交','通过')]
        files=set('abcd')
        def check(rows,visible):
            result=project_build.verified_deliveries(rows,visible)
            return project_build.milestone(visible,dict(rows=[]),[],result)
        self.assertEqual(check(chain,files)[1],'followup')
        self.assertEqual(set(check(chain,files)[-1]),files)
        for i,row in enumerate(chain):
            with self.subTest(kind=row[3]):
                self.assertEqual(check(chain,files-{row[2]})[1],'preparation')
                changed=chain.copy()
                changed[i]=(*row[:-1],'撤回')
                self.assertEqual(check(changed,files)[1],'preparation')
        self.assertEqual(check(chain[1:],files)[1],'preparation')
        chain[1]=(2,4,'b','收件回执','通过')
        self.assertEqual(check(chain,files)[1],'preparation')

    def test_zr25_reject_debit_as_any_of_25_kinds(self):
        debit='银行回单 去账 2023-04-01 流水号 SYN01 付款人 付款方 收款人 客户A 交易金额 100000.00元'
        for kind in practice.KINDS:
            a=dict(kind=kind,day='2023-04-01',ref='SYN01',amount=Decimal('100000.00'),
                   proof_payer='付款方',proof_payee='客户A',proof_exception='故意使用同一份去账回单作为例外',locator='第1行')
            for loc in ('第1行','第2页'):
                with self.subTest(kind=kind,loc=loc), self.assertRaises(Conflict):
                    practice.require_proof(dict(a,locator=loc),[['文本 · 行1',debit,'正文']])

    def test_zr25_credit_amount_direction_date_identity_and_locator(self):
        text='银行回单 入账 处置回款 2025-02-06 流水号 SYN06 付款人 处置方 收款人 客户A 交易金额 100000.00元'
        source=[['第1页 · 行1','资产评估报告 2025-02-03 评估金额 120000.00元','正文'],
                ['第2页 · 行1',text,'正文']]
        a=dict(kind='处置回款',day='2025-02-06',ref='SYN06',amount=Decimal('100000'),
               locator='第2页',proof_payer='处置方',proof_payee='客户A')
        practice.require_proof(a,source)
        practice.require_proof(dict(a,kind='评估',day='2025-02-03',amount=120000,locator='第1页'),source)
        for field,value in [('locator','第1页'),('locator','第1行'),('locator','第3页'),
                            ('proof_payer','处置'),('proof_payee','客户B'),('day','2025-03-04'),
                            ('ref','SYN06B'),('amount',Decimal('100000.01'))]:
            with self.subTest(field=field), self.assertRaises(Conflict):
                practice.require_proof({**a,field:value},source)
        for direction in ('去账','未到账','入账失败','作废','冲正','预计入账','预约入账','仅受理 不代表入账'):
            with self.subTest(direction=direction), self.assertRaises(Conflict):
                practice.require_proof(a,[['第2页 · 行1',text.replace('入账',direction),'正文']])

    def test_zr25_balance_is_not_a_transaction_amount(self):
        examples=['交易金额 100000元 余额 700000元','交易金额：人民币 100,000.00 余额 700000元',
                  '余额 700000元 入账金额 10万元','入账金额(元):100000.00','入账 100,000.00元']
        for text in examples:
            with self.subTest(text=text):
                import unicodedata
                self.assertEqual(practice.credit_amount(unicodedata.normalize('NFKC',text)),Decimal(100000))
        for text in ['交易金额未明 余额 100000元','余额 100000元','手续费 100000元','交易金额 100,00元',
                     '交易金额 100000元 入账金额 10000元','交易金额 -100000元','交易金额 100000.001元',
                     '交易金额 100000元/日','交易金额 人民币 100000元/日','交易金额 人民币 100000 /日','交易金额 100000']:
            with self.subTest(text=text):
                self.assertIsNone(practice.credit_amount(text))

    def test_zr25_reversal_requires_original_and_cap(self):
        a=dict(kind='到账核销',day='2025-02-15',ref='SYN15',amount=Decimal('50000'),
               locator='第1行',proof_payer='分配方',proof_payee='客户A',id=15,parent=14,state='通过')
        practice.require_proof(a,[['文本 · 行1','银行回单 入账 到账核销 2025-02-15 流水号 SYN15 付款人 分配方 收款人 客户A 交易金额 50000.00元','正文']])
        reversal=dict(a,kind='冲正',day='2025-02-16',ref='SYN16',amount=Decimal(1000),parent=15,id=16)
        proof=[['文本 · 行1','银行回单 冲正 2025-02-16 流水号 SYN16 原流水号 SYN15 付款人 分配方 收款人 客户A 交易金额 1000.00元','正文']]
        practice.require_proof(reversal,proof,a)
        practice.validate(reversal,{15:a})
        with self.assertRaises(Conflict):practice.require_proof(reversal,proof,dict(a,ref='SYN14'))
        with self.assertRaises(Conflict):practice.validate(dict(reversal,amount=50001),{15:a})

    def test_zr25_old_proof_corrections_are_single_successor_only(self):
        for kind in ('到账核销','处置回款','冲正'):
            with self.subTest(kind=kind):
                ident=uuid4()
                row=dict(id=ident,parent=None,kind=kind,ref='REF07',day_text='2025-01-02',
                         due_text=None,newer=False,amount=Decimal(5000))
                step=dict(subject=ident,rev=1,decision='通过')
                by=practice.register(MagicMock(side_effect=[[row],[step]]))
                self.assertEqual(by[ident]['state'],'需重核')
                current=dict(kind=kind,ref='REF07')
                with self.assertRaises(Conflict):practice.correction(current,by,ident,1)
                by[ident].update(state='撤回',rev=2)
                for kwargs in (dict(ref='REF08'),dict(kind='评估')):
                    with self.assertRaises(Conflict):practice.correction({**current,**kwargs},by,ident,2)
                self.assertEqual(practice.correction(current,by,ident,2),ident)
                by[uuid4()]=dict(supersedes=ident)
                with self.assertRaises(Conflict):practice.correction(current,by,ident,2)

    def test_zr25_nonstandard_and_auto(self):
        source=[['文本 · 行1','项目组内部纪要','正文']]
        a=dict(kind='内部移交',locator='第1行',day='2025-02-03')
        with self.assertRaises(Conflict):practice.require_proof(a,source)
        practice.require_proof(dict(a,proof_exception='原会议决议对接收人的安排'),source)
        source=[['文本 · 行1','资产评估报告 评估日期 2025-02-03','正文'],
                ['文本 · 行2','评估金额 120000.00元','正文']]
        a=dict(a,kind='评估',locator='文本 · 行2',amount=Decimal(120000),author='system_auto')
        practice.require_proof(a,source)
        with self.assertRaises(Conflict):practice.require_proof(dict(a,amount=120001),source)
