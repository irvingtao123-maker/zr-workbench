"""Populate verified, blank Office detail tables and re-read their rendered values."""
from copy import copy, deepcopy
from datetime import date, datetime
from decimal import Decimal as D, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
import re
from xml.etree import ElementTree
from zipfile import ZipFile, BadZipFile

from lxml.etree import XMLSyntaxError

from docx import Document
from docx.table import _Cell, _Row
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.packaging.core import DocumentProperties
from openpyxl.packaging.custom import CustomPropertyList

FIELDS = {
    '序号':'seq', '产品名称':'label', '信托产品名称':'label', '信托产品':'label',
    '产品':'label', '信托计划名称':'label', '合同编号':'number', '客户代号':'owner',
    '认购本金':'principal', '本金':'principal', '利息':'interest', '诉讼费':'fee_raw',
    '费用':'fee_raw', '申报金额':'amount', '债权金额':'amount', '申报总额':'amount',
    '债权申报金额':'amount', '利率':'word_rate', '年利率':'word_rate', '计息期间':'period',
    '起算时点':'period', '复核状态':'state', '重算利息':'recalc', '重算金额':'calculated',
    '认购金额':'principal', '年化收益率':'word_rate', '利息总计':'interest',
    '起息日':'start', '起息日期':'start', '合同到期':'maturity', '合同到期日':'maturity',
    '截止日':'until', '计息截止日':'until', '截止日期':'until', '期限':'term',
    '天数':'days', '计息天数':'days', '年基数':'basis', '计息年基数':'basis',
    '计息基数':'basis', '年计息天数':'basis', '信托合同编号':'number',
    '破清受理日':'acceptance', '破产受理日':'acceptance', '本息合计':'principal_interest',
    '计息天数（计算到破产受理日）':'acceptance_days', '计息天数(计算到破产受理日)':'acceptance_days',
}
MONEY = frozenset(('principal','interest','fee_raw','amount','recalc','calculated','principal_interest'))
TOTAL_LABEL = r'(?:申报债权总额|债权申报总额|申报金额合计|申报总额)'
TOTAL = re.compile(r'('+TOTAL_LABEL+r'\s*[：:]?\s*(?:人民币)?\s*)([_＿]+|[0-9,.，]+|\s*)(\s*元)')
APPLICANT = re.compile(r'((?:申\s*报\s*人|债\s*权\s*人)\s*[:：][ \u3000]*)([_＿]+|(?=$|\n))')
APPLICANT_LABEL = re.compile(r'(?:申\s*报\s*人|债\s*权\s*人)\s*[:：]')
DATES = ('start','until','maturity','acceptance')
SUM_LABELS = ('合计','总计','合计（元）','总计（元）')
EMPTY = '待核'

def key(text):
    compact=re.sub(r'\s+','',str(text))
    return FIELDS.get(re.sub(r'(?:（元）|\(元\)|/元|（人民币元）|（%）|\(%\))$','',compact))

def _day(v):
    if isinstance(v,datetime):return v.date()
    if isinstance(v,date):return v
    try:return date.fromisoformat(str(v))
    except ValueError as exc:raise ValueError('请核定计息日期') from exc

def _populate(source,confirmed):
    row=dict(source)
    # The workbook subtotal excludes legal costs. A trial cutoff cannot
    # establish the court's acceptance date, even when the values coincide.
    row['principal_interest']=None
    row['acceptance_days']=None
    if all(row.get(k) is not None for k in ('principal','interest')):
        row['principal_interest']=_money(row['principal'])+_money(row['interest'])
    if row.get('start') and row.get('until'):
        begin,end=(_day(row[k]) for k in ('start','until'))
        days=(end-begin).days
        if days<0 or (row.get('days') is not None and days!=_decimal(row['days'])):
            raise ValueError('计息区间与计息天数不符')
        row.update(days=days,period=f'{begin.year}.{begin.month}.{begin.day}-{end.year}.{end.month}.{end.day}')
        if row.get('acceptance') and _day(row['acceptance'])==end:
            row['acceptance_days']=days
        else:
            row['acceptance']=None
        if confirmed:
            basis=_decimal(row.get('basis'))
            if basis not in (360,365,366):
                raise ValueError('计息年基数待核')
            if row.get('word_rate') is None:
                raise ValueError('签核利率待核')
            expected=(_money(row['principal'])*_decimal(row['word_rate'])*days/basis).quantize(D('.01'),rounding=ROUND_HALF_UP)
            if expected!=_money(row['interest']):
                raise ValueError('签核利息与计息底稿重算不一致')
    else:
        row['acceptance']=None
        if confirmed and (row.get('start') or row.get('until')):
            raise ValueError('计息起止日须成对提供')
    return row

