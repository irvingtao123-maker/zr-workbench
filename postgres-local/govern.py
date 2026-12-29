"""Read-only source measures and separate, revision-bound governance decisions."""
import json,hashlib,re
from pathlib import Path
from decimal import Decimal as D
from collections import Counter,defaultdict
from flask import g,abort,request
import trace_data
from link_review import review
advice=json.loads(Path(__file__).with_name('govern-advice.json').read_text())
def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,default=str).encode()).hexdigest()
def document_use(header):
    # Titles and form structure take precedence over words inside cited documents.
    h=re.sub(r'\s+','',header)[:380]
    if '证据目录' in h[:30] and '证据名称' in h and '页码' in h:return '证据目录'
    if '起诉状' in h[:30] and all(word in h for word in ('原告','被告','诉讼请求')):return '起诉状'
    if h.startswith('合同编号') and '信托合同' in h[:120] and '受托人' in h:return '信托合同'
    if '信托计划说明书' in h[:90] and '受托人' in h and '委托人' in h:return '计划说明书'
    return '文种待核'

def amount_use(role,left,right):
    if role=='计算底稿':return '底稿本金核对'
    if role=='证据目录':return '目录引述'
    if role=='起诉状':
        if '诉讼请求' in left and '赔偿' in left:return '诉讼请求'
        if '支付' in left and '认购' in left:return '诉状陈述付款'
        return '诉状其他引述'
    if role in ('信托合同','计划说明书'):
        if '规模' in left and '优先' in right:return '规模与优先顺序'
        if '以上' in right and '收益' in left+right:return '收益分档'
    return '上下文待核'

# Reuse this request's RLS-filtered source rows. Cache only opaque hashes and fixed role labels.
_projection=(None,{}, {})
def source_profiles(rows):
    from semantic_worker import project_groups
    profiles={}
    project_groups(rows,profiles=profiles)
    return profiles
def current_reviews(rows,active,wanted=None):
    global _projection
    from semantic import MODEL,POLICY
    from semantic_worker import PROJECT,project_groups
    if not active or (wanted is not None and not wanted):return {},{}
    token=digest([POLICY,MODEL,[(a['fingerprint'],a['source']) for a in active]])
    key,hashes,profiles=_projection
    if key!=token:
        if wanted is not None:
            # project_groups derives the input hash from other documents in
            # the same plan/amount pool, including consumed claim references.
            # Never replace the full projection with a partially computed one.
            def pool(a):
                d=a['data']
                if a['amount'] and len(d['plans'])==1 and d['status'] not in ('背景或条款','副本目录冲突'):
                    return a['amount'],d['plans'][0]
            pools={pool(a) for a in active if a['fingerprint'] in wanted}-{None}
            active=[a for a in active if a['fingerprint'] in wanted or pool(a) in pools]
            if not active:return {},{}
        profiles={}
        hashes={(fp,src):h for fp,(src,v,h) in project_groups(rows,active,profiles).items()}
        if wanted is None:_projection=token,hashes,profiles
    extra='' if wanted is None else ' and fingerprint=any(%s::text[])'
    args=(PROJECT,POLICY,MODEL) if wanted is None else (PROJECT,POLICY,MODEL,list(wanted))
    return {x['fingerprint']:x for x in rows("""select fingerprint,source,result,input_hash,
          to_char(created,'YYYY-MM-DD HH24:MI') as at from desk.model_review
          where project_id=%s and policy=%s and model=%s"""+extra,args)
          if hashes.get((x['fingerprint'],x['source']))==x['input_hash']},profiles
def reference_sources(rows,seq=None):
    """The per-claim lookup uses the database view to avoid touching unrelated evidence."""
    return rows("""select a.id,a.file,a.seq,a.kind,a.unit,a.raw,a.amount,a.checks,a.fingerprint,a.review_rev,a.review_state,
        a.proposed,a.proposed_kind,a.title,a.edition,a.sha256,a.pos,a.offset_start
        from desk.fact_source a """+("where a.seq=%s " if seq is not None else "")+"order by a.id",(seq,) if seq is not None else ())

