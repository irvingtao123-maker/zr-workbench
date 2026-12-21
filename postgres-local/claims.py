"""Claim reconciliation. Original records are immutable. All amounts in CNY."""
import re,json,hashlib,io,uuid,datetime as dt,zipfile
from decimal import Decimal as D,ROUND_HALF_UP
from pathlib import Path
from collections import defaultdict
from flask import g,abort,send_file
from psycopg.types.json import Jsonb
import openpyxl
from support.local_case import WORD,word_text,docx_xml,claim_summary
from support.archive_classification import NAMES,classify_document
from scan_local import recognize

def sha(b):return hashlib.sha256(b).hexdigest()
def canon(x):return json.dumps(x,sort_keys=True,default=str,ensure_ascii=False).encode()
def cents(x):return D(str(x)).quantize(D('.01'),rounding=ROUND_HALF_UP)
def calc(principal,rate,start,end,base):
    return cents(principal*rate*(end-start).days/base)
def read_sources(content,lines,books):
    if len({l['file'] for l in lines})!=1:abort(409,'请选择唯一说明书版本')
    k=lines[0]['file']
    meta,f=content(k)
    with f:xml=docx_xml(f)
    doc=claim_summary(xml,str(k))
    table=xml.find(WORD+'body').findall(WORD+'tbl')[1]
    word={w['sequence']:w for w in doc['items']}
    for tr in table.findall(WORD+'tr')[1:]:
        cols=[word_text(c) for c in tr.findall(WORD+'tc')]
        w=word[int(cols[0].split('.')[0])]
        w.update(rate=D(cols[3].strip('%'))/100,period=cols[4],feeRaw=cols[5])
    sheets={}
    for k in sorted(books,key=str):
        _,f=content(k)
        with f:book=openpyxl.load_workbook(io.BytesIO(f.read()),data_only=True)
        sheets[k]=book['SU']
    return doc,word,sheets

