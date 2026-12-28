"""Local extraction. Every candidate is a substring of an immutable fragment."""
import io,json,re,zipfile,subprocess,unicodedata,hashlib
from decimal import Decimal as D,ROUND_HALF_UP
from pathlib import Path
import openpyxl,xlrd,pypdfium2 as pdf
from xml.etree import ElementTree as ET
from scan_local import BASE,recognize
try:
    from support.local_case import WORD,docx_xml,word_text
    from support.archive_classification import classify_document,NAMES
except ModuleNotFoundError as e:
    if e.name!='support':raise
    from local_case import WORD,docx_xml,word_text
    from archive_classification import classify_document,NAMES
from center_model import suggest,MODEL
ENGINE='local-1'
def fragments(data,r,ocr,issues,live=False,scans=None):
    ext=Path(r['filename']).suffix.lower()
    def lines(text,where,mode='正文'):
        for i,x in enumerate(text.splitlines(),1):
            if x.strip():yield [where+f' · 行{i}',x,mode]
    if ext in ('.html','.htm'):
        from case_jobs import webpage
        yield from lines(webpage(data),'网页正文')
    elif ext=='.pdf':
        dest=BASE/'center-ocr'/(r['sha256']+'.json')
        if scans is None and dest.is_file():ocr.update({int(k):v for k,v in json.loads(dest.read_text()).items()})
        with pdf.PdfDocument(data) as doc:
            for i in range(len(doc)):
                page=doc[i]
                txt=page.get_textpage().get_text_bounded()
                page.close()
                mode='正文'
                if scans is not None and i+1 in scans:
                    boxes=scans[i+1]['boxes']
                    if boxes:
                        for j,b in enumerate(boxes,1):
                            yield [f"第{i+1}页 · 行{j} · 框 {b['x']},{b['y']},{b['w']},{b['h']}",b['text'],'OCR']
                        continue
                    issues.append(f'第{i+1}页复读无文字，请核对影像')
                if len(''.join(txt.split()))<12:
                    if live and i+1 not in ocr and i<100:ocr.update(recognize(data,ext,[i+1]))
                    if ocr.get(i+1):txt=ocr[i+1];mode='OCR'
                    else:issues.append(f'第{i+1}页文字不足')
                yield from lines(txt,f'第{i+1}页',mode)
    elif ext in ('.png','.jpg','.jpeg'):
        if scans is not None:
            boxes=scans[1]['boxes']
            if not boxes:issues.append('需人工核对，复读无文字')
            for i,b in enumerate(boxes,1):
                yield [f"图片1 · 行{i} · 框 {b['x']},{b['y']},{b['w']},{b['h']}",b['text'],'OCR']
            return
        if not ocr and live:
            from pp_local import pp
            try:
                rows=pp(data,ext)
                if rows:
                    for i,b in enumerate(rows,1):
                        yield [f"图片1 · 行{i} · 框 {b['x']},{b['y']},{b['w']},{b['h']}",b['text'],'OCR']
                    return
            except Exception:issues.append('PP-OCR 未就绪，回退 Vision')
            ocr.update(recognize(data,ext,[1]))
        yield from lines(ocr.get(1,''),'图片1','OCR')
    elif ext=='.docx':
        body=docx_xml(io.BytesIO(data)).find(WORD+'body')
        for i,p in enumerate(body.findall(WORD+'p'),1):
            yield [f'段落{i}',word_text(p),'正文']
        for t,tbl in enumerate(body.findall(WORD+'tbl'),1):
            for i,tr in enumerate(tbl.findall(WORD+'tr'),1):
                for j,tc in enumerate(tr.findall(WORD+'tc'),1):
                    yield [f'表{t}行{i}列{j}',word_text(tc),'表格']
    elif ext=='.doc':
        raw=subprocess.run(['/usr/bin/textutil','-format','doc','-convert','txt','-stdin','-stdout','-encoding','UTF-8'],input=data,capture_output=True,timeout=25,check=True)
        yield from lines(raw.stdout.decode(),'转换文本')
    elif ext in ('.xls','.xlsx'):
        if ext=='.xlsx':
            wb=openpyxl.load_workbook(io.BytesIO(data),data_only=True,read_only=True,keep_links=False)
            sheets=((s.title,s.values) for s in wb)
            issues.append('读取保存时的单元格值，通用公式未重新执行')
        else:
            wb=xlrd.open_workbook(file_contents=data)
            def value(cell):
                if cell.ctype!=xlrd.XL_CELL_DATE:return cell.value
                # Never guess a date from a number. Fraction-only values are
                # times, and serial 60 in the 1900 calendar is a fictitious day.
                if cell.value<1 or (not wb.datemode and 60<=cell.value<61):return '日期待核'
                try:return xlrd.xldate_as_datetime(cell.value,wb.datemode).isoformat(sep=' ')
                except (OverflowError,ValueError):return '日期待核'
            sheets=((s.name,([value(cell) for cell in s.row(i)] for i in range(s.nrows))) for s in wb.sheets())
        for name,rows in sheets:
            for n,row in enumerate(rows,1):
                if n>100000:raise ValueError('row limit')
                for j,v in enumerate(row,1):
                    if v is not None and str(v).strip():yield [name+'!'+openpyxl.utils.get_column_letter(j)+str(n),str(v),'单元格']
    elif ext=='.pptx':
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for path in z.namelist():
                m=re.fullmatch(r'ppt/slides/slide(\d+).xml',path)
                if m:yield from lines('\n'.join(t.text or '' for t in ET.fromstring(z.read(path)).iter() if t.tag.endswith('}t')),'幻灯片'+m[1])
    elif ext=='.txt':yield from lines(data.decode('utf-8-sig'),'文本')
    elif ext=='.zip':
        with zipfile.ZipFile(io.BytesIO(data)) as z:issues.append(f'压缩包 {len(z.infolist())} 项，需安全解包后逐件核验')
    else:issues.append('格式待转换')