def all_sources(rows,proof_files=None):
    # As in desk.fact_source, under the caller's RLS. First resolve each visible
    # file and its active revision once. Avoid the per-amount repeat of the title,
    # version and most recent opinion queries. test_govern_timing compares every field.
    # The statement needs every numbered reference, the declared total and
    # the payment/report documents. Include all visible copies by content hash:
    # conflicting opinions on a duplicate must still invalidate approval.
    # The other fingerprint fields include kind and seq, so a duplicate of a
    # numbered item or of the declared total is already in that same set.
    subset="" if proof_files is None else """
        where a.seq<>0 or a.kind='申报债权总额'
           or v.sha256 in (select sha256 from versions where id=any(%s::uuid[]))"""
    return rows("""with versions as materialized (
            select id,doc,prior,sha256,edition,project_id from zr.version),
        files as materialized (
            select v.id,v.project_id,e.engine,v.sha256,v.edition,d.title
            from versions v join zr.document d on d.id=v.doc
            join desk.current_extraction e on (e.project_id,e.file,e.sha)=(v.project_id,v.id,v.sha256)
            where not exists(select from versions n where n.prior=v.id)),
        latest as materialized (
            select distinct on (candidate) candidate,rev,state,proposed,kind
            from desk.amount_review order by candidate,rev desc)
        select a.id,a.file,a.seq,a.kind,a.unit,a.raw,a.amount,a.checks,
         encode(sha256(convert_to(jsonb_build_array(v.sha256,a.engine,a.pos,a.offset_start,
                       a.raw,a.kind,a.unit,a.amount,a.seq)::text,'UTF8')),'hex') fingerprint,
         z.rev review_rev,z.state review_state,z.proposed,z.kind proposed_kind,
         v.title,v.edition,v.sha256,a.pos,a.offset_start
        from desk.current_amount a join files v on (a.project_id,a.file,a.engine)=(v.project_id,v.id,v.engine)
        left join latest z on z.candidate=a.id"""+subset+" order by a.id",
        () if proof_files is None else (proof_files,))

def target_revision(rows,key):
    # A claim revision uses only its own current sources, proof files and history.
    # The source fingerprint contains seq, so duplicate checks remain within this claim.
    claim=bool(re.fullmatch(r'L[1-9][0-9]{0,7}',key))
    h=build(rows,key,claim_revision=claim)
    return h['rev'],h['stamp']

def signed_originals(rows):
    """Use current countersigned lines only. An original contract is not a declaration form."""
    from origin_register import fingerprint
    approved=[]
    for r in rows("""select l.id,l.seq,l.label,l.amount,p.name product,s.file,d.facts,
          q.rev,q.fingerprint,q.fields
        from zr.line l join zr.sheet s on s.id=l.sheet_id and s.project_id=l.project_id
        join zr.tranche t on t.id=l.series and t.project_id=l.project_id
        join zr.product p on p.id=t.plan and p.project_id=t.project_id
        join desk.origin_claim_draft d on d.project_id=l.project_id and d.evidence=s.file
        join lateral(select * from desk.origin_review where project_id=d.project_id
          and number=d.contract_number order by rev desc limit 1) q on true
        where l.origin='原件复核' and q.state='通过' and not exists(
          select from jsonb_array_elements_text(q.fields->'versions') files(fid)
          where not exists(select from zr.version v where v.project_id=l.project_id and v.id=files.fid::uuid
              and not exists(select from zr.version n where n.prior=v.id)))
        order by l.seq,l.id""",()):
        evidence=r['fields'].get('versions',[])
        if (str(r['file']) not in evidence or fingerprint(r['facts'])!=r['fingerprint']
                or r['amount']!=D(r['fields']['amount'])):
            continue
        approved.append(dict(key='O'+str(r['id']),label=r['label'],amount=r['amount'],
            state='通过',choice='原件复核',chosen=r['amount'],source=None,rev=r['rev'],
            product=r['product'],seq=r['seq'],evidence=evidence,
            revision=digest([r['fingerprint'],r['rev'],r['fields']])))
    return approved

