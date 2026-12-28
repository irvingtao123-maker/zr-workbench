"""Active follow-up sources. Rechecks retain the original disclosure policy."""
import uuid
from flask import g,abort
import minutes_ai

# Same current-project scope as desk.reader_progress(). Return a flag only.
PENDING_STAGE_SQL="""create or replace function desk.pending_stage() returns boolean
    language sql stable security definer set search_path=pg_catalog as $$
    select coalesce((select r.actor='system_auto' and starts_with(r.note,'沿用原项目申报环节，待核实。')
        from desk.project_progress r join desk.identity() i using(project_id)
        where i.level in ('reader','lawyer','operator','admin')
        order by r.rev desc limit 1),true)
    $$;
    revoke all on function desk.pending_stage() from public;
    grant execute on function desk.pending_stage() to zr_web"""

def prepare(c):
    minutes_ai.prepare(c)
    c.execute(PENDING_STAGE_SQL)
    if c.info.dbname=='zr_workbench' and c.execute("select to_regprocedure('hub.reader_files()')").fetchone()[0]:
        # Expose only the category decision for readable files, never internal
        # follow-up material, processing status, text, or the reviewer roster.
        c.execute("""create or replace function desk.reader_follow_files() returns setof uuid
            language sql stable security definer set search_path=pg_catalog as $$
             select j.file from desk.minute_jobs j join desk.eligible_minutes() s on s.file=j.file
             where j.submitted and j.status in ('done','cached','private_done')
             and j.file in (select hub.reader_files()) and """+_FOLLOW_FILING.removesuffix(' as follow_filing')+"""
            $$;
            revoke all on function desk.reader_follow_files() from public;
            grant execute on function desk.reader_follow_files() to zr_web""")

LABEL={
    'queued':'跟进记录待分析',
    'blocked':'未分析，正文过短、过长或含敏感信息，请核对并上传脱敏新版本',
    'date':'未分析，正文与文件名日期缺失、冲突或无效，请核对后换版',
    'empty':'已分析，未发现明确的办理事项',
    'failed':'跟进分析失败，可单份重试',
    'inactive':'已暂停，请核对上传人权限和文件版本',
    'local':'仅本机保存，未发送给分析服务',
    'private':'按上传选择，未发送跟进正文',
    'private_pending':'等待本机提取跟进记录',
    'private_inactive':'本机提取已暂停，请核对上传人权限和文件版本',
    'private_failed':'本机提取失败，可单份重试',
    'private_done':'已在本机提取跟进记录',
    'private_empty':'本机未识别到明确事项，请核对原文',
    'done':'已提取跟进记录',
    'cached':'已复用相同正文和日期的跟进结果'
}

# Resolve only the classifier's explicit "no match" outcome. Derive from
# the current source instead of rewriting the immutable intake decision.
_FOLLOW_FILING="""exists (
    select from desk.minutes_ai ma
    join zr.version fv on (fv.project_id,fv.id)=(ma.project_id,ma.file)
    left join desk.auto_filing af on (af.file,af.sha)=(fv.id,fv.sha256)
    cross join lateral (select coalesce(af.decision,fv.classification) as choice) d
    where ma.file=j.file and ma.status_facts->0 is not null
      and choice->>'status'='unclassified' and choice->>'code' is null
      and choice->>'reason'='现有目录未能明确匹配，请按证明用途核对'
      and choice->'candidates'='[]'::jsonb
      and not exists(select from desk.category c where c.file=fv.id)
      and not exists(select from zr.version n where n.prior=fv.id)
    ) as follow_filing"""

def follow_archive(row):
    if not row.get('follow_filing') or row['status'] not in ('done','cached','private_done'):return
    name=row['title']
    if not minutes_ai.KIND.search(name) or any(word in name for word in (
            '九民会议纪要','全国法院民商事审判工作会议纪要','证据汇总','截图','新闻','自媒体')):return
    return dict(code='0503',status='classified',candidates=['0503'],
                reason='跟进资料已有可追溯的进展记录，按阶段通报归入项目管理。')