def evaluate(rows,content):
    lines=rows("""select l.id,l.seq,l.label,l.origin,l.amount,l.principal,l.interest,l.fee,l.fee_raw,l.row1,l.row2,
        s.file,s.declared,s.id sheet_id from line l join sheet s on l.sheet_id=s.id order by l.seq""")
    if not lines:abort(409,'没有申报明细')
    refs=rows("""select c.*,d.title,exists(select from version where prior=c.file) newer from calculation c join version v on v.id=c.file join document d on d.id=v.doc order by c.file,c.id""")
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
    for l in lines:
        i=l['seq'];w=word[i];k=l['id']
        start_doc,end_doc=[dt.date(*map(int,d.split('.'))) for d in w['period'].split('-')]
        l.update(period=w['period'],word_rate=w['rate'],word_days=(end_doc-start_doc).days,
                 alternative=calc(l['principal'],w['rate'],start_doc,end_doc,365))
        l['alternative_gap']=l['alternative']-l['interest']
        checks=l['checks']=[]
        flags=l['flags']=[]
        l['evidence']=evidence[k].copy()
        l['lots']=[v for v in lots if v['claim_line']==k]
        relevant={k}
        if (w['name']!=l['label'] or D(w['principal'])!=l['principal'] or D(w['amount'])!=l['amount']
            or D(w['interest'])!=l['interest'] or D(w['costs'])!=(l['fee'] or 0) or D(doc['amount'])!=l['declared']):
            abort(409,'申报原文与导入值不符，请核对来源')
        for c in refs:
            if c['claim_line']!=k:continue
            relevant.add(c['id'])
            if c['newer']:flags.append('底稿有新版')
            n=int(re.search(r'A(\d+)',c['cell'])[1])
            values=[x.value for x in sheets[c['file']][n]]
            seq,label,principal,_,rate,start,maturity,end,days,raw=values[:10]
            start,end=start.date(),end.date()
            rate=D(str(rate));principal=cents(principal)
            interest=calc(principal,rate,start,end,c['base'])
            if seq!=i:flags.append('底稿缺序号' if seq is None else '序号不一致')
            if label!=re.sub('0+([1-9]号)',r'\1',l['label']):flags.append('产品名差异')
            if principal!=l['principal']:flags.append('本金差异')
            if (days,rate,start,end,seq,maturity.date())!=(c['days'],c['rate'],c['start'],c['cutoff'],c['source_seq'],c['maturity']):flags.append('入库参数差异')
            if days!=(end-start).days or interest!=cents(raw) or interest!=c['rounded']:flags.append('底稿计算差异')
            if rate!=w['rate'] or w['period']!=f'{start.year}.{start.month}.{start.day}-{end.year}.{end.month}.{end.day}':flags.append('说明书与底稿起息日不同' if start_doc!=start else '利率或期间差异')
            checks.append(dict(file=c['file'],title=c['title'],cell=c['cell'],seq=seq,principal=principal,
                rate=rate,start=str(start),end=str(end),maturity=str(maturity.date()),days=(end-start).days,base=c['base'],
                cached=cents(raw),interest=interest,delta=interest-l['interest']))
        if len(checks)!=2:flags.append('底稿数量异常')
        same=len(checks)==2 and len({(x['interest'],x['days'],x['rate'],x['principal'],x['start'],x['end']) for x in checks})==1
        l['recalc']=checks[0]['interest'] if same else None
        if not same:flags.append('底稿不一致')
        if same and l['recalc']!=l['interest']:flags.append('分项利息差异')
        l['delta']=l['recalc']-l['interest'] if same else None
        l['line_gap']=l['amount']-l['principal']-l['interest']-(l['fee'] or 0)
        if l['line_gap']:flags.append('分项合计差异')
        l['fee_check']='原文横线' if l['fee'] is None else '待核诉讼费凭证'
        if w['feeRaw']!=l['fee_raw']:flags.append('费用原文格式差异')
        l['basis']='底稿相符' if checks and all(x['principal']==l['principal'] for x in checks) else '本金待核'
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
        if any(e['newer'] for e in l['evidence']):flags.append('引用有新版')
        if any(x['mapping']=='candidate' for x in l['lots']):flags.append('申报与批次为候选关联')
        l['flags']=list(dict.fromkeys(flags))
        l['issue_states']=[(x['kind'],x['state'],x['rev']) for x in issues if x['dst'] in relevant]
        finish(l)
    totals={key:sum((r[key] or D('0')) for r in lines) for key in ('principal','interest','amount','fee','line_gap','alternative')}
    totals['recalc']=sum(l['recalc'] for l in lines) if all(l['recalc'] is not None for l in lines) else None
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
    def compute():return snapshot(evaluate(rows,content))
    @app.get('/api/checks')
    def checks():
        from trace_data import trace_index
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
            if any(f in item.get('flags',[]) for f in ['引用有新版','底稿有新版','底稿不一致','入库参数差异']) or any(e.get('newer') for e in item['evidence']):
                abort(409,'存在版本或底稿冲突，请先核对')
            if any(status!='通过' for _,status,_ in item.get('issue_states',[])):abort(409,'请先处理关联差异')
            for file in {e['file'] for e in item['evidence']}|{lot['file'] for lot in item.get('lots',[])}:
                _,f=content(file)
                f.close()
        reason=field('reason',2000)
        g.c.execute("""insert into desk.claim_step(project_id,subject,rev,state,actor,reason,facts,details)
            values(%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,k,item['rev']+1,state,g.name,reason,item['facts'],Jsonb(details)))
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
            text=recognize(f.read(),ext,[page]).get(page)
        if not text:abort(422,'未读到可靠文字，请核对页码、扫描质量或本机识别引擎')
        g.c.execute("""insert into desk.ocr_page(project_id,file,page,text_content,suggestion)
        values(%s,%s,%s,%s,%s) on conflict do nothing""",(g.p,k,page,text,ocr_values(text)))
        audit('本机 OCR 第%d页'%page,str(k))
        return ocr_history(k)

    @app.get('/api/packages')
    def packages():
        guard('admin','operator','lawyer')
        return dict(items=rows("select id,actor,digest,to_char(created,'YYYY-MM-DD HH24:MI:SS') at from desk.package order by created desc"))
    def send(body):
        return send_file(io.BytesIO(body),as_attachment=True,download_name='中融申报核对材料-内部草稿.zip',mimetype='application/zip')
    @app.post('/api/packages')
    def generate():
        guard('admin','operator','lawyer')
        lock()
        data=compute()
        if field('stamp')!=data['stamp']:abort(409)
        from claim_docs import build
        body=build(data)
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
