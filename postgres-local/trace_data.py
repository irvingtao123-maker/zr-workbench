"""Trace verified sources from the configured project only."""
from pathlib import Path
import re,io,json,hashlib,threading,datetime as dt
from decimal import Decimal as D
from collections import defaultdict
import pypdfium2
from psycopg.types.json import Jsonb
from psycopg.rows import dict_row
ROOT=Path(__file__).resolve().parent.parent
try:
    from deployment import SETTINGS
except ModuleNotFoundError as exc:
    if exc.name!='deployment':raise
    SETTINGS={}
# Private import metadata is optional. It never selects or supplies business facts.
TRACE=SETTINGS.get('trace') or {'dynamic':True}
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
            if numbers is None:numbers=range(1,len(doc)+1)
            for n in numbers:
                pg=doc[n-1]
                tp=pg.get_textpage()
                raw=tp.get_text_range()
                # Preserve a visible boundary before a numbered heading. An
                # already fused identifier and section number is ambiguous.
                raw=re.sub(r'(?<=\d)\s+(?=\d{1,2}\.\d{1,2}\s*认购申请)', '。',raw)
                out.append(re.sub(r'\s+','',raw))
                tp.close();pg.close()
            return out
        finally:doc.close()
ACCOUNT=re.compile(r'账号[：:]([0-9]{10,30})(?![0-9.*＊×xX…〔-])')
def account(text,bank=None):
    matches=ACCOUNT.findall(text)
    require(len(matches)==1 and (not bank or bank in text),'account unavailable')
    return matches[0]

# PP-OCRv6 keeps labels and values in distinct boxes. A page-wide search can
# confuse the payer, recipient and identifiers elsewhere on a transfer slip.
RECIPIENTS={'对方账号','收款账号','收款人账号'}
RECIPIENT_VALUE=re.compile(r'[0-9](?:[ \u00a0\u3000]*[0-9]){9,29}')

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
    if not RECIPIENT_VALUE.fullmatch(text) or not re.fullmatch('[0-9]{10,30}',expected or ''):return label,'待核'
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

def mapped_series(rows):
    """An application draft can carry a payment candidate, never a verified fund chain."""
    if not TRACE:return []
    return rows("""select t.id,t.project_id,t.plan,t.raw_label,p.name,
             array_agg(l.seq order by l.seq) sequences
        from zr.tranche t join zr.product p on p.id=t.plan and p.project_id=t.project_id
        join zr.line l on l.series=t.id and l.project_id=t.project_id
        where l.origin is distinct from '原件复核'
        group by t.id,t.project_id,t.plan,t.raw_label,p.name
        having bool_or(exists(select from zr.mapping m where m.claim_line=l.id and m.project_id=l.project_id))
        order by min(l.seq),t.id""",())

def trace_legs(rows,plan):
    legs=rows("""select l.id line,l.seq,s.file sheet,l.row1,l.row2,l.principal,l.amount,l.interest,l.fee,l.fee_raw,
        m.status mapping,m.portion,b.id lot,b.price,b.acquired::text,c.number,c.file contract,c.id agreement,
        x.id tx,x.amount paid,to_char(x.occurred,'YYYY-MM-DD HH24:MI:SS') as paid_at,x.memo,x.stage,
        mr.status matching,mr.portion matched,z.opening,z.change,z.closing,z.id position_id,z.day::text as day,
        cl.text clause,cl.section,cl.id clause_id
        from line l join sheet s on s.id=l.sheet_id join mapping m on m.claim_line=l.id
        join lot b on b.id=m.lot_id join contract c on c.id=b.agreement and c.series=l.series
        join match_record mr on mr.lot_id=b.id join payment x on x.id=mr.tx
        join position z on z.lot_id=b.id and z.series=l.series join clause cl on cl.agreement=c.id and cl.kind in ('允许投向摘录','投资范围','投资范围摘录')
        where l.series=%s and l.origin is distinct from '原件复核' order by l.seq""",(plan['id'],))
    require([l['seq'] for l in legs]==plan['sequences'] and all(len({l[f] for l in legs})==len(plan['sequences']) for f in ('tx','agreement','lot','position_id')),'申报、付款或批次存在缺项或重复')
    return plan,legs