def _decimal(x):
    if isinstance(x, str):
        text = x.strip().replace('，',',')
        if not re.fullmatch(r'-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?',text):
            raise ValueError('数值格式需要核对')
        x = text.replace(',','')
    try:
        value = D(str(x))
        if not value.is_finite() or abs(value)>=D('1e16'):
            raise ValueError('数值不在可填写范围')
    except InvalidOperation as exc:
        raise ValueError('数值格式需要核对') from exc
    return value

def _money(x):
    value = _decimal(x)
    if value != value.quantize(D('.01')):
        raise ValueError('明细金额精度超过分，请先确定舍入规则')
    return value

def _verified_total(lines, confirmed):
    values = []
    for i,row in enumerate(lines,1):
        if row.get('amount') is not None:
            values.append(_money(row['amount']))
        if not confirmed:
            continue
        if not (row.get('label') and all(row.get(k) is not None for k in ('amount','principal','interest','fee_raw'))):
            raise ValueError(f'第 {i} 笔申报金额、费用或基础字段未核定')
        if sum(_money(row[k]) for k in ('principal','interest','fee_raw')) != values[-1]:
            raise ValueError(f'第 {i} 笔申报金额与分项合计不一致')
        for current,signed in [('recalc','interest'),('calculated','amount')]:
            if row.get(current) is not None and _money(row[current])!=_money(row[signed]):
                raise ValueError(f'第 {i} 笔重算金额与签核记录不一致')
    return sum(values,D('0.00')) if len(values)==len(lines) else None

def _value(row,k,word,confirmed):
    v=row.get(k)
    if v is None:
        if confirmed:
            raise ValueError(f'请核定模板字段 {next(s for s,f in FIELDS.items() if f==k)}')
        return EMPTY
    if k=='word_rate':
        rate=_decimal(v)
        return format(rate*100,'f')+'%' if word else rate
    if k in DATES:
        d=_day(v)
        return d.isoformat() if word else d
    if k in ('seq','days','basis','acceptance_days'):
        number=_decimal(v)
        if number!=int(number):
            raise ValueError('序号及天数必须为整数')
        return str(int(number)) if word else int(number)
    if k in MONEY:
        if k=='fee_raw' and re.fullmatch(r'[-—－\s]+', str(v)) and not confirmed:
            return str(v)
        d=_money(v)
        return format(d,'.2f') if word else d
    return str(v)

def draft_reason(fragments):
    """Current origin reviews establish a calculation cutoff but no court acceptance date."""
    for loc,value,*_ in fragments:
        if re.fullmatch(r'表\d+行\d+列\d+|.+![A-Z]+\d+',loc) and key(value) in ('acceptance','acceptance_days'):
            return '未核实法院受理日及对应计息天数，不能用计息截止日代填，仅可生成待核草稿'
    return ''

