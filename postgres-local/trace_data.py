"""Trace verified sources from the configured project only."""
from pathlib import Path
import re,io,json,hashlib,threading
from decimal import Decimal as D
from collections import defaultdict
import pypdfium2
from psycopg.types.json import Jsonb
from psycopg.rows import dict_row
ROOT=Path(__file__).resolve().parent.parent
from deployment import SETTINGS
TRACE=SETTINGS.get('trace',{})
LABEL=TRACE.get('label')
BANK=TRACE.get('bank')
PDF_LOCK=threading.Lock()
def digest(b):return hashlib.sha256(b).hexdigest()
def require(ok,why):
    if not ok:raise ValueError(why)

def import_trace(c):
    path=Path(TRACE['lead_report'])
    if not path.is_absolute() or path.resolve().is_relative_to(ROOT):raise ValueError('报告须在仓库外')
    body=path.read_bytes()
    records=[]
    group=''
    for n,line in enumerate(body.decode().splitlines(),1):
        if line.startswith('## 三'):break
        if line.startswith('### P'):group=line[4:6]
        if line.startswith('#### A4'):group='A4'
        if not group or not line.startswith('| '):continue
        fields=[f.strip() for f in line.strip('|').split('|')]
        if len(fields)!=6 or fields[0] in ('编号及线索','线索','标的企业'):continue
        if group=='A4':
            title,amount,no,what,state,dates=fields
            fields=[title,'S14',amount,no+' · '+what+' · '+state+' · '+dates,'核对登记与裁定','当前权属及对应产品']
        records.append(dict(key='L'+str(n),priority=group if group!='A4' else 'P1 明细',
            **dict(zip(('label','sources','scale','limits','next','gap'),fields))))
    require(len(records)==TRACE['lead_count'],'investigation source changed')
    plans=c.execute('select distinct project_id,plan from zr.tranche where raw_label=%s',(LABEL,)).fetchall()
    require(len(plans)==1,'plan ambiguous')
    c.execute("""insert into desk.trace_source(project_id,digest,report,source_date,entries)
        values(%s,%s,%s,%s,%s) on conflict do nothing""",(plans[0]['project_id'],digest(body),body,TRACE['report_date'],Jsonb(records)))
    return records

def pages(data,numbers):
    with PDF_LOCK:
        doc=pypdfium2.PdfDocument(data)
        try:
            out=[]
            for n in numbers:
                pg=doc[n-1]
                tp=pg.get_textpage()
                out.append(re.sub(r'\s+','',tp.get_text_range()))
                tp.close();pg.close()
            return out
        finally:doc.close()
def account(text):
    matches=re.findall(r'账号[：:]([0-9]{15})(?![0-9])',re.sub(r'(?<=\d{15})(?=\d{1,2}\.\d{1,2}认购申请)', ' ', text))
    require(len(matches)==1 and BANK in text,'account unavailable')
    return matches[0]

# PP-OCRv6 keeps labels and values in distinct boxes. A page-wide search can
# confuse the payer, recipient and identifiers elsewhere on a transfer slip.
RECIPIENTS={'对方账号','收款账号','收款人账号'}
RECIPIENT_VALUE=re.compile(r'(?:[0-9]{15}|[0-9]{6}[ \u00a0\u3000]+[0-9]{6}[ \u00a0\u3000]+[0-9]{3})')

def _valid_box(b):
    return (isinstance(b,dict) and isinstance(b.get('text'),str)
            and all(type(b.get(f)) is int for f in ('x','y','w','h'))
            and min(b['x'],b['y'])>=0 and min(b['w'],b['h'])>0)

def bank_boxes(rows,k):
    """Only page one of a current, digest-matched file in the caller's scope."""
    pages=rows("""select p.boxes,p.width,p.height from desk.pp_page p
        join zr.version v on p.project_id=v.project_id and p.file=v.id and p.sha=v.sha256
        where p.file=%s and p.page=1 and not exists
        (select from zr.version n where n.project_id=v.project_id and n.prior=v.id)""",(k,))
    if len(pages)!=1:return []
    p=pages[0]
    if not isinstance(p['boxes'],list) or not all(type(p.get(d)) is int and p[d]>0 for d in ('width','height')):return []
    if not all(_valid_box(b) and b['x']+b['w']<=p['width'] and b['y']+b['h']<=p['height'] for b in p['boxes']):return []
    return p['boxes']

