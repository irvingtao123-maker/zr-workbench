"""Replay and evidence controls. Generated dictionaries only, no database."""
from unittest import TestCase

import origin_register as register
import origins
from origin_inputs import bank_rows, payment_serial
from test_origin_register import documents, approved, projected, key
from test_payment_allocation import vote


class SignedAmounts(TestCase):
    def test_legacy_claim_missing_owner_reserves_payment(self):
        docs=documents('A0',owner=None,first=20)[:2]+documents()
        for total in ('100000','150000'):
            docs[-1]['value']=total
            rows=origins.ledger(docs)['rows']
            register.annotate_allocations(rows,{},legacy={'A0':'历史申报'})
            self.assertEqual(rows[1]['paymentCandidates'][0]['remaining'],'0.00')
            with self.assertRaisesRegex(ValueError,'可用余额'):
                vote(rows[1],'100000')

    def test_ambiguous_date_cannot_be_fixed_by_the_suggestion_window(self):
        docs=documents()
        docs[-1]['days']=['2024-01-01','2024-08-01']
        row=origins.ledger(docs)['rows'][0]
        candidate=row['paymentCandidates'][0]
        self.assertFalse(candidate['eligible'] or candidate['allocatable'])
        self.assertIn('日期不唯一',candidate['reason'])

    def test_bank_reversal_on_a_different_day_or_file(self):
        header=['交易日期','支出金额','交易流水号','原交易流水号','交易状态','方向']
        def sheet(body):
            return bank_rows([('表!'+col+str(i),value) for i,row in enumerate([header,*body],1)
                              for col,value in zip('ABCDEF',row)])
        docs=documents()
        serial='XX202403948'
        docs[-1].update(payment_serial(serial))
        for marker in [
                ['2024-01-01','100000',serial,'','已冲正','借'],
                ['2024-01-05','','XX202403949',serial,'退款','贷'],
                ['2024-01-02','-100000',serial,'','已撤销','借']]:
            credit=sheet([marker])
            self.assertEqual(credit['entries'],[])
            self.assertEqual(credit['reversals'][0]['serialDigest'],docs[-1]['serialDigest'])
            row=origins.ledger(docs+[dict(credit,file=key(708))])['rows'][0]
            p=row['paymentCandidates'][0]
            self.assertFalse(p['eligible'] or p['allocatable'])
            self.assertIn('冲正',p['reason'])
            self.assertNotIn('line',projected([row],{'A1':approved(origins.ledger(docs)['rows'][0])})[0])

    def test_historical_projection_rechecks_the_signed_values(self):
        row=origins.ledger(documents())['rows'][0]
        signed=approved(row)
        other=origins.ledger(documents(),'2024-02-01')['rows'][0]
        self.assertEqual(register.status(other,signed)['state'],'通过')
        for key,value in [('principal','999999'),('amount','1060090.1'),('fee','100'),
                          ('start','2023-01-01'),('until','2024-02-01'),('rate','66'),
                          ('interest','0'),('source','转让'),('versions',[]),('interest','NaN'),
                          ('fee','-1'),('basis',364),('until',None),('amount',None)]:
            with self.subTest(field=key,value=value):
                obsolete=dict(signed,fields={**signed['fields'],key:value})
                self.assertEqual(register.status(row,obsolete)['state'],'证据变化，需重核')
                self.assertNotIn('line',projected([row],{'A1':obsolete})[0])
