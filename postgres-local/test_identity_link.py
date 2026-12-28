"""Synthetic evidence only. No stored project, case identifiers or expected filings."""
from unittest import TestCase
from origins import parse, ledger
from test_origin_inputs import contract, shares, pay, row, PRODUCT, NUMBER
from transfer_forms import unit_basis, confirmed_scope, match_principal
from origin_register import proposal


class IdentityLinks(TestCase):
    def test_masked_page_does_not_drop_visible_code(self):
        from origin_inputs import anonymous_id
        head='脱敏文字副本 份额确认书 合同编号：'+NUMBER+' 中融示例1号集合资金信托计划'
        self.assertEqual(parse([('第1页',head)])['number'],NUMBER)
        for marker in ('作废','撤销','未生效','样本','模板'):
            self.assertFalse(parse([('第1页',head),('第2页',marker)]))
        for suffix in ('-1','_2'):
            self.assertIsNone(anonymous_id('付款人：客户AB'+suffix,'payer'))
            self.assertIsNone(anonymous_id('客户AB'+suffix))
        self.assertTrue(parse([('第1页',head.replace(NUMBER,'〔已遮蔽〕-E-12345678'))])['tailOnly'])
        self.assertTrue(row(contract(tailOnly=True),shares(),pay())['conflicts'])

    def test_liability_must_be_exact_and_replayable(self):
        from fee_evidence import parse_award
        from origin_register import check_signed_fields
        c=contract(trustee='示例信托有限公司')
        bank=pay(recipientName=c['trustee'])
        body='生效裁判费用承担（摘录）合同编号：'+NUMBER+'。权利人：客户A。承担方：示例信托有限公司。应返还权利人诉讼费用：80.50元。'
        a=dict(parse_award({1:[body]}),file='a')
        good=row(c,shares(),bank,a)
        payload=dict(owner='客户A',fee='80.50',payment=good['paymentId'],feeFile='a')
        fields=proposal(good,payload)
        self.assertEqual(fields['feeFile'],'a')
        for extra in ([],[dict(a,trustee='其他信托公司')],[dict(a,owner='客户B')],
                      [a,dict(a,file='b')],[dict(a,number='other')],[dict(a,file='b')]):
            bad=row(c,shares(),bank,*extra)
            with self.assertRaises(ValueError):proposal(bad,payload)
            with self.assertRaises(ValueError):check_signed_fields(bad,fields)
        for edit in (dict(fee='80.51'),dict(feeFile=None)):
            with self.assertRaises(ValueError):proposal(good,dict(payload,**edit))
        self.assertFalse(parse_award({1:[body+'已作废']}))

    def test_simple_transfer_cannot_bypass_unit_checks(self):
        ref=shares(kind='转让',acquired='2024-01-01',start='2024-01-02',owner='客户B',priorHolder='客户A',
                   price='990000',principal='1000000',fullTransfer=True)
        debit=pay(payer='客户B',payee='客户A',value='990000')
        a=dict(kind='转让协议',file='a',product=PRODUCT,number=NUMBER,assignedUnits='900000',quotes=[])
        for x in (row(contract(unitPrincipal='2'),ref,debit),row(contract(),ref,debit,a)):
            self.assertTrue(x['conflicts'])
            self.assertNotIn('interest',x)

    def test_verify_full_code_not_suffix_or_owner(self):
        code='K0123456789ABCDEF'
        c=contract(contractTag=code)
        for changes in ({},dict(contractTag='K0123456789ABCDE0'),dict(contractTag=code,partyConflict=True),
                        dict(contractTag=code,tagInvalid=True),dict(contractTag=code,owner='客户B')):
            x=row(c,shares(**changes),pay())
            self.assertTrue(x['conflicts'])
            self.assertNotIn('payment', x)
            self.assertNotIn('interest', x)
        normal=row(c,shares(contractTag=code),pay())
        self.assertEqual(normal['payment'],'pay')
        self.assertEqual(normal['owner'],'客户A')
        body='转让确认书 产品名称：示例1号，合同编号：'+NUMBER+'。转让方：客户B，受让方：客户A。合同核验码：'+code
        self.assertEqual(parse([('第1页',body)])['contractTag'],code)
        self.assertTrue(parse([('第1页',body+'。合同核验码：空')])['tagInvalid'])
        self.assertTrue(parse([('第1页',body+'。受让方：客户C')])['partyConflict'])

    def test_payment_does_not_create_an_acquisition(self):
        name='模拟信托有限公司'
        a=contract(trustee=name)
        b=pay(recipientName=name)
        x=row(a,b)
        self.assertEqual(x['unconfirmedDebits'][0]['file'],'pay')
        self.assertIn('缺份额凭证',x['flags'])
        for key in ('proof','payment','shares','start','interest','subtotal'):
            self.assertNotIn(key,x)
        for changes in (dict(payer='客户Z'),dict(recipientName='另一个受托人'),
                        dict(purpose=PRODUCT+'转让'),dict(serialConflict=True),dict(reversed=True)):
            self.assertNotIn('unconfirmedDebits',row(a,dict(b,**changes)))

    def test_duplicate_amount_with_one_possible_pairing(self):
        docs=[contract(),shares(),contract('second',number='second'),
              shares(file='s2',number='second',start='2024-01-03')]
        for doc in (docs[0],docs[2]):doc['trustee']='示例信托有限公司'
        earlier=pay('earlier',days=['2023-12-31'])
        later=pay('later',days=['2024-01-02'])
        for items in (docs+[earlier,later],list(reversed(docs+[earlier,later]))):
            rows=ledger(items)['rows']
            self.assertEqual({x['file']:x['payment'] for x in rows},{'f':'earlier','second':'later'})
            self.assertEqual(len({x['paymentId'] for x in rows}),2)
            self.assertTrue(all('付款多解' not in x['flags'] for x in rows))
            self.assertTrue(all(proposal(x,dict(payment=x['paymentId'],owner=x['owner'],fee='0')) for x in rows))
        for slips in ([earlier],[earlier,pay('other')],[earlier,later,pay('other')]):
            self.assertTrue(all(not x.get('payment') for x in ledger(docs+slips)['rows']))

    def test_conveyance_needs_matching_instruments(self):
        clause='每份信托单位的面值均为1元,对应1元信托本金,在信托计划存续期间,每份信托单位的面值及对应的信托本金不变。'
        self.assertEqual(unit_basis({2:[clause]}),dict(unitPage=2,unitPrincipal='1.00'))
        self.assertEqual(unit_basis({2:[clause*2]})['unitPrincipal'],'1.00')
        self.assertTrue(unit_basis({2:[clause],3:[clause.replace('1元','2元')]})['unitConflict'])
        for t in ['例如'+clause,clause.replace('不变','可变')]:
            self.assertFalse(unit_basis({5:[t]}))
        body=('本司同意贵方提交的信托受益权转让申请。转让方即不再享有编号为AB的合同项下的任何权利；'
              '受让方自本确认书出具之日起享有该信托计划1,000,000.00项下___份信托单位对应之信托受益权')
        self.assertEqual(confirmed_scope(body),'1000000.00')
        for t in ('作废'+body,'部分转让'+body,body.replace('即不再','继续')):
            self.assertIsNone(confirmed_scope(t))
        args=dict(owner='客户B',priorHolder='客户A',contractTag='K0123456789ABCDEF')
        agreement=dict(**args,assignedUnits='1000000',assignedPage=2,file='agreement')
        ref=dict(issuedUnits='1000000',acquired='2024-01-01')
        def check(doc):
            x=dict(**args,originalOwner='客户A',shares='1000000',principal='1000000',flags=[],conflicts=[],
                   unitPrincipal='1.00',price='1050000.00')
            match_principal(x,[contract()],ref,[doc])
            return x
        self.assertTrue(check(agreement)['fullTransfer'])
        self.assertEqual(check(agreement)['verifiedPrincipal'],'1000000.00')
        self.assertNotIn('start',check(agreement))
        self.assertTrue(check(dict(agreement,assignedUnits='3000'))['conflicts'])
        self.assertNotIn('fullTransfer',check(dict(agreement,owner='客户Z')))

    def test_review_boundaries(self):
        from origin_inputs import contract_code
        from origins import assignment_details
        for suffix in ('A','B','-C','_14','D-12'):
            self.assertEqual(contract_code('合同编号：'+NUMBER+suffix+'。'),NUMBER+suffix)
            self.assertEqual(contract_code('文'*790+'合同编号：'+NUMBER+suffix+'。',start_limit=800),NUMBER+suffix)
        self.assertIsNone(contract_code('文'*801+'合同编号：'+NUMBER+'。',start_limit=800))
        p='脱敏文字副本 份额确认书 合同编号：'+NUMBER+' 中融示例1号集合资金信托计划 本机原件提取'
        self.assertFalse(parse([('第1页',p),('第2页','原确认书已作废')]))
        lines=['1,000.00项下对应___份信托单位(以下简称“转让标的”)转让予受让方']
        info=assignment_details({1:lines,2:[lines[0].replace('1,','2,')]},PRODUCT,NUMBER)
        invalid=assignment_details({1:lines,2:[lines[0].replace('1,000.00','0.00')]},PRODUCT,NUMBER)
        self.assertTrue(invalid['assignmentConflict'])
        self.assertNotIn('assignedUnits',invalid)
        self.assertEqual(len(invalid['assignedSources']),2)
        self.assertTrue(info['assignmentConflict'])
        x=row(contract(),shares(kind='转让'),dict(info,file='agreement'))
        self.assertTrue(x['conflicts'])
        self.assertEqual([v['page'] for v in x['unitConflicts']],[1,2])

    def test_transfer_without_accrual_keeps_debit_unbookable(self):
        ref=shares(kind='转让',acquired='2024-01-02',start=None,owner='客户B',priorHolder='客户A',
                   price='990000',principal='1000000',fullTransfer=True)
        debit=pay(payer='客户B',payee='客户A',value='990000')
        x=row(contract(),ref,debit)
        self.assertEqual(x['transferDebit'],'pay')
        self.assertFalse(x['paymentCandidates'][0]['allocatable'])
        self.assertNotIn('payment',x)
        self.assertNotIn('interest',x)
        with self.assertRaises(ValueError):
            proposal(x,dict(payment=x['paymentCandidates'][0]['id'],owner='客户B',fee='0'))