def receipt_field(boxes,expected):
    """Return a field name and comparison only. Never return recognized numbers."""
    if not isinstance(boxes,list) or not all(map(_valid_box,boxes)):return '', '待核'
    labels=[]
    for b in boxes:
        label=''.join(b['text'].split()).removesuffix('：').removesuffix(':')
        if label in RECIPIENTS:labels.append((label,b))
    if len(labels)!=1:return '', '待核'
    label,left=labels[0]
    # Require both centres to fall within the other box's vertical span.
    def same_row(b):
        return abs(2*(b['y']-left['y'])+b['h']-left['h'])<min(b['h'],left['h'])
    values=[b for b in boxes if b['x']>=left['x']+left['w'] and same_row(b)]
    if len(values)!=1:return label,'待核'
    text=values[0]['text'].strip()
    if not RECIPIENT_VALUE.fullmatch(text):return label,'待核'
    return label,'全号相符' if ''.join(text.split())==expected else '全号不符'

def receipt_support(leg,expected,load):
    by_sha=defaultdict(set)
    for e in leg['proofs']:
        if e['role']!='银行影像':continue
        result=('', '已有新版') if e['newer'] else receipt_field(load(e['file']),expected)
        by_sha[e['sha256']].add(result)
    evidence=[]
    for sha,results in sorted(by_sha.items()):
        label,status=next(iter(results)) if len(results)==1 else ('','副本结果不同')
        evidence.append(dict(prefix=sha[:10],field=label,status=status))
    count=sum(x['status']=='全号相符' for x in evidence)
    complete=count==len(evidence) and count>=2
    gaps=[]
    if not complete:gaps.append('复查收款账号原件，至少核齐两种不同影像')
    if leg['matching']=='conflict':gaps.append('用途与合同产品冲突，需核实认购归属和用途填写依据')
    if not leg['received']:gaps.append('尚无已认可的专户入账，需核对收款流水、交易编号及申购匹配回执')
    elif leg['untraced']>0:gaps.append('另有去账金额尚未核对专户入账')
    return dict(matched=count,images=len(evidence),complete=complete,evidence=evidence,gaps=gaps)

def trace_legs(rows):
    if not TRACE:return None
    found=rows('select t.id,t.project_id,t.plan,t.raw_label,p.name from tranche t join product p on p.id=t.plan where t.raw_label=%s',(LABEL,))
    if len(found)!=1:return None
    plan=found[0]
    legs=rows("""select l.id line,l.seq,s.file sheet,l.row1,l.row2,l.principal,l.amount,l.interest,l.fee_raw,
        m.status mapping,m.portion,b.id lot,b.price,b.acquired::text,c.number,c.file contract,c.id agreement,
        x.id tx,x.amount paid,to_char(x.occurred,'YYYY-MM-DD HH24:MI:SS') as paid_at,x.memo,x.stage,
        mr.status matching,mr.portion matched,z.opening,z.change,z.closing,z.id position_id,z.day::text as day,
        cl.text clause,cl.id clause_id
        from line l join sheet s on s.id=l.sheet_id join mapping m on m.claim_line=l.id
        join lot b on b.id=m.lot_id join contract c on c.id=b.agreement and c.series=l.series
        join match_record mr on mr.lot_id=b.id join payment x on x.id=mr.tx
        join position z on z.lot_id=b.id and z.series=l.series join clause cl on cl.agreement=c.id and cl.section='7.2'
        where l.series=%s order by l.seq""",(plan['id'],))
    require([l['seq'] for l in legs]==TRACE['sequences'] and all(len({l[f] for l in legs})==len(TRACE['sequences']) for f in ('tx','agreement','lot','position_id')),'申报、付款或批次存在缺项或重复')
    return plan,legs

def trace_index(rows):
    """Only offer navigation for the exact records accepted by the trace reader."""
    try:source=trace_legs(rows)
    except ValueError:return {}
    return {l['line']:l for l in source[1]} if source else {}

