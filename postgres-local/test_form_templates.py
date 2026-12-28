import unittest
import os
from datetime import date
from decimal import Decimal as D
from io import BytesIO
from docx import Document
from openpyxl import Workbook,load_workbook
from openpyxl.styles import PatternFill
from form_export import export,looks_like_form,draft_reason
from zipfile import ZipFile

def saved(doc):
    f=BytesIO()
    doc.save(f)
    return f.getvalue()

def word():
    doc=Document()
    doc.add_paragraph('申 报 人：________')
    p=doc.add_paragraph('申报债权总额：')
    p.add_run('___')
    p.add_run('_____ 元。')
    for fields in [('产品','债权金额'),('产品','本金','利息','利率','诉讼费')]:
        table=doc.add_table(rows=2,cols=len(fields))
        for c,v in zip(table.rows[0].cells,fields):
            c.text=v
    return doc

ROW=dict(label='示例',principal='1000000.00',interest='800.02',fee_raw='15.00',word_rate=D('0.02'),amount='1000815.02')

BOOK_HEADER=['序号','产品名称','认购金额/元','期限','年化收益率','起息日','合同到期',
             '破清受理日','计息天数（计算到破产受理日）','利息总计/元','本息合计/元']
ITEM=dict(seq=1,label='合成产品',principal='36000',interest='360.00',word_rate='0.1',
          amount='36400',fee_raw='40',owner='T-001',start='2024-01-01',until='2024-02-06',
          basis=360,maturity='2025-01-01',term='12个月',acceptance='2024-02-06')

def statement():
    doc=Document()
    doc.add_paragraph('申 报 人：___')
    doc.add_paragraph('申报债权总额 ___ 元')
    for names in (['信托产品名称','债权金额（元）'],['信托产品名称','本金（元）','利息（元）','利率','起算时点','诉讼费']):
        table=doc.add_table(rows=4,cols=len(names))
        for c,v in zip(table.rows[0].cells,names):c.text=v
        table.cell(1,0).paragraphs[0].add_run(' ').bold=True
        doc.add_page_break()
    return doc

class FormTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('ZR_BLANK_FORM_FIXTURE'),'需提供已清空的双表测试样张')
    def test_blank_statement_layout(self):
        # A local opt-in fixture. Never import claimant data, only write synthetic rows.
        from pathlib import Path
        sample=Path(os.environ['ZR_BLANK_FORM_FIXTURE']).read_bytes()
        rendered=export(sample,'docx',[ITEM]*30,applicant='T-001',confirmed=True)
        doc=Document(BytesIO(rendered))
        self.assertEqual([len(t.rows) for t in doc.tables],[31,31])
        self.assertEqual(doc.tables[1].cell(30,0).text,'30. 合成产品')
        self.assertEqual(doc.tables[1].cell(30,1).text,'36000.00')

    def test_private_headings_rejected(self):
        for caption in ('申报人：曾用姓名','银行账户：1234567','客户乙','申报人：___，联系电话：110'):
            with self.subTest(caption=caption):
                doc=Document()
                table=doc.add_table(rows=3,cols=2)
                table.cell(0,0).text=caption
                table.cell(1,0).text='产品'
                table.cell(1,1).text='本金'
                book=Workbook()
                book.active.append(['申报金额明细表',caption])
                book.active.append(['产品','本金'])
                for ext,form in [('docx',doc),('xlsx',book)]:
                    with self.assertRaisesRegex(ValueError,'空白'):
                        export(saved(form),ext,[ITEM])
                self.assertFalse(looks_like_form([('表1行1列1',caption),('表1行2列1','产品'),('表1行2列2','本金')]))
        doc=word()
        doc.add_paragraph('联系电话：1234567')
        with self.assertRaisesRegex(ValueError,'空白'):export(saved(doc),'docx',[ITEM])

    def test_safe_word_cover_and_metadata(self):
        doc=Document()
        doc.core_properties.author='OldPrivateAuthor'
        doc.core_properties.last_modified_by='OldPrivateEditor'
        doc.core_properties.title='PreviousForm'
        doc.sections[0].header.paragraphs[0].text='脱敏文字副本 · 申报核对专用 · 以本机原件为准'
        for caption in ['申报金额说明书','申报金额','申报债权总额：________ 元，具体如下：',
                        '金额组成说明','代理信息已隐藏','特此说明。','      年   月   日']:
            doc.add_paragraph(caption)
        table=doc.add_table(rows=4,cols=2)
        table.cell(0,0).merge(table.cell(0,1)).text='债权申报金额明细表'
        table.cell(1,0).merge(table.cell(1,1)).text='申 报 人：___'
        table.cell(2,0).text='产品'
        table.cell(2,1).text='本金'
        raw=export(saved(doc),'docx',[ITEM],applicant='T-001',confirmed=True)
        with ZipFile(BytesIO(raw)) as package:
            self.assertFalse(any(path.startswith(('docProps/','customXml/')) for path in package.namelist()))
        read=Document(BytesIO(raw))
        self.assertEqual(read.tables[0].cell(1,0).text,'申 报 人：T-001')
        self.assertEqual(read.tables[0].cell(3,1).text,'36000.00')
        self.assertEqual(read.paragraphs[2].text,'申报债权总额：36400.00 元，具体如下：')
        self.assertIn('脱敏文字副本',read.sections[0].header.paragraphs[0].text)

    def test_hidden_word_residuals(self):
        for where in ['footer','header','comment','nested','hidden']:
            with self.subTest(where=where):
                doc=word()
                if where in ('header','footer'):
                    getattr(doc.sections[0],where).paragraphs[0].text='旧代理人'
                if where=='comment':
                    doc.add_comment(doc.paragraphs[0].runs[0],text='旧代理人',author='旧经办人')
                if where=='nested':
                    doc.tables[0].cell(0,0).add_table(rows=1,cols=1).cell(0,0).text='旧代理人'
                if where=='hidden':
                    doc.paragraphs[0].runs[0].font.hidden=True
                with self.assertRaisesRegex(ValueError,'空白'):export(saved(doc),'docx',[ITEM])

    def test_hidden_excel_residuals_and_clean_properties(self):
        from openpyxl.comments import Comment
        from openpyxl.packaging.custom import StringProperty
        book=Workbook()
        book.properties.creator='OldPrivateAuthor'
        book.properties.title='OldPrivateTitle'
        book.properties.lastModifiedBy='OldPrivateEditor'
        book.custom_doc_props.append(StringProperty(name='Secret',value='OldPrivateText'))
        book.active.append(['债权申报金额明细表'])
        book.active.append(['产品','本金'])
        template=saved(book)
        raw=export(template,'xlsx',[ITEM])
        with ZipFile(BytesIO(raw)) as package:
            self.assertFalse(any(b'OldPrivate' in package.read(path) for path in package.namelist()))
        for where in ['oddHeader','evenFooter','firstHeader','sheet','column','row','comment','format']:
            with self.subTest(where=where):
                book=load_workbook(BytesIO(template))
                sheet=book.active
                if where=='sheet':sheet.title='旧申报人'
                elif where=='column':sheet.column_dimensions['C'].hidden=True
                elif where=='row':sheet.row_dimensions[1].hidden=True
                elif where=='comment':sheet['A3'].comment=Comment('上次填报','旧申报人')
                elif where=='format':sheet['A3'].number_format='"旧申报人"0'
                else:getattr(sheet,where).left.text='旧申报人'
                with self.assertRaisesRegex(ValueError,'空白'):export(saved(book),'xlsx',[ITEM])

    def test_draft_reason_depends_on_columns(self):
        self.assertFalse(draft_reason([('段落1','受理日'),('表1行1列1','计息截止日')]))
        for field in ['破清受理日','破产受理日','计息天数（计算到破产受理日）']:
            self.assertIn('法院受理日',draft_reason([('明细!A2',field,'单元格')]))
            self.assertIn('待核草稿',draft_reason([('表1行2列2',field,'表格')]))

    def test_existing_claims_reader_colon_and_totals(self):
        import claims
        template=statement()
        p=template.paragraphs[1]
        p.text='申报债权总额'
        p.add_run('：人民币')
        p.add_run('＿＿＿ 元。')
        for table in template.tables:table.add_row().cells[0].text='合计'
        buf=export(saved(template),'docx',[ITEM,ITEM],applicant='T-001',confirmed=True)
        import xml.etree.ElementTree as ET
        xml=claims.docx_xml(BytesIO(buf))
        before=ET.tostring(xml)
        summary,rows=claims.statement(xml,'synthetic')
        self.assertEqual(ET.tostring(xml),before)
        self.assertTrue(summary['reconciled'])
        self.assertEqual(summary['claimant'],'T-001')
        self.assertEqual(rows[2]['period'],'2024.1.1-2024.2.6')
        doc=Document(BytesIO(buf))
        doc.tables[1].rows[-1].cells[1].text='0.01'
        with self.assertRaisesRegex(ValueError,'合计行'):
            claims.statement(claims.docx_xml(BytesIO(saved(doc))),'synthetic')
        doc.add_paragraph('申报债权总额 1 元')
        with self.assertRaisesRegex(ValueError,'总额'):
            claims.statement(claims.docx_xml(BytesIO(saved(doc))),'synthetic')

    def test_xlsx_body(self):
        book=Workbook()
        book.active.append(['申报人：___'])
        book.active.append(['申报总额：___ 元'])
        book.active.append(['产品','本金'])
        buf=export(saved(book),'xlsx',[ITEM],applicant='T-001',confirmed=True)
        table=load_workbook(BytesIO(buf)).active
        self.assertEqual([table['A1'].value,table['A2'].value],['申报人：T-001','申报总额：36400.00 元'])
        book.active['A1']='申报人：客户甲'
        with self.assertRaisesRegex(ValueError,'空白'):
            export(saved(book),'xlsx',[ITEM])

    def test_statement_round_trip(self):
        from support.local_case import claim_summary,docx_xml
        for count in [1,30]:
            with self.subTest(count=count):
                raw=export(saved(statement()),'docx',[dict(ITEM,source='转让')]*count,applicant='T-001',confirmed=True)
                doc=Document(BytesIO(raw))
                self.assertEqual([len(t.rows) for t in doc.tables],[count+1,count+1])
                self.assertTrue(doc.tables[0].cell(1,0).paragraphs[0].runs[0].bold)
                self.assertEqual(doc.tables[1].cell(1,4).text,'2024.1.1-2024.2.6')
                reread=claim_summary(docx_xml(BytesIO(raw)),'synthetic')
                self.assertEqual(reread['count'],count)
                self.assertEqual(D(reread['amount']),D('36400')*count)
                for i,x in enumerate(reread['items'],1):
                    self.assertEqual([x['sequence'],x['name'],x['difference']],[i,'（受让）合成产品','0.00'])

    def test_workbook_real_header(self):
        book=Workbook()
        sheet=book.active
        sheet.append(BOOK_HEADER)
        self.assertTrue(looks_like_form([(sheet.title+'!'+c.coordinate,c.value) for c in sheet[1]]))
        raw=export(saved(book),'xlsx',[ITEM],applicant='T-001',confirmed=True)
        row=list(load_workbook(BytesIO(raw)).active.values)[1]
        self.assertEqual(row[:5],(1,'合成产品',36000,'12个月',.1))
        self.assertEqual([v.date() for v in row[5:8]],[date(2024,1,1),date(2025,1,1),date(2024,2,6)])
        self.assertEqual(row[8:],(36,360,36360))

    def test_cutoff_not_court_acceptance(self):
        book=Workbook()
        book.active.append(BOOK_HEADER)
        for value in [None,'2025-03-15']:
            case=dict(ITEM,acceptance=value)
            with self.assertRaisesRegex(ValueError,'第 8 列'):
                export(saved(book),'xlsx',[case],applicant='T-001',confirmed=True)
            trial=export(saved(book),'xlsx',[case])
            self.assertEqual(list(load_workbook(BytesIO(trial)).active.values)[1][7:9],('待核','待核'))

    def test_total_row_and_multiple_sheets(self):
        book=Workbook()
        book.active.append(['产品','申报金额（元）'])
        book.active['A5']='总计'
        book.active['B2'].fill=PatternFill(patternType='solid',fgColor='FFAAAAAA')
        book.create_sheet().append(['产品','本金','利息','诉讼费','本息合计/元'])
        book.worksheets[1]['A4']='合计'
        raw=export(saved(book),'xlsx',[ITEM,ITEM],applicant='T-001',confirmed=True)
        sheets=load_workbook(BytesIO(raw)).worksheets
        self.assertEqual(sheets[0]['B5'].value,72800)
        self.assertEqual(sheets[0]['B3'].fill.fgColor.rgb,'FFAAAAAA')
        self.assertEqual(list(sheets[1].values)[3],('合计',72000,720,80,72720))
        with self.assertRaisesRegex(ValueError,'合计区前空行不足'):
            export(saved(book),'xlsx',[ITEM]*3,applicant='T-001',confirmed=True)

    def test_summary_in_word(self):
        doc=word()
        for t in doc.tables:t.add_row().cells[0].text='合计'
        raw=export(saved(doc),'docx',[ITEM]*2,applicant='T-001',confirmed=True)
        t=Document(BytesIO(raw)).tables[1]
        self.assertEqual([c.text for c in t.rows[-1].cells],['合计','72000.00','720.00','','80.00'])

    def test_refuse_used_forms(self):
        for index in (0,1):
            doc=statement()
            doc.paragraphs[index].text=' '
            with self.assertRaisesRegex(ValueError,'正文'):
                export(saved(doc),'docx',[ITEM],confirmed=True,applicant='T-001')
        for value in ('债权人：客户乙','申报债权总额 200 元','申报债权总额不详','申报人：___客户乙'):
            with self.subTest(value=value):
                doc=word()
                doc.add_paragraph(value)
                self.assertFalse(looks_like_form([('段落3',value),('表1行1列1','产品'),('表1行1列2','本金')]))
                with self.assertRaisesRegex(ValueError,'空白'):
                    export(saved(doc),'docx',[ITEM])
        book=Workbook()
        book.active.append(['产品','本金'])
        book.active['B5']='=SUM(B2:B4)'
        with self.assertRaisesRegex(ValueError,'B5'):
            export(saved(book),'xlsx',[ITEM])
        with self.assertRaisesRegex(ValueError,'无法打开'):
            export(b'invalid','docx',[ITEM])

    def test_reject_stale_business_values(self):
        for row in (dict(ITEM,days=35),dict(ITEM,owner='T-002'),dict(ITEM,basis=365),
                    dict(ITEM,calculated='36360'),dict(ITEM,recalc='359.99'),
                    dict(ITEM,interest='359.99',amount='36399.99')):
            with self.assertRaises(ValueError):
                export(saved(word()),'docx',[row],applicant='T-001',confirmed=True)

    def test_blank_applicant_no_underscore(self):
        doc=word()
        doc.paragraphs[0].text='申报人：'
        result=Document(BytesIO(export(saved(doc),'docx',[ITEM],applicant='T-001',confirmed=True)))
        self.assertEqual(result.paragraphs[0].text,'申报人：T-001')

    def test_name_independent_blank_form_detection(self):
        for a,b,c in [('表2行4列1','表2行4列2','表2行5列1'),('表一!A2','表一!B2','表一!A3')]:
            f=[(a,'产品名称'),(b,'债权金额（元）')]
            self.assertTrue(looks_like_form(f))
            self.assertFalse(looks_like_form(f+[(c,'甲产品')]))
        self.assertFalse(looks_like_form([('段落1','申报明细'),('表1行1列1','本金')]))

    def test_form(self):
        result=Document(BytesIO(export(saved(word()),'docx',[ROW,ROW],confirmed=True,applicant='客户A')))
        self.assertIn('客户A',result.paragraphs[0].text)
        self.assertEqual(result.paragraphs[1].text,'申报债权总额：2001630.04 元。')
        self.assertEqual(result.tables[1].cell(2,2).text,'800.02')

    def test_amount_guard(self):
        for row in [dict(ROW,amount=None),dict(ROW,amount='100.00'),dict(ROW,fee_raw=None)]:
            with self.assertRaises(ValueError):export(saved(word()),'docx',[row],confirmed=True,applicant='客户A')

    def test_nonempty(self):
        doc=word()
        doc.tables[1].cell(1,2).text='12.00'
        with self.assertRaisesRegex(ValueError,'已有内容'):export(saved(doc),'docx',[ROW])

    def test_merged(self):
        doc=word()
        doc.tables[0].cell(1,0).merge(doc.tables[0].cell(1,1))
        with self.assertRaisesRegex(ValueError,'合并'):export(saved(doc),'docx',[ROW])

    def test_merges_excel(self):
        book=Workbook()
        book.active.append(['产品','本金'])
        book.active.merge_cells('A2:B2')
        with self.assertRaisesRegex(ValueError,'合并'):export(saved(book),'xlsx',[ROW])

    def test_numbers_excel(self):
        book=Workbook()
        book.active.append(['产品','本金','利息','利率','费用'])
        buf=export(saved(book),'xlsx',[dict(ROW,label='=1+2'),ROW])
        table=load_workbook(BytesIO(buf)).active
        self.assertEqual(table['A2'].data_type,'s')
        self.assertEqual([c.data_type for c in table[2][1:]],['n']*4)
        self.assertEqual(sum(table['B'+str(i)].value for i in (2,3)),2000000)
        self.assertEqual(table['D2'].value,.02)
        self.assertEqual(table['C3'].value,800.02)
