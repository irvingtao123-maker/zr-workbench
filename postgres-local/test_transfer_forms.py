"""Synthetic documents. No ledger connection, original files, or reference answers."""
import copy
import unittest

from transfer_forms import attach_applications, parse_application

PRODUCT = '试验3号'
NUMBER = PRODUCT + '-E-00000888'
FORM = """脱敏文字副本 中融信托特殊业务申请表
业务类型 □退款 □受益权转让 □追加申购 □赎回 □撤销赎回
产品名称 中融-试验3号集合资金信托计划
合同签署 □ 是(合同编号:〔已遮蔽〕D-E-00000888 ) □ 否
存续份额 小写: 21,000.00 份 大写: 贰万壹仟 份
说明 退款时存续份额为0。退款金额 小写: 1,000.00 元
转让方式 □全部 □部分 申请份额 小写: 21,000.00 份
转让对价款:20,000.43元 受益权转让
申购金额 小写: 99,100.00 元 赎回方式 金额赎回 申请份额 小写: 22 份
申请日期: 2025年03月10日
转让方：客户A001
受让方：客户B002
本机原件提取的候选读数 申请日期: 2025年03月25日"""


def form(text=FORM, number=NUMBER):
    return parse_application({1: text.splitlines()}, text, PRODUCT, number)


def row(**kwargs):
    ledger = dict(number=NUMBER, product=PRODUCT, source='转让', owner='客户B002',
                  originalOwner='客户A001', priorHolder='客户A001', acquired='2025-03-11',
                  shares='21000', principal='21000.00', price='20000.43', fullTransfer=True,
                  flags=[], conflicts=[])
    ledger.update(kwargs)
    return ledger