def data(rows):
    source=trace_legs(rows)
    if not source:return None
    plan,legs=source
    proofs=defaultdict(list)
    for e in rows("""select r.dst,a.file,a.locator,c.purpose,v.sha256,v.edition,d.title,v.legacy_id is not null as legacy,
        exists(select 1 from version nv where nv.prior=v.id) newer
        from relation r join citation c on c.id=r.src join anchor a on a.id=c.anchor_id
        join version v on v.id=a.file join document d on d.id=v.doc order by a.file,c.id""",()):
        proofs[e.pop('dst')].append(e)
    for l in legs:
        l['proofs']=[dict(e,role=title if e['legacy'] and (key!='tx' or e['purpose']=='去账或受理影像待核') else '补充材料') for key,title in [('line','申报'),('clause_id','合同'),('tx','银行影像'),('lot','份额确认'),('position_id','份额变动')] for e in proofs[l[key]]]
        l['categories']=sorted({e['role'] for e in l['proofs']})
        originals=[e for e in l['proofs'] if e['role']=='银行影像']
        l['copies']=len({e['file'] for e in originals})
        l['images']=len({e['sha256'] for e in originals})
        l['steps']=rows("select state,rev from desk.claim_step where subject=%s order by rev desc limit 1",(l['line'],))
        l['issues']=rows("""select e.kind,e.observed,e.expected from exception e join relation r on r.src=e.id
        where r.dst in (%s,%s,%s) order by e.kind""",(l['line'],l['tx'],l['position_id']))
    reports=rows("""select id,file,start::text,"end"::text,as_of::text,total,status from disclosure
        where plan=%s order by start""",(plan['plan'],))
    for r in reports:
        r['holdings']=rows("""select h.id,h.category,h.amount,round(h.ratio*100,2) percent,a.name target
            from holding h left join asset a on a.id=h.target where h.report=%s order by h.amount desc""",(r['id'],))
        r['proofs']=proofs[r['id']]
    leads=rows("select digest,source_date::text,entries from desk.trace_source where project_id=%s order by source_date desc",(plan['project_id'],))
    nodes=rows("""select n.id,n.lot,n.parent,n.kind,n.label,n.day::text,n.amount,n.ref,n.file,n.locator,n.reason,n.author,n.lead,n.source_digest,
        d.title,v.edition,v.sha256,exists(select 1 from version v2 where v2.prior=n.file) newer,
        coalesce(r.state,'待复核') state,r.actor,r.reason opinion,
        to_char(n.created,'YYYY-MM-DD HH24:MI:SS') created from desk.trace_node n
        join version v on v.id=n.file join document d on d.id=v.doc
        left join lateral(select * from desk.trace_review where node=n.id order by rev desc limit 1) r on true
        where n.plan=%s order by n.created,n.id""",(plan['plan'],))
    totals={k:sum(x[k] for x in legs) for k in ('amount','principal','paid','interest','change')}
    totals['fee']=sum((D(x['fee_raw']) for x in legs if x['fee_raw']!='--------'),D('0'))
    require(totals['fee']+totals['interest']+totals['principal']==totals['amount'],'申报明细合计不平')
    byid={n['id']:n for n in nodes}
    for n in nodes:
        current=n
        visited=set()
        n['stale']=False
        while current:
            if current['id'] in visited or current['newer']:
                n['stale']=True;break
            visited.add(current['id'])
            if not current['parent']:break
            current=byid.get(current['parent'])
            if not current or current['state']!='认可':
                n['stale']=True;break
    for l in legs:
        valid=[n for n in nodes if n['lot']==l['lot'] and n['state']=='认可' and not n['stale']]
        receipts={n['id']:n['amount'] for n in valid if n['kind']=='专户入账'}
        l['received']=sum(receipts.values(),D(0))
        l['sent']=sum((n['amount'] for n in valid if n['kind']=='下游划付' and n['parent'] in receipts),D(0))
        l['pending']=l['received']-l['sent'] if receipts else None
        l['untraced']=l['paid']-l['received']
    runs=rows("select provider,at::text,status from search_run where plan=%s order by at desc",(plan['plan'],))
    findings=rows("""select f.summary,f.status,f.priority from finding f join search_run s on f.run=s.id where s.plan=%s""",(plan['plan'],))
    extra=[]
    for path,role in TRACE.get('supporting_files',{}).items():
        for r in rows('''select l.file,l.filename title,v.edition,v.sha256 from location l
                        join version v on v.id=l.file where l.path=%s order by v.edition''',(path,)):
            extra.append(dict(r,role=role))
    return dict(extra=extra,plan=plan,legs=legs,reports=reports,leads=leads,nodes=nodes,totals=totals,runs=runs,findings=findings)

