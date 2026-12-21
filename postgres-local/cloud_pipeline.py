"""Bounded, local analysis of a single authenticated object. No path used for file IO."""
import csv,io,re,hashlib,json,unicodedata,zipfile
from pathlib import Path
from decimal import Decimal
from werkzeug.exceptions import HTTPException
from archive_api import validate as file_ok
from center_parse import fragments,extract,classify_document,NAMES
from govern import document_use,amount_use
import pp_intake,relate,semantic,cloud_table

VERSION='cloud-4'
MAX_PARTS=100000
MAX_TEXT=4000000
MAX_AMOUNTS=10000
from deployment import SETTINGS, exclusion
LOCAL_ONLY=re.compile(r'试用|演练|测试|样例|模拟|合成件|培训|示范件|ZR[-_ ]?QA|SYNTHETIC|FIXTURE|SAMPLE|DEMO|TEST[\W_\d]',re.I)
FORMAL=re.compile(r'中融(?:国际)?信托|中融.{0,24}信托计划')
def clean(s):
    return unicodedata.normalize('NFKC',s).replace('\x00','').strip()
def reason(s):raise NeedsReview(s)
class NeedsReview(Exception):pass
def cells(data):
    try:text=data.decode('utf-8-sig')
    except UnicodeDecodeError:text=data.decode('gb18030')
    if '\0' in text:reason('CSV 含不可识别字符')
    for i,row in enumerate(csv.reader(io.StringIO(text,newline=''),strict=True),1):
        if i>100000 or len(row)>1024:reason('CSV 行列超过容量')
        for j,cell in enumerate(row,1):
            if cell.strip():yield [f'表1行{i}列{j}',cell,'表格']