number=r'(?<![\d.,．])(?<!\d，)[-+]?(?:\d{1,3}(?:[,，][ \u00a0\u202f\u3000]*\d{3})+|\d+)(?:[.．]\d+)?(?!\d|[,，.．]\d)'
rx=re.compile(number)
separator=re.compile(r'[,，][ \u00a0\u202f\u3000]*')
def clean_number(raw):
    # Keep the original token intact for document offsets. Never join across cells.
    if rx.fullmatch(raw) is None:raise ValueError('invalid grouping')
    return separator.sub('',raw).translate(str.maketrans('．０１２３４５６７８９','.0123456789'))

label=re.compile('申报债权总额|诉讼费|管理费|违约金|本金|利息|收益|余额|金额|价款|本息|合计|人民币|付款|收款|总额|出资额|注册资本')
# Never turn a damaged number into an apparently plausible leading or trailing amount.
# Validate whole numeric runs before matching individual substrings, including repeated punctuation.
# No tabs or line breaks: never concatenate neighbouring cells.
spaced_run=re.compile(r'(?<![\d.,．])(?<!\d，)[-+]?\d+(?:[ \u00a0\u202f\u3000]*[.,，．][.,，． \u00a0\u202f\u3000]*\d+)+')
damaged_prefix=re.compile(r'(?<!民)人币\s*$')
# A space without a grouping mark may separate columns. Do not infer a join.
ambiguous=re.compile(r'\d[ \u00a0\u202f\u3000]+[.,，．]?\d|\d[.．][ \u00a0\u202f\u3000]+\d|(?:[负−－]|[-+]\s+)\s*(?:人民币|CNY|[￥¥])?\s*\d|元\s*[/／]\s*(?:股|份|单|件|吨|人)|[（(]\s*\d[\d.,，．]*\s*(?:元)?\s*[)）]\s*元')
def scan_warnings(parts):
    for loc,text,mode in parts:
        if mode!='OCR':continue
        invalid=any(not rx.fullmatch(m[0]) for m in spaced_run.finditer(text))
        if invalid or ambiguous.search(text) or re.search(r'\d+(?:[.．]\d+){2,}|(?<!民)人币\s*\d|[,，]\d{3}[.．]\d{3}\s*元',text):
            yield '需人工核对 · '+loc+' 数字分隔或币种识别异常，查阅原页'

