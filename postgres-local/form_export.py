"""Map a blank Office table to internal draft rows without copying embedded content."""
from io import BytesIO
import re
from docx import Document
from openpyxl import Workbook, load_workbook

FIELDS={
 '序号':'seq','产品名称':'label','信托产品名称':'label','信托产品':'label','产品':'label',
 '认购本金':'principal','本金':'principal','利息':'interest','诉讼费':'fee_raw','费用':'fee_raw',
 '申报金额':'amount','债权金额':'amount','申报总额':'amount','利率':'word_rate',
 '计息期间':'period','起算时点':'period','复核状态':'state','重算利息':'recalc','重算金额':'calculated'}
def key(text):
    return FIELDS.get(re.sub(r'\s+|（元）|\(元\)|/元','',str(text)))
def export(raw,ext,lines):
    if ext=='xlsx':
        src=load_workbook(BytesIO(raw),read_only=True,keep_links=False)
        grids=[list(s.iter_rows(max_row=20,max_col=40,values_only=True)) for s in src]
    elif ext=='docx':
        src=Document(BytesIO(raw))
        grids=[[[v.text for v in row.cells] for row in t.rows[:20]] for t in src.tables]
    else:raise ValueError('模板仅支持 Word 或 Excel')
    choices=[]
    for index,grid in enumerate(grids):
        for row in grid:
            row=list(row)
            while row and not row[-1]:row.pop()
            keys=[key(x) for x in row]
            if 'label' in keys and ('amount' in keys or 'principal' in keys):choices.append((index,row,keys))
    if not choices or len(choices)>8 or len({n for n,_,_ in choices})!=len(choices):
        raise ValueError('每个明细表应有一行表头，含产品名称及本金或申报金额')
    if len({frozenset(keys) for _,_,keys in choices})!=len(choices):
        raise ValueError('存在用途相同的明细表，请核对适用范围')
    buf=BytesIO()
    if ext=='xlsx':
        book=Workbook()
    else:
        doc=Document()
        doc.add_heading('申报草稿 · 未递交',0)
    for i,(_,headers,keys) in enumerate(choices):
        if None in keys or len(set(keys))!=len(keys):raise ValueError('模板有未识别或重复的列，请核对字段')
        values=[headers]+[[l[k] if k!='word_rate' or l[k] is None else format(l[k]*100,'f')+'%' for k in keys] for l in lines]
        if ext=='xlsx':
            sheet=book.active if i==0 else book.create_sheet()
            sheet.title='申报草稿（未递交）'+str(i+1)
            for row in values:
                sheet.append(row)
                for cell in sheet[sheet.max_row]:
                    if isinstance(cell.value,str):cell.data_type='s'
            for column in sheet.columns:sheet.column_dimensions[column[0].column_letter].width=22
            sheet.freeze_panes='A2'
        else:
            t=doc.add_table(rows=0,cols=len(keys))
            t.style='Table Grid'
            for row in values:
                for c,v in zip(t.add_row().cells,row):c.text=str(v) if v is not None else '待核'
            doc.add_paragraph()
    (book if ext=='xlsx' else doc).save(buf)
    return buf.getvalue()
