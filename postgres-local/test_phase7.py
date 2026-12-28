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

    def test_originals_skip_statement_and_sheet_reads_during_refresh(self):
        from unittest.mock import MagicMock
        from uuid import uuid4
        conn=MagicMock()
        conn.info.dbname='zr_project_123456abcdef'
        cursor=conn.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchall.return_value=[dict(id=uuid4(),status='本地独立项目')]
        cursor.execute.return_value.fetchone.return_value=(1,)
        self.assertEqual(phase7.run(conn,{uuid4()}),{'originals':True})
        queries=[x.args[0] for x in cursor.execute.call_args_list]
        self.assertIn('from desk.origin_claim_draft',queries[-1])
        self.assertFalse(any('fragments' in q for q in queries))

    def test_rename(self):
        b=openpyxl.Workbook()
        s=b.active
        s.title='任意工作表名'
        s.append(['序号','产品名称','认购金额/元','期限','年化收益率','起息日','合同到期','截止日','天数','利息总计/元'])
        self.assertIs(claims.ledger_sheet(b),s)
        b.copy_worksheet(s)
        with self.assertRaises(ValueError):claims.ledger_sheet(b)

    def test_variable_workbooks(self):
        row=dict(interest=10,rate=1,days=360,start='a',end='b',maturity='c',principal=10,base=360)
        for n in (1,2,3):
            cases=[dict(row,file=i) for i in range(n)]
            self.assertTrue(claims.consistent_calculations(cases,range(n)))
            self.assertFalse(claims.consistent_calculations(cases,range(n+1)))
        cases[2]['base']=365
        self.assertFalse(claims.consistent_calculations(cases,range(3)))
        s=openpyxl.Workbook().active
        s.append(['序号','年基数'])
        s.append([1,'360天'])
        self.assertEqual(claims.sheet_basis(s,2),360)
        with self.assertRaises(ValueError):claims.sheet_basis(s,3)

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