class TransferFormTests(unittest.TestCase):
    def test_parser_to_proposal_and_version_control(self):
        from uuid import UUID

        import origin_lifecycle
        import origin_register
        import origins

        ids = [str(UUID(int=i)) for i in range(1, 5)]
        contract = dict(kind='合同', file=ids[0], number=NUMBER, product=PRODUCT, owner='客户A001',trustee='示例信托有限公司',
                        principal='21000.00', rate='6', page=3)
        proof = dict(kind='转让', file=ids[1], number=NUMBER, product=PRODUCT, owner='客户B002',
                     priorHolder='客户A001', price='20000.43', fullTransfer=True, shares='21000.00',
                     principal='21000.00', acquired='2025-03-11', start='2025-03-12')
        pay = dict(kind='付款', file=ids[2], payer='客户B002', payee='客户A001', value='20000.43',
                   purpose='受让' + PRODUCT, days=['2025-03-10'], locator='第1页')
        tag='K1234567890ABCDEF'
        contract['contractTag']=proof['contractTag']=tag
        lines=('合同核验码：'+tag+'。\n'+FORM).splitlines()
        source = dict(origins.parse([('第1页', line) for line in lines]), file=ids[3])
        self.assertEqual(source['kind'], '转让申请')
        self.assertEqual(source['number'], NUMBER)
        docs = [contract, proof, pay, source]
        x = origins.ledger(docs, '2025-04-10')['rows'][0]
        self.assertEqual(x['applicationSources'][0]['file'], ids[3])
        self.assertEqual(origin_lifecycle.references(x), ids)
        data = dict(owner='客户B002', fee='0', payment=x['paymentId'])
        signed = origin_register.proposal(x, data)
        self.assertEqual(signed['start'], '2025-03-12')
        without = origins.ledger(docs[:-1], '2025-04-10')['rows'][0]
        self.assertNotEqual(origin_register.fingerprint(x), origin_register.fingerprint(without))
        lost = origins.ledger([contract, pay, source], '2025-04-10')['rows'][0]
        self.assertNotIn('proof', lost)
        self.assertNotIn('start', lost)
        self.assertNotIn('paymentId', lost)
        for delta in (dict(price='20000.42'), dict(contractTag='KABC123ABC123ABCD')):
            modified = [contract, proof, pay, dict(source, **delta)]
            conflict = origins.ledger(modified, '2025-04-10')['rows'][0]
            self.assertTrue(conflict['conflicts'])
            self.assertNotIn('paymentId', conflict)
            with self.assertRaises(ValueError):
                origin_register.proposal(conflict, data)

    def test_auxiliary_fields_only(self):
        doc = form()
        self.assertEqual(doc, dict(kind='转让申请', number=NUMBER, product=PRODUCT, page=1,
                                   requested='21000.00', standing='21000.00', price='20000.43',
                                   applied='2025-03-10', owner='客户B002', priorHolder='客户A001', disputes=[]))
        self.assertEqual(form(FORM.replace('21,000.00 份', '2.10 万份'))['requested'], '21000.00')
        self.assertEqual(form(FORM.replace(' 小写:', '（小写）：')), doc)

    def test_wrapped_number_not_two_cells(self):
        text = FORM.replace('小写: 21,000.00 份', '小写:21,000.00份')
        for wrapped in ('21,000.0\n0', '21,00\n0.00', '21,0\r\n00.00'):
            self.assertEqual(form(text.replace('21,000.00', wrapped)), form())
        for apart in ('2100\n0.00', '21,00 0.00', '21,00\n0.0', '210\n00'):
            self.assertFalse(form(text.replace('21,000.00', apart))['requested'])

    def test_ignore_unrelated_or_blank(self):
        for text in (FORM.replace('特殊业务申请表', '信托合同'), '填表示例 ' + FORM, '已撤销 ' + FORM,
                     FORM.replace('21,000.00 份', ' 份').replace('20,000.43元', ' 元')):
            self.assertEqual(form(text), {})
        self.assertEqual(form(number=None), {})
        x = row()
        attach_applications(x, [dict(form(), file='a', number='其他-E-00000888'),
                                dict(form(), file='b', kind='份额')])
        self.assertEqual(x, row())

    def test_no_fill_and_no_false_acceptance(self):
        for source in (None, '份额', '转让'):
            x = row(source=source, fullTransfer=False, acquired=None, shares=None, price=None,
                    priorHolder=None, owner=None)
            before = copy.deepcopy(x)
            attach_applications(x, [dict(form(), file='a')])
            self.assertEqual(x.pop('applicationSources')[0]['file'], 'a')
            if source != '转让':
                self.assertIn('有转让申请，缺转让确认书', x['conflicts'])
                x['flags'].clear()
                x['conflicts'].clear()
            self.assertEqual(x, before)

    def test_consistency_and_disagreement(self):
        doc = dict(form(), file='a')
        x = row()
        attach_applications(x, [doc])
        self.assertEqual(x['conflicts'], [])
        self.assertNotIn('start', x)
        for key, value in [('product', '试验13号'), ('owner', '客户C003'), ('priorHolder', '客户D004'),
                           ('applied', '2025-03-12'), ('standing', '25000'), ('requested', '19000.00'),
                           ('price', '20000.44')]:
            x = row()
            attach_applications(x, [dict(doc, **{key: value})])
            self.assertTrue(x['conflicts'], key)
            self.assertEqual(x['conflicts'], x['flags'])
        docs = [doc, dict(doc, file='b', price='22000.55')]
        x, y = row(price=None), row(price=None)
        attach_applications(x, docs)
        attach_applications(y, reversed(docs))
        self.assertEqual(x, y)
        self.assertIn('转让申请对价冲突', x['conflicts'])
        self.assertIsNone(x['price'])

    def test_malformed_or_ambiguous_input(self):
        for text in (FORM.replace('20,000.43元', '20,00.43元'), FORM.replace('03月', '13月'),
                     FORM.replace('20,000.43元', '9 20000.43元'),
                     FORM.replace('□部分', '☑部分'), FORM.replace('合同签署', '合同编号：另号 合同签署'),
                     FORM.replace('客户B002', '客户A001'), FORM.replace('客户B002', '客户B002 受让方：客户C003'),
                     FORM.replace('转让对价款:', '转让对价款:123.45元 转让对价款:'),
                     FORM.replace('申请份额 小写: 21', '申请份额 小写: 22')):
            doc = form(text)
            self.assertTrue(doc['disputes'])
            x = row()
            attach_applications(x, [dict(doc, file='a')])
            self.assertTrue(set(doc['disputes']).issubset(x['conflicts']))
        x = parse_application({1: [FORM], 2: [FORM]}, FORM, PRODUCT, NUMBER)
        self.assertIn('同一文件含多份转让申请', x['disputes'])
