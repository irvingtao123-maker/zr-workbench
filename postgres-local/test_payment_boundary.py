"""Synthetic receipt boundaries only. No project or database connection."""
from unittest import TestCase
from origin_inputs import bank_rows, payment_for, payment_memo
from origins import parse, ledger
from test_origin_inputs import contract, shares, pay


def statement(purpose, remark='', status='成功', direction='借'):
    fields = ['交易日期','支出金额','付款人','收款人','交易用途','附言','交易状态','方向']
    values = ['2024-01-01','1000000','客户A','示例信托有限公司',purpose,remark,status,direction]
    return bank_rows([('流水!'+c+str(n),v) for n,cells in enumerate((fields,values),1)
                      for c,v in zip('ABCDEFGH',cells)])


def receipt(memo, title='回单(去账)', suffix=''):
    text=('脱敏文字副本 '+title+'\n交易时间 2024-01-01 13:12:00\n付款户名：客户A\n'
          '对方户名：示例信托有限公司\n交易金额 1,000,000.00元\n交易用途：'+memo+'\n'+suffix)
    return parse([('第1页',text)])


def row(record,*others):
    return ledger([contract(trustee='示例信托有限公司'),shares(),dict(record,file='p'),*others])['rows'][0]


class BankBoundaries(TestCase):
    def test_mixed_product_reference_in_one_or_two_cells(self):
        for purpose,other in [('示例1号、11号',''),('示例1号，11号',''),('示例1号','11号'),
                              ('示例1号','另一1号'),('示例11号',''),('示例1号/11号',''),
                              ('示例1号和示例11号',''),('示例1号','转让价款')]:
            with self.subTest(purpose=purpose,other=other):
                result=row(statement(purpose,other))
                self.assertNotIn('payment',result)
                self.assertFalse(any(p['allocatable'] for p in result['paymentCandidates']))
        self.assertEqual(row(statement('认购示例01号'))['payment'],'p')

    def test_debit_status_and_direction(self):
        for changes in [dict(direction='贷'),dict(status='交易失败'),dict(remark='交易失败'),
                        dict(remark='转账受理单'),dict(remark='仅受理'),dict(status='待处理')]:
            with self.subTest(changes=changes):
                self.assertFalse(statement('示例1号',**changes).get('entries'))

    def test_full_memo_before_generated_footer(self):
        footer='本机原件提取的候选读数\n交易失败 11号 2345678.00\n付款人：客户B'
        d=receipt('示例1号',suffix='提示：本回单不作为收款方收货依据，本受理单编号唯一。\n'+footer)
        self.assertEqual(d['payer'],'客户A')
        self.assertEqual(row(d)['payment'],'p')
        mixed=receipt('示例1号',suffix='说明'*160+'\n补充附言：11号\n'+footer)
        self.assertNotIn('payment',row(mixed))
        self.assertFalse(row(mixed)['paymentCandidates'][0]['allocatable'])

    def test_incoming_requested_and_failed_receipts_never_fall_through(self):
        for kind in ('回单(来账)','回单(去账)','银行回单 去账'):
            for status in ('转账失败','未成功','待扣款','已取消','已撤回','非到账凭证','仅受理'):
                with self.subTest(kind=kind,status=status):
                    d=receipt('示例1号',title=kind,suffix='汇款汇出\n'+'说明'*160+'\n'+status)
                    self.assertNotEqual(d.get('kind'),'付款')
        self.assertNotEqual(receipt('示例1号',title='回单(来账)',suffix='汇款汇出').get('kind'),'付款')
        d=receipt('示例1号',title='银行转账受理单',suffix='提示：仅表明已受理，不代表入账成功。')
        self.assertEqual(d['kind'],'受理')
        self.assertEqual(row(d)['accepted'],'p')
        self.assertEqual(row(d)['paymentCandidates'],[])

    def test_reversal_across_receipts(self):
        debit=receipt('示例1号',suffix='银行流水号：UNIT-7890123')
        refund=receipt('退款',title='回单(来账)',suffix='银行流水号：UNIT-4567890\n原交易流水号：UNIT-7890123')
        self.assertEqual(row(debit)['payment'],'p')
        result=row(debit,dict(refund,file='refund'))
        self.assertNotIn('payment',result)
        self.assertIn('冲正',result['paymentCandidates'][0]['reason'])
        self.assertFalse(result['paymentCandidates'][0]['allocatable'])

    def test_same_serial_cannot_hide_conflicting_sheet(self):
        slip=receipt('示例1号',suffix='银行流水号：UNIT-7890123')
        bad=statement('示例1号、11号')
        bad['entries'][0]['serialDigest']=slip['serialDigest']
        result=row(slip,dict(bad,file='sheet'))
        self.assertNotIn('payment',result)
        self.assertTrue(all('冲突' in c['reason'] for c in result['paymentCandidates']))

    def test_multiple_conflicting_payees_cannot_be_allocated(self):
        payment=receipt('示例1号',suffix='收款人：客户B')
        candidate=row(payment)['paymentCandidates'][0]
        self.assertIn('收款方待核',candidate['reason'])
        self.assertFalse(candidate['eligible'] or candidate['allocatable'])

    def test_negative_or_foreign_amount_does_not_become_a_positive_cny_debit(self):
        for amount in ('-1000000.00元','1000000.00港币','USD 1000000.00'):
            text='脱敏文字副本 回单(去账) 交易时间 2024-01-01 付款人：客户A，交易用途：示例1号，交易金额：'+amount
            self.assertNotEqual(parse([('第1页',text)]).get('kind'),'付款')

    def test_transfer_keeps_both_parties_and_product(self):
        text=('脱敏文字副本\n银行回单（去账）\n付款户名：客户A\n交易时间 2023-12-30\n'
              '交易用途\n受让示例1号\n对方户名：客户B\n交易金额 940,000.00元\n'
              '提示：本受理单编号唯一\n电子受理单\n本机原件提取的候选读数 100000.00')
        debit=parse([('第1页',text)])
        self.assertEqual((debit['payer'],debit['payee']),('客户A','客户B'))
        proof=shares(kind='转让',priorHolder='客户B',fullTransfer=True,principal='1000000.00',
                     price='940000.00',acquired='2023-12-30')
        r=ledger([contract(owner='客户B'),proof,dict(debit,file='t')])['rows'][0]
        self.assertEqual(r['payment'],'t')
        self.assertTrue(r['paymentCandidates'][0]['allocatable'])

    def test_missing_issue_transfer_and_privacy(self):
        d=payment_memo('交易用途：受让示例43号\n对方户名：合成人名\n交易账号：12345678901234')
        self.assertTrue(payment_for(d,'示例43号'))
        self.assertFalse(payment_for(d,'示例4号'))
        self.assertIn('受让',d['purpose'])
        self.assertNotIn('合成人名',str(d))
        self.assertNotIn('12345678901234',str(d))
        self.assertTrue(payment_for(payment_memo('交易用途\n试验集合\n摘要信息'),'试验集合'))
        self.assertNotIn('payment',row(receipt('受让示例1号')))
        self.assertNotIn('payment',row(pay(purpose='示例1号、11号')))

    def test_non_payment_tokens_in_contract(self):
        d=parse([('第1页','脱敏文字副本 合同编号：1234567890123456-E-12345678 '
                  '中融示例1号集合资金信托计划信托合同 认购小写：1,000,000.00元 汇款失败则退款，详见受理单。')])
        self.assertEqual(d['kind'],'合同')
