"""Claim reconciliation. Original records are immutable. All amounts in CNY."""
import re,json,hashlib,io,uuid,datetime as dt,zipfile
from decimal import Decimal as D,ROUND_HALF_UP
from pathlib import Path
from collections import defaultdict
from flask import g,abort,send_file
from psycopg.types.json import Jsonb
import openpyxl
try:
    from support.local_case import WORD,word_text,docx_xml,claim_summary
    from support.archive_classification import NAMES,classify_document
except ModuleNotFoundError as e:
    if e.name!='support':raise
    from local_case import WORD,word_text,docx_xml,claim_summary
    from archive_classification import NAMES,classify_document
from scan_local import recognize

def sha(b):return hashlib.sha256(b).hexdigest()
def canon(x):return json.dumps(x,sort_keys=True,default=str,ensure_ascii=False).encode()
def cents(x):return D(str(x)).quantize(D('.01'),rounding=ROUND_HALF_UP)
def calc(principal,rate,start,end,base):
    return cents(principal*rate*(end-start).days/base)
def product_key(label):
    return re.sub(r'(?<!\d)0+(?=\d+号)', '',re.sub(r'[_\s]', '',label))

def statement(xml,key):
    # Locate the two roles by their headers. Ambiguous templates require review.
    from copy import deepcopy
    ordered=deepcopy(xml)
    body=ordered.find(WORD+'body')
    # Normalise only a private parse copy. Formatting runs in Word often
    # separate the colon, the currency and the amount. Do not alter the file.
    heading=re.compile(r'申报债权总额\s*[：:]?\s*(?:人民币)?\s*((?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d{1,2})?)\s*元')
    count=0
    for p in body.findall(WORD+'p'):
        text=word_text(p)
        normalized,n=heading.subn(lambda m:'申报债权总额 '+m[1].replace('，',',')+' 元',text)
        if not n:continue
        count+=n
        cells=list(p.iter(WORD+'t'))
        cells[0].text=normalized
        for cell in cells[1:]:cell.text=''
    if count!=1:raise ValueError('申报总额缺失或不唯一')
    tables=body.findall(WORD+'tbl')
    def pick(headers):
        hits=[t for t in tables if [word_text(c) for c in t.find(WORD+'tr').findall(WORD+'tc')][:len(headers)]==headers]
        if len(hits)!=1:raise ValueError('说明书表头不唯一')
        return hits[0]
    first=pick(['信托产品名称','债权金额（元）'])
    second=pick(['信托产品名称','本金（元）','利息（元）','利率','起算时点','诉讼费'])
    for t in tables:body.remove(t)
    body.extend([first,second])
    totals={}
    for table,fields in [(first,[(1,'tableTotal')]),(second,[(1,'principal'),(2,'interest'),(5,'costs')])]:
        last=table.findall(WORD+'tr')[-1]
        cells=[word_text(c) for c in last.findall(WORD+'tc')]
        if cells and cells[0] in ('合计','总计','合计（元）','总计（元）'):
            for col,field in fields:
                if col>=len(cells) or not re.fullmatch(r'(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d{1,2})?',cells[col]):
                    raise ValueError('合计行金额格式待核')
                totals[field]=D(cells[col].replace(',','').replace('，',''))
            table.remove(last)
    doc=claim_summary(ordered,str(key))
    if any(D(doc[k])!=v for k,v in totals.items()):raise ValueError('合计行与逐笔明细不符')
    word={w['sequence']:w for w in doc['items']}
    for tr in second.findall(WORD+'tr')[1:]:
        cols=[word_text(c) for c in tr.findall(WORD+'tc')]
        w=word[int(cols[0].split('.')[0])]
        if product_key(cols[0].split('.',1)[1])!=product_key(w['name']):raise ValueError('两表产品不一致')
        w.update(rate=D(cols[3].strip('%'))/100,period=cols[4],feeRaw=cols[5])
    return doc,word

def ledger_sheet(book):
    hits=[]
    for sheet in book:
        head=[c.value for c in sheet[1][:10]]
        if len(head)==10 and head[:3]==['序号','产品名称','认购金额/元'] and head[4:7]==['年化收益率','起息日','合同到期'] and '利息' in str(head[9]):
            hits.append(sheet)
    if len(hits)!=1:raise ValueError('计息底稿缺失或不唯一')
    return hits[0]

