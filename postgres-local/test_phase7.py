import unittest,io
from pathlib import Path
import service,phase7,claims,openpyxl
from docx import Document

class Pilot(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(phase7.family('融睿01号15期A'),'融睿1号')
        self.assertNotEqual(phase7.family('融睿11号'),phase7.family('融睿1号'))
        self.assertNotEqual(phase7.family('融睿101号'),phase7.family('融睿11号'))

    def test_ambiguous(self):
        self.assertIsNone(phase7.scan('银行回单(去账)交易时间2024-05-01 100000.00元 300000.00元'))

    def test_real_db_refused(self):
        from types import SimpleNamespace
        with self.assertRaises(ValueError):
            phase7.run(SimpleNamespace(info=SimpleNamespace(dbname='zr_workbench')))

    def test_rename(self):
        b=openpyxl.Workbook()
        s=b.active
        s.title='任意工作表名'
        s.append(['序号','产品名称','认购金额/元','期限','年化收益率','起息日','合同到期','截止日','天数','利息总计/元'])
        self.assertIs(claims.ledger_sheet(b),s)
        b.copy_worksheet(s)
        with self.assertRaises(ValueError):claims.ledger_sheet(b)

    def test_tables(self):
        doc=Document()
        doc.add_paragraph('申报债权总额 100 元')
        for headers,row in [(['信托产品名称','本金（元）','利息（元）','利率','起算时点','诉讼费'],['1.测试01号','100','0','0%','2025.1.1-2025.1.2','—']),(['信托产品名称','债权金额（元）'],['1.测试1号','100'])]:
            t=doc.add_table(rows=2,cols=len(headers))
            for cells,vals in zip(t.rows,[headers,row]):
                for c,v in zip(cells.cells,vals):c.text=v
        data=io.BytesIO()
        doc.save(data)
        data.seek(0)
        self.assertEqual(claims.statement(claims.docx_xml(data),'k')[0]['count'],1)
