"""Cross-project regressions on synthetic values only."""
import unittest,uuid
from decimal import Decimal as D
from unittest.mock import MagicMock
import claims, origins, origin_register as reg

class ScopeTests(unittest.TestCase):
    def test_legacy(self):
        db=MagicMock()
        db.execute.side_effect=[[('合同-E-01020304','f','示例1号A类')],[('演示2号',)]]
        items=[dict(number=n,file=f,product=p) for n,f,p in [
            ('合同-E-01020304','a','无关1号'),('B','f','无关2号'),
            ('前缀-E-01020304','b','示例1号'),('C','d','演示2号'),
            ('其他-E-01020304','c','示例11号')]]
        self.assertEqual(set(origins.legacy_scope(db,'p',items)),{r['number'] for r in items[:4]})
        db.execute.side_effect=[[],[(None,)]]
        self.assertEqual(len(origins.legacy_scope(db,'p',items)),5)

    def test_sequence_not_reused_or_reassigned(self):
        p=uuid.UUID(int=7)
        ident=lambda name:uuid.uuid5(p,'line:origin:'+name)
        old=[(ident('Z'),2),(ident('retired'),9),(uuid.UUID(int=1),3)]
        self.assertEqual(reg.stable_sequences(p,old,['A','Z']),{'A':10,'Z':2})
        self.assertEqual(reg.stable_sequences(p,old,['retired','Z']),{'retired':9,'Z':2})

    def test_case_sheet_is_not_a_customer_crosswalk(self):
        cells=[]
        for k,h in [('甲','客户代号对照表'),('乙','客户代号对照表'),('丙','原始台账')]:
            cells.extend([(k+'!A1',h),(k+'!A2','合同编号'),(k+'!B2','客户代号'),
                          (k+'!A3','ab—102'),(k+'!B3','T-'+str(len(cells)+1))])
        tab=reg.alias_document(cells,'对照.xlsx')
        self.assertEqual([x['number'] for x in tab['entries']],['AB-102','AB-102'])
        self.assertEqual(tab['unresolvedCount'],1)
        r=dict(flags=[],conflicts=[])
        reg.attach_alias(r,[dict(x,file='f') for x in tab['entries']])
        self.assertIn('客户代号冲突',r['conflicts'])

    def test_posting_requires_exact_money_dates_and_party(self):
        fields=dict(amount='106.00',principal='100.00',interest='6.00',fee='0.00',
                     owner='T-001',start='2024-01-01',until='2024-12-31',rate='6',payment='p1')
        good=dict(fields,amount=D('106'),principal=D('100'),interest=D('6'),fee=D('0'),
                  file='v',seq=4,base=365,rate=D('0.06'),number='n',kind='份额',units=D(100),price=D(100),
                  seller=None,acquired=fields['start'],debits=[['p1','100','100','2023-12-30',True]])
        for found,n in [([],0),([good],1),([good,good],0),([dict(good,fee=D('0.01'))],0),
                        ([dict(good,owner='T-002')],0),([dict(good,base=360)],0),([dict(good,units=75)],0),
                        ([dict(good,debits=[['p2','100','100','2023-12-30',True]])],0),
                        ([dict(good,debits=[['p1','100','100','2023-12-30',False]])],0),
                        ([dict(good,debits=[])],0),([dict(good,price=99)],0),([dict(good,seller='T-X')],0)]:
            c=MagicMock()
            c.execute.return_value.fetchall.return_value=found
            row=dict(file='v',number='n',shares='100',source='份额',review=dict(fields=fields),
                     paymentCandidates=[dict(id='p1',value='100',day='2023-12-30')])
            self.assertEqual(origins.posted_rows(c,'p',[row]),n)
            self.assertEqual('postedSeq' in row,n==1)

    def test_legacy_basis_is_not_a_display_label(self):
        line=dict(basis='底稿相符',checks=[dict(base=360,days=12,start='2025-01-01',
             end='2025-01-13',maturity='2026-01-01')])
        out=claims.template_row(line)
        self.assertEqual((out['basis'],out['until'],out['days']),(360,'2025-01-13',12))
        self.assertIsNone(claims.template_row(dict(line,flags=['利率或期间差异']))['basis'])
        self.assertEqual(line['basis'],'底稿相符')