def sheet_basis(sheet,n):
    # Legacy sheets without an explicit basis keep the documented trial convention.
    cols=[c.column for c in sheet[1] if str(c.value).strip() in ('年基数','计息年基数','计息基数','年计息天数')]
    if not cols:return 365
    if len(cols)!=1:raise ValueError('年基数列不唯一')
    value=str(sheet.cell(n,cols[0]).value).strip().removesuffix('天')
    if value not in ('360','365','366'):raise ValueError('底稿年基数待核')
    return int(value)

def template_row(line):
    row=dict(line,basis=None)
    calculations=line.get('checks') or []
    if calculations and not set(line.get('flags',())) & {
            '底稿不一致','入库参数差异','说明书与底稿起息日不同','利率或期间差异','底稿计算差异'}:
        c=calculations[0]
        row.update(basis=c['base'],start=c['start'],until=c['end'],days=c['days'],maturity=c['maturity'])
    return row

def consistent_calculations(checks,files):
    return (bool(files) and len(checks)==len(files) and {x['file'] for x in checks}==set(files)
        and len({tuple(x[k] for k in ('interest','days','rate','principal','start','end','base','maturity')) for x in checks})==1)

def current_workbooks(rows, line_ids):
    """Preserve the set of expected documents even while a new edition has no calculation.

    A hidden version is evidence of a gap, never a source of amounts or titles.
    A document may have many old editions but exactly one active calculated one.
    """
    expected=set()
    active=defaultdict(set)
    refs=[]
    missing=False
    for r in rows("""select c.*,d.id workbook,d.title,
            exists(select from version n where n.project_id=c.project_id and n.prior=c.file) newer
            from calculation c left join version v on (v.project_id,v.id)=(c.project_id,c.file)
            left join document d on (d.project_id,d.id)=(v.project_id,v.doc)
            order by c.file,c.id"""):
        if r['claim_line'] not in line_ids:continue
        book=r['workbook']
        if book is None:
            missing=True
            continue
        expected.add(book)
        if not r['newer']:
            active[book].add(r['file'])
            refs.append(r)
    return refs,missing or any(len(active[b])!=1 for b in expected)

def read_sources(content,lines,books):
    if len({l['file'] for l in lines})!=1:abort(409,'请选择唯一说明书版本')
    k=lines[0]['file']
    meta,f=content(k)
    try:
        with f:doc,word=statement(docx_xml(f),k)
        sheets={}
        for k in sorted(books,key=str):
            _,f=content(k)
            with f:sheets[k]=ledger_sheet(openpyxl.load_workbook(io.BytesIO(f.read()),data_only=True))
    except (ValueError,ArithmeticError,KeyError,IndexError,AttributeError):
        abort(409,'表头或明细无法唯一匹配，请核对版本')
    return doc,word,sheets