def payment_flags(leg,proofs,transactions):
    flags=[]
    if len(transactions[leg['paid']])>1:flags.append('同一数额多笔付款')
    origins=defaultdict(set)
    for proof in proofs:
        if proof.get('sha256'):origins[proof['sha256']].add(proof['file'])
    if any(len(files)>1 for files in origins.values()):flags.append('同内容多出处')
    if leg['matching']=='conflict':flags.append('付款用途冲突')
    if not proofs:flags.append('缺原件或已换版')
    return flags

def monetary_traces(rows,seq):
    legs={};reports={};transactions=defaultdict(set);expected=0
    for series in trace_data.mapped_series(rows):
        if seq is not None and seq not in series['sequences']:continue
        expected+=len(series['sequences'])
        try:h=trace_data.data(rows,series['id'])
        except ValueError:continue  # incomplete mappings still count toward required coverage
        if not h:continue
        for leg in h['legs']:
            legs[leg['seq']]=leg
            transactions[leg['paid']].add(leg['tx'])
        for report in h['reports']:reports[report['id']]=report
    return legs,reports,transactions,expected

def build(rows,focus=None,*,claim_revision=False,reviewer=None,core=False,candidate_page=None):
    """core is a read projection. Never use it for a detail, review or decision."""
    paged=candidate_page is not None
    if paged and (core or type(candidate_page) is not int or candidate_page<0):
        raise ValueError('invalid candidate page')
    if (core or paged) and (focus is not None or claim_revision or reviewer is not None):
        raise ValueError('incompatible amount projection')
    seq=int(focus[1:]) if claim_revision else None
    events=defaultdict(list)
    for e in rows("""select key,rev,stamp,state,actor,reason,choice,to_char(created,'YYYY-MM-DD HH24:MI') at
      from desk.fact_event order by rev desc""",()):events[e['key']].append(e)
    if core:
        legs,reports,transactions,expected=monetary_traces(rows,seq)
        # An adopted candidate can contribute evidence and a revision to
        # the board digest. In that case keep the entire visible source set.
        approved_keys={k for k,v in events.items() if k.startswith('C') and v[0]['state']=='通过'}
        proof_files={p['file'] for leg in legs.values() for p in leg['proofs'] if p['role']=='银行影像'}
        proof_files.update(r['file'] for r in reports.values())
        src=all_sources(rows) if approved_keys else all_sources(rows,list(proof_files))
    else:
        src=reference_sources(rows,seq) if claim_revision else all_sources(rows)
    links={} if claim_revision or core else {x['source']:x for x in rows("select source,fingerprint,data from desk.cross_link where version='terms-2'",())}
    active=[];associations={}
    byfile=defaultdict(list); groups=defaultdict(list); seqs=defaultdict(list)
    for x in src:
        pos,start=x.pop('pos'),x.pop('offset_start')
        link=links.get(x['id'])
        if link and x['fingerprint']==link['fingerprint']:
            associations[x['fingerprint']]=link['data']
            active.append(dict(x,**link,pos=pos,offset_start=start,engine='local-1'))
        byfile[x['file']].append(x)
        groups[x['fingerprint']].append(x)
        if x['seq']:seqs[x['seq']].append(x)
    bills=rows("""select l.seq,l.id,l.label,l.amount,l.principal,l.interest,l.fee,s.file,s.declared
        from line l join sheet s on s.id=l.sheet_id
        where l.origin is distinct from '原件复核' order by l.seq""",())
    if len({l['seq'] for l in bills})!=len(bills) or len({l['file'] for l in bills})>1:
        abort(409,'申报说明书或明细序号不唯一，请先核对适用版本')
    from semantic import MODEL,codes
    facts=[];consumed=set();detail=None
    for fp,ref in groups.items():
        if len(ref)>1 and len({(x['review_state'],x['proposed'],x['proposed_kind']) for x in ref})>1:
            for x in ref:x['checks']=x['checks']+['副本复核意见不一致']
    def add(key,label,kind,value,refs,flags,choices,proofs=None,extra=None):
        nonlocal detail
        proofs=proofs or []
        flags=list(dict.fromkeys(flags))
        if any('副本复核意见不一致' in x['checks'] for x in refs):flags.append('副本复核意见不一致')
        if any(p.get('newer') for p in proofs):flags.append('引用有新版')
        if any(x['review_state'] for x in refs):flags.append('候选已办理，核对历史')
        history=events[key]
        # Unreviewed candidate rows expose no revision on a list. Detail,
        # decision, history and snapshot paths still compute the original stamp.
        stamp=(digest([key,value,refs,flags,choices,proofs,extra])
               if kind!='候选组' or history or focus==key else None)
        last=history[0] if history else {}
        state=('需重核' if last.get('stamp')!=stamp else last['state']) if history else '待核'
        row=dict(key=key,label=label,kind=kind,amount=value,state=state,flags=flags,refs=len(refs),
            files=len({x['file'] for x in refs+proofs}),rev=last.get('rev',0),choice=last.get('choice',''))
        row['chosen']=choices.get(row['choice']) if state=='通过' else None
        if key.startswith('C') or kind in ('申报','总额','去账','季末运用'):
            row['source']=next((r['id'] for r in refs if kind!='申报' or r['kind']=='申报金额'),None)
        if kind=='去账' and proofs:
            row['bank']=proofs[0]['file']
        if state=='通过' or kind!='候选组':
            # Only adopted evidence and bank/report anchors contribute to a monetary snapshot.
            # Old supplemental references remain visible and block fact approval separately.
            contributing=proofs if state=='通过' or kind in ('去账','季末运用') else []
            row['evidence']=sorted(set(str(r['file']) for r in refs+contributing))
            row['revision']=stamp
        if reviewer and state=='送审' and last['actor']==reviewer:
            row['can_act']=False
        facts.append(row)
        if focus==key:
            detail=dict(**row,stamp=stamp,sources=refs,proofs=proofs,history=history,choices=choices,extra=extra)
        return row
    def take(refs):
        for x in refs:consumed.add(x['fingerprint'])
    if not core:
        legs,reports,transactions,expected=monetary_traces(rows,seq)
    # Completeness is measured over all visible workbooks, even on the fast
    # single-claim submission path. Only the current row's evidence is priced.
    if claim_revision:
        workbook_files={x['file'] for x in rows("""select distinct file from desk.fact_source
              where kind='底稿利息' and seq<>0""",())}
    else:
        workbook_files={x['file'] for items in seqs.values() for x in items if x['kind']=='底稿利息'}
    if bills:
        from claims import current_workbooks
        current,gap=current_workbooks(lambda sql: rows(sql,()),{l['id'] for l in bills})
        workbook_files.update(r['file'] for r in current)
    for l in bills:
        if claim_revision and l['seq']!=seq:continue
        i=l['seq'];ref=seqs[i];take(ref)
        fields={x['kind']:x for x in ref if x['kind']!='底稿利息'}
        flags=[t for x in ref for t in x['checks'] if not t.startswith('原文横线')]
        books=[x['amount'] for x in ref if x['kind']=='底稿利息']
        valid=all(name in fields and fields[name]['file']==l['file'] and fields[name]['amount']==l[col] for name,col in
               [('申报金额','amount'),('本金','principal'),('利息','interest'),('诉讼费','fee')])
        complete=not gap and bool(books) and len(books)==len(workbook_files) and {x['file'] for x in ref if x['kind']=='底稿利息'}==workbook_files
        if not valid or not complete:flags.append('缺原件或已换版')
        if complete and len(set(books))>1:flags.append('底稿利息不一致')
        if l['fee']:flags.append('费用凭证待核')
        components=l['principal']+l['interest']+(l['fee'] or D(0))
        opts={'表一原列':l['amount'],'表二分项':components}
        if complete and None not in books and len(set(books))==1:opts['底稿重算']=l['principal']+books[0]+(l['fee'] or D(0))
        add('L'+str(i),'#'+str(i)+' '+l['label'],'申报',l['amount'] if valid else None,ref,flags,opts,
            legs[i]['proofs'] if i in legs else [],dict(id=l['id'],seq=i,components=components,delta=l['amount']-components))
    if claim_revision:
        if not detail:abort(404)
        return detail
    total=sum((l['amount'] for l in bills),D(0))
    declarations=[x for x in src if x['kind']=='申报债权总额' and bills and x['file']==bills[0]['file']]
    take(declarations)
    declared=declarations[0]['amount'] if len(declarations)==1 else None
    if bills:
        add('S','说明书正文与表一','总额',declared,declarations,
            ['缺原件或已换版'] if declared is None else ['正文与表一差额'] if declared!=total else [],
            {'保留正文':declared,'采用表一':total},extra=dict(table=total,lines=digest(bills)))
    repeated=Counter(l['tx'] for l in legs.values())
    for i,l in legs.items():
        proofs=[x for x in l['proofs'] if x['role']=='银行影像']
        ref=[x for p in proofs for x in byfile[p['file']] if x['raw'].replace(',','')==format(l['paid'],'.2f')]
        take(ref)
        flags=payment_flags(l,proofs,transactions)
        if repeated[l['tx']]>1:flags.append('同一流水关联多笔，核对分摊')
        add('P'+str(i),'#'+str(i)+' · '+l['paid_at'],'去账',l['paid'],ref,flags,{'仅认去账':l['paid']},proofs,
            dict(tx=l['tx'],memo=l['memo'],contract=l['number'],images=l['images'],link=l['matching']))
    for r in reports.values():
        ref=[x for x in byfile[r['file']] if x['amount']==r['total']]
        take(ref)
        add('R'+str(r['id']),r['end']+' · 计划整体','季末运用',r['total'],ref,
            [] if r['proofs'] else ['缺原件或已换版'],{'独立披露':r['total']},r['proofs'],dict(as_of=r['as_of']))
    # Count unique unconsumed fingerprints in the same order as the full
    # list. Paging earlier would split duplicate sources or include core rows.
    if paged:
        candidates=[fp for fp in groups if fp not in consumed]
        page=min(candidate_page,max(0,(len(candidates)-1)//25))
        wanted=set(candidates[page*25:page*25+25])
        reviews,profiles=current_reviews(rows,active,wanted)
    else:
        reviews,profiles=({}, {}) if core else current_reviews(rows,active)
    roles={fp:role for fp,(role,_) in profiles.items()}
    matching=defaultdict(list)
    def bucket(fp):
        x=groups[fp][0];d=associations.get(fp,{})
        if x['amount'] and len(d.get('plans',[]))==1 and d['status'] not in ('背景或条款','副本目录冲突'):
            return d['plans'][0],x['amount']
    if not core:
        for fp in groups:
            b=bucket(fp)
            if b and fp not in consumed:matching[b].append(fp)
    for fp,ref in groups.items():
        if fp in consumed or (core and 'C'+fp not in approved_keys):continue
        if paged and fp not in wanted:continue
        x=ref[0];flags=list(x['checks'])
        if len(ref)>1:flags.append('同内容多出处')
        if x['amount'] is None:flags.append('识别数值待核' if x['unit']=='元' and any('分隔' in z or '漏位' in z for z in x['checks']) else '单位不明')
        blocked=any(a['review_state'] in ('排除','退回') for a in ref)
        if blocked:flags.append('原金额已排除或退回，须先在文档与金额复核')
        choices={'独立留存':x['amount']}
        if focus=='C'+fp or events.get('C'+fp):
            choices.update({'佐证 #'+str(l['seq']):x['amount'] for l in bills})
        if blocked:choices={}
        related=associations.get(fp,{})
        f=add('C'+fp,x['title'],'候选组',x['amount'],ref,flags,choices,extra=x['kind'])
        if core:continue
        if fp in roles:
            f['sourceRole']=roles[fp]
            f['sourceUse']=profiles[fp][1]
        analysis=reviews.get(fp)
        if analysis and analysis['source'] in {r['id'] for r in ref}:
            judgement=codes(analysis['result'])
            f['judgement']=judgement['kind']
            f['risk']=judgement['risk']
            if judgement['kind'] in ('付款线索','入账线索','处置或回款'):
                caution={'起诉状':'诉状仅陈述款项，须另取收付凭证','证据目录':'目录仅列证据，须调取原件',
                         '信托合同':'合同仅列约定，须查交易记录','计划说明书':'说明书仅列条件，须查交易记录',
                         '计算底稿':'底稿仅供核算，须查交易记录'}.get(roles.get(fp),'须另核交易凭证、收付方向和主体')
                if x['amount'] is None:caution='金额或单位未明。'+caution
                f['modelCaution']=caution
                judgement['caution']=caution
            if focus=='C'+fp:
                detail['judgement']=dict(**judgement,model=MODEL,at=analysis['at'])
        f['association']=related.get('status','待补依据')
        peers=[p for p in matching.get(bucket(fp),[]) if groups[p][0]['sha256']!=x['sha256']]
        if related:related=dict(related,peer_count=len(peers))
        f['verification']=review(related).get('suggest')
        f['peers']=len(peers)
        f['proposals']=related.get('lines',[])
        if focus=='C'+fp:
            detail['relation']=dict(related,**review(related),sourceRole=roles.get(fp),sourceUse=f.get('sourceUse'),peer_count=len(peers),related=[dict(key='C'+other,title=groups[other][0]['title'],sourceRole=roles.get(other)) for other in sorted(peers)]) if related else None
    approved=defaultdict(list)
    for f in facts:
        if f['state']=='通过' and f['choice'].startswith('佐证 #'):
            approved['L'+f['choice'].split('#')[1]].append(f['key'])
    if focus:
        if not detail:abort(404)
        detail['links']=approved[focus]
        if focus.startswith('L'):detail['proposals']=[dict(key=f['key'],title=f['label'],sourceRole=f.get('sourceRole'),sourceUse=f.get('sourceUse')) for f in facts if int(focus[1:]) in f.get('proposals',[]) and f.get('association')=='产品及金额相符']
        detail['locators']={str(x['id']):x['locator'] for x in rows('select id,locator from desk.fact_source where id=any(%s::uuid[])',([x['id'] for x in detail['sources']],))}
        detail['pp']=rows('select file,boxes from desk.pp_check where file=any(%s::uuid[])',([p['file'] for p in detail['proofs']],))
        return detail
    metrics=[]
    def measure(name,values,expected):
        if not expected:return
        complete=len(values)==expected and expected>0 and None not in values
        metrics.append(dict(name=name,count=len([v for v in values if v is not None]),expected=expected,
                            amount=sum(values,D(0)) if complete else None))
    lines=[x for x in facts if x['kind']=='申报']
    measure('正文列示',[declared],int(bool(bills)))
    measure('表一申报',[x['amount'] for x in lines],len(bills))
    for kind in ('本金','利息','诉讼费'):
        measure(kind+' · 列明项',[x['amount'] for x in src if x['seq'] and x['kind']==kind and (kind!='诉讼费' or x['amount'] is not None)],
                len(bills) if kind!='诉讼费' else sum(l['fee'] is not None for l in bills))
    measure('表二分项',[l['principal']+l['interest']+(l['fee'] or D(0)) for l,x in zip(bills,lines) if x['amount'] is not None],len(bills))
    measure('专项去账 · 非入账',[x['amount'] for x in facts if x['kind']=='去账' and not any(t in x['flags'] for t in ('引用有新版','缺原件或已换版','同一流水关联多笔，核对分摊'))],expected)
    measure('全批复核采用',[x['chosen'] for x in lines if x['state']=='通过'],len(bills))
    approved=signed_originals(rows)
    measure('原件复核 · 已确认申报',[x['amount'] for x in approved],len(approved))
    if core:return dict(metrics=metrics,facts=facts,approvedOrigins=approved)
    if paged:
        return dict(core=True,metrics=metrics,facts=facts,advice=advice,
                    candidatePage=page,candidateTotal=len(candidates))
    return dict(metrics=metrics,facts=facts,approvedOrigins=approved,total=len(src),unique=len(groups),advice=advice,
           modelCount=sum('judgement' in x for x in facts),groupCount=sum(x['kind']=='候选组' for x in facts))

def install_govern(app,rows,one,guard,field,audit,content):
    @app.get('/api/govern')
    def overview_fact():
        guard('admin','operator','lawyer')
        view=request.args.get('view')
        if view=='core':
            h=build(rows,core=True)
            return dict(core=True,metrics=h['metrics'],advice=advice,
                        facts=[x for x in h['facts'] if x['kind']!='候选组'])
        if view=='candidates':
            page=request.args.get('page','0')
            if len(request.args.getlist('page'))>1 or not re.fullmatch(r'0|[1-9][0-9]{0,7}',page):
                abort(400)
            return build(rows,candidate_page=int(page))
        if view=='counts':
            h=build(rows)
            return dict(modelCount=h['modelCount'],groupCount=h['groupCount'])
        if view!='review':
            return build(rows)
        # No event means no submitted or stale decision. Check within this user's project.
        if not one('select exists(select from desk.fact_event where project_id=%s) as present',(g.p,))['present']:
            return dict(facts=[])
        # Reuse the version/stamp check. An old approval can now require a new review.
        return dict(facts=[{k:x[k] for k in ('key','label','state','can_act') if k in x}
                           for x in build(rows,reviewer=g.name)['facts']
                           if x['state'] not in ('待核','撤回')])
    @app.get('/api/govern/<key>')
    def fact_detail(key):
        guard('admin','operator','lawyer')
        h=build(rows,key)
        audit('查阅治理依据',key)
        return h
    @app.post('/api/govern/<key>')
    def decide_fact(key):
        state=field('state')
        if state=='送审':guard('admin','operator')
        elif state in ('通过','排除','退回','撤回'):guard('lawyer')
        else:abort(400)
        reason=field('reason',1000)
        one('select pg_advisory_xact_lock(hashtextextended(%s,0))',('claims'+str(g.p),))
        h=build(rows,key,claim_revision=bool(re.fullmatch(r'L[1-9][0-9]{0,7}',key)))
        if h['stamp']!=field('stamp') or h['rev']!=g.body.get('rev'):abort(409)
        if state=='送审':
            choice=field('choice')
            if h['state'] not in ('待核','退回','撤回','需重核') or choice not in h['choices']:abort(409)
        else:
            choice=h['choice']
            if state=='撤回':
                if h['state'] not in ('通过','排除'):abort(409)
            elif h['state']!='送审':abort(409)
            elif h['history'][0]['actor']==g.name:abort(403)
        if state=='通过' and ('副本复核意见不一致' in h['flags'] or h['choices'].get(choice) is None or '引用有新版' in h['flags'] or '缺原件或已换版' in h['flags'] or '同一流水关联多笔，核对分摊' in h['flags']):
            abort(409,'缺金额或依据已变化，请退回核查')
        if state in ('送审','通过'):
            for k in {x['file'] for x in h['sources']+h['proofs']}:
                _,f=content(k);f.close()
        g.c.execute("""insert into desk.fact_event(project_id,key,rev,stamp,actor,state,choice,reason)
          values(%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,key,h['rev']+1,h['stamp'],g.name,state,choice,reason))
        audit('治理'+state,key)
        return dict(ok=True)