def looks_like_form(fragments):
    # Detect headers before offering a download. Re-open and validate all
    # cells at export time, even for files named "模板".
    tables={}
    for loc,value,*_ in fragments:
        if not str(value).strip():continue
        word=re.fullmatch(r'(表\d+)行(\d+)列\d+',loc)
        excel=re.fullmatch(r'(.+)![A-Z]+(\d+)',loc)
        if not (word or excel):
            if loc.startswith('段落') and not _blank_body(str(value)):return False
            continue
        name,n=(word or excel).groups()
        tables.setdefault(name,{}).setdefault(int(n),[]).append(str(value).strip())
    found=set()
    for name,grid in tables.items():
        for n,values in grid.items():
            keys=[key(v) for v in values]
            if n>20 or 'label' not in keys or not {'amount','principal'}.intersection(keys):continue
            after=[vals for i,vals in grid.items() if i>n]
            if None in keys or len(keys)!=len(set(keys)):return False
            if any(not _blank_body(v) for i,vals in grid.items() if i<n for v in vals):return False
            if after and not (len(after)==1 and len(after[0])==1 and after[0][0] in SUM_LABELS):return False
            found.add(name)
    return bool(found) and len(found)==len(tables)

# Never carry arbitrary prose, a previous signatory or an unlabelled value into
# another applicant's document. Keep ordinary blank form headings and captions.
_CAPTION=re.compile(
    r'(?:附件[一二三四五六七八九十\d]{0,3}[:：]?)?'
    r'(?:(?:企业)?破产)?(?:普通|担保|优先|信托)?(?:债权)?(?:申报|利息|本息|计息|债权|合同|信托产品|金额)'
    r'(?:金额|明细|组成|利息|计算|测算|核算|汇总|登记|情况|分项|核对|清单|核查|说明|附){0,4}(?:书|表)?'
    r'(?:[（(](?:空白|样表|模板|元|人民币元)[）)])?')
_BLANK_NOTE=re.compile(
    r'(?:具体如下[:：]?|特此说明。?|(?:代理|个人|申报人)信息已隐藏|年[＿_]*月[＿_]*日|'
    r'(?:金额)?单位[:：](?:人民币)?元|脱敏文字副本(?:·申报核对专用)?(?:·以本机原件为准)?|'
    r'(?:签名|签字|签章|盖章|日期|填表日期)[:：]?[＿_]*(?:年[＿_]*月[＿_]*日)?)')

def _blank_body(text):
    if any(re.search(r'\d',m[2]) for m in TOTAL.finditer(text)):return False
    rest=TOTAL.sub('',text)
    if re.search(TOTAL_LABEL,rest):return False
    # A following name may sit in another run. Only accept a blank field or
    # underscore placeholders followed by punctuation or the end of the line.
    if APPLICANT_LABEL.search(APPLICANT.sub('',rest)):return False
    if any(re.match(r'[ \u3000]*[^\s，,。；;（）()、]',text[m.end():]) for m in APPLICANT.finditer(text)):return False
    residual=APPLICANT.sub('',rest)
    for line in residual.splitlines():
        clean=re.sub(r'\s+','',line).strip('，,。；;')
        if clean and not (_CAPTION.fullmatch(clean) or _BLANK_NOTE.fullmatch(clean)):return False
    return True

def _check_story(root):
    # Compare text nodes with the only paragraph locations we actually fill or
    # validate. Word can store further text in field results, nested tables,
    # revision ranges, text boxes and vertically merged continuation cells.
    if root.xpath('.//w:ins|.//w:del|.//w:fldSimple|.//w:fldChar|.//w:sdt|.//w:altChunk|.//w:object|'
                  './/w:txbxContent|.//w:pict|.//w:drawing|.//w:vanish|.//w:webHidden|.//w:specVanish|'
                  './/w:bookmarkStart|.//w:commentRangeStart|.//w:commentReference|.//w:tbl//w:tbl|'
                  './/w:instrText|.//w:delText|.//w:customXml|.//w:hyperlink|.//w:vMerge|.//w:hMerge'):
        raise ValueError('模板含批注、隐藏内容、修订、嵌套或纵向合并单元格，请使用空白表')
    if root.xpath('.//*[@w:author]') or root.xpath('.//comment()'):
        raise ValueError('模板含批注或编辑记录，请使用空白表')
    visible=root.xpath('./w:p/w:r/w:t/text()|./w:tbl/w:tr/w:tc/w:p/w:r/w:t/text()')
    if [t for t in visible if t.strip()]!=[t for t in root.xpath('.//text()') if t.strip()]:
        raise ValueError('模板存在未能核对的隐藏文字，请使用空白表')

