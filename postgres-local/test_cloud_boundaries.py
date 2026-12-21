"""Offline regressions on artificial cases only. No database, HTTP request or user records."""
from decimal import Decimal as D
import hashlib,io,unittest
from unittest.mock import patch
from types import SimpleNamespace
import openpyxl
import cloud_pipeline as cp
import cloud_worker as worker
import semantic,semantic_worker

bills=[dict(seq=i,label='示意'+k+'1号',principal=D(100),amount=D(110),interest=D(10),fee=D(20))
       for i,k in enumerate(('甲','乙'),1)]
titles=['产品','币种','本金（元）','利息（元）','诉讼费（元）','余额（元）']
def parse(data,suffix='csv',name='合成件'):
    if isinstance(data,str):data=data.encode()
    return cp.parse(dict(path=name+'.'+suffix,bytes=len(data),sha=hashlib.sha256(data).hexdigest()),data,bills)
def csv(rows):
    return '\n'.join(','.join(map(str,row)) for row in [titles]+rows)+'\n'
def row(plan,unit='人民币'):
    return [plan,unit,100,10,20,110]
def targets(doc):
    return [a['match']['lines'] for a in doc['amounts']]
class Boundaries(unittest.TestCase):
    def test_one_product_per_row(self):
        s,d=parse(csv([row('示意甲1号'),row('示意乙1号')]))
        self.assertEqual(s['policy'],'本地处理')
        self.assertEqual(targets(d),[[1],[1],[1],[],[2],[2],[2],[]])
        for a in d['amounts']:
            self.assertEqual(a['raw'],d['parts'][a['pos']][1][a['offset']:][:len(a['raw'])])
            if a['kind']=='余额':self.assertEqual(a['match']['status'],'背景或条款')
            vector=cp.features(d,a)
            self.assertEqual(len(vector),11)
            if a['kind']=='本金':
                self.assertIn('本金',vector[8])
                self.assertNotIn('利息',vector[9])
    def test_unrelated_row_never_inherits_header_or_path(self):
        _,d=parse(csv([row('示意甲1号'),row('未登记9号'),row('')]),name='示意甲1号')
        self.assertEqual(targets(d)[4:],[[]]*8)
        self.assertTrue(all(not a['match']['plans'] for a in d['amounts'][4:]))
    def test_foreign_currency_column(self):
        for unit in ('美元','港币','eur','英镑','日元','USD','ＵＳＤ','其他','待定','HKD','澳元'):
            with self.subTest(unit=unit):
                s,d=parse(csv([row('示意甲1号',unit)]))
                self.assertEqual(s['possible'],[])
                self.assertEqual(s['count'],4)
                self.assertTrue(all(a['amount'] is None and not a['match']['same']
                                    and '币种待复核' in a['checks'] for a in d['amounts']))
    def test_same_product_different_claim_fields(self):
        # The same number is principal on line 1 and interest on line 3.
        third=dict(bills[0],seq=3,principal=D(400),interest=D(100),amount=D(500))
        text='产品,本金（元）,利息（元）\n示意甲1号,100,100\n'.encode()
        _,d=cp.parse(dict(path='同产品测试.csv',bytes=len(text),sha=hashlib.sha256(text).hexdigest()),
                     text,bills+[third])
        self.assertEqual(targets(d),[[1],[3]])
        self.assertTrue(all(a['match']['status']=='产品及金额相符' for a in d['amounts']))
    def test_currency_header(self):
        for unit in ('美元','USD','港元','HKD','欧元','日元','欧元 EUR'):
            s,d=parse('产品,本金（'+unit+'）\n示意甲1号,100\n')
            self.assertEqual(s['count'],1)
            self.assertEqual(targets(d),[[]])
            self.assertIsNone(d['amounts'][0]['amount'])
            self.assertIn('币种待复核',d['amounts'][0]['checks'])
    def test_workbook(self):
        wb=openpyxl.Workbook()
        for k,name in enumerate(('甲','乙')):
            sheet=wb.active if not k else wb.create_sheet()
            sheet.title='子表!'+name
            sheet.append(titles);sheet.append(row('示意'+name+'1号','CNY'))
            sheet.append(row('其他产品'))
        content=io.BytesIO();wb.save(content);wb.close()
        _,d=parse(content.getvalue(),'xlsx')
        self.assertEqual(targets(d),[[1],[1],[1]]+[[]]*5+[[2],[2],[2]]+[[]]*5)
    def test_distinct_fields(self):
        _,d=parse('产品,付款金额（元）,收款金额（元）,本金（元）\n示意甲1号,48,27,10\n')
        self.assertEqual([a['direction'] for a in d['amounts']],['付款','收款','待核'])
        self.assertEqual(d['amounts'][-1]['match']['lines'],[])
        self.assertIn('相同数值的申报字段与原文性质不一致',d['amounts'][-1]['checks'])
    def test_no_outbound_eligibility_from_path(self):
        for text,name in [('资料\n本金 100 元','示意甲1号'),('中融信托\n本金 100 元','试用样例'),
                          ('中融信托\n本金 100 元\n试用材料','新文件')]:
            self.assertEqual(parse(text,'txt',name)[0]['policy'],'本地处理')
    def test_invalid_version(self):
        with self.assertRaises(ValueError):
            cp.parse(dict(path='测试.csv',bytes=1,sha='0'*64),b'a',bills)
        with self.assertRaises(cp.NeedsReview):parse(b'')

    def test_retry_revalidates_source(self):
        with patch.object(cp,'SETTINGS',{'sandbox':True}),patch.object(cp,'exclusion',return_value='内部'):
            s,d=parse('中融信托\n示意甲1号 本金 100 元','txt','业务文件')
        self.assertEqual(s['policy'],'等待脱敏判读')
        row=dict(summary=s,extraction=d)
        c=SimpleNamespace(info=SimpleNamespace(dbname='zr_workbench'))
        # Only simulations here. Bind a failing transport before calling the live logic.
        sequence=[]
        def probe(r,*,probe):
            self.assertTrue(probe)
            sequence.append('probe')
            if sequence.count('probe')==2:raise worker.Retired()
        def ask(*args):
            sequence.append('try')
            raise TimeoutError('offline')
        with patch.object(worker,'is_excluded',return_value=False),patch.object(worker,'duplicate',return_value=False), \
             patch.object(worker,'current',side_effect=lambda *_:sequence.append('check')), \
             patch.object(semantic_worker,'enabled',return_value=True),patch.object(semantic_worker,'ask',side_effect=ask), \
             patch.object(semantic_worker.time,'sleep'),patch.object(worker,'save') as save:
            with self.assertRaises(worker.Retired):worker.analyze(c,row,probe,semantic_worker.infer)
            save.assert_not_called()
        self.assertEqual(sequence,['probe','check','try','probe'])
        self.assertNotIn('review',d['amounts'][0])
if __name__=='__main__':
    import sys
    unittest.main(testRunner=unittest.TextTestRunner(stream=sys.stdout,verbosity=2))
