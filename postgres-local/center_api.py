import re
from decimal import Decimal
from flask import g,abort,request
from center_parse import ENGINE,NAMES
ACTIVE=""" e.engine=%s and e.sha=v.sha256 and not exists(select from zr.version n where n.prior=v.id) """
LATEST="""left join lateral (select * from desk.amount_review x where x.candidate=a.id order by rev desc limit 1) z on true"""

def amount_alerts(rows,project):
    """Keep original OCR alongside the page reading. Neither is an amount approval."""
    # One RLS-filtered pass per relation even on a fresh restore without planner statistics.
    return rows("""with visible as materialized (
         select id,doc,sha256,project_id,prior from zr.version),
      pages as materialized (select project_id,file,page,sha from desk.pp_page),
      docs as materialized (select project_id,id,title from zr.document),
      parsed as materialized (select project_id,file,engine,sha from desk.current_extraction)
      select a.file,a.page,a.issue,a.reading,coalesce(r.raw,a.reading) as raw,
             r.candidate,coalesce(r.unit,a.unit) as unit,
             coalesce(r.kind,'待核') as kind,a.note as reason,r.note,
             coalesce(r.state,'待核') as state,r.box,r.size
        from desk.amount_alert a
        join visible v on v.project_id=a.project_id and v.id=a.file
        join docs d on d.project_id=v.project_id and d.id=v.doc
        join parsed e on e.project_id=a.project_id and e.file=a.file
        join pages p on p.project_id=a.project_id and p.file=a.file
             and p.page=a.page and p.sha=v.sha256
        left join desk.page_reading r on (r.project_id,r.file,r.page,r.issue,r.reading)
                                     = (a.project_id,a.file,a.page,a.issue,a.reading)
        where a.project_id=%s and a.page>0 and e.engine=%s and e.sha=v.sha256
          and not exists(select from visible n where n.prior=v.id)
        order by d.title,a.file,a.page,a.issue,a.reading,a.unit,a.note""",(project,ENGINE))

def amount_purposes(rows):
    # Only copy strong label hints to byte-identical current locations. Keep kind and raw unchanged.
    data=rows("""with files as materialized (
        select id,sha256,project_id,prior from zr.version),
      visible as materialized (
        select a.id,a.pos,a.offset_start,a.raw,a.engine,a.project_id,v.sha256
        from desk.current_amount a join files v on (a.project_id,a.file)=(v.project_id,v.id)
        where a.seq is null and not exists(select from files n where n.prior=v.id))
      select b.id,case when l.data->>'word'='暂合计' then '暂合计' else l.data->>'tag' end as purpose
      from desk.cross_link l join visible a on a.id=l.source and a.project_id=l.project_id
      join visible b on (b.project_id,b.sha256,b.engine,b.pos,b.offset_start,b.raw)=
                        (a.project_id,a.sha256,a.engine,a.pos,a.offset_start,a.raw)
      where l.version='terms-2' and l.data->>'status'='背景或条款' and
      (l.data->>'word'='暂合计' or l.data->>'tag' in ('保全限额','实际冻结金额','资金占用费'))""",())
    return {r['id']:r['purpose'] for r in data}

