"""Synthetic-only regressions for product tracing. No workspace records, database, or network."""
import io
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from flask import Flask, g
from werkzeug.exceptions import Forbidden, NotFound
import asset_depth
import depth_worker
import investigation
import practice
import probe8
import trace_data
import trace_scope


class ContractScope(unittest.TestCase):
    def setUp(self):
        self.product='样例9号'
        self.quote='信托资金主要投资于银行存款、股权投资、其他信托计划份额及债券。'
        self.file=uuid4()
        self.row=dict(plan=self.product,contract_number='产品-E-91234567',file=self.file,
                      edition=2,title='脱敏副本',sha256='a'*64,fragments=[['第3页',self.quote]])

    def content(self,*texts):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen.canvas import Canvas
        pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
        buf=io.BytesIO()
        pdf=Canvas(buf,pagesize=(600,500))
        for line in texts:
            pdf.setFont('STSong-Light',12)
            pdf.drawString(20,300,line)
            pdf.showPage()
        pdf.save()
        meta=dict(sha256=self.row['sha256'],filename='示例.pdf')
        def open_file(ident):
            self.assertEqual(ident,self.file)
            return meta,io.BytesIO(buf.getvalue())
        return open_file

    def test_pdf_and_image_from_draft_only(self):
        owner=uuid4()
        def rows(sql,args):
            if sql==trace_scope.SOURCES:return []
            self.assertEqual(args[1],owner)
            return [self.row] if args[2] in (None,self.file) else []
        content=self.content('中融-样例9号集合资金信托计划合同编号-E-91234567','正文',self.quote)
        product,=trace_scope.scope_products(rows,content,owner)
        self.assertEqual(product['key'],str(self.file))
        self.assertEqual(product['clause']['page'],3)
        self.assertIn('股权投资',product['clause']['quote'])
        png,_=trace_scope.scope_image(rows,content,owner,self.file,self.file,3)
        self.assertEqual(png.read(4),b'\x89PNG')
        with self.assertRaises(NotFound):trace_scope.scope_image(rows,content,owner,self.file,uuid4(),3)
        with self.assertRaises(NotFound):trace_scope.scope_image(rows,content,owner,uuid4(),self.file,3)

    def test_pdf_supersedes_wrong_locator_and_rejects_wrong_plan(self):
        content=self.content('中融-样例9号集合资金信托计划-E-91234567',self.quote)
        clause,reason=trace_scope.draft_clause(self.row,content)
        self.assertFalse(reason)
        self.assertEqual(clause['page'],2)
        wrong=dict(self.row,plan='样例19号')
        self.assertIsNone(trace_scope.draft_clause(wrong,content)[0])
        denied=self.content('中融-样例9号集合资金信托计划-E-91234567','未经批准，不得将'+self.quote)
        self.assertIsNone(trace_scope.draft_clause(self.row,denied)[0])

    def test_shared_scope_rechecks_authorization_and_tranche_without_reparsing(self):
        original=self.content('中融-样例9号集合资金信托计划之信托合同（A类）',self.quote,self.quote)
        common=dict(self.row,locator='PDF 2',raw_label='样例9号A类',seqs=[1],
                    digest=self.row['sha256'],status='有效',rev=1,target_rev=1,newer=False)
        sources=[dict(common,id=uuid4(),**change) for change in
                 ({},{'title':'同页第二项'},{'raw_label':'样例9号B类'},
                  {'digest':'b'*64},{'locator':'PDF 3'},{'edition':3},{})]
        def rows(sql,args):
            return sources if sql==trace_scope.SOURCES else []
        reads=[]
        def content(key):
            reads.append(key)
            if len(reads)==7:raise Forbidden()
            return original(key)
        project=uuid4()
        with patch.object(trace_scope,'page_text',wraps=trace_scope.page_text) as extract:
            with self.assertRaises(Forbidden):
                trace_scope.scope_products(rows,content,project,pick='all')
            self.assertEqual(reads,[self.file]*7)
            self.assertEqual(extract.call_count,6)
            result=trace_scope.scope_products(rows,content,project,pick='all')
            self.assertEqual(extract.call_count,12)
            self.assertEqual(len(reads),14)
        self.assertEqual(result[0]['clause']['quote'],self.quote)
        self.assertEqual(result[1]['clause']['title'],'同页第二项')
        self.assertIsNone(result[2]['clause'])
        self.assertIsNone(result[3]['clause'])
        self.assertEqual(result[4]['clause']['page'],3)
        self.assertEqual(result[5]['clause']['edition'],3)

    def test_draft_fallback_reads_each_page_once(self):
        original=self.content('中融-样例9号集合资金信托计划合同编号-E-91234567',self.quote,'扫描件')
        with patch.object(trace_scope,'page_text',wraps=trace_scope.page_text) as extract:
            clause,reason=trace_scope.draft_clause(self.row,original)
        self.assertFalse(reason)
        self.assertEqual(clause['page'],2)
        self.assertEqual(extract.call_count,3)

    def test_legacy_series_is_not_a_single_fixed_case(self):
        plans=[dict(id='z',sequences=[9,14]),dict(id='b',sequences=[201])]
        def rows(sql,args):
            if not args:return plans
            seqs=next(x['sequences'] for x in plans if x['id']==args[0])
            return [dict(seq=k,line=k,tx=k,agreement=k,lot=k,position_id=k) for k in seqs]
        self.assertEqual(set(trace_data.trace_index(rows)),{9,14,201})
        with self.assertRaises(ValueError):trace_data.trace_legs(lambda *_:[],plans[0])

    def test_account_length_and_exact_comparison(self):
        number='0000111122223333444'
        self.assertEqual(trace_data.account('开户银行：乙账号：'+number+'。'),number)
        boxes=[dict(text='收款人账号',x=1,y=1,w=10,h=8),dict(text='0000 1111 2222 3333 444',x=16,y=1,w=50,h=8)]
        self.assertEqual(trace_data.receipt_field(boxes,number)[1],'全号相符')
        self.assertEqual(trace_data.receipt_field(boxes,number[:-1]+'5')[1],'全号不符')
        self.assertEqual(trace_data.receipt_field(boxes,'***444')[1],'待核')
        for suffix in ('***','1.2认购申请','账号：'+number,'1'*15):
            with self.assertRaises(ValueError):trace_data.account('账号：'+number+suffix)

    def test_dedicated_transfer_account_not_trustee_fee_account(self):
        incoming='委托人应将信托资金划付至以下信托财产专户：开户行：甲银行户名：测试账号：123456789123456'
        fee='信托报酬支付至受托人指定的如下账户：开户行：乙银行账号：7777777777777777'
        row={'number':'001234','clause':self.quote}
        text=trace_data.contract_pages(['合同001234',fee,self.quote,incoming],row)
        self.assertEqual(row['bank_page'],4)
        self.assertEqual(trace_data.account(text,'甲银行'),'123456789123456')
        for pages in ([fee],[incoming,incoming],[incoming+fee],
                      [incoming[:-5]+'*****',fee],[incoming+'1.2认购申请的审核',fee],
                      [incoming.replace('应将','不得将'),fee]):
            with self.assertRaises(ValueError):trace_data.collection_account(pages)

    def test_dynamic_page_binding_without_guessing(self):
        row={'number':'001234','clause':self.quote}
        text='开户银行：虚构银行账号：123456789123456'
        found=trace_data.contract_pages(['合同001234',self.quote,'正文','正文',text],row)
        self.assertEqual(trace_data.account(found),'123456789123456')
        self.assertEqual((row['scope_page'],row['bank_page']),(2,5))
        with self.assertRaises(ValueError):trace_data.contract_pages(['001234',self.quote,text,text],row)