def trace_index(rows):
    """Only offer navigation for the exact records accepted by the trace reader."""
    index={}
    for plan in mapped_series(rows):
        try:_,legs=trace_legs(rows,plan)
        except ValueError:continue
        index.update((l['line'],l) for l in legs)
    return index

def data(rows,series=None):
    choices=mapped_series(rows)
    if series is not None:choices=[t for t in choices if t['id']==series]
    if not choices:return None
    plan,legs=trace_legs(rows,choices[0])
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
    nodes=downstream(rows,plan,legs)
    totals={k:sum(x[k] for x in legs) for k in ('amount','principal','paid','interest','change')}
    totals['fee']=sum((D(x['fee']) for x in legs if x.get('fee') is not None),D('0'))
    require(totals['fee']+totals['interest']+totals['principal']==totals['amount'],'申报明细合计不平')
    runs=rows("select provider,at::text,status from search_run where plan=%s order by at desc",(plan['plan'],))
    findings=rows("""select f.summary,f.status,f.priority from finding f join search_run s on f.run=s.id where s.plan=%s""",(plan['plan'],))
    extra=[]
    for path,role in (TRACE.get('supporting_files',{}) if plan['raw_label']==LABEL else {}).items():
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
    # Read backwards from the reported total so neither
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

def locate(texts,match,label):
    found=[(n,t) for n,t in enumerate(texts,1) if match(t)]
    require(len(found)==1,label+'定位缺失或不唯一')
    return found[0]

def collection_account(texts):
    """Require a unique deposit instruction when the contract also lists a fee account."""
    candidates=[]
    # The purpose must introduce this bank block. A mention of a trust
    # account elsewhere on the page is not sufficient to select an account.
    deposit=re.compile(r'(?:划付|支付|汇入|汇至|划入|转入|转至|缴入|缴付)(?:至|到)?'
                       r'(?:以下|如下|下列)?(?:的)?(?:信托财产专户|信托资金专户|信托计划专户)'
                       r'[：:。]?(?:开户行|开户银行)[：:]')
    for page,text in enumerate(texts,1):
        for match in deposit.finditer(text):
            prefix=text[max(0,match.start()-24):match.start()]
            require(not re.search(r'(?:不得|禁止|切勿|报酬|手续费|保管费|分配款|非认购)[^。；]{0,18}$',prefix),
                    '未能核实信托财产专户用途')
            # A masked, truncated or duplicate instruction must not silently
            # fall back to the only unmasked (possibly unrelated) account.
            before=re.split(r'[。；]|(?:开户行|开户银行)[：:]',text[match.end():])[0]
            require(len(before)<=125,'未能核实信托财产专户用途')
            require(bool(ACCOUNT.search(before)) and len(re.findall('账号[：:]',before))==1,
                    '信托财产专户账号不完整或有多项')
            require(len(ACCOUNT.findall(text))==1,'同页存在多项账号，请核对信托财产专户')
            candidates.append((page,match.group()+before))
    if candidates:
        require(len(candidates)==1,'信托财产专户定位缺失或不唯一')
        return candidates[0]
    page,bank=locate(texts,lambda t:bool(ACCOUNT.search(t)),'合同账户')
    require(not re.search(r'报酬|手续费|保管费|分配款|不得.{0,15}划付|禁止.{0,15}转入',bank),
            '未能核实信托财产专户用途')
    return page,bank

def contract_pages(texts,leg):
    require(bool(texts) and leg['number'][-4:] in texts[0],'合同编号不符')
    clause=re.sub(r'\s+','',leg['clause'])
    require(len(clause)>=12,'投资范围依据不完整')
    leg['scope_page'],_=locate(texts,lambda t:clause in t,'投资范围')
    leg['bank_page'],bank=collection_account(texts)
    duties=[n for n,t in enumerate(texts,1) if re.search(r'受托人(?:的)?(?:职责|义务)|信托财产(?:的)?管理和运用',t)]
    leg['duty_pages']=duties
    return bank