def outcomes(rows,*,with_filing=False):
    extra=','+_FOLLOW_FILING if with_filing else ''
    return rows("""select v.id as file,v.edition,
        coalesce((select filename from zr.location where file=v.id order by path limit 1),d.title) title,
        j.status,j.tries,h.reason,h.locator,
        exists(select from desk.minutes_ai m cross join lateral jsonb_array_elements(m.facts) z
                  where m.file=v.id and coalesce(z->>'action','')<>'') actionable"""+extra+"""
        from zr.version v join zr.document d on d.id=v.doc
        left join desk.minute_jobs j on j.file=v.id and j.submitted
        left join desk.register_hold h on h.file=v.id
        where v.project_id=%s and (j.status is not null or h.file is not null)
        and not exists(select from zr.version n where n.prior=v.id)
        and v.id in (select file from desk.minute_sources())
        order by title,v.id""",(g.p,))

def describe(row):
    state=row['status']
    label=LABEL.get(state)
    if state=='private' and not minutes_ai.KIND.search(row['title']):label=None
    if state in ('queued','private_pending'):
        if row['tries']:label=('本机提取' if state=='private_pending' else '跟进分析')+'未成功，已安排自动重试'
        elif not minutes_ai.KIND.search(row['title']):label=None
    if state in ('done','cached','private_done') and not row['actionable']:label+='，无新增行动项'
    if row['reason']:
        hold=row['reason']+' · '+row['locator']
        label=label+'。'+hold if label else hold
    return label

def analysis_detail(rows,version):
    # Never offer reanalysis of historical originals, a superseded version,
    # unsubmitted work, or the same version while another job is running.
    result=rows("""select j.status,m.revision,
        coalesce((select filename from zr.location where file=s.file order by path limit 1),'') title,
        """+_FOLLOW_FILING+""" from desk.minute_jobs j
        join desk.minute_sources() s on j.file=s.file
        left join desk.minutes_ai m on m.file=s.file and m.project_id=s.project_id
        where s.project_id=%s and s.file=%s and j.submitted""",(g.p,version))
    if not result:return
    row=result[0]
    status=row['status']
    if not row['revision'] or status not in LABEL:return
    return dict(label=LABEL[status],revision=row['revision'],local=status.startswith('private'),archive=follow_archive(row),
                retry=(g.user['level'] in ('operator','admin') or g.get('team_work')) and status in
                   ('done','cached','empty','failed','private_done','private_empty','private_failed'))

def related_tasks(items,version,previous):
    """Only link tasks resolvable from the follow-up view, including finished work."""
    prior={t['id']:t for t in previous}
    result=[]
    for t in items:
        if t['id'] not in prior and not any(ref['file']==version for ref in t.get('feedbackFiles',())):
            continue
        row={key:t.get(key) for key in ('id','title','status','feedbackState')}
        if prior.get(t['id'],{}).get('cited'):row['cited']=True
        result.append(row)
    return result

def current_tasks(rows,query):
    items=rows(query)
    minutes_ai.apply(rows,items,[])
    return items

def check_current(items,key):
    """A feedback-only revision does not increment zr.object.rev."""
    task=next((t for t in items if t['id']==key),None)
    if task is None:abort(409,'事项已合并或依据已变化，请刷新后核对')
    if task['assignee'] and task['assignee']!=g.name and g.user['level']!='admin' and not g.get('team_work'):
        abort(403,'仅指定经办人或管理员可办理')
    if task.get('feedbackRevision')!=g.body.get('feedbackRevision'):
        abort(409,'资料反馈已更新，请重新打开任务并核对最新依据')
    return task

def annotate(rows,items):
    if g.user['level'] not in ('admin','operator','lawyer'):return
    by_file={str(r['file']):r for r in outcomes(rows,with_filing=True)}
    for item in items:
        row=by_file.get(str(item.get('file') or item.get('id')))
        if row and (label:=describe(row)):
            item.update(followStatus=label,followRetry=row['status'] in ('failed','private_failed') and (g.user['level']!='lawyer' or bool(g.get('team_work'))))
            if not (item.get('manual') or item.get('automatic') or item.get('packet')) and item.get('state')=='未分类':
                if decision:=follow_archive(row):
                    item.update(followCategory=decision,automatic=decision['code'],state='自动分类')