class CurrentChain(unittest.TestCase):
    def test_colon_statement_and_totals_share_claim_reader(self):
        from test_form_templates import statement,ITEM,saved,export
        template=statement()
        template.paragraphs[1].text='申报债权总额：人民币＿＿＿＿元。'
        for table in template.tables:table.add_row().cells[0].text='合计'
        buf=export(saved(template),'docx',[ITEM],applicant='T-001',confirmed=True)
        h=dict(reports=[],plan=dict(raw_label='合成产品'),legs=[
          dict(sheet='statement',seq=1,principal=trace_data.D('36000'),amount=trace_data.D('36400'),contract='C')])
        with patch('trace_data.pages',side_effect=ValueError('进入合同校验')):
            with self.assertRaisesRegex(ValueError,'进入合同校验'):
                trace_data.verify_sources(h,lambda _:buf,None)
        h['legs'][0]['amount']+=1
        with self.assertRaisesRegex(ValueError,'说明书明细不一致'):
            trace_data.verify_sources(h,lambda _:buf,None)

    def test_approved_contract_by_lot_and_evidence(self):
        from decimal import Decimal as D
        pid,lot,file,line=uuid4(),uuid4(),uuid4(),uuid4()
        leg=dict(line=line,seq=19,principal=D('88.73'),number='SAMPLE',contract=file,series=uuid4(),lot=lot,
                 plan=uuid4(),raw_label='样例甲',txid='tx1',paid=D('88.73'),paid_at='2025-12-01',
                 matched=D('88.73'),matching='已确认',rev=2,fields={'payment':'tx1'},created='2026-01-01')
        docs=[dict(key='O'+str(line),rev=2,evidence=[str(file)])]
        def rows(sql,args):
            if 'select l.id line' in sql:return [leg]
            self.assertIn('from desk.trace_node',sql)
            self.assertEqual(args,(leg['created'],leg['created'],leg['plan'],[lot]))
            return [dict(id=i,lot=lot,kind=k,parent=p,state='认可',amount=D('20'),newer=stale)
                    for i,k,p,stale in [(1,'专户入账',None,False),(2,'下游划付',1,False),
                                    (3,'专户入账',None,True),(4,'下游划付',3,False)]]
        with patch('govern.signed_originals',return_value=docs):
            for choice in (dict(lot=lot),dict(file=file)):
                result=trace_data.original_chain(rows,pid,**choice)
                self.assertEqual(result['legs'][0]['received'],20)
                self.assertEqual(result['legs'][0]['sent'],20)
                self.assertTrue(result['nodes'][-1]['stale'])
            leg['matched']=D(88)
            with self.assertRaises(ValueError):trace_data.original_chain(rows,pid,lot=lot)
            leg['matched']=leg['paid']
            docs[0]['rev']=4
            with self.assertRaises(ValueError):trace_data.original_chain(rows,pid,file=file)
            self.assertIsNone(trace_data.original_chain(lambda *_:[],pid,file=file))
            with self.assertRaises(ValueError):trace_data.original_chain(lambda *_:[leg,leg],pid,file=file)