def parse(row,data,bills,excluded=False):
    if row['bytes']!=len(data) or hashlib.sha256(data).hexdigest()!=row['sha']:raise ValueError('version')
    name=Path(row['path']).name
    ext=Path(name).suffix.lower()
    try:
        if ext!='.csv':file_ok(name,data)
        elif len(name.encode())>240 or not name.isprintable():reason('CSV 文件名不符合要求')
    except HTTPException as error:
        reason(error.description if re.search('[一-龥]',error.description) else '文件内容与格式不一致')
    if ext=='.zip':reason('压缩包需核查后将每份案卷分别上传')
    if ext=='.csv' and not 0<len(data)<=52428800:reason('CSV 为空或大于 50 MiB')
    if ext in ('.docx','.xlsx','.pptx'):
        with zipfile.ZipFile(io.BytesIO(data)) as doc:
            if any(b'<!DOCTYPE' in doc.read(k).upper() for k in doc.namelist() if k.lower().endswith(('.xml','.rels'))):
                reason('文档包含外部声明，需核查')
    if ext=='.pdf':
        import pypdfium2 as pdf
        with pdf.PdfDocument(data) as doc:
            if len(doc)>500:reason('超过 500 页，请分卷后上传')
    scans=pp_intake.infer(data,ext)
    issues=[]
    chunks=cells(data) if ext=='.csv' else fragments(data,dict(filename=name,sha256=row['sha']),{},issues,False,scans)
    parts=[];length=0
    for loc,text,mode in chunks:
        s=text.replace('\x00','').strip()
        if not s:continue
        length+=len(s)
        if length>MAX_TEXT or len(parts)>=MAX_PARTS or len(s)>131072:reason('文字超过单件容量，请分卷后上传')
        parts.append([loc,s,mode])
    from page_numbers import prepare
    parts,issues,held=prepare(parts,scans,issues)
    if len(parts)>MAX_PARTS:reason("文字超过单件容量，请分卷后上传")
    if not parts:reason('未识别到文字，请核对原件清晰度或文件格式')
    sample='\n'.join(p[1] for p in parts[:150])[:12000]
    hint=classify_document('解析稿.txt',sample.encode('utf-8'))
    code=hint.get('code')
    role=document_use(sample)
    names,match=relate.matcher(bills)
    pathnames=names(row['path'])
    header=sorted({n for x in parts[:24] if x[2] not in ('单元格','表格') for n in names(x[1][:1800])})
    tables=cloud_table.index(parts,names)
    amount_rows=[]
    safe_forms=FORMAL.search(clean(sample)) or bool(header)
    suppressed=excluded or not SETTINGS or exclusion() in clean(row['path']) or any(exclusion() in clean(p[1]) for p in parts) or LOCAL_ONLY.search(clean(row['path'])) or any(LOCAL_ONLY.search(clean(p[1])) for p in parts)
    for j,start,raw,kind,unit,amount,_,checks in extract(parts,{},flag_foreign_headers=True,held=held):
        if len(amount_rows)>=MAX_AMOUNTS:reason('金额候选过多，请分卷后上传')
        loc,text,mode=parts[j]
        if text[start:start+len(raw)]!=raw:raise ValueError('anchor')
        if amount is not None and not amount.is_finite():raise ValueError('amount')
        evidence,index=cloud_table.projected(parts,dict(pos=j,checks=checks))
        labels,currency_risk=tables.get(j,([],False))
        if evidence is parts:
            d=match(parts,row['path'],j,start,raw,kind,amount,header,pathnames)
        else:
            # Restrict product recognition to this row, with no path or document fallback.
            restricted=[['产品',' '.join(labels),'表格']]+evidence
            d=match(restricted,'',2,start,raw,kind,amount,[],[])
            if not labels:checks.append('本行未识别到申报产品')
            currency_risk=currency_risk or cloud_table.foreign(evidence[0][1])
        # Keep exact numerical matches as clues. A conflicting field is never an affirmative link.
        left=(''.join(x[1] for x in evidence[max(0,index-3):index])+text[:start])[-50:]
        right=(text[start+len(raw):]+''.join(x[1] for x in evidence[index+1:index+4]))[:55]
        usage=amount_use(role,left,right)
        if d['plans'] and d['basis']!='目录':safe_forms=True
        fields={'本金':'本金','费用':'费用','利息':'利息','申报':'申报','诉讼费':'费用','申报债权总额':'申报'}
        field=fields.get(kind,fields.get(d['tag']))
        matches=[x for x in d['same'] if int(x.split()[0][1:]) in d['lines']]
        target=[x for x in matches if x.endswith(' '+field)] if field else matches
        if d['status']=='产品及金额相符' and d['basis']=='目录':
            d['status']='多个可能或仅目录'
        if target and d['status'] in ('多个可能或仅目录','产品及金额相符'):
            d['lines']=sorted({int(x.split()[0][1:]) for x in target})
            if len(d['lines'])==1 and d['basis']!='目录' and field:
                d['status']='产品及金额相符'
        if matches and field and not target:
            checks.append('相同数值的申报字段与原文性质不一致')
            d.update(status='产品与金额不一致',lines=[])
        if d['status'] in ('背景或条款','多产品待辨','缺单位或金额'):d['lines']=[]
        if d['status']=='产品及金额相符' and not field:
            checks.append('金额性质需核验')
        if currency_risk or cloud_table.foreign(text[max(0,start-18):start+len(raw)+12]):
            checks.append('币种待复核')
            d.update(status='缺单位或金额',lines=[],same=[]);amount=None;unit='币种待核'
        direction=('收款' if re.search('已收|收款金额|实收|收到|入账|贷方|到账',left[-16:])
                   else '付款' if re.search('已付|支付|付款金额|实付|汇出|借方|转出',left[-16:]) else '待核')
        if direction=='收款' and re.search('已付|付款金额|转出|借方',left[-16:]):direction='待核'
        v=semantic.validate(semantic.profile(d,evidence,index,start,raw,amount,role,usage,[]))
        fingerprint=semantic.sha(semantic.dump([row['sha'],j,start,raw,kind,unit,format(amount,'f') if amount is not None else None]))
        amount_rows.append(dict(pos=j,offset=start,raw=raw,kind=kind,unit=unit,amount=str(amount) if amount is not None else None,
          checks=checks,where=loc,mode=mode,role=v[0],usage=usage,direction=direction,match=d,fp=fingerprint))
    if not code:issues.append('文种需要人工确认')
    if any(not p['boxes'] for p in scans.values()):issues.append('有扫描页没有识别出文字')
    if not amount_rows:issues.append('未提取到金额，请核对是否需要补录')
    if suppressed or not safe_forms:
        policy='本地处理'
    elif amount_rows:policy='等待脱敏判读'
    else:policy='无金额'
    summary=dict(engine=VERSION,ocr='PP-OCRv6' if scans else '',ocrPages=len(scans),category=NAMES.get(code) or (role if role!='文种待核' else '待确认'),
        code=code,suggestions=[NAMES[k] for k in hint.get('candidates',[]) if k in NAMES],count=len(amount_rows),fragments=len(parts),issues=issues[:30],
        policy=policy,recognized=bool(safe_forms),linked=sum(1 for a in amount_rows if a['match']['lines']),
        reviewed=0,possible=sorted(set(n for a in amount_rows for n in a['match']['lines'])))
    result=dict(amounts=amount_rows,parts=parts,pages={str(k):p for k,p in scans.items()})
    if len(semantic.dump(result).encode())>48*1024**2:reason('识别结果超出单卷容量，请分卷后上传')
    return summary,result

def features(result,a,other=()):
    evidence,index=cloud_table.projected(result['parts'],a)
    return semantic.validate(semantic.profile(a['match'],evidence,index,a['offset'],a['raw'],
        Decimal(a['amount']) if a['amount'] is not None else None,a['role'],a['usage'],other))