def require_current_reports(h):
    # Governance deliberately retains obsolete reports for review; do not drop them in data().
    for r in h['reports']:
        require(any(p['file']==r['file'] and not p['newer'] for p in r['proofs']),'报告版本需核对')

def verify_portfolio(r,body):
    """Bind category, amount and percentage to the same numbered row of the report."""
    items=r['holdings']
    require(sum(i['amount'] for i in items)==r['total'] and sum(i['percent'] for i in items)==100,'报告金额比例不平')
    # The two reports use the same layout. Read backwards from the total so neither
    # the DB's sort order nor a stray value elsewhere on the page can prove a match.
    end=f"合计{r['total']:,.2f}100.00%"
    require(body.count(end)==1,'报告组合合计不符')
    before=body[:body.index(end)]
    remaining={f"{i['category']}{i['amount']:,.2f}{i['percent']:.2f}%" for i in items}
    require(len(remaining)==len(items),'组合明细重复')
    for no in range(len(items),0,-1):
        matches=[row for row in remaining if before.endswith(str(no)+row)]
        require(len(matches)==1,'组合明细不符')
        remaining.remove(matches[0])
        before=before.removesuffix(str(no)+matches[0])

def verify_sources(h,read,load_boxes):
    require_current_reports(h)
    accounts=[];last=None;files=set();ocr_hits=0
    def take(k):
        files.add(k)
        return read(k)
    from support.local_case import claim_summary,docx_xml
    claim=claim_summary(docx_xml(io.BytesIO(take(h['legs'][0]['sheet']))),'local')
    for l in h['legs']:
        w=claim['items'][l['seq']-1]
        require(w['sequence']==l['seq'] and w['name']==LABEL and D(w['amount'])==l['amount'] and D(w['principal'])==l['principal'],'说明书明细不一致')
        cover,bank,scope,duty=pages(take(l['contract']),[1,17,22,23])
        require(l['number'][-4:] in cover and '5.7.2' in bank and '7.2信托财产' in scope and '7.7.1' in duty,'合同定位异常')
        require(any(p['file']==l['contract'] and p['role']=='合同' and not p['newer'] for p in l['proofs']),'合同版本需核对')
        accounts.append(account(bank))
        require(l['copies']>=1 and l['sheet']==h['legs'][0]['sheet'],'回单或申报版本异常')
        require(l['price']==l['principal']==l['portion']==l['paid']==l['matched']==D(TRACE['principal']),'批次金额不平')
        require(l['day']==l['acquired'] and l['opening']+l['change']==l['closing'] and (last is None or last==l['opening']),'份额不连续')
        last=l['closing']
        proof=next(e for e in l['proofs'] if e['role']=='份额确认' and '份额确认书' in e['title'])
        text=pages(take(proof['file']),[1])[0]
        require(l['number'] in text and l['day'].replace('-','年',1).replace('-','月')+'日' in text,'份额确认编号或日期不符')
        require(all(f"{l[key]:,.2f}" in text for key in ['opening','change','closing']),'份额确认数字不符')
        for e in l['proofs']:
            if e['file'] not in files and e['role']=='银行影像':take(e['file'])
        l['recipient_check']=receipt_support(l,accounts[-1],load_boxes)
        l['ocr_match']=l['recipient_check']['complete']
        ocr_hits+=int(l['ocr_match'])
    for r in h['reports']:
        base,body,note=pages(take(r['file']),[2,3,4])
        accounts.append(account(body))
        require(TRACE['report_label'] in base and f"{r['total']:,.2f}" in body,'管理报告不符')
        verify_portfolio(r,body)
        require(r['as_of'].replace('-','年',1).replace('-','月').replace('年0','年')+'日' in note,'报告时点不符')
        r['paid_in']=re.search('实收信托[：:]([0-9,.]+)',base)[1]
        r['duration']=re.search('报告期末投资组合平均剩余期限(\\d+)',body)[1]
    require(len(set(accounts))==1 and len(accounts)==5,'专户或报告数量异常')
    for e in h['extra']:take(e['file'])
    checks=[leg['recipient_check'] for leg in h['legs']]
    return dict(bank=BANK,tail=accounts[0][-4:],matched=len(accounts),files=len(files),ocr_hits=ocr_hits,
                receipt_matches=sum(o['matched'] for o in checks),receipt_images=sum(o['images'] for o in checks))