class RunIsolation(unittest.TestCase):
    def test_pending_does_not_display_previous(self):
        a,b='样例9号','样例10号'
        runs,results,history=investigation.split_runs([
            dict(n=1,id='61',product=a,status='排队中',result=None),
            dict(n=2,id='58',product=a,status='部分检索',result={'first':['之前的线索']}),
            dict(n=1,id='43',product=b,status='部分检索',result={'first':['本次线索']})])
        self.assertEqual([r['id'] for r in runs],['61','43'])
        self.assertEqual(results,{b:{'first':['本次线索']}})
        self.assertEqual([r['id'] for r in history],['58'])
        self.assertNotIn('result',history[0])

    def test_other_product_not_allowed(self):
        app=Flask(__name__)
        with app.test_request_context('/api/investigation',method='POST'):
            g.user=dict(level='operator');g.shadow='synthetic';g.p=uuid4()
            g.c=MagicMock();g.c.execute.return_value.fetchall.return_value=[dict(product='样例9号')]
            g.body=dict(product='样例8号')
            with self.assertRaises(Forbidden):investigation.api(cloud=True)
            self.assertEqual(g.c.execute.call_count,2)

    def test_independent_runs_collect_bridge_and_five_step_evidence_without_network(self):
        seeds=[(42,'样例1号')]
        docs=[
            ('a'*64,'a.pdf',['中融-样例1号投资于中融-示例2号，贷款。']),
            ('b'*64,'b.pdf',['中融-示例2号信托贷款合同，抵押合同，案号（2024）京01执123号。']),
            ('c'*64,'c.pdf',['依据（2024）京01执123号执行裁定，进入（2025）京01执恢77号。']),
            ('d'*64,'d.pdf',['（2025）京01执恢77号司法拍卖成交，尚未收回全部本金。']),
            ('e'*64,'e.pdf',['案号（2026）京01执恢99号已收到执行款。'])]
        db=MagicMock()
        def walk(plans):return asset_depth.walk(plans,reader=lambda:docs)
        with patch.object(probe8,'docs',return_value=docs),patch.object(investigation,'docs',return_value=docs),\
             patch.object(depth_worker,'walk',side_effect=walk),patch.object(depth_worker,'sweep') as sweep,\
             patch.object(investigation.deepseek_local,'answer') as model,\
             patch.object(investigation.public_cn,'research') as web:
            investigation.run(db,seeds,online=False)
        web.assert_not_called();model.assert_not_called();sweep.assert_not_called()
        written=[args.args[1] for args in db.execute.call_args_list if 'update desk.research_run set result' in args.args[0]]
        result,status,ident,product=written[0]
        self.assertEqual((ident,product),seeds[0])
        self.assertEqual(status,'部分检索')
        d=result.obj['depth']['示例2号']
        self.assertEqual(d['missing'],[])
        self.assertTrue(d['links'])
        self.assertIn('否定',d['steps']['回款'][0]['state'])
        sources=[args.args[1][0] for args in db.execute.call_args_list if 'insert into desk.research_source' in args.args[0]]
        self.assertEqual(set(sources),{x*64 for x in 'abcd'})