def round2(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def extract(parts,mapping,*,flag_foreign_headers=False,held=None):
    for row in _extract(parts,mapping,flag_foreign_headers):
        if held and row[0] in held and row[6] is None:
            yield (*row[:5],None,None,row[7]+[held[row[0]]])
        else:yield row

def _extract(parts,mapping,flag_foreign_headers):
    import page_numbers
    from cloud_table import foreign
    headers={}
    for pos,(where,line,mode) in enumerate(parts):
        if mode=='OCR' and page_numbers.region(where):
            yield page_numbers.reading(pos,where,line)
            continue
        cell=re.fullmatch(r'(表\d+)行(\d+)列(\d+)',where)
        sheet=re.fullmatch(r'(.+![A-Z]+)(\d+)',where)
        group=(cell[1],cell[3]) if cell else (sheet[1],) if sheet else None
        if group and len(line)<30 and label.search(line) and not re.search(r'\d',line):
            headers[group]=line
        head=headers.get(group,'')
        spec=mapping.get(where)
        if spec:
            raw=line.strip()
            if re.fullmatch(r'[-—－\s]+',raw):
                yield (pos,line.index(raw),raw,spec['kind'],'元',None,spec['seq'],spec['checks']+['原文横线，金额未列明'])
                continue
            try:value=round2(D(clean_number(raw)))
            except Exception:raise ValueError('invalid cell')
            if value!=spec['amount']:raise ValueError('source mismatch')
            yield (pos,line.index(raw),raw,spec['kind'],'元',value,spec['seq'],spec['checks'])
            continue
        if mode=='OCR' and ambiguous.search(line):continue
        broken=[(t.start(),t.end()) for t in spaced_run.finditer(line) if not rx.fullmatch(t[0])]
        damaged=iter(broken)
        span=next(damaged,None)
        for m in rx.finditer(line):
            while span and span[1]<=m.start():span=next(damaged,None)
            if span and span[0]<m.end():continue
            left=line[max(0,m.start()-28):m.start()]
            right=line[m.end():m.end()+12]
            unit=re.match(r'\s*(亿元|万元|元|万|亿)',right)
            prefix=re.search(r'(人民币|CNY|￥|¥)\s*$',left)
            hint=list(label.finditer(left))
            column=bool(head and m[0]==line)
            if column:
                hint=list(label.finditer(head))
                if not unit:unit=re.search(r'(亿元|万元|元)',head)
                if not flag_foreign_headers and foreign(head):continue
            isolated=mode=='OCR' and m[0]==line and re.fullmatch(r'[-+]?[0-9,]{1,15}\.\d{2}',separator.sub(',',line))
            if not (column or isolated or unit or prefix or (hint and re.fullmatch(r'[\s:：￥¥（）()元万元亿]*',left[hint[-1].end():]))):continue
            if re.match(r'\s*(?:[%％年月日号份次天期]|股|美元|港元|日元|欧元|克|件|人次)',right) or re.search(r'美元|港币|港元|USD|HKD',left):continue
            if (mode=='OCR' or flag_foreign_headers) and re.match(r'\s*[万亿](?:股|份|美元|港元|日元|欧元|克|件|人次)',right):continue
            if mode=='OCR' and (foreign(left) or foreign(right[:4])):continue
            digits=clean_number(m[0])
            if len(digits.split('.')[0])>16:continue
            typ=hint[-1][0] if hint else '金额待定'
            u=unit[1] if unit else ('元' if prefix else '未明')
            checks=[]
            if column:checks.append('核对表头 · '+head)
            if isolated:checks.append('独立数字，核对币种和对应栏目')
            if u in ('万','亿','未明'):checks.append('币种或单位待核')
            if mode=='OCR':checks.append('对照扫描原件')
            if typ=='金额待定':checks.append('性质待核')
            if mode=='OCR' and damaged_prefix.search(left):
                yield (pos,m.start(),m[0],typ,u,None,None,checks+['币种文字残缺，金额可能漏位，核对原页'])
                continue
            if mode=='OCR' and u=='元' and re.search('[,，]',m[0]) and re.search(r'[.．]\d{3}$',m[0]):
                yield (pos,m.start(),m[0],typ,u,None,None,checks+['千分位与小数分隔符存疑，核对原页后填写'])
                continue
            v=D(digits)*{'万元':10000,'亿元':100000000}.get(u,1)
            if round2(v)!=v:checks.append('已四舍五入至分')
            yield (pos,m.start(),m[0],typ,u,None if u in ('未明','万','亿') else round2(v),None,checks)
