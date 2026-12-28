"""Derive local project records only from visible, current evidence."""
import psycopg
from local_project import check

def dispatch(c,pid):
    c.execute("""insert into desk.task_plan(project_id,task,rev,assignee,reason,file,claim_line,actor)
        select t.project_id,t.id,o.rev,a.login,'自动分派，请核对凭证和计算依据',s.file,l.id,'system_auto'
        from zr.task t join zr.object o on o.id=t.id
        cross join lateral (select case when count(*)=1 then min(login) end as login from desk.account
            where project_id=t.project_id and enabled and level='operator') a
        left join zr.line l on o.source_key='p7:'||l.sheet_id::text||':'||l.seq::text
        left join zr.sheet s on s.id=l.sheet_id
        where t.project_id=%s and o.source_key like 'p7:%%' and t.status='待办理'
        and not exists(select from desk.task_plan p where p.task=t.id) on conflict do nothing""",(pid,))

def milestone(visible,book,minutes,verified,notices=()):
    """Only current versions count. A report of a filing is not proof of submission."""
    from decimal import Decimal
    active=set(map(str,visible))
    if not active:return 's1','preparation','尚无有效案卷，请补充原件。',[]
    rows=book['rows']
    matched=[r for r in rows if all(str(r.get(k)) in active for k in ('file','proof'))
             and r.get('principal') and r.get('shares') and not r.get('conflicts')
             and ((r.get('source')!='转让' and Decimal(r['principal'])==Decimal(r['shares'])>0)
                  or (r.get('source')=='转让' and r.get('fullTransfer') and r.get('interest') is not None
                      and r.get('acquired') and r.get('price') and r.get('priorHolder') and r.get('owner'))) ]
    basis={str(r[k]) for r in matched for k in ('file','proof')}
    if verified:
        basis.update(str(f) for f in verified)
        return 's3','followup','已复核实际递交记录，回执及审核结论仍按各自凭证核对。',sorted(basis)
    if notices:
        basis.update(map(str,notices))
        return 's3','preparation','会议通知已复核，进入核查阶段。申报递交情况另核。',sorted(basis)
    if rows and len(matched)==len(rows):
        return 's3','preparation',f'{len(rows)} 笔合同均已核对份额或受让依据，进入资产核查。付款、身份和申报仍需核对。',sorted(basis)
    if minutes:
        return 's2','preparation','已按纪要更新跟进记录，尚无足够凭证确认申报。',sorted(str(f) for f in minutes)
    # Do not log a revision on each file during a bulk upload.
    return 's2','preparation','已收到案卷，自动开始资料建档。',[min(active)]

def verified_deliveries(actions,visible):
    """A delivery depends on the entire chain back to an active mandate."""
    from practice import KINDS
    index={key:(parent,file,kind,state) for key,parent,file,kind,state in actions}
    active=set(visible)
    verified=set()
    for key,(_,_,kind,_) in index.items():
        if kind!='实际递交':continue
        seen=set()
        chain=set()
        while key in index and key not in seen:
            seen.add(key)
            parent,file,kind,state=index[key]
            if state!='通过' or file not in active:break
            chain.add(file)
            if kind=='委托授权' and parent is None:
                verified.update(chain)
                break
            if parent not in index or index[parent][2] not in KINDS[kind]:break
            key=parent
    return verified

