import io,json,zipfile,datetime
from docx import Document
from docx.shared import Pt
from docx.oxml.ns import qn
from openpyxl import Workbook
from openpyxl.styles import Font,PatternFill,Alignment
from openpyxl.utils import get_column_letter
from claims import canon,sha

def build(data,template=None):
    lines=data['lines'];t=data['totals']
    doc=Document()
    normal=doc.styles['Normal']
    normal.font.name='Calibri'
    normal.font.size=Pt(10.5)
    normal.element.rPr.rFonts.set(qn('w:eastAsia'),'宋体') if normal.element.rPr.rFonts is not None else None
    doc.sections[0].footer.paragraphs[0].text='中融信托   /   内部核对草稿   ·   未递交'
    doc.add_heading('债权申报金额说明书',0)
    doc.add_paragraph('内部核对草稿　｜　'+str(datetime.date.today())+'　｜　人民币元')
    doc.add_paragraph('申报人及签章、受理机构、案号、递交日期均须按正式材料核定。此件不替代签署原件、申报回执或审查结论。')
    doc.add_heading('一、原申报口径',1)
    table=doc.add_table(rows=0,cols=2);table.style='Table Grid'
    for label,k in [('说明书正文','declared'),('表一逐笔合计','amount'),('表二本金','principal'),('表二利息','interest'),('表二列示诉讼费','fee'),('表二分项合计','components'),('正文减表一','gap'),('表一减表二','line_gap'),('参考底稿逐笔重算利息','recalc'),('本金加重算利息及费用（待核）','calculated')]:
        a,b=table.add_row().cells;a.text=label;b.text=f"{t[k]:,.2f}" if t[k]!=None else '待核'
    doc.add_heading('二、计算依据与待核事项',1)
    doc.add_paragraph('按计息底稿各自列示的本金、年率和日期差，按 365 天折算，逐笔四舍五入到分。各表作为并列参考，仅汇总一次。到期后计息、截止日及费用的依据须另行核实。费用横线保留，仅在合计时按零参与运算。')
    for r in lines:
        if '说明书与底稿起息日不同' in r['flags']:
            doc.add_paragraph(f"第 {r['seq']} 笔　说明书 {r['period']}，底稿起息 {r['checks'][0]['start']}。若仅按说明书期间试算，利息 {r['alternative']:,.2f} 元，与原列相差 {r['alternative_gap']:,.2f} 元。受让前权益范围待核。")
    for issue in data['issues']:
        doc.add_paragraph(f"{issue['kind']}　{issue['observed']} / {issue['expected']}　〔{issue['state']}〕")
    doc.add_page_break()
    doc.add_heading('三、逐笔申报明细',1)
    table=doc.add_table(rows=0,cols=4);table.style='Table Grid'
    for values in [['序号','产品','原列金额','复核进度']]+[[str(r['seq']),r['label'],f"{r['amount']:,.2f}",r['state']] for r in lines]:
        for cell,text in zip(table.add_row().cells,values):cell.text=text
    doc.add_paragraph('原件与页码见随附工作簿。经办意见、复核状态及建议调整均单列，未改写原始金额。')
    doc.add_paragraph('经办人 __________　　　复核人 __________　　　日期 __________')
    word=io.BytesIO();doc.save(word)
    book=Workbook();book.remove(book.active)
    def sheet(name,header,rows):
        ws=book.create_sheet(name)
        ws.append(header.split())
        for row in rows:
            ws.append(row)
            for cell in ws[ws.max_row]:
                if isinstance(cell.value,str):cell.data_type='s'
                if cell.data_type=='n' and cell.value is not None and not isinstance(cell.value,int):cell.number_format='#,##0.00########'
                cell.alignment=Alignment(wrap_text=True,vertical='top')
        for cell in ws[1]:
            cell.fill=PatternFill('solid',fgColor='125D59');cell.font=Font(bold=True,color='FFFFFF')
            ws.column_dimensions[get_column_letter(cell.column)].width=34 if cell.value in ('事项','产品','文件','说明','证据缺口','提示','处理依据','核对记录','来源版本','目的') else 19
        ws.freeze_panes='B2';ws.auto_filter.ref=ws.dimensions
    sheet('申报原值','序号 产品 本金 利息 诉讼费原文 表一金额 行差额 重算利息 利息差 本金核对 证据缺口 提示 状态 重算金额（待核）',
        ([r['seq'],r['label'],r['principal'],r['interest'],r['fee_raw'],r['amount'],r['line_gap'],r['recalc'],r['delta'],r['basis'],'、'.join(r['missing']),'、'.join(r['flags']),r['state'],r['calculated']] for r in lines))
    sheet('起息日对照','序号 说明书期间 底稿起息日 底稿截止日 说明书天数 分项利息 说明书期间试算 试算减原列',
        ([r['seq'],r['period'],(r['checks'] or [{}])[0].get('start'),(r['checks'] or [{}])[0].get('end'),r['word_days'],r['interest'],r['alternative'],r['alternative_gap']] for r in lines))
    sheet('参考底稿','申报行 原序号 文件 区域 本金 年率 起息 到期 截止 天数 年基数 原表取分 重算利息 差额',
        ([r['seq'],c['seq'],c['title'],c['cell'],c['principal'],str(c['rate'].normalize()*100)+'%',c['start'],c['maturity'],c['end'],c['days'],c['base'],c['cached'],c['interest'],c['delta']] for r in lines for c in r['checks']))
    sheet('证据目录','申报行 文件 版本 定位 目的 来源版本 SHA256',
        ([r['seq'],e['title'],e['edition'],e['locator'],e['purpose'],str(e['file']),e['sha256']] for r in lines for e in r['evidence']))
    sheet('合同与批次','申报行 合同号 取得价 候选本金 付款金额 用途原文 付款匹配 合同版本',
        ([r['seq'],x['number'],x['price'],x['portion'],x['amount'],x['memo'],{'conflict':'用途冲突','candidate':'候选'}.get(x['matching'],x['matching']),str(x['file'])] for r in lines for x in r['lots']))
    sheet('差异','事项 原值 对照 差额 状态',([r[k] for k in ['kind','observed','expected','delta','state']] for r in data['issues']))
    sheet('经办及律师复核','事项 修订 账号 时间 动作 处理依据 核对记录',
        ([str(r.get('seq',r.get('kind'))),h['rev'],h['actor'],h['at'],h['state'],h['reason'],' / '.join(h['details'].values())] for r in lines+data['issues'] for h in r['history']))
    x=io.BytesIO();book.save(x)
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('01-申报金额说明书-内部草稿.docx',word.getvalue())
        z.writestr('02-申报明细与证据目录.xlsx',x.getvalue())
        if template:
            z.writestr('04-卷内版式-待复核.docx',fill_template(template,lines))
        z.writestr('03-核对快照.json',canon(data))
    return output.getvalue()


def fill_template(source,lines):
    # Rebuild the two business tables only. No prior signatures, fields or embedded files.
    original=Document(io.BytesIO(source))
    out=Document()
    out.add_heading('申报明细 · 内部核对草稿，未递交',0)
    for column in ('债权金额（元）','本金（元）'):
        table,=[t for t in original.tables if len(t.columns)>1 and t.cell(0,1).text.strip()==column]
        expected=2 if column.startswith('债') else 6
        if len(table.columns)!=expected:raise ValueError('模板列数不符')
        new=out.add_table(rows=1,cols=expected)
        new.style='Table Grid'
        for old,col in zip(table.columns,new.columns):col.width=old.width
        for old,cell in zip(table.rows[0].cells,new.rows[0].cells):cell.text=old.text
        for r in lines:
            name=str(r['seq'])+'. '+r['label']
            values=[name,r['amount']] if expected==2 else [name,r['principal'],r['interest'],
                str((r['word_rate']*100).normalize())+'%',r['period'],r['fee_raw']]
            for cell,v in zip(new.add_row().cells,values):cell.text=str(v)
        out.add_paragraph()
    result=io.BytesIO()
    out.save(result)
    return result.getvalue()
