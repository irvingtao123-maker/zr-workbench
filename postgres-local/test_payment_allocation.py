"""Payment/lot regression tests. Generated inputs only, no project connections."""
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import patch
from werkzeug.exceptions import Conflict

import origins
import origin_register as reg
import trace_data
from trace_api import check_paid_by_day
from test_origin_register import documents, key, projected
from test_smoke import sample
from cloud7.smoke import validate, Inconsistent


def fixtures(total='140000',other='60000'):
    a,b,p=documents()
    c,d,_=documents('A2',first=20)
    return [a,b,c,d,dict(p,value=total),dict(p,file=key(23),value=other,days=['2023-12-31'])]


def allocation(r,*values):
    return dict(owner='客户A',fee='0',allocations=[dict(id=p['id'],portion=v)
                for p,v in zip(r['paymentCandidates'],values) if v])


def vote(r,*amounts,state='通过'):
    return dict(state=state,rev=2,fields=reg.proposal(r,allocation(r,*amounts)),fingerprint=reg.fingerprint(r))


class AllocationTests(TestCase):
    def test_full_transfer_split_by_price_and_seller_only(self):
        contract,_,pay=documents(owner='客户B')
        proof=dict(kind='转让',file=key(11),number='A1',product=contract['product'],owner='客户A',
                   priorHolder='客户B',fullTransfer=True,principal='100000.00',price='94000.00',
                   shares='76000.5',acquired='2023-12-30',start='2024-01-01')
        pay.update(payee='客户B',days=['2023-12-30'],value='60000.00',recipient=False)
        other=dict(pay,file=key(999),value='34000.00')
        row=origins.ledger([contract,proof,pay,other],'2024-12-31')['rows'][0]
        amounts=[p['value'] for p in row['paymentCandidates']]
        self.assertEqual(len(amounts),2)
        signed=vote(row,*amounts)
        records,_=projected([row],{'A1':signed})
        self.assertEqual(records['line'][0]['principal'],'100000.00')
        self.assertEqual(sum(D(x['portion']) for x in records['match_record']),94000)
        self.assertTrue(all(x['payee']==records['lot'][0]['prior_holder'] for x in records['payment']))
        for bad in (dict(payee='客户C'),dict(payer='客户B'),dict(file=None),dict(locator=None),
                    dict(day='2024-01-01'),dict(remaining='0')):
            test=dict(row,paymentCandidates=[dict(row['paymentCandidates'][0],**bad),row['paymentCandidates'][1]])
            with self.subTest(bad=bad),self.assertRaises(ValueError):vote(test,*amounts)
        with self.assertRaises(ValueError):vote(row,'50000','50000')
        with self.assertRaises(ValueError):vote(dict(row,fullTransfer=False),*amounts)

    def test_shared_debit_rejects_other_payee_even_for_same_buyer(self):
        old={'A1':vote(self.a,'40000','60000',state='待律师复核')}
        self.b.update(source='转让',priorHolder='客户B')
        reg.annotate_allocations(self.rows,old)
        self.assertEqual([p['remaining'] for p in self.b['paymentCandidates']],['0.00','0.00'])

    def setUp(self):
        self.rows=origins.ledger(fixtures())['rows']
        self.a,self.b=self.rows

    def test_split_and_merged_debit(self):
        a,b=self.rows
        old={'A1':vote(a,'40000','60000')}
        fp=reg.fingerprint(b)
        reg.annotate_allocations(self.rows,old)
        self.assertEqual(fp,reg.fingerprint(b))
        self.assertEqual([x['remaining'] for x in b['paymentCandidates']], ['100000.00','0.00'])
        old['A2']=vote(b,'100000')
        result,_=projected(self.rows,old)
        self.assertEqual(len(result['payment']),2)
        self.assertEqual(len(result['line']),2)
        confirmed=[m for m in result['match_record'] if m['status']=='已确认']
        self.assertEqual(sorted(D(x['portion']) for x in confirmed),[40000,60000,100000])
        for tx in result['payment']:
            self.assertEqual(D(tx['amount']),sum(D(x['portion']) for x in confirmed if x['tx']==tx['id']))

    def test_pending_holds_funds_return_or_replaced_contract_releases(self):
        old={'A1':vote(self.a,'70000','30000',state='待律师复核')}
        reg.annotate_allocations(self.rows,old)
        with self.assertRaisesRegex(ValueError,'可用余额'):vote(self.b,'100000')
        vote(self.b,'70000','30000')
        returned={'A1':dict(old['A1'],state='退回')}
        reg.annotate_allocations(self.rows,returned)
        vote(self.b,'100000')
        self.a['proof']=key(666)
        reg.annotate_allocations(self.rows,old)
        vote(self.b,'100000')

    def test_restored_superseded_votes_fail_closed(self):
        old={'A1':vote(self.a,'100000'),'A2':vote(self.b,'100000')}
        reg.annotate_allocations(self.rows,old)
        self.assertTrue(all(reg.status(x,old[x['number']])['state']=='证据变化，需重核' for x in self.rows))
        result,_=projected(self.rows,old)
        self.assertNotIn('line',result)

    def test_zero_invalid_and_overallocated_parts(self):
        valid=allocation(self.a,'40000','60000')
        first=valid['allocations'][0]
        for item in [None,{},[],[first,first], [dict(first,id=key(93),portion='100000')],
                     [dict(first,portion='100000.001')],[dict(first,portion=100000)],
                     [dict(first,portion='1e5')],[dict(first,portion='-1')],[dict(first,portion='0')],
                     [dict(first,portion='NaN')],[dict(first,portion='100001')],[dict(first,portion='99999')]]:
            with self.subTest(item=item),self.assertRaises(ValueError):
                reg.proposal(self.a,dict(valid,allocations=item))
        with self.assertRaises(ValueError):vote(self.a,'30000','70000')
        with self.assertRaises(ValueError):reg.proposal(self.a,dict(valid,payment=first['id']))
        with self.assertRaises(ValueError):reg.proposal(self.a,dict(valid,owner='客户B'))

    def test_block_reversal_wrong_payee_date_product_and_unknown_payer(self):
        for change in [dict(reversed=True),dict(recipient=False),dict(purpose='测试信托1号冲正'),
                       dict(purpose='测试信托11号'),dict(purpose='测试信托1号和测试信托11号'),
                       dict(payer='客户B'),dict(payer=None),dict(days=['2023-11-30']),
                       dict(days=['2023-12-31','2024-01-01'])]:
            docs=fixtures()
            docs[-1].update(change)
            row=origins.ledger(docs)['rows'][0]
            with self.subTest(change=change),self.assertRaises(ValueError):vote(row,'40000','60000')
        docs=documents()
        docs[2]['payer']=None
        row=origins.ledger(docs)['rows'][0]
        with self.assertRaisesRegex(ValueError,'付款人代号'):
            reg.proposal(row,dict(owner='客户A',payment=row['paymentId'],fee='0'))

    def test_legacy_reserves_conflicting_debit(self):
        reg.annotate_allocations(self.rows,{},legacy={'A1':'已有申报'})
        with self.assertRaisesRegex(ValueError,'可用余额'):vote(self.b,'100000')

    def test_serial_hash_cross_source_and_disagreement(self):
        from origin_inputs import bank_rows,payment_serial
        serial='TESTBANK-2026010100042'
        digest=payment_serial('银行流水号：'+serial,labelled=True)
        self.assertEqual(len(digest['serialDigest']),64)
        self.assertNotIn(serial,str(digest))
        parts=[('表!A1','交易日期'),('表!B1','支出金额'),('表!C1','流水号'),
               ('表!A2','2026-01-01'),('表!B2','100000'),('表!C2',serial)]
        self.assertEqual(bank_rows(parts)['entries'][0]['serialDigest'],digest['serialDigest'])
        parsed=origins.parse([('第1页','银行回单 去账 2024-01-01 付款人：客户A，收款人：客户B，测试信托1号 100000.00元 银行流水号：'+serial)])
        self.assertEqual(parsed['serialDigest'],digest['serialDigest'])
        a,b,p=documents()
        p.update(digest)
        q=dict(p,file=key(20),locator='明细!B2')
        sources=[a,b,p,q]
        for docs in (sources,list(reversed(sources))):
            row=origins.ledger(docs)['rows'][0]
            self.assertEqual(row['payment'],p['file'])
            self.assertEqual(len(row['paymentCandidates']),2)
            self.assertEqual(sum(c['allocatable'] for c in row['paymentCandidates']),1)
        for change in [dict(value='120000'),dict(purpose='测试信托1号及11号'),
                       dict(payer='客户B'),dict(reversed=True),dict(recipient=False)]:
            r=origins.ledger([a,b,p,dict(q,**change)])['rows'][0]
            self.assertNotIn('payment',r)
            self.assertFalse(any(x['eligible'] or x['allocatable'] for x in r['paymentCandidates']))
        self.assertEqual(payment_serial('流水号：TEST123456 流水号：TEST654321',labelled=True),{'serialConflict':True})
        self.assertFalse(payment_serial('流水号：TEST123456****',labelled=True))

    def test_same_day_equal_debits_require_distinct_bank_serials(self):
        from origin_inputs import payment_serial
        a,b,p=documents()
        p['value']='50000'
        q=dict(p,file=key(20))
        r=origins.ledger([a,b,p,q])['rows'][0]
        with self.assertRaises(ValueError):vote(r,'50000','50000')
        p.update(payment_serial('TEST-001'))
        q.update(payment_serial('TEST-002'))
        r=origins.ledger([a,b,p,q])['rows'][0]
        self.assertEqual(len(vote(r,'50000','50000')['fields']['allocations']),2)

    def test_lot_paid_and_receipt_dates_use_allocated_portions(self):
        vote1=vote(self.a,'40000','60000')
        first=dict(line='X',seq=1,principal=D('100000'),number='A1',contract='file',series='series',lot='lot',
                   plan='plan',raw_label='产品',matching='已确认',rev=2,fields=vote1['fields'],created='2026-01-01')
        tx=[dict(first,txid=p['id'],paid=D(p['value']),paid_at=p['day'],matched=D(v))
            for p,v in zip(self.a['paymentCandidates'],('40000','60000'))]
        with patch('govern.signed_originals',return_value=[dict(key='OX',rev=2,evidence=['file'])]):
            def chain():
                return trace_data.original_chain(lambda s,args:tx if 'select l.id line' in s else [],'pid',lot='lot')
            lot=chain()['legs'][0]
            self.assertEqual((lot['paid'],lot['paid_at'],len(lot['payments'])),(100000,'2023-12-31',2))
            one=dict(kind='专户入账',day='2023-12-31',lot='lot',amount=D('40000'),id=1)
            two=dict(one,id=2,amount=D('30000'))
            with self.assertRaises(Conflict):check_paid_by_day(lot,[one],two)
            check_paid_by_day(lot,[one],dict(two,day='2024-01-01'))
            tx[0].update(matched=D('50000'))
            with self.assertRaises(ValueError):chain()

    def test_smoke_rejects_overcommit(self):
        data=sample()
        row=data['origins']['rows'][0]
        for index in range(2):
            reviewed=dict(amount='105',fee='0',principal='100',interest='5',payment=None,owner='客户A',
                          allocations=[dict(id='q',portion='100')])
            info=dict(number=str(index),review=dict(state='通过',fields=reviewed),
                      paymentCandidates=[dict(id='q',payer='客户A',allocatable=True,value='200')])
            if index:data['origins']['rows'].append(dict(row,**info))
            else:row.update(info)
            data['list/claims']['items'].append(dict(origin='原件复核',amount='105',fee='0',interest='5',principal='100'))
        data['origins'].update(confirmed=2,confirmedTotal='210',total='200')
        data['home']['stats'].update(lines=2,total='210')
        data['home']['drafts'].update(n=2,principal='200')
        self.assertEqual(validate(data)['confirmed'],2)
        for item in data['origins']['rows']:item['paymentCandidates'][0]['value']='199.99'
        with self.assertRaisesRegex(Inconsistent,'shared_payment'):validate(data)