def _check_doc(doc):
    # The package writer visits only referenced parts. Drop old preview images,
    # author/company properties, extended properties and bibliography data.
    for rels in (doc.part.package.rels,doc.part.rels):
        for relid,rel in list(rels.items()):
            kind=rel.reltype.rsplit('/',1)[-1]
            if kind in ('core-properties','extended-properties','custom-properties','thumbnail','customXml'):
                del rels[relid]
            elif kind in ('header','footer'):
                story=rel.target_part.element
                _check_story(story)
                for p in story.xpath('./w:p|./w:tbl/w:tr/w:tc/w:p'):
                    text=''.join(p.xpath('./w:r/w:t/text()'))
                    if not _blank_body(text) or APPLICANT_LABEL.search(text) or TOTAL.search(text):
                        raise ValueError('模板页眉页脚有未核对文字，请使用空白表')
            elif kind not in ('officeDocument','settings','styles','stylesWithEffects','numbering',
                              'webSettings','fontTable','theme'):
                raise ValueError('模板包含批注、附注或其他附加内容，请使用空白表')
    _check_story(doc._element.body)

def _check_book(src):
    src.properties=DocumentProperties(creator=None)
    src.custom_doc_props=CustomPropertyList()
    src.loaded_theme=None
    if src.defined_names or src.code_name:
        raise ValueError('模板含自定义名称，请使用空白表')
    for fmt in src._number_formats:
        # A quoted cell format can display a former applicant or a different
        # amount even when the stored cell is genuinely empty.
        if (';;;' in fmt or any(value and not re.fullmatch(r'[元年月日天时分秒人民币￥¥%., /()\-]+',value)
                                for value in re.findall(r'"([^"]*)"',fmt))):
            raise ValueError('模板含自定义显示文字或隐藏格式，请使用空白表')
    for n,sheet in enumerate(src,1):
        if not (re.fullmatch(r'(?:Sheet|工作表|表|附表|附件)\s*[一二三四五六七八九十\d]*',sheet.title,re.I)
                or _CAPTION.fullmatch(sheet.title)):
            raise ValueError(f'第 {n} 表名称需核对，请使用空白表')
        if (sheet.defined_names or sheet.sheet_properties.codeName or sheet.tables
                or sheet.data_validations.count or sheet.conditional_formatting
                or sheet.auto_filter.filterColumn or sheet.protection.sheet
                or any(dim.hidden for dim in (*sheet.row_dimensions.values(),*sheet.column_dimensions.values()))):
            raise ValueError(f'第 {n} 表有隐藏区域、名称或额外规则，请使用空白表')
        for name in ('oddHeader','oddFooter','evenHeader','evenFooter','firstHeader','firstFooter'):
            hf=getattr(sheet,name)
            for part in (hf.left,hf.center,hf.right):
                text=re.sub(r'&(?:P|N|\[Page\]|\[Pages\])','',part.text or '')
                if not _blank_body(text) or APPLICANT_LABEL.search(text) or TOTAL.search(text):
                    raise ValueError(f'第 {n} 表页眉页脚有未核对文字，请使用空白表')

