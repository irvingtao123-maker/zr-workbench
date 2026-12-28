"""P0/P1 regression fixtures. All documents, accounts and project IDs are synthetic."""
from datetime import datetime
from io import BytesIO
from pathlib import Path
import shutil,subprocess,tempfile
from types import SimpleNamespace
from unittest import TestCase,skipUnless
from unittest.mock import MagicMock,patch
from zipfile import ZipFile
from xml.etree import ElementTree
import xlrd
from flask import Flask,g
from openpyxl import Workbook
from werkzeug.exceptions import Conflict

import center_parse,origins,origin_register as register
from origin_inputs import anonymous_id,bank_rows
from test_form_templates import word,saved
from test_origin_register import documents,key,PROJECT,proposal,approved,projected
from test_payment_allocation import vote

TRUST='示例信托有限公司'
DEBIT='银行回单（去账）\n交易时间 2024-01-01\n付款人：客户A\n收款人：示例信托有限公司\n交易金额 100,000.00元\n交易用途：测试信托1号\n银行流水号：PAY-12345'
REVERSAL='银行回单（来账）\n交易时间 2024-01-02\n冲正\n银行流水号：REV-12345\n原交易流水号：PAY-12345'
HEAD='信托合同 合同编号：ABC-12345 中融测试信托1号集合资金信托计划。认购本金：100000元。委托人：客户A。受托人：示例信托有限公司。'
TIER='5万元（含）以上对应年化收益率：8%。'
FIELDS=['交易日期','支出金额','付款人','收款人','交易用途']

def bank(payer='CASE-2024',day='2024-01-01'):
    return [FIELDS,[day,100000,payer,TRUST,'测试信托1号']]

def workbook(values):
    wb=Workbook()
    for row in values:wb.active.append(row)
    return saved(wb)

def parts(raw,name):
    return list(center_parse.fragments(raw,dict(filename=name),{},[]))

def payment(*pages):
    return origins.parse([('第%d页 · 行1'%n,t) for n,t in enumerate(pages,1)],pages[0])

