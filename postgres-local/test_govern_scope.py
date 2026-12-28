"""Offline amount governance tests with fabricated records only."""
import unittest
from decimal import Decimal as D
from unittest.mock import patch
from uuid import uuid4
from flask import Flask
from werkzeug.exceptions import Conflict, NotFound

import govern
import practice
import origin_register


def signed_line():
    f=str(uuid4())
    facts=dict(number='SAMPLE-999',file=f,product='样例8号',principal='500',start='2024-02-29')
    return dict(id=uuid4(),seq=7,file=f,label='原件样例',amount=D('505.00'),product='样例8号',
                facts=facts,rev=2,fingerprint=origin_register.fingerprint(facts),
                fields=dict(versions=[f,str(uuid4())],amount='505.00'))


def leg(seq,amount,proofs=True):
    return dict(seq=seq,paid=D(amount),proofs=[dict(role='银行影像',file=uuid4(),sha256='a'*64)] if proofs else [],
                tx=uuid4(),paid_at='2024-10-11',memo='',number=str(seq),images=1,matching='confirmed')


class Governance(unittest.TestCase):
    def setUp(self):
        self.line=signed_line()

    def rows(self,query,args=()):
        if "l.origin='原件复核'" in query:
            self.assertIn('n.prior=v.id',query)
            self.assertIn("q.state='通过'",query)
            return [self.line]
        if 'from line l join sheet' in query:
            self.assertIn("l.origin is distinct from '原件复核'",query)
        return []

    def test_no_fabricated_statement_or_review_when_only_originals(self):
        value=govern.build(self.rows)
        self.assertEqual(value['facts'],[])
        self.assertEqual(value['metrics'],[dict(name='原件复核 · 已确认申报',count=1,expected=1,amount=D(505))])
        self.assertEqual(value['approvedOrigins'][0]['evidence'],self.line['fields']['versions'])
        with self.assertRaises(NotFound):
            govern.target_revision(self.rows,'L7')
        self.assertEqual(govern.build(lambda *_:[])['metrics'],[])

    def test_review_invalidated_by_changed_evidence_or_amount(self):
        self.line['facts']['start']='2024-03-01'
        self.assertEqual(govern.signed_originals(self.rows),[])
        self.line=signed_line()
        self.line['amount']=D(1000)
        self.assertEqual(govern.signed_originals(self.rows),[])
        self.line=signed_line()
        self.line['fields']['versions']=[]
        self.assertEqual(govern.signed_originals(self.rows),[])

    def test_no_ambiguous_statement_joins(self):
        def rows(query,args):
            return [dict(seq=1,file=uuid4()),dict(seq=1,file=uuid4())] if 'from line l join sheet' in query else []
        with self.assertRaises(Conflict):govern.build(rows)

    def inspect_payments(self,*legs):
        choices=[dict(id=p['seq'],sequences=[p['seq']]) for p in legs]
        results={p['seq']:dict(legs=[p],reports=[]) for p in legs}
        with patch.object(govern.trace_data,'mapped_series',return_value=choices), \
                patch.object(govern.trace_data,'data',side_effect=lambda _,i:results[i]):
            data=govern.build(self.rows)
        return data['facts'],next(m for m in data['metrics'] if '去账' in m['name'])

    def test_dynamic_coverage_and_duplicates_across_series(self):
        first=leg(5,'163.80')
        facts,m=self.inspect_payments(first)
        self.assertEqual((m['count'],m['expected'],m['amount']),(1,1,D('163.80')))
        self.assertEqual(facts[0]['flags'],[])
        first['proofs'].append(first['proofs'][0].copy())
        self.assertEqual(self.inspect_payments(first)[0][0]['flags'],[])
        first['proofs'][-1]['file']=uuid4()
        second=leg(8,'163.80')
        facts,m=self.inspect_payments(first,second)
        self.assertEqual(m['amount'],D('327.60'))
        self.assertEqual(facts[0]['flags'],['同一数额多笔付款','同内容多出处'])
        self.assertEqual(facts[1]['flags'],['同一数额多笔付款'])
        second['tx']=first['tx']
        facts,m=self.inspect_payments(first,second)
        self.assertNotIn('同一数额多笔付款',facts[0]['flags'])
        self.assertTrue(all('同一流水关联多笔，核对分摊' in f['flags'] for f in facts))
        self.assertIsNone(m['amount'])
        _,m=self.inspect_payments(first,leg(2,'48',False))
        self.assertEqual((m['count'],m['expected'],m['amount']),(1,2,None))

    def test_board_keeps_versions_and_product(self):
        app=Flask(__name__)
        practice.install(app,lambda *_:{},self.rows,lambda *_:None,None,None,None)
        with app.test_request_context('/api/board'),patch.object(practice,'register',return_value={}):
            body=app.view_functions['board']()['body']
        self.assertEqual(body['contributions'][0]['chosen'],'505.00')
        self.assertEqual(body['evidence'][0]['files'],self.line['fields']['versions'])
        self.assertEqual(body['products'],[dict(name='样例8号 · 原件复核',seq=['7'],amount='505.00')])
        self.assertEqual(body['adopted'][0]['choice'],'原件复核')