def reconcile(c,pid,visible,book):
    prev=c.execute("""select r.rev,r.phase,r.stage,r.actor,r.note,
        case when p.status<>'本地独立项目' then p.phase end,
        case when p.status<>'本地独立项目' then p.stage end
        from desk.project_progress r join zr.project p on p.id=r.project_id
        where r.project_id=%s order by r.rev desc limit 1""",(pid,)).fetchone()
    if prev and prev[3]!='system_auto':return
    if not prev and not visible:return
    if not prev and c.execute("""select 1 from zr.project where id=%s and status<>'本地独立项目'
            and (phase in ('s3','s4') or stage in ('filing','followup','distribution'))""",(pid,)).fetchone():
        return  # Never replace a previously imported human milestone.
    minutes=[f for f, in c.execute("""select file from desk.minutes_ai
                where project_id=%s and file=any(%s::uuid[]) and facts<>'[]'::jsonb
                and file in (select file from desk.minute_sources())""",(pid,list(visible)))]
    actions=list(c.execute("""select a.id,a.parent,a.file,a.kind,
          (select decision from desk.case_step where subject=a.id order by rev desc limit 1)
          from desk.case_action a where a.project_id=%s""",(pid,)))
    verified=verified_deliveries(actions,visible)
    notices={f for _,parent,f,kind,state in actions if kind=='会议通知' and parent is None and state=='通过' and f in visible}
    phase,stage,note,basis=milestone(visible,book,minutes,verified,notices)
    if prev:
        prior=c.execute('select files from desk.progress_basis where project_id=%s and rev=%s',(pid,prev[0])).fetchone()
        old=set(map(str,prior[0])) if prior else set()
        stale=bool(old-set(map(str,visible)))
        # Old workers sometimes overwrote an imported stage with a lower
        # automatic revision. Recover the project label, never a delivery fact.
        floor=max(prev[1],prev[5] or '')
        regression=phase<floor
        if regression:
            phase=floor
            note='保留当前项目阶段，请核对最新案卷及办理情况。'
        stages=('preparation','filing','followup','distribution')
        imported=prev[6] in stages and stages.index(prev[6])>stages.index(stage)
        if imported:
            stage=prev[6]
            note='沿用原项目申报环节，待核实。递交、回执和到账以复核凭证为准。'
        elif regression or (prev[2]=='followup' and stage!='followup'):
            note='原依据已换版、移除或不再成立，需重核。'+note
        if (phase,stage)==prev[1:3] and prior and not stale:
            if old==set(basis) and prev[4]==note:return
            if phase=='s2' and not minutes and not regression and prev[4]==note:return
    rev=prev[0]+1 if prev else 1
    if c.execute("""insert into desk.project_progress(project_id,rev,phase,stage,note,actor)
        values(%s,%s,%s,%s,%s,'system_auto') on conflict do nothing returning rev""",
        (pid,rev,phase,stage,note)).fetchone():
        c.execute("""insert into desk.progress_basis(project_id,rev,files) values(%s,%s,%s::uuid[])""",
                  (pid,rev,basis))

def advance(name,previous):
    if name!='zr_workbench':check(name)
    import phase7,desk_refresh,origins,origin_register
    with psycopg.connect(dbname=name) as c:
        pid,status=c.execute('select id,status from zr.project').fetchone()
        if name!='zr_workbench' and status!='本地独立项目':raise ValueError('项目不匹配')
        if not c.execute("select pg_try_advisory_xact_lock(hashtext('project_builder'))").fetchone()[0]:return previous
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(pid),))
        c.execute('set local session authorization zr_extract')
        visible=frozenset(r[0] for r in c.execute('select v.id from zr.version v where not exists(select from zr.version n where n.prior=v.id)'))
        c.execute('reset session authorization')
        fingerprint=(visible,c.execute("""select (select count(*) from desk.case_step),
          (select count(*) from desk.case_action),(select count(*) from desk.origin_review),
          (select count(*) from desk.minutes_ai),(select max(created) from desk.minutes_ai),
          (select count(*) from desk.minute_sources()),
          count(*),max(created) from desk.extraction""").fetchone(),
          tuple(c.execute("select login,level from desk.account where enabled and level in ('operator','admin','lawyer') order by login")))
        if fingerprint==previous:return previous
        c.execute("""insert into desk.account(login,secret,level,project_id,enabled)
            values('system_auto','!','reader',%s,false) on conflict do nothing""",(pid,))
        desk_refresh.sync(c,pid,visible)
        book=origins.sync(c,pid,visible)
        origin_register.sync(c,pid,book)
        reconcile(c,pid,visible,book)
        if name!='zr_workbench' and visible:
            result=phase7.run(c,visible)
            if result.get('waiting'):return previous
            dispatch(c,pid)
        return fingerprint