class ClaimSafeguards(TestCase):
    def test_zr01_content_of_each_download_and_scope_changes(self):
        a=documents(number='ALPHA-01')
        b=documents(number='BETA-02',owner='客户B',first=20)
        for docs,product in ((a,'星海1号'),(b,'星海2号')):
            docs[0]['product']=docs[1]['product']=docs[2]['purpose']=product
            docs[2]['payer']=docs[0]['owner']
        rows=origins.ledger(a+b)['rows']
        scope=origins.export_scope(rows)
        reviews={r['number']:dict(state='通过',rev=2,fingerprint=register.fingerprint(r),
                 fields=register.proposal(r,dict(proposal(r),owner=r['owner']))) for r in rows}
        records=[dict(id=d['file'],data=d,filename='原件.pdf',size_bytes=1) for d in a+b]
        template=key(50)
        book=workbook([['序号','客户代号','合同编号','产品','本金','利息','费用','申报金额']])
        def download(ext,raw,group,final=False,version=scope):
            route='/api/origins?template='+template+'&group='+group+'&scope='+version+'&confirmed='+str(int(final))
            with Flask(__name__).test_request_context(route),patch.object(register,'reviews',return_value=reviews),\
                    patch.object(origins,'posted_rows',return_value=2),patch('case_store.fetch',return_value=BytesIO(raw)):
                g.user,g.p,g.c=dict(level='operator'),PROJECT,MagicMock()
                g.c.execute.return_value.fetchall.return_value=records+[dict(id=template,filename='空表.'+ext,
                  data=dict(formCandidate=True),size_bytes=len(raw),legacy_id=None,sha256='3'*64)]
                g.c.execute.return_value.fetchone.side_effect=[dict(n=0),None]
                with origins.endpoint() as response:
                    response.direct_passthrough=False
                    with ZipFile(BytesIO(response.get_data())) as z:
                        return ''.join(''.join(ElementTree.fromstring(z.read(n)).itertext())
                                       for n in z.namelist() if n.endswith('.xml'))
        for ext,raw in [('docx',saved(word())),('xlsx',book)]:
            for final in (False,True):
                for selected,other in ((a,b),(b,a)):
                    xml=download(ext,raw,selected[0]['file'],final)
                    self.assertIn(selected[0]['product'],xml)
                    for field in ('product','owner','number'):self.assertNotIn(other[0][field],xml)
                for group in ('',key(404)):
                    with self.assertRaises(Conflict):download(ext,raw,group,final)
                with self.assertRaises(Conflict):download(ext,raw,a[0]['file'],final,'stale')
        with self.assertRaises(Conflict):origins.final_group([dict(rows[0],owner=None)],key(10),draft=True)

    def test_zr02_page_orders_separate_files_duplicates_and_unknown_serial(self):
        docs=documents()[:2]
        for payments in [[payment(DEBIT,REVERSAL)],[payment(REVERSAL,DEBIT)],
                         [payment(DEBIT),payment(REVERSAL),payment(DEBIT)],
                         [payment(DEBIT,REVERSAL.replace('PAY-12345','***'))],
                         [payment(DEBIT.replace('PAY-12345','***'),REVERSAL)]]:
            row=origins.ledger(docs+[dict(p,file=key(i)) for i,p in enumerate(payments,31)])['rows'][0]
            self.assertNotIn('payment',row,payments)
            self.assertTrue(row['paymentCandidates'])
            self.assertFalse(any(p['eligible'] or p['allocatable'] for p in row['paymentCandidates']))
        multi=payment(DEBIT,DEBIT.replace('PAY-12345','PAY-22222'),REVERSAL)
        row=origins.ledger(docs+[dict(multi,file=key(13))])['rows'][0]
        self.assertEqual(row['paymentLocator'],'第2页')

    def test_zr02_actual_pdf_native_text_and_fragments(self):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen.canvas import Canvas
        pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
        for pair in [(DEBIT,REVERSAL),(REVERSAL,DEBIT)]:
            buf=BytesIO()
            canvas=Canvas(buf,pagesize=(600,500))
            for text in pair:
                canvas.setFont('STSong-Light',12)
                for y,line in enumerate(text.splitlines()):canvas.drawString(20,460-20*y,line)
                canvas.showPage()
            canvas.save()
            raw=buf.getvalue()
            doc=dict(filename='fixture.pdf',sha256='7'*64)
            fragments=list(center_parse.fragments(raw,doc,{},[],scans={}))
            c=MagicMock()
            c.execute.return_value.fetchall.return_value=[
                (key(12),doc['sha256'],len(raw),fragments,doc['filename'],doc['filename'],None,'已解析')]
            with patch('case_store.fetch',return_value=BytesIO(raw)):
                origins.sync(c,PROJECT,[key(12)])
            parsed=next(call.args[1][3].obj for call in c.execute.call_args_list if call.args[0].startswith('insert into desk.origin_record'))
            self.assertEqual(len(parsed['entries']),1)
            self.assertEqual(len(parsed['reversals']),1)
            row=origins.ledger(documents()[:2]+[dict(parsed,file=key(12))])['rows'][0]
            self.assertNotIn('payment',row)
            self.assertIn('冲正',row['paymentCandidates'][0]['reason'])

    def test_zr04_fixed_and_applicable_tier(self):
        def read(first,second):
            parsed=origins.parse([('第1页',HEAD+first),('第2页',second)])
            return origins.ledger([dict(parsed,file=key(10)),*documents(number='ABC-12345')[1:]])['rows'][0]
        first='约定年利率：6%。'
        conflict=read(first,TIER)
        self.assertIn('利率冲突',conflict['conflicts'])
        self.assertEqual({(r['kind'],r['rate'],r['page']) for r in conflict['rateChoices']},
                         {('档位','8',2),('明示','6',1)})
        self.assertNotIn('interest',conflict)
        with self.assertRaises(ValueError):register.proposal(conflict,{})
        self.assertEqual(read(first,TIER.replace('8%','6.00%'))['interest'],'6000.00')
        priority=read(first,TIER+'以合同年利率为准。')
        self.assertEqual(priority['interest'],'6000.00')
        self.assertEqual(priority['prioritySources'][0]['page'],2)
        self.assertNotIn('interest',read('第一期'+first,'第二期'+TIER))
        # An issuance tranche is not a time segment of one holding.
        series='本次发行的第十期信托单元项下B类信托单位的参考年化收益率见下表：'
        single=read(series+TIER.replace('8%','6%'),'')
        self.assertEqual(single['interest'],'6000.00')
        self.assertNotIn('interest',read(series+'第二计息期'+TIER.replace('8%','6%'),''))
        self.assertNotIn('interest',read('第一期信托收益按以下利率计息'+TIER.replace('8%','6%'),''))
        self.assertNotIn('interest',read('2024-01-01至2024-03-31'+first,TIER))

    def test_zr05_assignment_needs_documented_claim_counterparty(self):
        contract,_,pay=documents(owner='客户B')
        proof=dict(kind='转让',file=key(11),number='A1',product=contract['product'],owner='客户A',
                   priorHolder='客户B',fullTransfer=True,principal='100000.00',price='94000.00',
                   shares='76000.5',acquired='2023-12-30',start='2024-01-01')
        pay.update(payee='客户B',days=['2023-12-30'],value='60000.00',recipient=False)
        docs=[dict(contract,trustee=None),proof,pay,dict(pay,file=key(999),value='34000.00')]
        def build(*extra):return origins.ledger(docs+list(extra),'2024-12-31')['rows'][0]
        blank=build()
        amounts=[p['value'] for p in blank['paymentCandidates']]
        self.assertEqual(len(amounts),2)
        with self.assertRaisesRegex(ValueError,'相对方'):vote(blank,*amounts)
        correction=dict(contract,file=key(33),trusteePage=8)
        fixed=build(correction)
        self.assertEqual(fixed['trusteeFile'],key(33))
        signed=vote(fixed,*amounts)
        self.assertIn('line',projected([fixed],{'A1':signed})[0])
        self.assertNotIn('line',projected([blank],{'A1':signed})[0])
        with self.assertRaises(ValueError):vote(build(correction,dict(contract,file=key(34),trustee='其他信托公司')),*amounts)
        db=MagicMock()
        db.execute.return_value=[('其他信托公司',)]
        origins.check_counterparty(db,PROJECT,[fixed])
        with self.assertRaisesRegex(ValueError,'相对方'):vote(fixed,*amounts)

    def test_zr06_storage_only_is_not_pending(self):
        limit=50*1024**2
        for ext in ('pptx','doc','docx','xlsx','xls','jpg','png','jpeg'):
            self.assertFalse(origins.storage_only(limit,'x.'+ext,'原件库'))
            self.assertTrue(origins.storage_only(limit+1,'x.'+ext.upper(),'原件库'))
        for ext in ('zip','pdf','txt','html','htm'):
            self.assertFalse(origins.storage_only(limit+1,'x.'+ext,'原件库'))
        with Flask(__name__).test_request_context('/api/origins',method='POST'),\
              patch.object(register,'reviews',return_value={}),patch.object(register,'decide',return_value='ok'):
            g.user,g.p,g.c,g.body=dict(level='operator'),PROJECT,MagicMock(),dict(number='A1')
            g.c.execute.return_value.fetchall.return_value=[dict(id=d['file'],data=d) for d in documents()]
            g.c.execute.return_value.fetchone.side_effect=[dict(n=1,large=[[key(99),limit+1,'x.pptx','原件库']]),None]
            self.assertEqual(origins.endpoint(),'ok')

    def test_zr11_partial_evidence_invalidates_approval_and_blocks_its_payment(self):
        original=origins.ledger(documents())['rows'][0]
        old=approved(original)
        for pos in range(3):
            docs=documents()
            docs[pos]['incomplete']=True
            r=origins.ledger(docs)['rows'][0]
            self.assertNotIn('paymentId',r)
            self.assertEqual(register.status(r,old)['state'],'证据变化，需重核')
            with self.assertRaises(ValueError):register.proposal(r,proposal(original))
            self.assertNotIn('line',projected([r],{'A1':old})[0])
        self.assertEqual(register.status(original,old)['state'],'通过')

    def test_zr11_worker_boundaries_to_origin_state(self):
        import center_worker
        def check(chars=100,lines=1,size=100,error=None):
            def synthetic(data,info,ocr,issues,*args):
                yield ('文本 · 行1','x'*(chars-lines+1),'正文')
                for n in range(1,lines):yield ('文本 · 行'+str(n+1),'x','正文')
                if error=='error':raise ValueError('fixture')
                if error=='missing':issues.append('第2页文字不足')
            db=MagicMock()
            db.execute.return_value.fetchone.return_value=None
            doc=dict(id=key(10),sha256='3'*64,classification={'rules':1},space='原件库',
                     size_bytes=size,filename='fixture.txt',legacy_id=None)
            with patch('case_store.fetch',return_value=BytesIO(b' ' * size)),\
                    patch.object(center_worker,'fragments',side_effect=synthetic),\
                    patch.object(center_worker,'classify_document',return_value={}),\
                    patch.object(center_worker,'upload_amounts',return_value=[]),\
                    patch('pp_intake.index'):
                center_worker.process(db,doc,{}, {})
            args=next(call.args[1] for call in db.execute.call_args_list if call.args[0].startswith('insert into desk.extraction'))
            state=args[4]
            c=MagicMock()
            c.execute.return_value.fetchall.return_value=[(key(10),'3'*64,size,[('文本 · 行1',HEAD)],'fixture.txt','fixture.txt',None,state)]
            origins.sync(c,PROJECT,[key(10)])
            parsed=next(call.args[1][3].obj for call in c.execute.call_args_list if call.args[0].startswith('insert into desk.origin_record'))
            self.assertEqual(parsed['kind'],'合同')
            self.assertEqual(bool(parsed.get('incomplete')),state!='已解析')
            return state
        for args in [dict(chars=4000000,lines=2),dict(chars=100000,lines=100000),dict(size=16*1024**2)]:
            self.assertEqual(check(**args),'已解析')
        for args in [dict(chars=4000001,lines=2),dict(chars=100001,lines=100001),dict(size=16*1024**2+1),
                     dict(error='error'),dict(error='missing')]:
            self.assertEqual(check(**args),'部分解析',args)

    def test_zr17_same_customer_code_all_roles(self):
        code='CASE-2024'
        for text,role in [('客户代号：','holder'),('持有人：','holder'),('付款人：','payer'),('受让人：','buyer')]:
            self.assertEqual(anonymous_id(text+code,role),code)
        for who in (code,'','NONE','普通公司','ABC','CASE-2024/CASE-2025','A12345678901'):
            record=bank_rows(parts(workbook(bank(who)),'合成.xlsx'))
            row=origins.ledger(documents(owner=code)[:2]+[dict(record,file=key(14))])['rows'][0]
            self.assertEqual(record['entries'][0]['payer'],code if who==code else None)
            self.assertEqual(row['paymentCandidates'][0]['allocatable'],who==code)
            if who==code:register.proposal(row,dict(proposal(row),owner=code))

    def test_zr18_xls_typed_dates_both_calendars_and_xlsx(self):
        expected=bank_rows(parts(workbook(bank(day=datetime(2024,1,1,12))),'合成.xlsx'))
        for mode,serial in ((0,45292.5),(1,43830.5)):
            for value,ctype in ((serial,xlrd.XL_CELL_DATE),('2024-01-01',xlrd.XL_CELL_TEXT),
                                (serial,xlrd.XL_CELL_NUMBER),(60,xlrd.XL_CELL_DATE)):
                sheet=MagicMock(nrows=2)
                sheet.name='Sheet'
                rows=bank(day=value)
                sheet.row.side_effect=lambda i:[SimpleNamespace(ctype=ctype if i and j==0 else xlrd.XL_CELL_NUMBER if i and j==1 else xlrd.XL_CELL_TEXT,
                                                               value=v) for j,v in enumerate(rows[i])]
                with patch.object(xlrd,'open_workbook',return_value=SimpleNamespace(datemode=mode,sheets=lambda:[sheet])):
                    parsed=bank_rows(parts(b'fixture','合成.xls'))
                if ctype==xlrd.XL_CELL_NUMBER or (value==60 and mode==0):
                    self.assertEqual(parsed['unresolvedCount'],1)
                elif value!=60:self.assertEqual(parsed,expected)

    @skipUnless(shutil.which('soffice'),'LibreOffice is needed to synthesize a BIFF8 workbook')
    def test_zr18_real_biff8_roundtrip(self):
        rows=bank(day=datetime(2024,1,1,12,30,25))
        rows.extend([bank('CASE-2025',day='2024-02-29')[1],bank('CASE-2026',day=45292)[1]])
        raw=workbook(rows)
        expected=bank_rows(parts(raw,'synthetic.xlsx'))
        self.assertEqual([t['days'] for t in expected['entries']],[['2024-01-01'],['2024-02-29']])
        self.assertEqual(expected['unresolvedCount'],1)
        with tempfile.TemporaryDirectory() as folder:
            local=Path(folder)
            source=local/'synthetic.xlsx'
            source.write_bytes(raw)
            subprocess.run([shutil.which('soffice'),'-env:UserInstallation='+(local/'lo').as_uri(),
                            '--headless','--convert-to','xls:MS Excel 97','--outdir',folder,str(source)],
                           check=True,capture_output=True,timeout=40)
            binary=source.with_suffix('.xls').read_bytes()
        self.assertTrue(binary.startswith(bytes.fromhex('d0cf11e0a1b11ae1')))
        cells=parts(binary,'synthetic.xls')
        self.assertIn('2024-01-01 12:30:25',[v for _,v,_ in cells])
        self.assertEqual(bank_rows(cells),expected)
