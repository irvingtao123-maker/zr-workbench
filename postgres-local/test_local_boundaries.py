"""No DB, external service, credentials or client documents. Compare both intake routes."""
import io
import unittest
from decimal import Decimal as D
import openpyxl
import center_worker
import relate
from test_cloud_boundaries import bills, parse, titles, row


class LocalBoundaries(unittest.TestCase):
    def evaluate(self,doc,claims=bills):
        parts=doc['parts']
        match=relate.upload_matcher(parts,'示意甲1号.xlsx',*relate.matcher(claims))
        result=[]
        for pos,offset,raw,kind,unit,amount,_,checks in center_worker.upload_amounts(parts,{}):
            a=dict(pos=pos,offset_start=offset,raw=raw,kind=kind,unit=unit,amount=amount,checks=checks)
            result.append((amount,match(a)))
        return result

    def workbook(self,rows):
        book=openpyxl.Workbook()
        for n in range(2):
            sheet=book.active if n==0 else book.create_sheet()
            for data in rows:sheet.append(data)
        f=io.BytesIO()
        book.save(f)
        book.close()
        _,doc=parse(f.getvalue(),'xlsx')
        local=self.evaluate(doc)
        self.assertEqual(len(local),len(doc['amounts']))
        for (amount,link),a in zip(local,doc['amounts']):
            self.assertEqual(amount,D(a['amount']) if a['amount'] else None)
            for key in ('plans','lines','same','status'):
                self.assertEqual(link[key],a['match'][key])
        return local

    def test_rows_and_unidentified_product(self):
        values=self.workbook([titles,row('示意甲1号'),row('示意乙1号'),row('未知产品')])
        self.assertEqual([d['lines'] for _,d in values],([[1]]*3+[[]]+[[2]]*3+[[]]*5)*2)

    def test_currency(self):
        for unit in ('ＵＳＤ','欧元','其他',''):
            values=self.workbook([titles,row('示意甲1号',unit)])
            self.assertTrue(values and all(v is None and not d['lines'] and not d['same'] for v,d in values))
        values=self.workbook([['产品','本金（港元）'],['示意甲1号',100]])
        self.assertTrue(values and all(v is None for v,_ in values))

    def test_field_conflicts(self):
        values=self.workbook([['产品','本金（元）'],['示意甲1号',10]])
        self.assertTrue(values and all(not d['lines'] and d['status']=='产品与金额不一致' for _,d in values))
        extra=dict(bills[0],seq=3,principal=D(400),interest=D(100),amount=D(500))
        _,doc=parse('产品,本金（元）,利息（元）\n示意甲1号,100,100\n')
        values=self.evaluate(doc,bills+[extra])
        self.assertEqual([d['lines'] for _,d in values],[[1],[3]])

if __name__=='__main__':
    unittest.main()