def evaluate(rows,content,project=None):
    lines=rows("""select l.id,l.seq,l.label,l.origin,l.amount,l.principal,l.interest,l.fee,l.fee_raw,l.row1,l.row2,
        s.file,s.declared,s.id sheet_id from line l join sheet s on l.sheet_id=s.id where l.origin<>'原件复核' order by l.seq""")
    if not lines:abort(409,'没有申报明细')
    refs,missing_book=current_workbooks(rows,{l['id'] for l in lines})
    doc,word,sheets=read_sources(content,lines,{r['file'] for r in refs})
    if len(word)!=len(lines):abort(409,'说明书与明细笔数不符')
    evidence=defaultdict(list)
    for e in rows("""select r.dst,c.purpose,a.file,a.locator,v.edition,v.sha256,d.title,
        exists(select 1 from version where prior=v.id) newer from relation r join citation c on c.id=r.src
        join anchor a on a.id=c.anchor_id join version v on v.id=a.file join document d on d.id=v.doc order by c.id"""):
        evidence[e.pop('dst')].append(e)
    lots=rows("""select m.claim_line,m.portion,m.status mapping,b.id lot,b.price,c.number,c.file,c.status,
        p.id payment,p.amount,p.memo,mr.status matching,pos.id position
        from mapping m join lot b on b.id=m.lot_id join contract c on c.id=b.agreement
        left join match_record mr on mr.lot_id=b.id left join payment p on p.id=mr.tx
        left join position pos on pos.lot_id=b.id order by m.id,p.id,pos.id""")
    issues=rows("""select e.id,e.kind,e.observed,e.expected,e.delta,r.dst from exception e left join relation r on r.src=e.id order by e.kind""")
    hist=defaultdict(list)
    for step in rows("""select subject,rev,actor,state,reason,details,facts,to_char(created,'YYYY-MM-DD HH24:MI:SS') at from desk.claim_step order by rev desc"""):
        hist[step.pop('subject')].append(step)
    def finish(r):
        r['facts']=sha(canon(r))
        h=r['history']=hist[r['id']]
        r['rev']=h[0]['rev'] if h else 0
        r['state']=('需重核' if h[0]['facts']!=r['facts'] else h[0]['state']) if h else '待经办'
    for issue in issues:
        issue['evidence']=evidence[issue['id']]+evidence[issue['dst']]
        for c in refs:
            if c['id']==issue['dst']:
                issue['evidence'].append(dict(file=c['file'],title=c['title'],locator=c['cell'],purpose='计算来源',newer=c['newer']))
        if issue['dst']==lines[0]['sheet_id']:
            issue['evidence'].append(dict(file=lines[0]['file'],title='申报金额说明书',locator='正文与表一',purpose='正文总额'))
        finish(issue)
    if project:
        import live_evidence
        _,linked=live_evidence.project(rows,project,lines)
    for l in lines:
        i=l['seq'];w=word[i];k=l['id']
        start_doc,end_doc=[dt.date(*map(int,d.split('.'))) for d in w['period'].split('-')]
        bases={c['base'] for c in refs if c['claim_line']==k}
        base=next(iter(bases)) if len(bases)==1 else 365
        l.update(period=w['period'],word_rate=w['rate'],word_days=(end_doc-start_doc).days,
                 alternative=calc(l['principal'],w['rate'],start_doc,end_doc,base))
        l['alternative_gap']=l['alternative']-l['interest']
        checks=l['checks']=[]
        flags=l['flags']=[]
        l['evidence']=[e for e in evidence[k] if not (e['newer'] and e['purpose']=='计息来源')]
        l['lots']=[v for v in lots if v['claim_line']==k]
        relevant={k}
        if (w['name']!=l['label'] or D(w['principal'])!=l['principal'] or D(w['amount'])!=l['amount']
            or D(w['interest'])!=l['interest'] or D(w['costs'])!=(l['fee'] or 0) or D(doc['amount'])!=l['declared']):
            abort(409,'申报原文与导入值不符，请核对来源')
        for c in refs:
            if c['claim_line']!=k:continue
            relevant.add(c['id'])
            n=int(re.search(r'(?:^|!)A(\d+)',c['cell'])[1])
            try:
                if sheet_basis(sheets[c['file']],n)!=c['base']:flags.append('入库参数差异')
            except ValueError:flags.append('入库参数差异')
            values=[x.value for x in sheets[c['file']][n]]
            seq,label,principal,_,rate,start,maturity,end,days,raw=values[:10]
            start,end=start.date(),end.date()
            rate=D(str(rate));principal=cents(principal)
            interest=calc(principal,rate,start,end,c['base'])
            if seq!=i:flags.append('底稿缺序号' if seq is None else '序号不一致')
            if product_key(label or '')!=product_key(l['label']):flags.append('产品名差异')
            if principal!=l['principal']:flags.append('本金差异')
            if (days,rate,start,end,seq,maturity.date())!=(c['days'],c['rate'],c['start'],c['cutoff'],c['source_seq'],c['maturity']):flags.append('入库参数差异')
            if days!=(end-start).days or interest!=cents(raw) or interest!=c['rounded']:flags.append('底稿计算差异')
            if rate!=w['rate'] or w['period']!=f'{start.year}.{start.month}.{start.day}-{end.year}.{end.month}.{end.day}':flags.append('说明书与底稿起息日不同' if start_doc!=start else '利率或期间差异')
            checks.append(dict(file=c['file'],title=c['title'],cell=c['cell'],seq=seq,principal=principal,
                rate=rate,start=str(start),end=str(end),maturity=str(maturity.date()),days=(end-start).days,base=c['base'],
                cached=cents(raw),interest=interest,delta=interest-l['interest']))
        if missing_book:flags.append('底稿版本待核')
        if missing_book or not checks or len(checks)!=len(sheets):flags.append('底稿数量异常')
        same=not missing_book and consistent_calculations(checks,sheets)
        l['recalc']=checks[0]['interest'] if same else None
        if not same:flags.append('底稿不一致')
        if same and l['recalc']!=l['interest']:flags.append('分项利息差异')
        l['delta']=l['recalc']-l['interest'] if same else None
        l['line_gap']=l['amount']-l['principal']-l['interest']-(l['fee'] or 0)
        if l['line_gap']:flags.append('分项合计差异')
        l['fee_check']='原文横线' if l['fee'] is None else '待核诉讼费凭证'
        if w['feeRaw']!=l['fee_raw']:flags.append('费用原文格式差异')
        l['basis']='底稿相符' if same and all(x['principal']==l['principal'] for x in checks) else '本金待核'
        for lot in l['lots']:
            for obj in ('lot','payment','position'):
                relevant.add(lot[obj])
                l['evidence'].extend(evidence[lot[obj]])
            if lot['price']!=lot['portion'] or lot['portion']!=l['principal']:flags.append('批次本金待核')
            if lot['matching']=='conflict':flags.append('付款用途冲突')
        l['issues']=[x['kind'] for x in issues if x['dst'] in relevant]
        required=['合同','付款','份额']+(['受让'] if l['origin']=='受让' else [])+(['费用'] if l['fee'] is not None else [])
        covered={q for q in required if any(e['purpose'].startswith('【'+q+'】') for e in evidence[k] if e['file']!=l['file'])}
        for lot in l['lots']:
            if lot['file']:covered.add('合同')
            if evidence[lot['payment']]:covered.add('付款')
            if evidence[lot['position']]:covered.add('份额')
        if '费用' in covered:l['fee_check']='已关联待核'
        l['missing']=[q for q in required if q not in covered]
        if not any(e['file']==l['file'] for e in evidence[k]):l['missing'].append('说明书')
        if any(e['newer'] and e['purpose']!='计息来源' for e in l['evidence']):flags.append('引用有新版')
        if any(x['mapping']=='candidate' for x in l['lots']):flags.append('申报与批次为候选关联')
        l['flags']=list(dict.fromkeys(flags))
        l['issue_states']=[(x['kind'],x['state'],x['rev']) for x in issues if x['dst'] in relevant]
        if project:live_evidence.annotate(linked,[l])
        finish(l)
    totals={key:sum((r[key] or D('0')) for r in lines) for key in ('principal','interest','amount','fee','line_gap','alternative')}
    totals['recalc']=sum(l['recalc'] for l in lines) if all(l['recalc'] is not None for l in lines) else None
    # Keep the derived figure separate from the original and from review stamps.
    for l in lines:
        usable=l['recalc'] is not None and not set(l['flags']).intersection({
            '引用有新版','入库参数差异','本金差异','产品名差异','底稿计算差异','补充材料金额待核'})
        l['calculated']=l['principal']+l['recalc']+(l['fee'] or 0) if usable else None
    totals['calculated']=sum(l['calculated'] for l in lines) if all(l['calculated'] is not None for l in lines) else None
    totals['transfer_gap']=sum(r['recalc']-r['alternative'] for r in lines if r['origin']=='受让' and r['recalc'] is not None)
    totals.update(declared=lines[0]['declared'],gap=lines[0]['declared']-totals['amount'],components=totals['amount']-totals['line_gap'])
    return dict(lines=lines,issues=issues,totals=totals)