def _template(raw,ext):
    with ZipFile(BytesIO(raw)) as package:
        if len(package.infolist())>4096 or sum(i.file_size for i in package.infolist())>100*1024**2:
            raise ValueError('模板解包后超限，请精简模板')
        if len(set(package.namelist()))!=len(package.namelist()):
            raise ValueError('模板内有重名组件，请重新保存')
        for name in package.namelist():
            low=name.lower()
            if (re.search(r'/(?:comments|people|threadedcomments|persons|printersettings|media|drawings|pivot|charts|richdata)',low)
                    or low.endswith(('/connections.xml','/calcchain.xml','/metadata.xml'))):
                raise ValueError('模板含批注、图像或附加内容，请使用空白表')
            if low.endswith(('vbaproject.bin','.exe')) or any(s in low for s in ('/embeddings/','/activex/','/externallinks/')):
                raise ValueError('模板包含嵌入对象')
            if low.endswith(('.xml','.rels')) and b'<!DOCTYPE' in package.read(name).upper():
                raise ValueError('模板含不支持的文档声明')
            if low in ('word/settings.xml','word/styles.xml','word/styleswitheffects.xml'):
                tree=ElementTree.fromstring(package.read(name))
                if any(e.tag.rsplit('}',1)[-1] in ('docVars','documentProtection','vanish','webHidden','specVanish')
                       for e in tree.iter()):
                    raise ValueError('模板含隐藏数据或保护设置，请使用空白表')
            if low.endswith('.rels'):
                relations=ElementTree.fromstring(package.read(name))
                if any(rel.get('TargetMode','').lower()=='external' for rel in relations):
                    raise ValueError('模板含外部引用，请使用独立模板')
    if ext=='xlsx':
        src=load_workbook(BytesIO(raw),read_only=False,keep_links=False)
        if any(s.sheet_state!='visible' for s in src):
            raise ValueError('模板含不可见工作表，请核对后使用')
        _check_book(src)
        for i,sheet in enumerate(src,1):
            for c in sheet._cells.values():
                if c.data_type=='f' or c.comment or c.hyperlink:
                    raise ValueError(f'第 {i} 表 {c.coordinate} 含公式、批注或链接，请提供纯空白版本')
        grids=[list(s.iter_rows(max_row=20,max_col=40,values_only=True)) for s in src]
    elif ext=='docx':
        src=Document(BytesIO(raw))
        _check_doc(src)
        grids=[[[v.text for v in row.cells] for row in t.rows[:20]] for t in src.tables]
    else:
        raise ValueError('模板仅支持 Word 或 Excel')
    choices=[]
    for index,grid in enumerate(grids):
        for pos,row in enumerate(grid):
            row=list(row)
            while row and row[-1] in (None,''):row.pop()
            keys=[key(x) for x in row]
            if 'label' in keys and ('amount' in keys or 'principal' in keys):
                if None in keys or len(set(keys))!=len(keys):
                    bad=next(i for i,k in enumerate(keys,1) if k is None or k in keys[:i-1])
                    raise ValueError(f'第 {index+1} 表第 {pos+1} 行第 {bad} 列未识别或重复，请核对字段')
                choices.append((index,pos,keys))
    if not choices or len(choices)>8 or len({n for n,_,_ in choices})!=len(choices):
        raise ValueError('每个明细表应有一行表头，含产品名称及本金或申报金额')
    if len({frozenset(keys) for _,_,keys in choices})!=len(choices):
        raise ValueError('存在用途相同的明细表，请核对适用范围')
    identified={index for index,_,_ in choices}
    for i,table in enumerate(src.worksheets if ext=='xlsx' else src.tables):
        if i in identified:continue
        if ext=='xlsx':
            present=any(c.value is not None for c in table._cells.values())
        else:
            present=any(cell.text.strip() for row in table.rows for cell in row.cells)
        if present:raise ValueError(f'第 {i+1} 表不是已识别明细表，请核对适用范围')
    return src,choices

def _replacements(text,applicant,total,confirmed):
    if not _blank_body(text):
        raise ValueError('模板正文的申报人或申报总额不是空白项，请改用空白表')
    replacements=[]
    for m in TOTAL.finditer(text):
        replacements.append((*m.span(2),format(total,'.2f') if total is not None else EMPTY))
    for m in APPLICANT.finditer(text):
        if confirmed and not applicant:
            raise ValueError('请核定模板申报人')
        replacements.append((*m.span(2),applicant or EMPTY))
    return sorted(replacements,reverse=True)

