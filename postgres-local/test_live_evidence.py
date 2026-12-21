import service,live_evidence as live,form_export
from io import BytesIO
from decimal import Decimal
from unittest import TestCase
from docx import Document
import openpyxl
class EvidenceTests(TestCase):
 def test_yuan(self):
    self.assertEqual(live.identify('认购金额：12.34万元')[1][0][1],123400)
    self.assertFalse(live.identify('未支付 本金：123元'))
    self.assertFalse(live.identify('USD 付款金额：123元'))
 def test_identity(self):
    bills=[dict(seq=i,label='融睿01号',amount=1,principal=2) for i in (1,2)]
    def verify(text):
        return live.project(lambda *_:[dict(excerpt=text,prior=None)],None,bills)[0][0]['seq']
    self.assertIsNone(verify('信托合同 融睿11号 第2笔'))
    self.assertIsNone(verify('信托合同 融睿1号'))
    self.assertEqual(verify('信托合同 融睿1号 第2笔'),2)
 def test_doc(self):
    doc=Document()
    table=doc.add_table(rows=1,cols=2)
    table.cell(0,0).text='申报金额'
    table.cell(0,1).text='信托产品'
    buf=BytesIO();doc.save(buf)
    result=form_export.export(buf.getvalue(),'docx',[dict(label='测试',amount=Decimal('100.00'))])
    self.assertEqual(Document(BytesIO(result)).tables[0].cell(1,0).text,'100.00')
 def test_xlsx(self):
    book=openpyxl.Workbook()
    book.active.append(['本金','产品名称'])
    buf=BytesIO();book.save(buf)
    result=form_export.export(buf.getvalue(),'xlsx',[dict(label='=1+2',principal=2)])
    self.assertEqual(openpyxl.load_workbook(BytesIO(result)).active['B2'].data_type,'s')
    book.active['C1']='未知'
    buf=BytesIO();book.save(buf)
    with self.assertRaises(ValueError):form_export.export(buf.getvalue(),'xlsx',[])
 def test_split_template(self):
    book=openpyxl.Workbook()
    book.active.append(['产品名称','申报金额'])
    book.create_sheet().append(['信托产品','本金','利息','重算金额'])
    buf=BytesIO();book.save(buf)
    rows=[dict(label='产品甲',amount=30,principal=22,interest=8,calculated=29)]
    result=openpyxl.load_workbook(BytesIO(form_export.export(buf.getvalue(),'xlsx',rows)))
    self.assertEqual([s['B2'].value for s in result],[30,22])
    self.assertEqual(result.worksheets[1]['D2'].value,29)
    book.copy_worksheet(book.active)
    buf=BytesIO();book.save(buf)
    with self.assertRaises(ValueError):form_export.export(buf.getvalue(),'xlsx',rows)

 def test_match_contract_pair(self):
    rows=[dict(file=str(i),title=str(i),prior=None,excerpt=x+' 产品名称：融睿1号\n合同编号：AB-123456') for i,x in enumerate(['信托合同','份额确认书'])]
    def matches():
        return live.project(lambda *_:[dict(x) for x in rows],None,[])[0]
    self.assertEqual(matches()[0]['peer']['file'],'1')
    rows.append(dict(rows[1],file='3'))
    self.assertTrue(all('peer' not in x for x in matches()))
 def test_assessment(self):
    self.assertEqual(live.identify('资产评估报告 评估金额：12.34万元')[:2],('估值',[('评估金额',Decimal('123400'))]))

 def test_number_suffix_before_hao(self):
    docs=['合同编号：〔已遮蔽〕-A-E-00001234 中融-融睿 1 号集合资金信托计划','信托份额确认书 根据合同编号为〔已遮蔽〕-A-E-00001234号《中融-融睿1号集合资金信托计划》']
    items=live.project(lambda *_:[dict(file=i,title=str(i),prior=None,excerpt=text) for i,text in enumerate(docs)],None,[])[0]
    self.assertEqual(items[0]['peer']['file'],1)