def snapshot(data):
    for x in data['lines']+data['issues']:x['stamp']=sha(canon([x['facts'],x['rev']]))
    data['stamp']=sha(canon(data))
    return data

def ocr_values(text):
    return Jsonb(classify_document('识别稿.txt',text.encode()))

def install_claims(app,one,rows,guard,field,audit,content):
    def lock():
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
    def compute():return snapshot(evaluate(rows,content,g.p if g.user['level'] in ('admin','operator','lawyer') else None))
    @app.get('/api/checks')
    def checks():
        from trace_data import trace_index
        if not one("select 1 from zr.line where origin<>'原件复核' limit 1"):
            return dict(lines=[],issues=[],totals={})
        data=compute()
        supported=trace_index(rows)
        # Navigation is outside the immutable claim snapshot used for review and export.
        for line in data['lines']:
            line['traceable']=line['id'] in supported
        return data
    @app.post('/api/checks/<uuid:k>')
    def decide(k):
        guard('operator','admin','lawyer')
        lock()
        data=compute()
        item=next((r for r in data['lines']+data['issues'] if r['id']==k),None)
        if not item:abort(404)
        if field('stamp')!=item['stamp']:abort(409)
        state=field('state')
        if state=='送审':
            guard('admin','operator')
            if item['state']=='送审':abort(409)
            details={'action':field('action',80)}
            if details['action'] not in ['保留原值','建议调整','补证后再核']:abort(400)
            if details['action']=='建议调整':details['proposal']=field('proposal',500)
            if 'seq' in item:
                for key in ['principal','interest','fee','proof']:
                    details[key]=field(key,500)
        else:
            guard('lawyer')
            if state not in ['通过','退回','保留意见'] or item['state']!='送审':abort(409)
            last=item['history'][0]
            if last['actor']==g.name:abort(403)
            details=last['details']
            if state=='通过' and (item.get('missing') or details['action']=='补证后再核'):abort(409,'存在缺件或需补证，请退回或保留意见')
        if state=='通过':
            if any(f in item.get('flags',[]) for f in ['引用有新版','底稿有新版','底稿不一致','入库参数差异','补充材料金额待核']) or any(e.get('newer') for e in item['evidence']):
                abort(409,'存在版本或底稿冲突，请先核对')
            if any(status!='通过' for _,status,_ in item.get('issue_states',[])):abort(409,'请先处理关联差异')
            for file in {e['file'] for e in item['evidence']}|{lot['file'] for lot in item.get('lots',[])}:
                _,f=content(file)
                f.close()
        reason=field('reason',2000)
        g.c.execute("""insert into desk.claim_step(project_id,subject,rev,state,actor,reason,facts,details)
            values(%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,k,item['rev']+1,state,g.name,reason,item['facts'],Jsonb(details)))
        if state=='通过' and re.fullmatch('zr_project_[a-f0-9]{12}',g.c.info.dbname):
            current=compute()
            if current['lines'] and all(x['state']=='通过' for x in current['lines']+current['issues']):
                prev=one('select rev,phase,actor,stage from desk.project_progress order by rev desc limit 1')
                if prev and prev['phase']=='s3' and prev['actor']=='system_auto':
                    g.c.execute("""insert into desk.project_progress(project_id,rev,phase,stage,note,actor)
                      values(%s,%s,'s4',%s,'全部申报明细及差异已复核，待交付。递交情况以凭证为准。',%s)
                      on conflict do nothing""",(g.p,prev['rev']+1,prev['stage'],g.name))
        audit('申报核对 '+state,str(k))
        return dict(ok=True)

    @app.get('/api/files/<uuid:k>/ocr')
    def ocr_history(k):
        guard('admin','operator','lawyer')
        return dict(pages=rows('select page,text_content,suggestion from desk.ocr_page where file=%s order by page',(k,)),names=NAMES)
    @app.post('/api/files/<uuid:k>/ocr')
    def ocr(k):
        guard('admin','operator')
        page=g.body.get('page')
        if type(page)!=int or not 1<=page<=5000:abort(400)
        r,f=content(k)
        with f:
            ext=Path(r['filename']).suffix.lower()
            if ext not in ('.pdf','.jpg','.png','.jpeg') or (ext!='.pdf' and page!=1):abort(400,'仅支持 PDF 页或单张图片')
            if one('select 1 from desk.ocr_page where file=%s and page=%s',(k,page)):return ocr_history(k)
            if r['size_bytes']>50*1024**2:
                if ext!='.pdf' or not isinstance(f.name,str):abort(422,'请上传较小图片')
                import pypdfium2 as pdf
                from case_jobs import slice_pdf
                from trace_data import PDF_LOCK
                with PDF_LOCK,pdf.PdfDocument(Path(f.name)) as doc:
                    if page>len(doc):abort(400)
                    image=slice_pdf(doc,page-1,page)
                text=recognize(image,ext,[1]).get(1)
            else:text=recognize(f.read(),ext,[page]).get(page)
        if not text:abort(422,'未读到可靠文字，请核对页码、扫描质量或本机识别引擎')
        g.c.execute("""insert into desk.ocr_page(project_id,file,page,text_content,suggestion)
        values(%s,%s,%s,%s,%s) on conflict do nothing""",(g.p,k,page,text,ocr_values(text)))
        audit('本机 OCR 第%d页'%page,str(k))
        return ocr_history(k)

    @app.get('/api/claim-templates')
    def templates():
        guard('admin','operator','lawyer')
        return dict(items=rows('''select v.id,l.filename from zr.version v join zr.location l on l.file=v.id
            where v.project_id=%s and v.size_bytes<=5242880 and (l.filename like '%%模板%%' or l.filename like '%%样表%%')
            and lower(l.filename)~'[.](xlsx|docx)$' and not exists(select from zr.version n where n.prior=v.id)
            order by l.filename,v.id''',(g.p,)))

    @app.get('/api/packages')
    def packages():
        guard('admin','operator','lawyer')
        return dict(items=rows("select id,actor,digest,to_char(created,'YYYY-MM-DD HH24:MI:SS') at from desk.package order by created desc"))
    def send(body):
        return send_file(io.BytesIO(body),as_attachment=True,download_name='申报核对材料-内部草稿.zip',mimetype='application/zip')
    @app.post('/api/packages')
    def generate():
        guard('admin','operator','lawyer')
        lock()
        data=compute()
        if field('stamp')!=data['stamp']:abort(409)
        if any(set(l['flags']) & {'引用有新版','底稿不一致','入库参数差异'} for l in data['lines']):
            abort(409,'申报来源已换版或底稿不一致，请重新核对后生成')
        from claim_docs import build
        fmeta,fp=content(data['lines'][0]['file'])
        with fp:template=fp.read()
        try:body=build(data,template)
        except (ValueError,IndexError,KeyError):abort(409,'说明书模板不适用，请核实表头')

        if g.body.get('template'):
            from form_export import export
            tid=field('template')
            choice=next((r for r in templates()['items'] if str(r['id'])==tid),None)
            if not choice:abort(409,'模板已变更或不可访问')
            meta,f=content(choice['id'])
            ext=choice['filename'].lower().split('.')[-1]
            with f:raw=f.read()
            try:extra=export(raw,ext,[template_row(l) for l in data['lines']])
            except ValueError as exc:abort(409,str(exc))
            except Exception:abort(409,'无法读取模板，请检查表格格式')
            out=io.BytesIO(body)
            with zipfile.ZipFile(out,'a',compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr('05-按模板列生成-未递交.'+ext,extra)
                z.writestr('模板来源.json',canon(dict(file=tid,sha256=meta['sha256'])))
            body=out.getvalue()
        ident=one('insert into desk.package(project_id,actor,digest,source_digest,body) values(%s,%s,%s,%s,%s) returning id',
            (g.p,g.name,sha(body),data['stamp'],body))
        audit('生成申报草稿',str(ident['id']))
        return send(body)
    @app.get('/api/packages/<uuid:k>')
    def download_package(k):
        guard('admin','operator','lawyer')
        row=one('select body,digest from desk.package where id=%s',(k,))
        if not row:abort(404)
        if sha(row['body'])!=row['digest']:abort(409)
        audit('下载历史草稿',str(k))
        return send(row['body'])