def _cover_paragraphs(doc,choices):
    for index,p in enumerate(doc.paragraphs):
        yield index,p
    for index,pos,_ in choices:
        table=doc.tables[index]
        # Walk physical cells once, even for horizontally merged title rows.
        for r,row in enumerate(table.rows[:pos]):
            for c,tc in enumerate(row._tr.tc_lst):
                for n,p in enumerate(_Cell(tc,table).paragraphs):
                    yield (index,r,c,n),p

def _body(doc,choices,applicant,total,confirmed):
    # Work across formatting runs. Only the placeholder may change.
    changed={}
    for index,p in _cover_paragraphs(doc,choices):
        text=p.text
        replacements=_replacements(text,applicant,total,confirmed)
        if not replacements:
            continue
        if ''.join(r.text for r in p.runs)!=text:
            raise ValueError('模板正文包含复杂域，无法安全填入')
        for start,end,replacement in replacements:
            append=start==len(text)
            text=text[:start]+replacement+text[end:]
            offset=0
            inserted=False
            for run in p.runs:
                original=run.text
                stop=offset+len(original)
                if not inserted and (offset<=start<stop or append and start==stop):
                    run.text=original[:start-offset]+replacement+original[end-offset:]
                    inserted=True
                elif start<stop and offset<end:
                    run.text=original[max(end-offset,0):]
                offset=stop
            if not inserted:
                raise ValueError('模板正文空格位置无法确定')
        changed[index]=text
    return changed

def _excel_covers(src,choices,applicant,total,confirmed):
    changed={}
    for i,pos,_ in choices:
        sheet=src.worksheets[i]
        for c in sheet._cells.values():
            if c.row>pos or c.value is None:continue
            if not isinstance(c.value,str):
                raise ValueError(f'第 {i+1} 表 {c.coordinate} 预填内容需核对')
            text=c.value
            for start,end,value in _replacements(text,applicant,total,confirmed):
                text=text[:start]+value+text[end:]
            if text!=c.value:
                c.value=text
                c.data_type='s'
                changed[(i,c.coordinate)]=text
    return changed

def _merged(row,width):
    cells=row._tr.tc_lst
    return (len(cells)!=width or any(c.grid_span!=1 or c.vMerge is not None for c in cells)
            or len({id(c._tc) for c in row.cells})!=width)

def _sums(label,keys,values,word):
    if keys[0] in MONEY:
        raise ValueError('合计标题与金额列重叠，请核对模板')
    totals=[label]
    for i,key_ in enumerate(keys[1:],1):
        if key_ not in MONEY:
            totals.append('')
            continue
        amounts=[r[i] for r in values]
        if EMPTY in amounts:
            totals.append(EMPTY)
            continue
        value=sum((D('0') if re.fullmatch('[-—－ ]+',str(v)) else _money(v) for v in amounts),D('0'))
        totals.append(format(value,'.2f') if word else value)
    return totals

def _write_cell(cell,value):
    # Preserve the original paragraph style and the first run's typography.
    p=cell.paragraphs[0]
    if p.runs:
        p.runs[0].text=value
        for run in p.runs[1:]:run.text=''
    else:p.add_run(value)
    for extra in cell.paragraphs[1:]:
        extra._p.getparent().remove(extra._p)