def verify_sources(h,read,load_boxes):
    require_current_reports(h)
    accounts=[];last=None;files=set();ocr_hits=0
    def take(k):
        files.add(k)
        return read(k)
    from claims import statement,docx_xml
    label=h['plan']['raw_label']
    bank_name=BANK if label==LABEL else None
    claim,by_seq=statement(docx_xml(io.BytesIO(take(h['legs'][0]['sheet']))),'local')
    require(len(by_seq)==len(claim['items']),'说明书申报编号重复')
    for l in h['legs']:
        require(l['seq'] in by_seq,'缺少对应的申报编号')
        w=by_seq[l['seq']]
        require(w['sequence']==l['seq'] and w['name']==label and D(w['amount'])==l['amount'] and D(w['principal'])==l['principal'],'说明书明细不一致')
        bank=contract_pages(pages(take(l['contract']),None),l)
        require(any(p['file']==l['contract'] and p['role']=='合同' and not p['newer'] for p in l['proofs']),'合同版本需核对')
        accounts.append(account(bank,bank_name))
        if not bank_name:
            detected=re.search(r'(?:开户行|开户银行)[：:]([^：:。]{2,60}?)(?=账号|银行账号|账户|银行账户|户名|。)',bank)
            if detected:bank_name=detected[1]
        require(l['copies']>=1 and l['sheet']==h['legs'][0]['sheet'],'回单或申报版本异常')
        require(l['price']==l['principal']==l['portion']==l['paid']==l['matched'] and l['principal']>0,'批次金额不平')
        require(l['day']==l['acquired'] and l['opening']+l['change']==l['closing'] and (last is None or last==l['opening']),'份额不连续')
        last=l['closing']
        proof=next((e for e in l['proofs'] if e['role']=='份额确认' and '份额确认书' in e['title'] and not e['newer']),None)
        require(proof,'份额确认书需核对')
        l['proof_page'],text=locate(pages(take(proof['file']),None),lambda t:l['number'] in t,'份额确认')
        require(l['number'] in text and l['day'].replace('-','年',1).replace('-','月')+'日' in text,'份额确认编号或日期不符')
        require(all(f"{l[key]:,.2f}" in text for key in ['opening','change','closing']),'份额确认数字不符')
        for e in l['proofs']:
            if e['file'] not in files and e['role']=='银行影像':take(e['file'])
        l['recipient_check']=receipt_support(l,accounts[-1],load_boxes)
        l['ocr_match']=l['recipient_check']['complete']
        ocr_hits+=int(l['ocr_match'])
    for r in h['reports']:
        texts=pages(take(r['file']),None)
        report_label=TRACE.get('report_label') if label==LABEL else None
        report_label=report_label or re.sub(r'^中融[-－—–]?|集合资金信托计划$','',h['plan']['name'])
        norm=lambda t:re.sub(r'(?<!\d)0+(?=\d+号)','',t)
        r['base_page'],base=locate(texts,lambda t:norm(report_label) in norm(t) and '实收信托' in t,'管理报告产品')
        r['portfolio_page'],body=locate(texts,lambda t:f"合计{r['total']:,.2f}100.00%" in t,'组合合计')
        accounts.append(account(body,bank_name))
        verify_portfolio(r,body)
        end=dt.date.fromisoformat(r['as_of'])
        when=rf'{end.year}年0?{end.month}月0?{end.day}日'
        r['date_pages']=[n for n,t in enumerate(texts,1) if re.search(when,t)]
        require(r['date_pages'],'报告时点不符')
        r['paid_in']=re.search('实收信托[：:]([0-9,.]+)',base)[1]
        r['duration']=re.search('报告期末投资组合平均剩余期限(\\d+)',body)[1]
    require(len(set(accounts))==1 and len(accounts)==len(h['legs'])+len(h['reports']),'专户或报告数量异常')
    for e in h['extra']:take(e['file'])
    checks=[leg['recipient_check'] for leg in h['legs']]
    return dict(bank=bank_name or '开户行名称待核',tail=accounts[0][-4:],matched=len(accounts),files=len(files),ocr_hits=ocr_hits,
                receipt_matches=sum(o['matched'] for o in checks),receipt_images=sum(o['images'] for o in checks))


def transfer_key(text):
    import unicodedata
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',text)).upper()