def project(rows,tasks,nodes):
    tasks[:]=[t for t in tasks if t['reason']!='登记未确定经办人，请分派核实'
              or t['rev']>1 or (t.get('edition') and not t.get('superseded'))]
    minutes_ai.apply(rows,tasks,nodes)
    if not nodes:return
    intake=[]
    for row in outcomes(rows):
        label=describe(row)
        if label and (row['reason'] or row['status'] not in ('done','cached','private_done')):
            intake.append(dict(file=row['file'],title=row['title'],edition=row['edition'],
                               reason=label,retry=row['status'] in ('failed','private_failed','empty','private_empty')))
    nodes[0]['intake']=intake
    nodes[0]['progressBasis']=rows("""select v.id as file,v.edition,
          coalesce((select filename from zr.location where file=v.id order by path limit 1),d.title) title
          from desk.progress_basis b join zr.version v on v.id=any(b.files) join zr.document d on d.id=v.doc
          where b.project_id=%s and b.rev=(select max(rev) from desk.project_progress where project_id=b.project_id)
          order by title,v.id""",(g.p,))

def retry():
    if g.user['level'] not in ('operator','admin') and not g.get('team_work'):abort(403)
    try:file=uuid.UUID(str(g.body.get('file')))
    except ValueError:abort(400,'请选择要重试的文件')
    if not g.c.execute('select desk.retry_minutes(%s) ok',(file,)).fetchone()['ok']:
        abort(409,'文件已换版、无权处理或当前无需重试')
    g.c.execute('insert into desk.log(actor,action,target,project_id) values(%s,%s,%s,%s)',
                (g.name,'重试跟进分析',str(file),g.p))
    return dict(ok=True)

# Only propose a change. Both views read the same active versions and task statuses.
_CHECKPOINTS={
    's1':{'scope-mandate','authority-handover','team-handover'},
    's2':{'intake-check','product-position','index-versions'},
    's3':{'filing-proof','feedback-result','meeting-report','property-sale'},
}

def stage_advice(project,nodes):
    phase,stage=project.get('phase'),project.get('stage')
    if phase not in ('s1','s2','s3','s4') or not stage:return None
    def advice(reason,target=phase,step=stage):
        return dict(reason=reason,phase=target,stage=step,change=(target,step)!=(phase,stage))

    records=[r for n in nodes for r in n.get('records') or []]
    passed={r['kind'] for r in records if r['state']=='通过'}
    updates=[(n['id'],u) for n in nodes for u in n.get('updates',[])
             if u.get('actor')=='system_auto']
    latest={}
    for node,u in updates:
        key=u.get('task') or u.get('id')
        latest[key]=max(latest.get(key,''),u['day'])
    if any(u.get('conflict') and u['day']==latest[u.get('task') or u.get('id')] for _,u in updates):
        return advice('同一事项的反馈有冲突，请先核对原文，暂时保留当前阶段。')
    if any(r['state']=='需重核' for r in records) or (project.get('note') or '').startswith('原依据已换版、移除或不再成立，需重核。'):
        return advice('原依据有变化，请在阶段记录中核实后再调整。')
    active={node for node,u in updates if u['day']==latest[u.get('task') or u.get('id')]}
    if '分配方案' in passed and stage!='distribution':
        return advice('分配方案已复核，实际到账仍需单独核对。',max(phase,'s3'),'distribution')
    if '实际递交' in passed and stage in ('preparation','filing'):
        return advice('实际递交记录已复核，请跟进回执及审核结果。',max(phase,'s3'),'followup')
    if phase<'s3' and passed & {'会议通知','会议结果','调查记录','权属登记','实际递交'}:
        return advice('已有经复核的程序或资产核查记录。','s3')
    tasks=[t for n in nodes if n.get('phase')==phase for t in n.get('tasks',[])]
    if phase in _CHECKPOINTS and _CHECKPOINTS[phase]<={t['step'] for t in tasks} and all(
            t['status']=='已完成' for t in tasks):
        return advice('本阶段关键待办均已办结，请核对下一阶段安排。',{'s1':'s2','s2':'s3','s3':'s4'}[phase])
    if active & {'claim-feedback','claim-meeting'}:
        if phase<'s3':
            return advice('跟进资料已涉及债权审查或债权人会议，建议进入核查阶段。','s3')
        if stage=='preparation' and 'claim-filing' in active:
            return advice('跟进资料已涉及申报及后续核查，请确认是否已开始办理申报。',phase,'filing')
        if stage=='followup' and '实际递交' not in passed:
            return advice('当前在跟进申报进展，沟通反馈不能确认已递交。')
    return None