def _word(doc,index,pos,keys,values):
    table=doc.tables[index]
    rows=list(table.rows)
    footer=None
    for i,row in enumerate(rows[pos:],pos+1):
        where=f'第 {index+1} 表第 {i} 行'
        if _merged(row,len(keys)):
            col=next((j for j,tc in enumerate(row._tr.tc_lst,1) if tc.grid_span!=1 or tc.vMerge is not None),1)
            raise ValueError(where+f'第 {col} 列有合并或缺失单元格，请核对明细区')
        if i==pos+1:continue
        for col,c in enumerate(row.cells,1):
            if c.tables or c._tc.xpath('.//w:drawing|.//w:pict'):
                raise ValueError(where+f'第 {col} 列已有内容，请使用空白表')
            if not c.text.strip():continue
            if i==len(rows) and col==1 and c.text.strip() in SUM_LABELS:
                footer=_sums(c.text.strip(),keys,values,True)
                continue
            raise ValueError(where+f'第 {col} 列已有内容，请使用空白表')
    if footer:
        last=rows.pop()
        for cell,v in zip(last.cells,footer):_write_cell(cell,v)
    anchor=rows[pos]._tr
    for offset,fields in enumerate(values,1):
        if pos+offset<len(rows):
            row=rows[pos+offset]
        else:
            clone=deepcopy(anchor)
            for mark in clone.xpath('./w:trPr/w:tblHeader'):
                mark.getparent().remove(mark)
            anchor.addnext(clone)
            row=_Row(clone,table)
        anchor=row._tr
        for cell,v in zip(row.cells,fields):_write_cell(cell,v)
    # Preprinted blank rows cannot masquerade as claims on re-import.
    for blank in rows[pos+1+len(values):]:
        table._tbl.remove(blank._tr)
    if footer:values.append(footer)

def _excel(src,index,pos,keys,values):
    sheet=src.worksheets[index]
    if sheet.sheet_state!='visible':
        raise ValueError(f'第 {index+1} 表不可见')
    footer=None
    for cell in sheet._cells.values():
        if cell.value is None:continue
        where=f'第 {index+1} 表 {cell.coordinate}'
        if cell.row<pos+1:continue
        if cell.column>len(keys):raise ValueError(where+' 超出表头范围，请核对模板')
        if cell.row==pos+1:continue
        if footer is None and cell.column==1 and str(cell.value).strip() in SUM_LABELS:
            footer=(cell.row,_sums(str(cell.value).strip(),keys,values,False))
            continue
        raise ValueError(where+' 已有内容，请核对预留明细区')
    if footer:
        row,totals=footer
        if pos+1+len(values)>=row:
            raise ValueError(f'第 {index+1} 表第 {row} 行合计区前空行不足，请扩充预留明细区')
    bottom=footer[0] if footer else pos+len(values)+1
    for area in sheet.merged_cells.ranges:
        if area.min_col<=len(keys) and area.min_row<=bottom and area.max_row>=pos+1:
            raise ValueError(f'第 {index+1} 表 {area} 存在合并单元格')
    pending=list(enumerate(values,pos+2))
    if footer:pending.append(footer)
    hidden={c for dim in sheet.column_dimensions.values() if dim.hidden
            for c in range(dim.min or 1,min(dim.max or len(keys),len(keys))+1)}
    for i,fields in pending:
        if sheet.row_dimensions[i].hidden:
            raise ValueError(f'第 {index+1} 表第 {i} 行已隐藏，请核对模板')
        for col,(name,v) in enumerate(zip(keys,fields),1):
            cell=sheet.cell(i,col)
            if col in hidden:
                raise ValueError(f'第 {index+1} 表第 {col} 列已隐藏，请核对模板')
            if footer and i==footer[0] and col==1:continue
            if isinstance(cell,MergedCell) or cell.value is not None:
                raise ValueError(f'第 {index+1} 表 {cell.coordinate} 无法安全写入')
            if not cell.has_style and i>pos+2 and not (footer and i==footer[0]):
                cell._style=copy(sheet.cell(pos+2,col)._style)
            if isinstance(v,D) and len(v.normalize().as_tuple().digits)>15:
                raise ValueError('金额或利率超过 Excel 有效精度，需先复核')
            if v=='':continue
            cell.value=v
            if isinstance(v,str):
                cell.data_type='s'
            elif isinstance(v,date):
                cell.number_format='yyyy-mm-dd'
            elif name=='word_rate':
                cell.number_format='0.00####%'
            elif name in MONEY:
                cell.number_format='#,##0.00'
    return footer