def ensure_new_transfer(rows,pid,record,channel):
    """Shared between the two editors, both holding the project claims lock.

    A settlement and a customer receipt require separate credits even when
    they belong to the same recovery. Never credit one bank row twice.
    Keep reservations for invisible evidence until the lawyer closes the
    record. Restoring a source must not reactivate a duplicate transfer.
    """
    from flask import abort
    existing=rows("""select 'trace' channel,x.id,x.ref,x.file,x.locator
        from desk.trace_node x where x.project_id=%s
          and x.kind in ('专户入账','下游划付','处置回款')
          and coalesce((select r.state from desk.trace_review r
                        where (r.project_id,r.node)=(x.project_id,x.id)
                        order by r.rev desc limit 1),'待复核') in ('认可','待复核')
        union all select 'case',a.id,a.ref,a.file,a.locator from desk.case_action a
          where a.project_id=%s and a.kind in ('到账核销','处置回款','冲正')
          and coalesce((select s.decision from desk.case_step s
                        where (s.project_id,s.subject)=(a.project_id,a.id)
                        order by s.rev desc limit 1),'待复核') not in ('撤回','退回')""",(pid,pid))
    ref=transfer_key(record['ref'])
    where=transfer_key(record['locator'])
    if not ref or not where:abort(400,'请填写流水编号及凭证位置')
    for old in existing:
        if channel==old['channel'] and old['id']==record.get('id'):continue
        if ref==transfer_key(old['ref']):abort(409,'该交易流水已登记，请核对原记录')
        if record['file']==old['file'] and where==transfer_key(old['locator']):
            abort(409,'同一凭证位置已有资金登记，若为不同流水请定位到行')

def mark_stale(nodes):
    """Invalidating an upstream debit invalidates every dependent observation."""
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
            parent=byid.get(current['parent'])
            if (not parent or parent['state']!='认可' or parent['lot']!=n['lot'] or
                    parent.get('plan')!=n.get('plan') or
                    (parent.get('day') and current.get('day') and current['day']<parent['day'])):
                n['stale']=True;break
            current=parent

def project_trace_nodes(rows,pid):
    """Keep the immutable review record even after its lot or source disappears."""
    nodes=rows("""with current_files as materialized (
          select v.id from zr.version v where v.project_id=%s
           and not exists(select from zr.version s where s.project_id=v.project_id and s.prior=v.id)
        )
        select n.id,n.lot,n.parent,n.plan,n.day::text,n.author,n.label,n.kind,n.ref,n.amount,
           case when o.source_key like 'origin:%%' then c.file else c.series end as selection,
           o.id is null as archived,
           o.id is null or not exists(select from current_files f where f.id=n.file)
           or not exists(select from current_files f where f.id=c.file)
           or (o.source_key like 'origin:%%' and (q.state is distinct from '通过'
                 or l.status<>'已确认' or n.created<q.created
                 or (q.fields->'versions' ? c.file::text) is not true
                 or exists(select from jsonb_array_elements_text(q.fields->'versions') v(fid)
                     where not exists(select from current_files f where f.id=v.fid::uuid)))) newer,
           coalesce(r.state,'待复核') state,r.actor,r.reason opinion
        from desk.trace_node n
        left join zr.lot l on (l.id,l.project_id)=(n.lot,n.project_id)
        left join zr.contract c on (c.id,c.project_id)=(l.agreement,l.project_id)
        left join zr.object o on o.id=c.id and o.archived_at is null
        left join lateral(select state,actor,reason from desk.trace_review u where u.project_id=n.project_id
                          and u.node=n.id order by rev desc limit 1) r on true
        left join lateral(select state,created,fields from desk.origin_review s where s.project_id=n.project_id
                          and s.number=c.number order by rev desc limit 1) q on true
        where n.project_id=%s order by n.created,n.id""",(pid,pid))
    mark_stale(nodes)
    parents={n['parent'] for n in nodes if n['state'] in ('认可','待复核')}
    for n in nodes:n['hasChildren']=n['id'] in parents
    return nodes

def current_trace_ids(rows,pid):
    return {str(n['id']) for n in project_trace_nodes(rows,pid) if n['state']=='认可' and not n['stale']}