def install_center(app,one,rows,guard,field,audit,content):
    @app.get('/api/center')
    def center():
        guard('admin','operator','lawyer')
        review_only=request.args.get('view')=='review'
        if review_only and not one("""select exists(select from desk.amount_review where project_id=%s)
                or exists(select from desk.box_event where project_id=%s) as present""",(g.p,g.p))['present']:
            return dict(items=[],docs=[])
        docs=rows("""select e.file,d.title,v.edition,e.state,coalesce((select e.category||jsonb_build_object('code',case when f.decision->>'status'='classified' then f.decision->'code' end,'ai',null,'suggestions',f.decision->'candidates','source',f.decision->'reason') from desk.auto_filing f where f.file=e.file and f.sha=e.sha),e.category) category,e.issues,jsonb_array_length(e.fragments) parts,
        (select code from desk.category where file=e.file order by revision desc limit 1) manual,
        count(*) over(partition by v.sha256) copies
        from desk.current_extraction e join zr.version v on v.id=e.file join zr.document d on d.id=v.doc where """+ACTIVE+""" order by d.title""",(ENGINE,))
        # Resolve RLS-visible versions once, including supersessions and file hashes.
        # Avoid re-running the permission and review subqueries for every token.
        candidates=rows("""with versions as materialized (
            select id,project_id,sha256,prior from zr.version),
          files as materialized (
            select e.file,e.project_id,e.engine from desk.current_extraction e join versions v
              on (e.project_id,e.file,e.sha)=(v.project_id,v.id,v.sha256)
            where e.engine=%s and not exists(select from versions n where n.prior=v.id)),
          latest as materialized (
            select distinct on (candidate) candidate,state,rev,proposed,actor
            from desk.amount_review order by candidate,rev desc)
          select a.file,a.id,a.kind,a.raw,a.unit,a.amount,a.seq,a.checks,coalesce(z.state,'待核对') state,z.proposed,
            coalesce(z.rev,0) rev,z.actor=%s mine from desk.current_amount a join files using(project_id,file,engine)
            left join latest z on z.candidate=a.id
            order by a.seq nulls last,a.file,a.pos,a.offset_start""",(ENGINE,g.name))
        from page_locator import ALGORITHM
        index={r['candidate']:r for r in rows('''with latest as materialized (
            select distinct on (candidate) candidate,state,actor from desk.box_event order by candidate,rev desc)
            select p.candidate,p.hits,b.state,b.actor=%s mine from desk.anchor_check p
            left join latest b using(candidate) where algorithm=%s''',(g.name,ALGORITHM))}
        if review_only:
            # Use the exact same live versions and anchor algorithm as the full listing.
            items=[]
            for x in candidates:
                marker=index.get(x['id'])
                pending=marker and marker['state']=='送审'
                if pending or x['state'] not in ('待核对','撤回'):
                    item={k:x[k] for k in ('file','id','raw','state','seq')}
                    # A page marker and an amount may have different submitters.
                    if x['state']=='送审' and x['mine']:item['can_act']=False
                    if pending:
                        item['locating']='框选待复核'
                        if marker['mine']:item['can_mark_review']=False
                    items.append(item)
            files={x['file'] for x in items}
            return dict(items=items,docs=[dict(file=d['file'],title=d['title']) for d in docs if d['file'] in files])
        for x in candidates:x.pop('mine')
        alerts=amount_alerts(rows,g.p)
        # An alert can point to a live, same-file value only. Never expose retired candidates.
        visible={(x['file'],x['id'],x['raw']) for x in candidates}
        purposes=amount_purposes(rows)
        for alert in alerts:
            if (alert['file'],alert['candidate'],alert['raw']) in visible:
                purposes[alert['candidate']]=alert['kind']
            else:
                alert['candidate']=None
        for x in candidates:
            if x['id'] in purposes:x['purpose']=purposes[x['id']]
            b=index.get(x['id'])
            if b:x['locating']={'送审':'框选待复核','通过':'框选已通过'}.get(b['state'],'仅原页' if not b['hits'] else '同页多处' if b['hits']>1 else '单处命中')
        supplements={x['file']:x['label'] for x in rows('select file,label from desk.recovery')}
        for x in docs:x['supplement']=supplements.get(x['file'])
        return dict(docs=docs,items=candidates,codes=NAMES,alerts=alerts)
    @app.get('/api/center/file/<uuid:k>')
    def extracted(k):
        guard('admin','operator','lawyer')
        row=one("""select e.sha,e.issues,coalesce((select e.category||jsonb_build_object('code',case when f.decision->>'status'='classified' then f.decision->'code' end,'ai',null,'suggestions',f.decision->'candidates','source',f.decision->'reason') from desk.auto_filing f where f.file=e.file and f.sha=e.sha),e.category) category,e.fragments->0 as "first",e.fragments->1 as "second",
          (select count(*) from desk.category where file=e.file) revision from desk.current_extraction e join zr.version v on v.id=e.file where e.file=%s and """+ACTIVE,(k,ENGINE))
        if not row:abort(409)
        scans=rows('select page,width,height from desk.pp_page where file=%s order by page',(k,))
        row['pages']=[x['page'] for x in scans]
        row['geometry']={str(x['page']):[x['width'],x['height']] for x in scans}
        rec=one('select label,items from desk.recovery where file=%s and sha=%s',(k,row['sha']))
        if rec and rec['label']=='压缩包核对':
            for item in rec['items']:
                item['matches']=rows('''select v.id as file,d.title,v.edition from zr.version v join zr.document d on d.id=v.doc
                    where v.sha256=%s and not exists(select from zr.version n where n.prior=v.id) order by v.id''',(item.pop('sha'),))
        row['supplement']=rec
        audit('查看解析依据',str(k))
        return row
    @app.get('/api/center/<uuid:k>')
    def detail_amount(k):
        guard('admin','operator','lawyer')
        row=one("""select a.*,e.sha,e.fragments->a.pos fragment,r.kind reading_kind,
        case when a.pos>0 then e.fragments->(a.pos-1) end before,e.fragments->(a.pos+1) after
        from desk.current_amount a join desk.current_extraction e on e.file=a.file and e.engine=a.engine
        join zr.version v on v.id=a.file
        left join desk.page_reading r on (r.project_id,r.file,r.candidate,r.raw)=(a.project_id,a.file,a.id,a.raw)
        where a.id=%s and """+ACTIVE,(k,ENGINE))
        if not row:abort(409)
        _,f=content(row['file'])
        f.close()
        from relate import local_field
        parts=([row['before']] if row['before'] else [])+[row['fragment']]
        field_hint=local_field(parts,len(parts)-1,row['offset_start'],row['raw'])
        reading_kind=row.pop('reading_kind')
        if reading_kind:
            row['purpose']=reading_kind
        elif field_hint and row['seq'] is None:
            row['purpose']='暂合计' if field_hint[1]=='暂合计' else field_hint[0]
        row['marks']=rows('select actor,state,reason,rev from desk.box_event where candidate=%s order by rev desc',(k,))
        row['can_mark']=bool(one('select 1 from desk.anchor_check where candidate=%s',(k,)))
        row['history']=rows("""select rev,state,kind,actor,proposed,reason,to_char(created,'YYYY-MM-DD HH24:MI') at from desk.amount_review where candidate=%s order by rev desc""",(k,))
        audit('核看金额原文',str(k))
        return row
    @app.post('/api/center/<uuid:k>')
    def review_amount(k):
        state=field('state')
        if state=='送审':guard('admin','operator')
        elif state in ('通过','退回','排除','撤回'):guard('lawyer')
        else:abort(400)
        reason=field('reason',1000)
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
        a=one("""select a.file,z.actor,z.state,z.proposed,z.kind,coalesce(z.rev,0) rev from desk.current_amount a
          join desk.current_extraction e on e.file=a.file and e.engine=a.engine join zr.version v on v.id=a.file """+LATEST+
          ' where a.id=%s and '+ACTIVE,(k,ENGINE))
        if not a or a['rev']!=g.body.get('rev'):abort(409)
        _,f=content(a['file'])
        f.close()
        if state=='送审':
            if a['state'] not in (None,'退回','撤回'):abort(409)
            kind=field('kind',40)
            value=field('proposed',35,True)
            if value and not re.fullmatch(r'-?\d{1,26}(?:\.\d{1,2})?',value):abort(400)
            value=Decimal(value) if value else None
        else:
            if a['state'] not in (('通过','排除') if state=='撤回' else ('送审',)):abort(409)
            if state!='撤回' and a['actor']==g.name:abort(403)
            value,kind=a['proposed'],a['kind']
            if state=='通过' and value is None:abort(400,'金额空缺，请退回或排除')
        g.c.execute("""insert into desk.amount_review(project_id,candidate,rev,actor,state,reason,proposed,kind)
           values(%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,k,a['rev']+1,g.name,state,reason,value,kind))
        audit('金额'+state,str(k))
        return dict(ok=True)