def _readback(raw,ext,tables,body,choices):
    word=ext=='docx'
    result=Document(BytesIO(raw)) if word else load_workbook(BytesIO(raw),keep_links=False)
    if word:
        read={k:p.text for k,p in _cover_paragraphs(result,choices)}
        if any(read.get(i)!=v for i,v in body.items()):
            raise ValueError('模板正文回读不一致')
    if not word and any(result.worksheets[i][cell].value!=v for (i,cell),v in body.items()):
        raise ValueError('工作表表头回读不一致')
    for index,pos,values in tables:
        table=result.tables[index] if word else result.worksheets[index]
        for i,fields in enumerate(values,pos+1):
            if word:
                ok=[c.text for c in table.rows[i].cells]==fields
            else:
                def matches(cell,v):
                    if isinstance(v,date):
                        return isinstance(cell.value,date) and _day(cell.value)==v
                    if isinstance(v,(D,int)):
                        return cell.data_type=='n' and cell.value is not None and D(str(cell.value))==v
                    return cell.data_type!='f' and (cell.value or '')==v
                ok=all(matches(table.cell(i+1,j),v) for j,v in enumerate(fields,1))
            if not ok:
                raise ValueError(f'第 {index+1} 表第 {i+1} 行回读不一致')

def export(raw,ext,lines,*,applicant=None,confirmed=False):
    """The caller validates access, snapshot freshness and the review decision."""
    lines=list(lines)
    if not lines:
        raise ValueError('没有可导出的明细')
    total=_verified_total(lines,confirmed)
    if confirmed and any(r.get('owner') and r['owner']!=applicant for r in lines):
        raise ValueError('表中申报人与复核记录不一致，请分户导出')
    lines=[_populate(r,confirmed) for r in lines]
    try:src,choices=_template(raw,ext)
    except (BadZipFile,ElementTree.ParseError,KeyError,XMLSyntaxError,IndexError,TypeError,AttributeError,OSError,RuntimeError) as e:
        raise ValueError('模板无法打开，请核对文件格式') from e
    word=ext=='docx'
    body=(_body(src,choices,applicant,total,confirmed) if word else
          _excel_covers(src,choices,applicant,total,confirmed))
    tables=[]
    header_sets=[keys for _,_,keys in choices]
    # The paired statement has no sequence column. The intake parser joins
    # the two tables using the leading ordinal in each product cell.
    paired=(word and ['label','amount'] in header_sets and
            ['label','principal','interest','word_rate','period','fee_raw'] in header_sets)
    if paired and confirmed:
        if sum(len(TOTAL.findall(text)) for text in body.values())!=1:
            raise ValueError('两表说明书需核对正文申报总额位置')
        if not applicant or not any(APPLICANT_LABEL.search(text) for text in body.values()):
            raise ValueError('两表说明书需核对正文申报人位置')
    for index,pos,keys in choices:
        values=[]
        for n,row in enumerate(lines,pos+2):
            items=[]
            for j,k in enumerate(keys,1):
                try:items.append(_value(row,k,word,confirmed))
                except ValueError as e:
                    label=next(s for s,f in FIELDS.items() if f==k)
                    raise ValueError(f'第 {index+1} 表第 {n} 行第 {j} 列需核定{label}') from e
            values.append(items)
        if word:
            if paired and 'seq' not in keys:
                for i,(data,record) in enumerate(zip(values,lines),1):
                    label=data[keys.index('label')]
                    if record.get('source')=='转让' and not label.startswith('（受让）'):label='（受让）'+label
                    data[keys.index('label')]=str(i)+'. '+label
            _word(src,index,pos,keys,values)
        else:
            if 'start' in keys and 'interest' in keys:
                for data,record in zip(values,lines):
                    label=data[keys.index('label')]
                    if record.get('source')=='转让' and not label.startswith('（受让）'):
                        data[keys.index('label')]='（受让）'+label
            footer=_excel(src,index,pos,keys,values)
            if footer:tables.append((index,footer[0]-2,[footer[1]]))
        tables.append((index,pos,values))
    buf=BytesIO()
    src.save(buf)
    data=buf.getvalue()
    _readback(data,ext,tables,body,choices)
    return data
