"""Synthetic originals only. No references to a project database or prior claims."""
import unittest

from origins import parse,ledger
from origin_inputs import parse_document, bank_rows, tiers_for, anonymous_id, interest_basis

PRODUCT='示例1号'
NUMBER='1234567890123456-E-12345678'

def contract(file='f',**kw):
    row=dict(file=file,kind='合同',product=PRODUCT,number=NUMBER,principal='1000000.00',owner='客户A',rate='6.0')
    row.update(kw)
    return row

def shares(**kw):
    row=dict(file='s',kind='份额',product=PRODUCT,number=NUMBER,shares='1000000.00',owner='客户A',
             start='2024-01-01',end='2024-12-31')
    row.update(kw)
    return row

def pay(file='pay',**kw):
    row=dict(kind='付款',file=file,payer='客户A',recipient=True,value='1000000',purpose=PRODUCT,days=['2024-01-01'])
    row.update(kw)
    return row

def row(*docs):
    return ledger(list(docs))['rows'][0]

class OriginTests(unittest.TestCase):
    def test_explicit_day_count_methods(self):
        for basis,words in [
            (360,'按实际天数/360计息'),(360,'应计利息＝本金×年利率×实际计息天数 ÷ 360'),
            (365,'每年按365天计息'),(365,'年计息基数：365日'),(365,'日利率=年利率除以365'),
            (365,'ACT/365 Fixed'),(360,'ACTUAL／３６０'),(366,'全年按366个自然日计息'),
            (360,'计息基础：ACT/360'),
            (366,'计算利息时，每年按366天计息'),(360,'计息按一年360天计算'),
            (365,'按实际持有天数／365计算'),(365,'计息年基数为【365】天')]:
            result=interest_basis({4:[words]})
            self.assertEqual(result,dict(basis=basis,basisChoices=[dict(page=4,value=basis)],basisConflict=False),words)

    def test_day_count_no_implicit_default(self):
        for words in ['合同第30/67页','30 / 59','产品期限：360天，工作日以银行营业日为准','投资期为365天','工作日按每年365天列示',
                      '计息基数：365个工作日','每年按365个工作日计息','认购资金360万元','信托期限366日计息',
                      '示例：本金×年利率×实际天数/360','不采用ACT/360','年化业绩比较基准按实际天数/365测算',
                      '托管费按年化收益率÷365计提','本机原件提取的候选读数：按实际天数/360','实际天数/360000',
                      '按实际天数/365计算业绩比较基准']:
            self.assertEqual(interest_basis({1:[words]}),dict(basis=None,basisChoices=[],basisConflict=False),words)

    def test_day_count_conflicting_clauses(self):
        result=interest_basis({7:['按实际天数/365'],2:['ACT/360，实际天数/360'],3:['每年按365天计息']})
        self.assertEqual(result,dict(basis=None,basisConflict=True,basisChoices=[
            dict(page=2,value=360),dict(page=3,value=365),dict(page=7,value=365)]))
        duplicate=interest_basis({8:['ACT/365'],2:['按实际天数/365']})
        self.assertEqual(duplicate['basis'],365)
        self.assertEqual(len(duplicate['basisChoices']),2)

    def test_day_count_unsupported_clauses(self):
        for words in ['ACT/ACT','30/360','30E/360','ACT/365L','计息年基数：364天',
                      '每年按365.25天计息','实际天数/当年实际天数','按实际天数/360。计息基础为ACT/ACT',
                      '计息基数365或366天','ACT/365/366','计息年基数365天，闰年按366天']:
            result=interest_basis({1:[words]})
            self.assertTrue(result['basisConflict'],words)
            self.assertIsNone(result['basis'],words)
            self.assertTrue(result['basisChoices'],words)

    def contract_dates(self,clause,file='a'):
        parts=[('第1页','合同编号：'+NUMBER+' 中融示例1号集合资金信托计划信托合同'),
               ('第2页','认购金额：100万元。约定年利率：6%。'),('第3页',clause)]
        return dict(parse(parts),file=file)

    def test_same_number_period_conflict(self):
        for label,first,other in [('起息日','2024-01-01','2024-01-02'),
                                  ('到期日','2024年12月31日','2025-01-01'),
                                  ('投资期限','365天','366天')]:
            for a,b in [(first,other),(other,first)]:
                f=self.contract_dates(label+'：'+a,'a')
                g=self.contract_dates(label+'：'+b,'b')
                for records in [(f,g),(g,f,shares())]:
                    x=row(*records)
                    self.assertIn(('期限' if label=='投资期限' else label)+'冲突',x['conflicts'])
                    self.assertNotIn('interest',x)
                    self.assertEqual([v['file'] for v in x['periodChoices']],['a','b'])
                    self.assertEqual([v['page'] for v in x['periodChoices']],[3,3])

    def test_period_disputes_stop_calculation(self):
        for reason,clause in [('起息日冲突','计息起始日：2024.01.02'),
                              ('到期日冲突','到期日期：2025/01/01'),
                              ('到期日无效','到期日：2025-02-29'),
                              ('期限与起止日冲突','合同期限：3个月'),
                              ('起息日冲突','起息日：2024-01-01；起息日：2024年1月2日')]:
            scenario=self.contract_dates(clause)
            x=ledger([scenario,shares()],'2027-01-01',True)['rows'][0]
            self.assertIn(reason,x['flags'])
            self.assertNotIn('interest',x)
        x=ledger([contract(),shares(end='2023-01-01')],'2027-01-01',True)['rows'][0]
        self.assertIn('日期倒置',x['flags'])
        self.assertNotIn('interest',x)

    def test_consistent_and_missing_period(self):
        first=self.contract_dates('起息日：20240101。到期日：2024-12-31。计息期限：365天。')
        self.assertEqual(row(first,shares(end=None))['interest'],'60000.00')
        self.assertNotIn('interest',row(first,shares(start=None)))
        dates=self.contract_dates('计息期限：12个月。')
        ref=shares(start='2024-02-29',end='2025-02-28')
        same=self.contract_dates('合同期限为1年。','b')
        self.assertEqual(row(dates,ref,same)['days'],365)
        self.assertEqual(row(self.contract_dates('投资期限1个月'),shares(start='2024-01-31',end='2024-02-29'))['days'],29)

    def test_identification_expiry_is_not_a_contract_date(self):
        from origin_inputs import confirmation
        for label in ('身份证明文件','身份证件','营业执照','有效证件','护照'):
            note=label+' 到期日 2010-11-12 至 2030-11-12'
            a=self.contract_dates(note)
            self.assertNotIn('periodFacts',a)
            self.assertEqual(row(a,shares())['interest'],'60000.00')
            b=self.contract_dates(note+'。本期投资到期日2025-01-01')
            self.assertIn('到期日冲突',row(b,shares())['flags'])
            self.assertEqual(confirmation(note+'。到期日2024-12-31')['end'],'2024-12-31')

    def test_period_ignores_unrelated_examples(self):
        f=self.contract_dates('例如：起息日为2024年2月1日。贷款到期日2025年1月1日。预计投资期限12个月。认购期限3天。')
        self.assertNotIn('periodFacts',f)
        self.assertEqual(row(f,shares())['days'],365)

    def test_product_size_is_not_investor_principal(self):
        from origin_inputs import labeled_principal
        a=labeled_principal({1:['本信托计划预计为人民币壹拾亿元(小写:¥1,000,000,000元)。信托资金最低募集规模，即人民币伍仟万元整(小写:¥50,000,000元)。'],2:['委托人认购金额小写:¥1,200,000.00元']})
        self.assertEqual(a,{'1200000.00':2})

    def test_complete_contract_key(self):
        for code in (NUMBER, NUMBER.replace('-', '—\n')):
            a=parse([('第1页','合同编号：'+code+'中融示例1号集合资金信托计划信托合同')])
            b=parse([('第1页','份额确认书 根据合同编号为'+code+'中融示例1号集合资金信托计划')])
            self.assertEqual(a['number'],NUMBER)
            self.assertEqual(a['number'],b['number'])

    def test_aliases(self):
        self.assertEqual(anonymous_id('委托人：客户B，受让方：客户C'),'客户B')
        self.assertEqual(anonymous_id('委托人：客户B，受让方：客户C','buyer'),'客户C')
        self.assertEqual(anonymous_id('付款人：客户B，收款人：客户C','payer'),'客户B')
        self.assertIsNone(anonymous_id('客户A 客户B'))
        self.assertIsNone(anonymous_id('姓名已遮蔽'))
        self.assertEqual(anonymous_id('客户代号：T-001'), 'T-001')
        self.assertIsNone(anonymous_id('客户代号：123456789012345678'))

    def test_payment_roles(self):
        self.assertIsNone(anonymous_id('付款人：〔已遮蔽〕，收款人：客户C','payer'))
        self.assertIsNone(anonymous_id('收款人：客户代号：Q-001','payer'))
        self.assertIsNone(anonymous_id('受益人：客户B','holder'))
        self.assertEqual(anonymous_id('汇款人匿名码：P-101','payer'),'P-101')

    def test_confirmation_fields(self):
        for prefix in ('脱敏文字副本 ', ''):
            head=prefix+'份额确认书 根据合同编号为'+NUMBER+'中融示例1号集合资金信托计划'
            fields='取得日2024年1月1日 资金金额小写（币种：人民币）1,000,000.00 本次认/申购的份额份数1,000,000.00 到期日2024年12月31日 年化收益率6%'
            ref=parse([('第1页',head+fields)])
            self.assertEqual((ref['principal'],ref['shares']),('1000000.00','1000000.00'))
            self.assertEqual((ref['start'],ref['end'],ref['rate']),('2024-01-01','2024-12-31','6'))
            self.assertFalse(ref['disputes'])
            unknown=parse([('第1页',head+'打印日2023年1月1日 认购金额：100 份数待核')])
            self.assertIsNone(unknown['principal'])
            self.assertIsNone(unknown['start'])
            bad=parse([('第1页',head+fields+' 认购金额：2,000,000.00元')])
            self.assertIn('凭证金额冲突',bad['disputes'])
            self.assertIsNone(bad['principal'])
            self.assertNotIn('interest',row(contract(number=bad['number']),dict(bad,file='s')))

    def test_tier_grouping(self):
        for mark in [',','，']:
            clause='1'+mark+'100万元（含）以上6.00%'
            docs=[('第1页','脱敏文字副本 合同编号：'+NUMBER+' 中融示例1号集合资金信托计划信托合同 登记系统 认购小写：1,000,000.00元 委托人：客户A'),
                  ('第2页',clause)]
            self.assertIsNone(parse(docs)['rate'])
            self.assertEqual(parse(docs)['owner'],'客户A')
            self.assertEqual(tiers_for({2:[clause]},'11000000')[0],'6.00')
            self.assertEqual(tiers_for({1:['100万元（含）至1,100万元（不含）5.00%',clause]},'1000000')[0],'5.00')

    def test_principal_scope(self):
        cover='脱敏文字副本 合同编号：'+NUMBER+' 中融示例1号集合资金信托计划信托合同'
        actual='本次认购信托资金金额（大写）贰佰叁拾万元整，（小写）￥2,300,000.00元'
        labels=['最低认购金额100万元。','起始认购金额：100万元。','本机原件提取的候选读数：认购金额100万元。','认购金额：100万元（含）以上6.00%。',
                '认购金额1,100万元（含）至2,000万元（不含）6.5%。','认购金额100万元至200万元。',
                '示例：认购金额100万元。','追加认购金额：1万元的整数倍。','认购费（小写）：200.00元。']
        for text in labels:
            result=parse([('第1页',cover),('第2页',text),('第3页',actual)])
            self.assertEqual(result['principal'],'2300000.00',text)
            self.assertEqual(result['page'],3)
            only=parse([('第1页',cover),('第2页',text)])
            self.assertIsNone(only['principal'],text)
        result=parse([('第1页',cover),('第2页','最低认购金额100万元，'+actual)])
        self.assertEqual(result['principal'],'2300000.00')
        conflict=parse([('第1页',cover),('第2页','本次认购金额：100万元。'),('第3页',actual)])
        self.assertIsNone(conflict['principal'])
        self.assertEqual(len(conflict['amountChoices']),2)
        self.assertEqual(conflict['amountContexts'],{'1000000.00':'认购金额：100万元','2300000.00':'小写）￥2,300,000.00元'})
        safe=parse([('第1页',cover),('第2页','委托人：客户B 认购金额：100万元。'),('第3页',actual)])
        detail=row(dict(safe,file='x'))['conflictSources'][0]
        self.assertEqual(detail['amountContexts'],conflict['amountContexts'])
        self.assertNotIn('客户',str(detail['amountContexts']))

    def test_conflict_unresolved(self):
        a=row(contract('a',rate='6'),contract('b',rate='8'),shares())
        b=row(contract('a',rate='8'),contract('b',rate='6'),shares())
        for r in [a,b]:
            self.assertNotIn('interest',r)
            self.assertIn('利率冲突',r['flags'])
            self.assertEqual(len(r['conflictSources']),2)
        self.assertNotIn('interest',row(contract('a'),contract('b',owner='客户B'),shares()))
        self.assertIsNone(row(contract('a'),contract('b',principal='100.00'),shares())['principal'])
        self.assertEqual(row(contract('a'),contract('b',rate='6.00'),shares())['interest'],'60000.00')
        self.assertNotIn('interest',row(contract('a'),shares(rate='8.00')))

    def test_explicit_basis_on_contract_and_conflicts_between_documents(self):
        f=self.contract_dates('每年按360天计息。')
        self.assertEqual(row(f,shares())['interest'],'60833.33')
        for a,b in ((f,contract('b',basis=365)),(contract('b',basis=365),f)):
            x=row(a,b,shares())
            self.assertIn('计息年基数待核',x['conflicts'])
            self.assertNotIn('interest',x)
        self.assertNotIn('interest',row(self.contract_dates('计息基础：30/360'),shares()))

    def test_explicit_full_transfer_to_seller(self):
        text=('转让确认书 产品名称：示例1号，合同编号：'+NUMBER+'。转让方式：全部。'
              '转让方：客户A，受让方：客户B。受让本金：100万元。转让对价：90万元。受让份额：88万份。'
              '转让确认日：2024年01月01日。受让起息日：2024年01月02日。')
        p=parse([('第1页','银行回单 去账 2024-01-01 付款人：客户B，收款人：客户A，示例1号受让对价 900000.00元')])
        p['file']='pay'
        c=contract(contractEnd='2024-12-31')
        def calc(source,pmt=p):
            ref=dict(parse([('第1页',source)]),file='s')
            return ledger([c,ref,pmt],'2024-12-31')['rows'][0]
        x=calc(text)
        self.assertEqual((x['shares'],x['price'],x['start'],x['payment']),('880000.00','900000.00','2024-01-02','pay'))
        self.assertEqual(x['interest'],'59835.62')
        self.assertNotIn('payment',calc(text,dict(p,payee='客户C')))
        self.assertNotIn('payment',calc(text,dict(p,value='1000000.00')))
        for source in (text.replace('全部','部分'),text.replace('受让起息日','原起息日'),
                       text.replace('90万元','90万元。转让对价：91万元'),text.replace('客户A','客户B')):
            self.assertNotIn('interest',calc(source))

    def test_ambiguous_alias_on_confirmation(self):
        self.assertNotIn('interest',row(contract(),shares(),shares(file='s2',owner='客户B')))
        self.assertIn('付款人待核',row(contract(owner=None),shares(owner=None),pay(payer=None))['flags'])

    def test_other_candidates_are_visible(self):
        earlier=pay('old',days=['2023-12-30'])
        a=row(contract(),shares(),earlier,pay())
        self.assertEqual(set(a['alternatives']),{'pay','old'})
        self.assertNotIn('payment',a)
        self.assertIn('付款多解',a['flags'])
        b=row(contract(),shares(),earlier,pay(payer='客户B'))
        self.assertEqual(b['payment'],'old')
        self.assertEqual(b['alternatives'],['pay'])
        self.assertEqual(len(b['paymentCandidates']),2)

    def test_mixed_product_memo_and_split_without_purpose(self):
        for purpose in ('示例11号','示例1号和示例11号','示例1号、11号'):
            result=row(contract(),shares(),pay(purpose=purpose))
            self.assertNotIn('payment',result)
            self.assertIn('用途待核',result['paymentCandidates'][0]['reason'])
        result=row(contract(),shares(),pay('A',purpose='',value='350000'),pay('B',purpose='',value='650000'))
        self.assertEqual(len(result['paymentCandidates']),2)
        self.assertFalse(any(p['eligible'] for p in result['paymentCandidates']))

    def test_reuse_unresolved(self):
        rows=ledger([contract(),contract('b',number='N2'),shares(),shares(file='s2',number='N2'),pay()])['rows']
        for a in rows:
            self.assertNotIn('payment',a)
            self.assertFalse(a['paymentCandidates'][0]['eligible'])

    def test_office_contract(self):
        parts=[('段落1','信托合同'),('段落2','产品名称：'+PRODUCT),('段落3','合同编号：AB-1111'),
               ('段落4','认购金额：100.00万元'),('段落5','约定年利率：6.00%'),('段落6','客户代号：B-001')]
        a=parse_document(parts,'合同.docx','',parse)
        self.assertEqual((a['principal'],a['owner'],a['rate']),('1000000.00','B-001','6.00'))
        self.assertFalse(parse_document(parts,'合同模板.docx','',parse))

    def test_counterparty_check(self):
        from origin_inputs import institution
        trustee='蓝桥信托有限责任公司'
        self.assertEqual(institution('受托人：'+trustee),trustee)
        self.assertEqual(institution('回单(去账) 对方户名 〔已遮蔽〕 汇款汇出 '+trustee+' 〔已遮蔽〕',True),trustee)
        self.assertIsNone(institution('回单(去账) 对方户名 〔已遮蔽〕 备注 '+trustee+' 〔已遮蔽〕',True))
        for offset in ('转账','汇款汇出','13:15:28','13:15:28转账','13:15:28汇款汇出','13:15:28转账汇出','13:15:28汇出汇款'):
            self.assertEqual(institution('回单(去账) 对方账号 〔已遮蔽〕 '+offset+trustee+' 〔已遮蔽〕',True),trustee)
        for name in ('蓝山信托有限责任公司',None,trustee):
            item=row(contract(trustee=trustee),shares(),pay(recipient=None,recipientName=name))
            self.assertEqual('payment' in item,name==trustee)
        self.assertNotIn('payment',row(contract(),shares(),pay(recipient=None)))
        self.assertNotIn('payment',row(contract(),shares(),pay(reversed=True)))

    def test_explicit_late_payment_and_reversal_remain_for_review(self):
        result=row(contract(),shares(),pay('far',days=['2023-11-01']),pay('reverse',reversed=True),pay())
        self.assertEqual(result['payment'],'pay')
        codes={t['file']:t for t in result['paymentCandidates']}
        self.assertIn('七天',codes['far']['reason'])
        self.assertIn('冲正',codes['reverse']['reason'])
        self.assertFalse(codes['far']['eligible'] or codes['reverse']['eligible'])

    def test_bank_xlsx(self):
        parts=[]
        for n,b in enumerate([['交易日期','支出金额（元）','付款人','收款人','用途','币种'],
                                ['2023-12-29','1,000,000.00','客户A','信托公司',PRODUCT,'人民币'],
                                ['2024-01-01 00:00:00','1000000','客户A','信托公司',PRODUCT,'CNY'],
                                ['2023-12-29','1000000','客户A','信托公司',PRODUCT,'USD']],1):
            parts.extend((f'明细!{col}{n}',s,'单元格') for col,s in zip('ABCDEF',b))
        a=bank_rows(parts)
        self.assertEqual(len(a['entries']),2)
        r=row(contract(),shares(),dict(a,file='book'))
        self.assertEqual({t['locator'] for t in r['paymentCandidates']},{'明细!B2','明细!B3'})
        self.assertEqual(len({t['id'] for t in r['paymentCandidates']}),2)
        self.assertNotIn('payment',r)
        self.assertFalse(parse_document(parts,'空白模板.xlsx','',parse))
