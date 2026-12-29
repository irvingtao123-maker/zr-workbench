"""Core amount projection against fabricated bills, grants and PG16 sources."""
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from flask import Flask, abort
from psycopg.rows import dict_row

import disaster_db
import govern
from test_govern_scope import leg


class AmountDemand(TestCase):
    def setUp(self):
        self.line=dict(seq=1,id=uuid4(),label='样例',amount=D('99.87'),principal=D('97.86'),
                       interest=D('2.01'),fee=D('0.00'),file=uuid4())
        self.paid=leg(1,'97.86')
        self.bank=self.paid['proofs'][0]['file']
        self.report=dict(id=uuid4(),end='2024-10-12',as_of='2024-10-12',total=D('123.45'),
                         proofs=[],file=uuid4())
        def ref(kind,n,seq=1,file=None):
            return dict(id=uuid4(),file=file or self.line['file'],seq=seq,title=kind,kind=kind,
                        raw=n,amount=D(n),checks=[],fingerprint=str(uuid4()),sha256='sample',
                        pos=1,offset_start=0,unit='元',review_state=None,proposed=None,proposed_kind=None)
        bank=ref('其他','97.86',None,self.bank)
        self.src=[ref('本金','97.86'),ref('利息','2.01'),ref('申报金额','99.87'),ref('诉讼费','0.00'),
                  ref('底稿利息','2.01',1,uuid4()),ref('申报债权总额','99.87',0),bank,
                  dict(bank,file=uuid4(),id=uuid4(),review_state='退回'),
                  ref('披露','123.45',0,self.report['file']),ref('无关','8.90',0,uuid4())]
        self.events=[]
        self.allowed=True
        self.access=[]
        self.reads=[]
        self.enterContext(patch.object(govern.trace_data,'mapped_series',return_value=[dict(id=1,sequences=[1])]))
        self.enterContext(patch.object(govern.trace_data,'data',return_value=dict(legs=[self.paid],reports=[self.report])))
        app=Flask(__name__)
        app.testing=True
        govern.install_govern(app,self.rows,None,self.guard,None,None,None)
        self.client=app.test_client()

    def guard(self,*levels):
        self.access.append(levels)
        if not self.allowed:abort(403)

    def rows(self,sql,args):
        self.reads.append(sql)
        if 'from desk.fact_event' in sql:return self.events
        if 'from desk.current_amount' in sql:
            if args:
                self.assertEqual(set(args[0]),{self.bank,self.report['file']})
                return deepcopy(self.src[:-1])
            return deepcopy(self.src)
        if 'from line l join sheet' in sql:return [self.line]
        return []

    def test_core_matches_money_flags_and_review_versions(self):
        for state in ('待核','通过','需重核'):
            full=self.client.get('/api/govern').json
            self.reads.clear()
            with patch.object(govern,'current_reviews',side_effect=AssertionError('unrequested model lookup')):
                core=self.client.get('/api/govern?view=core').json
            self.assertFalse(any('cross_link' in sql for sql in self.reads))
            self.assertEqual(core['metrics'],full['metrics'])
            self.assertEqual(core['advice'],full['advice'])
            self.assertNotIn('modelCount',core)
            self.assertEqual(core['facts'],[x for x in full['facts'] if x['kind']!='候选组'])
            self.assertEqual([x['kind'] for x in core['facts']],['申报','总额','去账','季末运用'])
            claim,total,payment,_=core['facts']
            self.assertEqual(claim['amount'],'99.87')
            self.assertEqual(claim['state'],state)
            self.assertEqual(total['amount'],'99.87')
            self.assertIn('副本复核意见不一致',payment['flags'])
            if state=='待核':
                self.events=[dict(key='L1',stamp=claim['revision'],rev=1,state='通过',choice='表一原列')]
            if state=='通过':
                self.assertEqual(claim['chosen'],'99.87')
                self.paid['proofs'][0]['newer']=True

    def test_candidate_stamp_still_guards_details_and_approval(self):
        row=next(x for x in govern.build(self.rows)['facts'] if x['kind']=='候选组')
        self.assertNotIn('revision',row)
        key=row['key']
        detail=govern.build(self.rows,key)
        self.assertEqual(len(detail['stamp']),64)
        self.events=[dict(key=key,stamp=detail['stamp'],rev=1,state='通过',choice='独立留存')]
        def candidate():
            return next(x for x in govern.build(self.rows)['facts'] if x['key']==key)
        approved=candidate()
        self.assertEqual(approved['revision'],detail['stamp'])
        self.assertEqual(approved['state'],'通过')
        self.events[0]['stamp']='0'*64
        self.assertEqual(candidate()['state'],'需重核')

    def test_candidate_page_matches_full_list_after_consumption_and_deduplication(self):
        sample=self.src[-1]
        for i in range(52):
            self.src.append(dict(sample,id=uuid4(),title='候选'+str(i),fingerprint=str(uuid4())))
        self.src.append(dict(sample,id=uuid4(),file=uuid4(),review_state='退回'))
        full=self.client.get('/api/govern').json
        items=[x for x in full['facts'] if x['kind']=='候选组']
        self.assertEqual(len(items),53)
        self.assertIn('副本复核意见不一致',items[0]['flags'])
        for requested,actual in [(0,0),(1,1),(2,2),(9,2)]:
            with patch.object(govern,'review',wraps=govern.review) as suggest:
                data=self.client.get('/api/govern?view=candidates&page='+str(requested)).json
            self.assertEqual(data['candidateTotal'],53)
            self.assertEqual(data['candidatePage'],actual)
            self.assertEqual(data['metrics'],full['metrics'])
            self.assertEqual(data['facts'][:4],full['facts'][:4])
            page=items[actual*25:actual*25+25]
            self.assertEqual(data['facts'][4:],page)
            self.assertEqual(suggest.call_count,len(page))
        self.src=self.src[:9]
        self.assertEqual(self.client.get('/api/govern?view=candidates').json['candidateTotal'],0)

    def test_candidate_model_projection_includes_global_peers_and_does_not_poison_cache(self):
        def item(fp,amount,plan):
            return dict(fingerprint=fp,source=uuid4(),amount=D(amount),
                        data=dict(plans=[plan],status='产品及金额相符'))
        active=[item('a',9,'X'),item('b',9,'X'),item('c',9,'Y'),item('d',8,'X')]
        def query(sql,args):
            self.assertIn('fingerprint=any',sql)
            self.assertEqual(args[-1],['a'])
            return [dict(fingerprint='a',source=active[0]['source'],input_hash='active')]
        def groups(rows,subset,profiles):
            self.assertEqual([x['fingerprint'] for x in subset],['a','b'])
            return {'a':(active[0]['source'],None,'active')}
        with patch.object(govern,'_projection',(None,{},{})),patch('semantic_worker.project_groups',groups):
            result,_=govern.current_reviews(query,active,{'a'})
            self.assertEqual(list(result),['a'])
            self.assertEqual(govern._projection,(None,{},{}))

    def test_reject_invalid_page_before_query(self):
        for value in ('-1','1.2','0&page=1','123456789','bad',''):
            self.assertEqual(self.client.get('/api/govern?view=candidates&page='+value).status_code,400)
        self.assertFalse(self.reads)

    def test_analysis_counts_are_separate_and_exact(self):
        full=self.client.get('/api/govern').json
        self.assertEqual(self.client.get('/api/govern?view=counts').json,
                         {k:full[k] for k in ('modelCount','groupCount')})
        self.assertEqual(full['groupCount'],1)

    def test_denied_before_source_access_and_no_decisions_from_partial_data(self):
        self.allowed=False
        for view in ('counts','core','review','candidates'):
            self.assertEqual(self.client.get('/api/govern?view='+view).status_code,403)
        self.assertEqual(self.access,[('admin','operator','lawyer')]*4)
        for opts in (dict(focus='L1'),dict(reviewer='test'),dict(claim_revision=True)):
            with self.assertRaises(ValueError):govern.build(self.rows,core=True,**opts)
            with self.assertRaises(ValueError):govern.build(self.rows,candidate_page=0,**opts)
        self.assertFalse(self.reads)

    def test_sql_keeps_visible_duplicates_and_excludes_replaced_files(self):
        home=Path(self.enterContext(TemporaryDirectory(dir='/private/tmp')))
        self.enterContext(disaster_db.isolated(home))
        c=self.enterContext(disaster_db.connection(home))
        c.execute("""create schema zr;create schema desk;
          create table zr.version(id uuid,doc uuid,project_id uuid,sha256 text,edition int,prior uuid);
          create table zr.document(id uuid,title text);
          create table desk.current_extraction(project_id uuid,file uuid,engine text,sha text);
          create table desk.current_amount(project_id uuid,file uuid,engine text,id uuid,seq int,
             kind text,unit text,raw text,amount numeric,checks jsonb,pos int,offset_start int);
          create table desk.amount_review(candidate uuid,rev int,state text,proposed numeric,kind text)""")
        ids=[uuid4() for _ in range(7)]
        project=uuid4()
        for i,(file,sha,seq,kind) in enumerate(zip(ids,'abcddeb',[1,0,None,None,None,None,0],
                ['本金','申报债权总额','旧文档','银行','银行','不相关','另一候选'])):
            c.execute('insert into zr.version values (%s,%s,%s,%s,1,%s)',
                      (file,file,project,sha,ids[2] if i==5 else None))
            c.execute("insert into zr.document values (%s,'样例')",(file,))
            c.execute("insert into desk.current_extraction values (%s,%s,'v',%s)",(project,file,sha))
            c.execute("""insert into desk.current_amount values
                (%s,%s,'v',%s,%s,%s,'元','8.00',8.00,'[]',0,0)""",(project,file,uuid4(),seq,kind))
        c.row_factory=dict_row
        rows=lambda sql,args:c.execute(sql,args).fetchall()
        selected=govern.all_sources(rows,ids[2:4])
        self.assertEqual(selected,[x for x in govern.all_sources(rows) if x['file'] in (ids[0],ids[1],ids[3],ids[4])])
        self.assertEqual({x['file'] for x in selected},{ids[0],ids[1],ids[3],ids[4]})
        self.assertEqual({x['file'] for x in govern.all_sources(rows,[])},set(ids[:2]))