class Binding(unittest.TestCase):
    def test_receipt_identity_and_duplicate_locator_across_editors(self):
        from werkzeug.exceptions import Conflict
        prior=dict(id=uuid4(),channel='trace',ref='ＡＢ　００１',file=uuid4(),locator='第２页 第３行')
        rows=lambda *_:[prior]
        trace_data.ensure_new_transfer(rows,'p',prior,'trace')
        for channel in ('case','trace'):
            for rec in [dict(prior,id=uuid4(),ref='ab001',file=uuid4()),
                        dict(prior,id=uuid4(),ref='NEW',locator='第2页第3行')]:
                with self.assertRaises(Conflict):trace_data.ensure_new_transfer(rows,'p',rec,channel)
            trace_data.ensure_new_transfer(rows,'p',dict(prior,id=uuid4(),ref='NEW',locator='第2页第4行'),channel)

    def test_ancestor_version_invalidates_trace_selection_and_asset_recovery(self):
        nodes=[dict(id=i,lot='L',kind=k,parent=p,state='认可',amount=trace_data.D('15'),newer=False)
               for i,k,p in [(1,'专户入账',None),(2,'下游划付',1),(3,'底层标的',2),(4,'处置回款',3)]]
        leg=dict(lot='L',paid=trace_data.D('15'))
        trace_data.downstream(lambda *_:nodes,dict(plan='p'),[leg])
        self.assertEqual(leg['recovered'],15)
        nodes[0]['newer']=True
        trace_data.downstream(lambda *_:nodes,dict(plan='p'),[leg])
        self.assertIsNone(leg['recovered'])
        self.assertEqual(trace_data.current_trace_ids(lambda *_:nodes,'p'),set())
        actions=[dict(id='a',kind='调查记录',parent=None,newer=False,asset_sources=[dict(node='3')]),
                 dict(id='b',kind='权属登记',parent='a',newer=False),
                 dict(id='c',kind='处置成交',parent='b',newer=False),
                 dict(id='d',kind='处置回款',parent='c',newer=False,amount=100)]
        steps=[dict(subject=a['id'],decision='通过') for a in actions]
        for a in actions:a.update(day_text='2025-02-01',due_text=None)
        with Flask(__name__).test_request_context('/'):
            g.p=uuid4()
            options=practice.asset_links(MagicMock(side_effect=[[dict(key='lot:L'),dict(key='trace:3')],nodes]))
            self.assertEqual(options,[dict(key='lot:L')])
            by=practice.register(MagicMock(side_effect=[actions,steps,nodes]))
        self.assertEqual(by['d']['state'],'需重核')
        self.assertIsNone(practice.totals(by)['处置回款'])

    def test_many_batches_are_deduplicated_and_stale_keys_rejected(self):
        links=[dict(key='lot:1'),dict(key='lot:2'),dict(key='run:12')]
        self.assertEqual(practice.resolve_bindings(['lot:1','lot:2','run:12','lot:1'],links),links)
        from werkzeug.exceptions import Conflict
        with self.assertRaises(Conflict):practice.resolve_bindings(['run:84'],links)

    def test_binding_propagates_and_invalidated_parent_stops_credit(self):
        actions=[dict(id='a',kind='调查记录',parent=None,newer=True,asset_link='样例1号 · 调查 #41',asset_sources=[dict(run='41')]),
                 dict(id='b',kind='权属登记',parent='a',newer=False),
                 dict(id='c',kind='处置成交',parent='b',newer=False),
                 dict(id='d',kind='处置回款',parent='c',newer=False,amount=100)]
        steps=[dict(subject=a['id'],decision='通过') for a in actions]
        for a in actions:a.update(day_text='2025-02-01',due_text=None)
        rows=MagicMock(side_effect=[actions,steps])
        by=practice.register(rows)
        self.assertEqual(by['d']['asset_sources'][0]['run'],'41')
        self.assertEqual(by['d']['state'],'需重核')
        self.assertIsNone(practice.totals(by)['处置回款'])



class IndependentScope(unittest.TestCase):
    def test_stale_payment_never_leaks_partial_chain(self):
        import trace_api
        app=Flask(__name__)
        trace_api.install_trace(app,MagicMock(),MagicMock(),MagicMock(),None,None,None)
        @app.before_request
        def user():
            g.user={'level':'operator'}
            g.p=uuid4()
        plan=uuid4()
        chain={'plan':{'id':plan},'legs':[{'amount':123}],'reports':[{'partial':True}],'nodes':[{}]}
        with patch.object(trace_data,'mapped_series',return_value=[plan]),patch.object(trace_api,'data',return_value=chain),patch.object(trace_data,'verify_sources',side_effect=ValueError('private diagnostic')):
            client=app.test_client()
            view=client.get('/api/trace?view=overview')
            self.assertEqual(view.status_code,200)
            self.assertTrue(view.json['scopeOnly'])
            self.assertEqual(view.json['pendingSeries'],str(plan))
            self.assertNotIn('private',view.text)
            for key in ('legs','reports','nodes'):self.assertEqual(view.json[key],[])
            self.assertEqual(client.get('/api/trace').status_code,409)
            self.assertEqual(client.get('/api/trace?view=overview&series='+str(plan)).status_code,409)

if __name__=='__main__':unittest.main()