def downstream(rows,plan,legs,since=None):
    nodes=rows("""select n.id,n.lot,n.parent,n.kind,n.label,n.day::text,n.amount,n.ref,n.file,n.locator,n.reason,n.author,n.lead,n.source_digest,
        d.title,v.edition,v.sha256,(exists(select 1 from version v2 where v2.prior=n.file) or
        (%s::timestamptz is not null and n.created < %s::timestamptz)) newer,
        coalesce(r.state,'待复核') state,r.actor,r.reason opinion,
        to_char(n.created,'YYYY-MM-DD HH24:MI:SS') created from desk.trace_node n
        join version v on v.id=n.file join document d on d.id=v.doc
        left join lateral(select * from desk.trace_review where node=n.id order by rev desc limit 1) r on true
        where n.plan=%s and n.lot=any(%s::uuid[]) order by n.created,n.id""",(since,since,plan['plan'],[l['lot'] for l in legs]))
    mark_stale(nodes)
    for l in legs:
        valid=[n for n in nodes if n['lot']==l['lot'] and n['state']=='认可' and not n['stale']]
        receipts={n['id']:n['amount'] for n in valid if n['kind']=='专户入账'}
        l['received']=sum(receipts.values(),D(0))
        l['sent']=sum((n['amount'] for n in valid if n['kind']=='下游划付' and n['parent'] in receipts),D(0))
        l['pending']=l['received']-l['sent'] if receipts else None
        l['untraced']=l['paid']-l['received']
        recoveries=[n['amount'] for n in valid if n['kind']=='处置回款']
        l['recovered']=sum(recoveries,D(0)) if recoveries else None
    return nodes


def original_chain(rows,pid,*,file=None,lot=None):
    """A countersigned lot. Count each allocated portion once, never the whole shared wire."""
    from govern import signed_originals
    if (file is None)==(lot is None):raise ValueError('选择本笔合同或批次')
    items=rows("""select l.id line,l.seq,l.principal,c.number,c.file contract,c.series,
        b.id lot,t.plan,t.raw_label,x.dedup txid,x.amount paid,(x.occurred at time zone 'Asia/Shanghai')::date::text paid_at,
        m.portion matched,m.status matching,q.rev,q.fields,q.created
      from zr.line l join zr.mapping a on a.claim_line=l.id and a.status='已确认'
      join zr.lot b on b.id=a.lot_id and b.status='已确认'
      join zr.contract c on c.id=b.agreement and c.series=l.series and c.status='已确认'
      join zr.tranche t on t.id=l.series
      join zr.match_record m on m.lot_id=b.id and m.status='已确认'
      join zr.payment x on x.id=m.tx
      join lateral(select rev,fields,created,state from desk.origin_review where project_id=c.project_id
                    and number=c.number order by rev desc limit 1) q on q.state='通过'
      where l.project_id=%s and l.origin='原件复核'
        and ((%s::uuid is not null and c.file=%s) or (%s::uuid is not null and b.id=%s))""",
        (pid,file,file,lot,lot))
    if not items:return None
    items=sorted(items,key=lambda p:(p['paid_at'],p['txid']))
    r=items[0]
    require(len({v['txid'] for v in items})==len(items) and
            all((v['lot'],v['line'],v['rev'],v['fields'])==(r['lot'],r['line'],r['rev'],r['fields'])
                for v in items),'本笔分摊不唯一')
    proof=next((v for v in signed_originals(rows) if v['key']=='O'+str(r['line']) and v['rev']==r['rev']),None)
    # A secondary purchase pays the previous holder, never a trustee account.
    require(r['fields'].get('source')!='转让','转让价款不可认定为信托专户入账')
    expected=r['fields'].get('allocations')
    if expected is None:
        require(len(items)==1 and r['txid']==r['fields'].get('payment') and
                r['matched']==r['paid'],'本笔全额付款不一致')
    else:
        require(not r['fields'].get('payment') and len(expected)==len(items)
                and {p['id']:D(p['portion']) for p in expected}=={p['txid']:p['matched'] for p in items},
                '本笔分摊与签核明细不一致')
    paid=sum((p['matched'] for p in items),D(0))
    require(proof and str(r['contract']) in proof['evidence'] and paid==r['principal']
            and all(0<v['matched']<=v['paid'] for v in items),'本笔的原件或复核依据已变化')
    plan=dict(id=r['series'],plan=r['plan'],raw_label=r['raw_label'])
    leg={k:r[k] for k in ('line','seq','principal','number','contract','lot','paid','paid_at','matched','matching')}
    leg.update(paid=paid,matched=paid,
               payments=[{k:v[k] for k in ('txid','paid_at','paid','matched')} for v in items])
    nodes=downstream(rows,plan,[leg],r['created'])
    return dict(original=True,revision=r['rev'],originalFile=r['contract'],plan=plan,legs=[leg],nodes=nodes,leads=[],reports=[],extra=[])
