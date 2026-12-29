"""Local-only API. One connection and one project-bound transaction per request."""
import hashlib, secrets, re, os, stat, tempfile, uuid
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from flask import Flask, g, request, abort, jsonify, send_file
from werkzeug.exceptions import HTTPException
from waitress import serve
import cloud_oidc
import json, project_progress, follow_activity
from datetime import date
from trace_data import trace_index

app=Flask(__name__, static_folder=None)
app.config.update(MAX_CONTENT_LENGTH=16384)
ph=PasswordHasher()
dummy=ph.hash(secrets.token_urlsafe())
host='127.0.0.1:19312'
root=Path(__file__).resolve().parent
def db(database=None):
    return psycopg.connect(dbname=database,user='zr_web',row_factory=dict_row,connect_timeout=4,
        options='-c jit=off -c statement_timeout=8000 -c lock_timeout=3000 -c search_path=pg_catalog,zr')

def one(q,args=()):
    return g.c.execute(q,args).fetchone()
def rows(q,args=()):
    return g.c.execute(q,args).fetchall()
def field(k,n=128,optional=False):
    x=g.body.get(k,'')
    if not isinstance(x,str) or len(x)>n or '\x00' in x or (not optional and not x.strip()):
        abort(400)
    return x
def password():
    value=field('password')
    if len(value.strip())<12:abort(400,'密码至少需要 12 个字符')
    return ph.hash(value)
def audit(action,target=None):
    g.c.execute('insert into desk.log(actor,action,target,project_id,principal_login) values(%s,%s,%s,%s,%s)',
        (g.user['login'],action,target,g.user['project_id'],g.get('principal_login') or g.user['login']))
def guard(*levels):
    if g.get('team_work') and request.endpoint=='upload' and 'relative' not in request.form:abort(403)
    if g.user['level'] in levels:return
    if 'admin' in levels and g.get('team_owner') and not g.get('shadow') and request.endpoint in (
            'accounts','manage','preview','share','release_review','shares','read_share','revoke'):
        return
    if g.get('team_work') and not g.get('shadow') and {'operator','lawyer'}.intersection(levels):
        return
    abort(403)

def handler_sql(statement):
    if not (g.get('team_work') or g.get('directory_admin')):return statement
    return statement.replace("level in ('admin','operator')","login in (select hub.handlers())")

def check_pwd(h,s):
    try:return ph.verify(h,s)
    except VerifyMismatchError:return False

import desk_http
desk_http.install(app,lambda *args: db(*args),one,lambda:host)

cloud_oidc.install(app,one,audit)

@app.get('/api/opencloud/ready')
def oc_ready():
    return dict(ready=one("select hub.ready() ok")['ok'])

@app.get('/admin')
@app.get('/local')
@app.get('/recover')
@app.get('/signed-out')
@app.get('/')
def index():
    if request.path=='/admin' and app.config.get('TEAM_ACCOUNTS'):
        from flask import redirect
        return redirect(cloud_oidc.ORIGIN+'/project-desk/',303)
    return send_file(Path(__file__).parent/'desk.html')
@app.get('/<any("entry.css","entry.js","desk.js","desk.css","practice.js","cloud.js","flow.js"):name>')
def static_asset(name):return send_file(Path(__file__).parent/name)

@app.post('/api/setup')
@app.post('/api/admin/login')
@app.post('/api/login')
def login():
    if app.config.get('TEAM_ACCOUNTS') and request.path!='/api/login':abort(403,'请使用统一登录')
    setup=request.path=='/api/setup'
    name='admin' if setup else field('login',32)
    s=field('code' if setup else 'password')
    a=one('select *,blocked_until>now() as blocked from desk.account where login=%s for update',(name,))
    # Check the entry point before charging failures to a different account type.
    if a and ((a['level']=='admin') != (setup or request.path=='/api/admin/login')
              or (setup and a['enabled'])):
        check_pwd(dummy,s)
        abort(401,'账号、口令或设置码无效')
    if name=='system_auto':abort(401)
    if a and a['blocked']:abort(429)
    if a and one('select hub.is_cloud(%s) as value',(name,))['value']:
        check_pwd(dummy,s)
        abort(401,'账号、口令或设置码无效')
    valid=check_pwd(a['secret'] if a else dummy,s)
    if not a or not valid or (setup and (a['enabled'] or a['level']!='admin')) or (not setup and not a['enabled']):
        if a:
            g.user=a
            g.c.execute("""update desk.account set failures=(failures+1)%%5,
            blocked_until=case when failures>=4 then now()+interval '5 min' end where login=%s""",(name,))
            audit('验证失败')
            g.failed_login=True
        abort(401,'账号、口令或设置码无效')
    g.user=a
    if setup:
        if s==field('password'):abort(400)
        g.c.execute('update desk.account set enabled=true,secret=%s where login=%s',(password(),name))
    g.c.execute('update desk.account set failures=0,blocked_until=null where login=%s',(name,))
    g.c.execute("delete from desk.session where expires<=now() or touched<=now()-interval '30 min'")
    token=secrets.token_urlsafe(32)
    g.c.execute("insert into desk.session(digest,login,expires) values(%s,%s,now()+interval '8 hours')",(hashlib.sha256(token.encode()).hexdigest(),name))
    audit('首次启用' if setup else '登录')
    return dict(token=token)

@app.post('/api/logout')
def logout():
    if g.cloud:cloud_oidc.require_logout_browser(g.digest)
    redirect_to=cloud_oidc.begin_logout(g.digest) if g.cloud and g.body.get('cloud') is True else None
    g.c.execute('delete from desk.session where digest=%s',(g.digest,))
    cloud_oidc.discard(g.digest)
    audit('退出')
    return dict(ok=True,redirect=redirect_to)
@app.post('/api/password')
def change_password():
    if g.cloud:abort(403,'云盘账号在 OpenCloud 中管理密码')
    if not check_pwd(one('select secret from desk.account where login=%s',(g.name,))['secret'],field('old')):
        g.c.execute('delete from desk.session where digest=%s',(g.digest,))
        audit('修改密码验证失败')
        g.failed_login=True
        abort(401,'原密码有误，请重新登录')
    g.c.execute('update desk.account set secret=%s where login=%s',(password(),g.name))
    g.c.execute('delete from desk.session where login=%s',(g.name,))
    audit('修改密码')
    return dict(ok=True)

@app.get('/api/accounts')
def accounts():
    guard('admin')
    directory=app.config.get('TEAM_ACCOUNTS',False)
    visible=rows("select login,level,enabled,hub.is_cloud(login) cloud from desk.account where project_id=%s order by login",(g.p,))
    if directory:visible=[a for a in visible if a['level']!='admin']
    return dict(directory=directory,members=rows("select login,label,uid is not null managed,pending from hub.roster()") if directory else [],accounts=visible,
        log=rows("select actor,action,target,to_char(at,'YYYY-MM-DD HH24:MI:SS') as time from desk.log where project_id=%s order by id desc limit 100",(g.p,)))

@app.post('/api/accounts')
def manage():
    guard('admin')
    name=field('login',32)
    if name in ('admin','system_auto') or name==g.name or not re.fullmatch('[a-z][a-z0-9_]{2,31}',name):abort(400)
    action=field('action')
    if app.config.get('TEAM_ACCOUNTS') and one('select hub.is_cloud(%s) as value',(name,))['value']:abort(403,'请使用团队管理')
    if action in ('role','reset') and one('select hub.is_cloud(%s) as value',(name,))['value']:abort(403,'云盘账号仅可停用或启用')
    if action in ('create','role'):
        level=field('level')
        if level not in ('reader','operator','guest','lawyer'):abort(400)
    if action=='create':
        if not one('insert into desk.account(login,secret,project_id,level) values(%s,%s,%s,%s) on conflict do nothing returning login',(name,password(),g.p,level)):abort(409,'账号名已使用')
    else:
        if not one("select login from desk.account where login=%s and project_id=%s and level<>'admin' for update",(name,g.p)):abort(404)
        if action=='role' and (level=='guest' or one('select level from desk.account where login=%s',(name,))['level']=='guest'):abort(400,'访客与内部账号不能互转')
        if action=='disable':
            g.c.execute("update desk.shared set revoked=now() where recipient=%s and revoked is null and project_id=%s",(name,g.p))
        if action=='role':g.c.execute('update desk.account set level=%s where login=%s',(level,name))
        elif action in ('enable','disable'):g.c.execute('update desk.account set enabled=%s where login=%s',(action=='enable',name))
        elif action=='reset':g.c.execute('update desk.account set secret=%s,failures=0,blocked_until=null where login=%s',(password(),name))
        else:abort(400)
        g.c.execute('delete from desk.session where login=%s',(name,))
    audit(action+(' '+level if action in ('create','role') else ''),name)
    return dict(ok=True)

# The original workbench's 13 nodes and 48 step IDs. Instructions are not activity.
MILESTONES = json.loads(Path(__file__).with_name('milestones.json').read_text())
MILESTONE_STEPS = {s['id']:s for n in MILESTONES for s in n['steps']}
for step in MILESTONE_STEPS.values():
    step['requiresEvidence']=bool(step['trigger']) or step['id'] in ('scope-mandate','authority-handover','report-send')
ACTION_NODES = {
    'M11': ('委托授权',),
    'claim-filing': ('实际递交','收件回执'),
    'claim-feedback': ('审查反馈','补正通知','补件办理','确认总额','确认明细'),
    'claim-meeting': ('会议通知','改期通知','会议结果'),
    'property-evidence': ('调查记录','权属登记','权利负担','评估','处置成交','处置回款'),
    'M41': ('律师意见','分配方案','到账核销','冲正'),
    'M42': ('通报定稿','送达登记'),
    'M43': ('内部移交',)
}

MILESTONE_IDS={n['id'] for n in MILESTONES}
STEP_NODE={s['id']:n['id'] for n in MILESTONES for s in n['steps']}
KIND_NODE={kind:node for node,kinds in ACTION_NODES.items() for kind in kinds}

def task_sources(file=None):
    # These are the original citations, separate from the current assignment's file.
    return rows("""select distinct t.id as task,a.file,d.title,v.edition,
               exists(select from zr.version newer where newer.prior=v.id) superseded
        from zr.task t join zr.relation r on r.dst=t.id join zr.citation c on c.id=r.src
        join zr.anchor a on a.id=c.anchor_id join zr.version v on v.id=a.file join zr.document d on d.id=v.doc
        where t.project_id=%s""" + (" and a.file=%s" if file else '') + ' order by d.title,a.file',
        (g.p,file) if file else (g.p,))

def milestones(actions, privileged, tasks, upcoming, *, include_sources=True):
    source_nodes={str(a['id']):KIND_NODE.get(a['kind']) for a in actions if a['state']!='撤回'}
    for t in tasks:
        t['node']=STEP_NODE.get(t['step']) or t['node'] or (source_nodes.get(t['origin']) if t['kind']=='程序' else None)
        if t['kind']=='金额' and re.fullmatch(r'L[1-9][0-9]{0,7}',t['origin'] or ''):
            t['node']='claim-filing'
        t['originals']=[]
    if privileged and include_sources:
        by_id={t['id']:t for t in tasks}
        for source in task_sources():
            t=by_id.get(source.pop('task'))
            if t:t['originals'].append(source)
    updates=follow_activity.updates(rows)
    result=[]
    for node in MILESTONES:
        kinds=ACTION_NODES.get(node['id'],())
        related=[{k:a[k] for k in ('id','parent','title','day','kind','state','unconfirmed_day','file')}
                 for a in reversed(actions) if a['kind'] in kinds and a['state']!='撤回']
        node_tasks=[t for t in tasks if t['node']==node['id']]
        node_updates=[a for a in updates if a['node']==node['id']]
        refs={}
        if privileged:
            for t in node_tasks:
                for ref in t['originals']:refs[ref['file']]=ref
                if t['file']:refs[t['file']]=dict(file=t['file'],title=t['document'],edition=t['edition'],superseded=t['superseded'])
            for entry in node_updates:
                for ref in entry['files']:refs[ref['file']]=ref
        if node['id']=='claim-meeting':
            active={a['id'] for a in upcoming if a['kind'] in ('会议通知','改期通知')}
            for r in related:r['scheduled']=r['id'] in active
        result.append(dict(node,sources=list(refs.values()),tasks=[{k:t[k] for k in ('id','step','title','status')} for t in node_tasks],
                           updates=node_updates,
                           records=related if privileged else None))
    return result

project_progress.install(app,one,rows,guard,field,audit)
follow_activity.install(app,one,rows,guard,field,audit,MILESTONES)


def supplemental(lines=None):
    if g.user['level'] not in ('admin','operator','lawyer'):return [],{}
    if lines is None:lines=rows('select seq,label,amount,principal from zr.line where project_id=%s',(g.p,))
    return live_evidence.project(rows,g.p,lines)

def drive_access():
    result=dict(cloudBound=False,cloudRoot=None)
    if (not app.config.get('UNIFIED_LOCAL') or not g.get('cloud')
        or g.user['level'] not in ('admin','operator','lawyer') or hasattr(g,'shadow')
        or re.fullmatch('zr_project_[a-f0-9]{12}',g.c.info.dbname)):
        return result
    import project_access
    bound=one('select desk.project_root() id')['id']
    if bound:
        result.update(cloudBound=True,cloudRoot=project_access.personal_root(bound))
    return result

def filing_summary(project, nodes, events):
    """Project the same reviewed progress as home, without roster, files or metrics."""
    def pick(item, keys):
        return {key:item[key] for key in keys if key in item}
    result=[]
    for node in nodes:
        item=dict(id=node['id'],records=[
            pick(row,('id','parent','kind','day','state','unconfirmed_day'))
            for row in node['records'] or ()])
        if node['id']=='claim-filing':
            item['tasks']=[pick(t,('id','step','title','status')) for t in node['tasks']]
        if node['id'] in ('claim-filing','claim-feedback'):
            item['updates']=[pick(u,('id','kind','title','day','logged')) for u in node['updates']]
        result.append(item)
    return dict(project=pick(project,('stage','pendingStage')),milestones=result,
                events=[pick(e,('node','kind','reported','title','note','source')) for e in events])

@app.get('/api/home')
def home(task_items=None,*,area=None):
    filing_only=task_items is None and request.args.get('view')=='filing-progress'
    if filing_only and g.user['level'] not in ('admin','operator','lawyer'):abort(403)
    if g.user['level']=='guest':return dict(user=g.user)
    # Sample before reading the view. A commit between this response and
    # the first polling interval must not become an unseen baseline.
    revision=None
    if task_items is None and not filing_only and app.config.get('UNIFIED_LOCAL') and (
            g.user['level'] in ('operator','admin','lawyer') or
            (g.user['level']=='reader' and g.cloud and app.config.get('TEAM_ACCOUNTS'))):
        import desk_refresh
        revision=desk_refresh.tick()['rev']
    actions=list(practice.register(rows).values()) if g.user['level']!='reader' else []
    progress=dict(submitted=sum(x['kind']=='实际递交' and x['state']=='通过' for x in actions),
      pending=sum(x['state']=='待律师复核' for x in actions),stale=sum(x['state']=='需重核' for x in actions))
    privileged=g.user['level']!='reader'
    active=[x for x in actions if x['state']=='通过']
    closed={(x['parent'],x['kind']) for x in active}
    upcoming=[]
    for x in active:
        if not x['due'] or x['kind'] not in ('会议通知','改期通知','补正通知'):continue
        if any((x['id'],k) in closed for k in ('改期通知','会议结果','补件办理','实际递交')):continue
        upcoming.append({k:x[k] for k in ('id','title','kind','owner','due')})
    tasks=task_items if task_items is not None else rows(handler_sql(queries['tasks']))
    additions,_=supplemental()
    if app.config.get('UNIFIED_LOCAL') and privileged:
        import desk_queue
        tasks=desk_queue.compact(g.c,g.p,tasks,additions,actions)
    if app.config.get('UNIFIED_LOCAL'):
        routed={'checks':[],'review':[],'trace':[]}
        if area is not None:
            if area not in routed:abort(400,'无效的事项范围')
            if not privileged:abort(403)
        follow=[]
        by_file={x['file']:x for x in additions}
        for t in tasks:
            target=None
            if t['step']=='filing-reconcile':
                target='review' if t['title'].endswith('最终确认') else 'checks'
            elif t['step']=='intake-review' and not t['due'] and not t['title'].startswith('核实送达'):
                item=by_file.get(t['file'],{})
                if item.get('kind')=='付款' or '付款' in t['title']:target='trace'
                elif item.get('kind') not in ('补正','回执','程序'):target='review'
            if target:routed[target].append(t)
            else:follow.append(t)
        tasks=follow
        # A task's destination cannot change the area requested by a caller.
        if task_items is not None and area is not None:
            day=one("select (now() at time zone 'Asia/Shanghai')::date::text today")['today']
            return dict(items=routed[area],today=day)
    nodes=milestones(actions,privileged,tasks,upcoming,include_sources=not filing_only)
    if app.config.get('UNIFIED_LOCAL') and privileged:
        import meeting_flow
        meeting_flow.project(rows,tasks,nodes)
    elif app.config.get('UNIFIED_LOCAL') and g.user['level']=='reader':
        import minutes_ai
        minutes_ai.apply_reader(rows,tasks,nodes)
    for n in nodes:
        n['supplements']=[a for a in additions if a['node']==n['id']]
    events=rows('''select id,title,kind,node,reported::text,day::text,note,
            case when %s then source end as source from event where project_id=%s
            order by reported desc nulls last,id''',(privileged,g.p))
    for event in events:
        event['tasks']=[{k:t.get(k) for k in ('id','step','title','status','feedbackState')} for t in tasks if t['event_id']==event['id']]
    day=one("select (now() at time zone 'Asia/Shanghai')::date::text today")['today']
    project=project_progress.current(one)
    if project.get('status')=='迁移待复核':
        project['pendingStage']=not project.get('registered') or (
            app.config.get('UNIFIED_LOCAL') and one('select desk.pending_stage() pending')['pending'])
    if filing_only:
        return filing_summary(project,nodes,events)
    if app.config.get('UNIFIED_LOCAL') and privileged:
        project['advice']=meeting_flow.stage_advice(project,nodes)
    if task_items is not None:
        return dict(project=project,today=day,items=tasks,milestones=nodes,events=events,
            schedule=upcoming,changes=follow_activity.history(rows),
            registrations=rows(project_progress.HISTORY,(g.p,)) if privileged else [])
    work=sorted((t for t in tasks if t['status']!='已完成'),
                key=lambda t:(t['due'] or '9999-12-31',t['title']))
    drafts=one('select count(*) n,sum(principal) principal from desk.origin_claim_draft where project_id=%s',(g.p,)) if app.config.get('UNIFIED_LOCAL') and privileged else None
    mine=[x for x in work if x['assignee']==g.name]
    independent=bool(re.fullmatch('zr_project_[a-f0-9]{12}',g.c.info.dbname))
    roster={}
    if app.config.get('TEAM_ACCOUNTS') and not independent:
        roster={r['login']:r['label'] for r in rows("select login,label from hub.roster()") if r['label']}
    return dict(unified=bool(app.config.get('UNIFIED_LOCAL')),revision=revision,user=dict(g.user,cloud=g.cloud,contribute=bool(g.get('team_work')),teamWork=bool(g.get('team_work')),teamOwner=bool(g.get('team_owner') and not independent),
        team=bool(app.config.get('TEAM_ACCOUNTS') and g.cloud and not g.get('shadow') and g.user['level'] in ('reader','lawyer')),
        roster=roster if app.config.get('TEAM_ACCOUNTS') else None,display=roster.get(g.name) or g.get('cloud_profile',{}).get('displayName') or g.name,
        independent=independent,**drive_access()),progress=progress,drafts=drafts,mine=mine[:10],today=day,
        schedule=sorted(upcoming,key=lambda x:x['due'])[:8],schedule_count=len(upcoming),
        assigned=len(mine),unassigned=sum(not x['assignee'] or not x['available'] for x in work) if privileged else None,
        overdue=sum(bool(x['due'] and x['due']<day) for x in work) if privileged else None,
        project=project,milestones=nodes,
        stats=one("""select (select count(*) from document) docs,(select count(*) from exception where status='待核') issues,
        %s::integer pending,
        (select count(*) from filing) filings,count(*) lines,sum(principal) principal,sum(amount) total,max(header_delta) gap from claim_check""",(len(work),)),
        events=events,
        issues=rows('select id,kind,observed,expected,delta,status from exception order by kind'))

queries={
'claims':"""select c.seq,c.label,c.amount,c.principal,c.interest,c.fee_raw,c.line_delta,c.declared,s.file,
 l.origin,c.fee,p.name product,p.id product_id,t.raw_label,l.id as claim_id
 from claim_check c join sheet s on s.id=c.sheet_id
 join line l on l.sheet_id=c.sheet_id and l.seq=c.seq
 left join tranche t on t.id=l.series left join product p on p.id=t.plan order by c.seq""",
'calcs':"""select l.seq,c.source_seq,c.cell,c.start::text,c.cutoff::text,c.days,c.rate,c.rounded,c.match_state,c.file from calculation c join line l on l.id=c.claim_line order by l.seq,c.file""",
'files':"""select v.id file,d.title,d.kind,d.batch,v.edition,v.size_bytes,(select count(*) from desk.note n where n.file=v.id) notes from document d join version v on v.doc=d.id order by d.batch,d.title,v.id""",
'evidence':"""select d.title,a.locator,c.purpose,c.status,r.kind,o.kind as subject,a.file from citation c join anchor a on a.id=c.anchor_id join version v on v.id=a.file join document d on d.id=v.doc join relation r on r.src=c.id join object o on o.id=r.dst order by d.title,a.locator""",
'contracts':"""select l.seq,t.raw_label,l.id as claim_id,b.id as lot_id,c.id as agreement_id,p.id as position_id,c.number,b.acquired::text,b.price,p.opening,p.change,p.closing,c.status,c.file from contract c join tranche t on t.id=c.series left join lot b on b.agreement=c.id left join mapping m on m.lot_id=b.id left join line l on l.id=m.claim_line left join position p on p.lot_id=b.id order by l.seq""",
'payments':"""select p.id as payment_id,b.id as lot_id,c.id as agreement_id,to_char(p.occurred,'YYYY-MM-DD HH24:MI') as day,p.memo,p.amount,p.stage,c.number,m.portion,m.status,m.reason,
 (select case when count(*)=1 then min(l.seq) end from mapping mm join line l on l.id=mm.claim_line where mm.lot_id=m.lot_id and l.series=c.series) seq,
 (select t.raw_label from tranche t where t.id=c.series) raw_label from payment p left join match_record m on m.tx=p.id left join lot b on b.id=m.lot_id left join contract c on c.id=b.agreement order by p.occurred""",
'holdings':"""select p.name,d.start::text,d."end"::text,d.as_of::text,d.status,h.category,h.amount,round(h.ratio*100,4) as percent,d.file from disclosure d join product p on p.id=d.plan join holding h on h.report=d.id order by d.start,h.category""",
'runs':"""select to_char(at,'YYYY-MM-DD HH24:MI') as day,provider,terms,status,new_count,fetched,total,case when status in ('error','failed') then '检索失败' when fetched is null or total is null then '覆盖未知' when fetched<total then '部分取回' else '按登记数量齐备' end coverage from search_run order by at desc""",
'tasks':"""select t.id,o.rev,t.title,t.status,t.outcome,t.minutes,
 (case when f.task is not null then f.deadline when p.task is not null then p.deadline else t.due end)::text due,
 t.step,t.origin as event_id,tn.node,coalesce(p.assignee,f.assignee) assignee,
 f.assignee original_assignee,f.reason original_reason,coalesce(f.deadline,t.due)::text original_due,
 f.kind,f.subject origin,coalesce(p.reason,f.reason) reason,o.source_batch is not null as template,
 coalesce(p.file,incoming.id) file,d.title document,v.edition,p.claim_line,l.seq,l.label product,
 exists(select from zr.version newer where newer.prior=p.file) superseded,
 exists(select from desk.account a where a.project_id=t.project_id and a.enabled and a.level in ('admin','operator')
         and a.login=coalesce(p.assignee,f.assignee)) available
 from task t
 -- Keep the unique-key lookup per visible task. Flattening this join can scan
 -- the entire object registry, evaluating the project policy for every row.
 join lateral (select rev,source_batch,source_key,created_at from object
               where id=t.id offset 0) o on true
 left join desk.follow_link f on f.task=t.id
 left join desk.task_node tn on (tn.project_id,tn.task)=(t.project_id,t.id)
 left join lateral (select * from desk.task_plan tp where tp.project_id=t.project_id and tp.task=t.id order by tp.rev desc limit 1) p on true
 left join version incoming on incoming.id=case when left(o.source_key,7)='intake:' then substring(o.source_key from 8)::uuid end
 left join version v on v.id=coalesce(p.file,incoming.id) left join document d on d.id=v.doc
 left join line l on l.id=p.claim_line where (o.source_key is null or left(o.source_key,7)<>'intake:' or (incoming.id is not null and not exists(select from version n where n.prior=incoming.id))) order by o.created_at desc,t.title"""
}
def task_context():
    if g.user['level'] not in ('admin','operator') and not g.get('team_work'):return []
    return rows(handler_sql("select login from desk.account where enabled and level in ('admin','operator') and project_id=%s order by login"),(g.p,))

@app.get('/api/tasks/options')
def task_options():
    guard('operator','admin')
    return dict(people=task_context(),milestones=MILESTONES,claims=rows('select seq,label from zr.line order by seq'),
        files=rows("""select v.id,d.title,v.edition from zr.version v join zr.document d on d.id=v.doc
          where not exists(select from zr.version n where n.prior=v.id) order by d.title,v.edition"""))

def save_plan(key,rev,previous=None):
    if not any(k in g.body for k in ('assignee','due','reason','file','seq')):return
    previous=previous or {}
    def read(k,n,old=None):
        return field(k,n,True).strip() if k in g.body else str(previous.get(old or k) or '')
    assignee=read('assignee',32)
    deadline=read('due',10)
    reason=read('reason',500)
    file=read('file',36)
    seq=read('seq',6)
    reassigned=bool(previous.get('assignee') and previous['assignee']!=assignee)
    revised_due=bool(previous) and deadline!=(previous.get('due') or '')
    if previous.get('origin'):
        # The original request and its deadline remain on the immutable follow_link.
        if g.user['level']!='admin' and not g.get('team_work'):abort(403,'补证任务仅项目管理员可改派')
        if revised_due or file or seq:abort(409,'改派补证任务时须保留原期限和原事项')
        if not reassigned:
            if reason!=previous.get('reason'):abort(409,'仅在改派时填写新依据')
            return
    if previous.get('assignee') and not assignee:abort(400,'改派时请选择接手人')
    if (reassigned or revised_due) and ('reason' not in g.body or not reason):abort(400,'改派或调整期限时请填写本次依据')
    if deadline and (not reason or not assignee):abort(400,'设置期限请同时指定经办人并填写期限依据')
    if deadline:
        try:
            if date.fromisoformat(deadline).isoformat()!=deadline:raise ValueError
        except ValueError:abort(400,'请核对期限日期')
    if assignee and not one(handler_sql("""select 1 from desk.account where project_id=%s and enabled
       and level in ('admin','operator') and login=%s for share"""),(g.p,assignee)):abort(403,'请重新选择有效经办人')
    line=None
    if seq:
        if not re.fullmatch('[1-9][0-9]{0,5}',seq):abort(400)
        choices=rows('select id from zr.line where seq=%s and project_id=%s',(int(seq),g.p))
        if len(choices)!=1:abort(400,'请选择唯一的申报笔次')
        line=choices[0]['id']
    if file:
        try:file=uuid.UUID(file)
        except ValueError:abort(400)
        if not one('select id from zr.version where project_id=%s and id=%s',(g.p,file)):abort(404)
        if file!=previous.get('file') and one('select 1 from zr.version where prior=%s',(file,)):abort(409,'该依据已有新版本，请重新选择')
    fields=(assignee or None,deadline or None,reason or None,file or None,line)
    old=(previous.get('assignee'),previous.get('due'),previous.get('reason'),previous.get('file'),previous.get('claim_line'))
    if fields==old:return
    g.c.execute("""insert into desk.task_plan(project_id,task,rev,assignee,deadline,reason,file,claim_line,actor)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,key,rev,*fields,g.name))

try:
    from deployment import ROOTS as ARCHIVE_ROOTS, archive_root
except ModuleNotFoundError as e:
    if e.name!='deployment':raise
    from local_roots import ORIGINALS as ARCHIVE_ROOTS
    def archive_root():return root.parent

def source_folder(space,path):
    # A storage key is not a project directory. Never return the file name.
    if space=='上传库':return ['上传资料']
    if space!='本地案卷' or not path or '\\' in path or re.search(r'[\x00-\x1f\x7f]',path):return []
    parts=path.split('/')
    if parts[0] not in ARCHIVE_ROOTS or any(p.strip() in ('','.','..') for p in parts):return []
    return parts[:-1]

@app.get('/api/list/<key>')
def listing(key):
    if key not in queries:abort(404)
    result=rows(handler_sql(queries[key]) if key=='tasks' else queries[key])
    if key=='tasks':
        return home(result,area=request.args.get('area'))
    if key in ('claims','payments','contracts'):
        # Use the same verified set of contracts, payments and positions as the tracing view.
        supported=trace_index(rows)
        for r in result:
            if key=='payments':
                r['traceable']=any((r['seq'],r['payment_id'],r['lot_id'],r['agreement_id'])==
                    (l['seq'],l['tx'],l['lot'],l['agreement']) for l in supported.values())
            else:
                leg=supported.get(r['claim_id'])
                r['traceable']=bool(leg and (key=='claims' or
                    (r['lot_id'],r['agreement_id'],r['position_id'])==(leg['lot'],leg['agreement'],leg['position_id'])))
            for field_name in ('claim_id','lot_id','agreement_id','position_id','payment_id'):
                r.pop(field_name,None)
    if key=='files':
        if g.user['level']=='reader' and g.cloud and app.config.get('TEAM_ACCOUNTS'):
            available={r['file'] for r in rows('select hub.reader_files() file')}
            import meeting_flow
            follow={r['file'] for r in rows('select desk.reader_follow_files() file')}
            for r in result:
                r['canDownload']=r['file'] in available
                if r['file'] in follow and (decision:=meeting_flow.follow_archive(
                        dict(title=r['title'],status='done',follow_filing=True))):
                    r.update(automatic=decision['code'],state='classified')
        for r in result:
            code=r['manual'] or r['automatic']
            r['category']=NAMES.get(code,'待归档')
            r['archiveParent']=ARCHIVE_PARENTS.get(code,'') if r['manual'] or r['state']=='classified' else ''
            r['state']='人工确认' if r['manual'] else {'classified':'自动分类','provisional':'候选待核','unclassified':'未分类'}.get(r['state'],'未分类')
    if key=='files' and g.user['level'] in ('admin','operator','lawyer'):
        # Later versions are stored as uploads. Keep the first version's directory
        # by logical document, without guessing if there are multiple locations.
        folders={x['doc']:source_folder(x['space'],x['path']) for x in rows("""
            select v.doc,min(l.space) space,min(l.path) path from zr.version v
            join zr.location l on (l.project_id,l.file)=(v.project_id,v.id)
            where v.project_id=%s and v.edition=1 group by v.doc having count(*)=1""",(g.p,))}
        sources={}
        for src in rows("""select d.file,d.path,d.state from desk.delivery d where d.project_id=%s
             and not exists(select from desk.removal x where (x.project_id,x.path)=(d.project_id,d.path) and x.desired<>'恢复')
             order by created,path""",(g.p,)):
            *folder,title=src['path'].split('/')
            sources.setdefault(src['file'],[]).append(dict(folder=folder or ['上传资料'],title=title,sync=src['state'],source=src['path']))
        for x in rows("""select m.file,m.path,d.path archive from desk.member m join desk.delivery d on d.file=m.parent
             join zr.version v on v.id=m.parent where m.project_id=%s
             and not exists(select from zr.version n where n.prior=m.parent) and not exists
             (select from desk.removal b where b.project_id=d.project_id and b.path=d.path and b.desired<>'恢复')""",(g.p,)):
            *folder,title=(x['archive']+'（包内）/'+x['path']).split('/')
            sources.setdefault(x['file'],[]).append(dict(folder=folder,title=title,sync='包内原件'))
        from case_jobs import progress
        states_by_id=progress(rows)
        scanned={r['file']:r['pages'] for r in rows("""select p.file,count(*) pages from desk.pp_page p join zr.version v on p.file=v.id and p.sha=v.sha256 group by p.file""")}
        scans={r['file']:r for r in rows("select file,count(*) pages,(array_agg(suggestion order by page))[1] hint from desk.ocr_page group by file")}
        tags={}
        for n in rows("""select id,file,body from desk.note
                where project_id=%s and body like 'zr.note/1/%%' order by at desc,id""",(g.p,)):
            for tag in note_fields(n).get('tags',[]):
                tags.setdefault(n['file'],{})[tag]=None
        for r in result:
            r['tags']=list(tags.get(r['file'],{}))
            r['folder']=folders.get(r['doc'],[])
            r.update(states_by_id.get(r['file'],{}))
            aliases=sources.get(r['file'])
            if aliases:
                states={a['sync'] for a in aliases}
                r['sync']=next(s for s in ['同名冲突','需处理','重试中','待同步','已同步','本地保存','包内原件'] if s in states)
                if r['folder'] and r['folder']!=['上传资料'] and r['edition']==1:
                    aliases=[dict(folder=r['folder'],title=r['title'],sync='')]+aliases
                r['sources']=aliases
                r['folder']=aliases[0]['folder']
            r['pp_pages']=scanned.get(r['file'],0)
            scan=scans.get(r['file'])
            r['ocr']=''
            if scan:
                codes=scan['hint'].get('candidates',[])
                r['ocr']=str(scan['pages'])+' 页'+(' · '+NAMES.get(codes[0],'') if codes else '')
    if key=='files':
        if app.config.get('UNIFIED_LOCAL') and g.user['level'] in ('admin','operator','lawyer'):
            import meeting_flow
            meeting_flow.annotate(rows,result)
            import origin_register
            origin_register.annotate(rows,g.p,result)
            for item in result:
                if item.get('followCategory'):
                    code=item['automatic']
                    item.update(category=NAMES[code],archiveParent=ARCHIVE_PARENTS[code])
                    if item.get('ledgerStatus') in (None,'未提取建档要素'):
                        item['ledgerStatus']='项目跟进资料'
                if item.get('packet'):
                    item['ledgerStatus']='按包内文件分别建档' if (item.get('processing') or '').startswith('已展开') else '解包完成后按文件建档'
                elif not item.get('ledgerStatus'):
                    if item.get('large') and not (item['title'] or '').lower().endswith(('.pdf','.txt','.htm','.html')):
                        item['ledgerStatus']='仅存储，超过解析上限，请拆分或转为 PDF'
                    else:
                        item['ledgerStatus']='解析需处理，请核对格式或清晰度' if item.get('processing')=='需处理' else '尚未完成建档'
        return dict(items=result,drive=drive_access(),groups=[dict(name=g['name'],children=[c['name'] for c in g['children']]) for g in TAXONOMY['groups']])
    if key=='claims':
        supplements,linked=supplemental(result)
        for r in result:r['supplements']=linked.get(r['seq'],[])
        return dict(items=result,supplements=supplements)
    return dict(items=result)

def bind_task(k,node):
    g.c.execute('insert into desk.task_node(project_id,task,node,actor) values(%s,%s,%s,%s)',(g.p,k,node,g.name))

@app.post('/api/tasks')
def task():
    guard('operator','admin')
    if 'step' in g.body and ('id' in g.body or field('step') not in MILESTONE_STEPS):
        abort(400,'请选择有效的里程碑步骤')
    node=field('node') if 'node' in g.body else None
    if node and (node not in MILESTONE_IDS or 'step' in g.body and STEP_NODE[g.body['step']]!=node):
        abort(400,'请选择有效的里程碑')
    # Upload and archive.link take the project lock before any task row lock.
    # Read a possibly superseded version only after a concurrent upload commits.
    if g.body.get('file') or 'id' in g.body or 'step' in g.body:
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
    if 'id' not in g.body:
        title=field('title',180).strip()
        if 'step' in g.body:
            if MILESTONE_STEPS[g.body['step']]['trigger'] and not field('file',36,True).strip():
                abort(400,'请关联能证明该步骤适用的原件')
            # A second window may still show the Add button for this step.
            one('select pg_advisory_xact_lock(hashtextextended(%s,0))',
                ('milestone:'+str(g.p)+':'+g.body['step'],))
            if app.config.get('UNIFIED_LOCAL'):
                import meeting_flow
                exists=any(t['step']==g.body['step'] and t['status']!='已完成'
                           for t in meeting_flow.current_tasks(rows,handler_sql(queries['tasks'])))
            else:
                exists=one("select id from task where project_id=%s and step=%s and status<>'已完成' limit 1",
                           (g.p,g.body['step']))
            if exists:
                abort(409,'此步骤已有待核或未结任务，请刷新后查看')
        k=uuid.uuid4()
        g.c.execute("insert into object(id,project_id,kind) values(%s,%s,'task')",(k,g.p))
        g.c.execute("""insert into task(id,project_id,title,owner,step,status)
        select %s,id,%s,lead,%s,'待办理' from project where id=%s""",(k,title,g.body.get('step','手工登记'),g.p))
        if node and 'step' not in g.body:bind_task(k,node)
        save_plan(k,1)
        audit('新增任务',str(k))
    else:
        try:k=uuid.UUID(field('id'))
        except ValueError:abort(400)
        rev=g.body.get('rev')
        minutes=g.body.get('minutes')
        if type(rev)!=int or (minutes is not None and (type(minutes)!=int or not 0<=minutes<=1000000)):abort(400)
        status=field('status')
        outcome=field('outcome',2000,True).strip()
        if status not in ('办理中','待办理','已完成') or (status=='已完成' and not outcome):abort(400,'完成任务时请填写办理结果')
        obj=one("select rev from object where id=%s and project_id=%s and kind='task' for update",(k,g.p))
        if not obj:abort(404)
        if obj['rev']!=rev:abort(409)
        prev=one("select * from ("+handler_sql(queries['tasks'])+") current_task where id=%s",(k,))
        if not prev:abort(404)
        if app.config.get('UNIFIED_LOCAL') and (prev['template'] or 'feedbackRevision' in g.body
                                              or prev['step']=='手工登记'):
            import meeting_flow
            projected=meeting_flow.check_current(meeting_flow.current_tasks(rows,handler_sql(queries['tasks'])),k)
            if projected['assignee'] and not prev['assignee']:
                if not field('assignee',32,True).strip():abort(400,'请确认该事项的经办人')
                if projected['assignee']!=g.body['assignee'] and not field('reason',500,True).strip():
                    abort(400,'改派时请填写本次依据')
        if prev['assignee'] and g.name!=prev['assignee'] and g.user['level']!='admin' and not g.get('team_work'):abort(403)
        spec=MILESTONE_STEPS.get(prev['step'])
        if spec and (spec['trigger'] or spec['requiresEvidence'] and status=='已完成'):
            evidence=field('file',36,True).strip() if 'file' in g.body else prev['file']
            if not evidence:abort(400,'该步骤需先关联原件')
            if str(evidence)==str(prev['file']) and prev['superseded']:abort(409,'依据已换版，请重新核对')
        if node:
            if prev['step']!='手工登记' or prev['node']:abort(409,'任务已有归属，请刷新核对')
            bind_task(k,node)
        if not one('update task set status=%s,outcome=%s,minutes=%s where id=%s returning id',(status,outcome or None,minutes,k)):abort(404)
        g.c.execute('insert into desk.follow_log(project_id,task,rev,status,outcome,minutes,actor) values(%s,%s,%s,%s,%s,%s,%s)',(g.p,k,rev+1,status,outcome or None,minutes,g.name))
        save_plan(k,rev+1,prev)
        audit('任务更新 '+status,str(k))
    return dict(id=k)

def note_fields(row):
    # A legacy free-text note (even copied from another row) is never decoded by prefix alone.
    prefix='zr.note/1/'+str(row['id'])+'/'
    if row['body'].startswith(prefix):
        try:
            data=json.loads(row['body'][len(prefix):])
            if (isinstance(data,dict) and set(data)=={'body','locator','excerpt','tags'}
                and all(isinstance(data[k],str) for k in ('body','locator','excerpt'))
                and isinstance(data['tags'],list) and all(isinstance(t,str) for t in data['tags'])):
                return data
        except (ValueError,RecursionError):pass
    return dict(body=row['body'])

@app.route('/api/files/<uuid:k>/notes',methods=['GET','POST'])
def note(k):
    v=one("""select v.edition,d.title,not exists(select from zr.version where prior=v.id) latest
             from zr.version v join zr.document d on d.id=v.doc where v.id=%s and v.project_id=%s""",(k,g.p))
    if not v:abort(404)
    if request.method=='POST':
        guard('operator','admin')
        body=field('body',2000).strip()
        locator=field('locator',160,True).strip()
        excerpt=field('excerpt',800,True).strip()
        tags=list(dict.fromkeys(t.strip() for t in re.split(r'[,，、]',field('tags',240,True)) if t.strip()))
        if len(tags)>8 or any(len(t)>24 or not t.isprintable() for t in tags):
            abort(400,'标签最多 8 个，每个不超过 24 字')
        key=uuid.uuid4()
        if locator or excerpt or tags:
            body='zr.note/1/'+str(key)+'/'+json.dumps(dict(body=body,locator=locator,excerpt=excerpt,tags=tags),
                ensure_ascii=False,separators=(',',':'))
            if len(body)>2000:abort(400,'批注和摘录合计过长，请缩短后重试')
        g.c.execute('insert into desk.note(id,project_id,file,author,body) values(%s,%s,%s,%s,%s)',(key,g.p,k,g.name,body))
        audit('新增内部批注',str(k))
    privileged=g.user['level'] in ('operator','admin','lawyer')
    notes=[]
    for n in rows("""select id,author,body,to_char(at,'YYYY-MM-DD HH24:MI') as time
                     from desk.note where file=%s and project_id=%s order by at desc,id""",(k,g.p)):
        data=note_fields(n)
        notes.append(dict(author=n['author'],time=n['time'],**(data if privileged else {'body':data['body']})))
    pages=[]
    scope={}
    if privileged and v['latest'] and any(n.get('locator') for n in notes):
        pages=[p['page'] for p in rows("""select p.page from desk.pp_page p join zr.version v
              on p.file=v.id and p.sha=v.sha256 where p.file=%s""",(k,))]
        # Use the existing contract page route, which rechecks version and clause on every read.
        from trace_scope import SOURCES
        for source in rows("select id,locator from ("+SOURCES+") s where file=%s and not newer",(g.p,g.p,k)):
            page=re.fullmatch(r'(?:PDF\s*([1-9]\d{0,4})|第\s*([1-9]\d{0,4})\s*页)',source['locator'] or '',re.I)
            if page:scope[page[1] or page[2]]=str(source['id'])
        from trace_scope import scope_products
        for item in scope_products(rows,content,g.p,only=k):
            clause=item.get('clause')
            if clause and clause['file']==str(k):scope[str(clause['page'])]=item['key']
    return dict(notes=notes,pages=pages,scope=scope,**v)

@app.get('/api/files/<uuid:k>/related')
def file_related(k):
    guard('operator','admin','lawyer')
    if not one('select id from zr.version where id=%s and project_id=%s',(k,g.p)):abort(404)
    # Match only the latest task plan and the actual source version. Never infer by title.
    tasks=rows("""select id,title,status from ("""+handler_sql(queries['tasks'])+""") t where file=%s""",(k,))
    by=practice.register(rows)
    actions=[{key:a[key] for key in ('id','title','kind','state','locator')}
             for a in by.values() if a['file']==k]
    # A supporting reference is independent of the primary proof. Unlink by revision.
    materials=[]
    for m in rows("""select m.subject,m.purpose,m.locator,
            exists(select from zr.version v where v.project_id=m.project_id and v.prior=m.file) newer
            from desk.case_material m
            where m.project_id=%s and m.file=%s and m.removed is null and not exists(
                select from desk.case_material u where u.project_id=m.project_id
                    and u.subject=m.subject and u.removed=m.rev)
            order by m.created desc,m.subject,m.rev""",(g.p,k)):
        a=by.get(m['subject'])
        if a:materials.append(dict(id=a['id'],title=a['title'],state=a['state'],
            purpose=m['purpose'],locator=m['locator'],newer=m['newer']))
    progress=rows("""select a.id,a.title,a.kind,a.day::text AS day
            from desk.follow_source s join desk.follow_activity a
              on (a.project_id,a.id)=(s.project_id,s.activity)
            where s.project_id=%s and s.file=%s order by a.day desc,a.created desc,a.id""",(g.p,k))
    linked={s['task'] for s in task_sources(k)}-{t['id'] for t in tasks}
    if linked:
        tasks+=rows("select id,title,status,true as cited from zr.task where project_id=%s and id=any(%s)",(g.p,list(linked)))
    analysis=None
    if app.config.get('UNIFIED_LOCAL'):
        import meeting_flow
        analysis=meeting_flow.analysis_detail(rows,k)
    if analysis:
        # Use the very same active-version, task and milestone projection as
        # the follow-up view. Never link a similarly named file by text.
        h=home(rows(handler_sql(queries['tasks'])))
        tasks=meeting_flow.related_tasks(h['items'],k,tasks)
        for n in h['milestones']:
            for e in n['updates']:
                if e.get('actor')=='system_auto' and any(f['file']==k for f in e['files']):
                    progress.append({key:e[key] for key in ('id','title','kind','day')})
        progress.sort(key=lambda e:e['day'],reverse=True)
    return dict(tasks=tasks,actions=actions,materials=materials,progress=progress,analysis=analysis)

def verified_file(row):
    path=Path(row['path'])
    if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] not in ARCHIVE_ROOTS:abort(403)
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY
    fd=os.open(archive_root(),flags)
    try:
        for part in path.parts[:-1]:
            sub=os.open(part,flags,dir_fd=fd)
            os.close(fd)
            fd=sub
        source=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    finally:os.close(fd)
    with os.fdopen(source,'rb') as f:
        meta=os.fstat(f.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size!=row['size_bytes']:abort(409)
        buf=tempfile.SpooledTemporaryFile(max_size=4194304)
        h=hashlib.sha256()
        while block:=f.read(1024*1024):
            h.update(block)
            buf.write(block)
        if h.hexdigest()!=row['sha256']:
            buf.close()
            abort(409,'原件指纹已变化，请复核版本')
        buf.seek(0)
        return buf

@app.get('/api/files/<uuid:k>')
def download(k):
    if g.cloud and g.user['level']=='reader' and app.config.get('TEAM_ACCOUNTS'):
        if not one('select hub.reader_file(%s) ok',(k,))['ok']:
            abort(403,'原件尚未通过云盘同步和权限核验，请稍后刷新，如仍不可用请联系经办人')
    else:guard('operator','admin','lawyer')
    row,f=content(k)
    audit('下载原件',str(k))
    response=send_file(f,as_attachment=True,mimetype='application/octet-stream',download_name=row['filename'],conditional=False)
    response.content_length=row['size_bytes']
    return response

from archive_api import install,NAMES
try:
    from support.archive_classification import TAXONOMY
except ModuleNotFoundError as e:
    if e.name!='support':raise
    from archive_classification import TAXONOMY
ARCHIVE_PARENTS={c['code']:g['name'] for g in TAXONOMY['groups'] for c in g['children']}
content=install(app,one,rows,guard,field,audit,verified_file,queries)
from claims import install_claims
import live_evidence
install_claims(app,one,rows,guard,field,audit,content)

from trace_api import install_trace
install_trace(app,rows,one,guard,field,audit,content)

import cloud_api
cloud_api.install(app,one,rows,guard,field,audit)

@app.get('/api/cloud')
def cloud_status():
    guard('admin','operator','lawyer')
    scans=rows("select to_char(at,'YYYY-MM-DD HH24:MI:SS') as time,outcome,stats,at>now()-interval '150 seconds' recent from hub.scan order by id desc limit 12")
    catalog=rows("select * from hub.catalog() order by path")
    return dict(scans=scans,items=catalog,input=cloud_api.progress(rows),drive=drive_access())

from center_api import install_center
install_center(app,one,rows,guard,field,audit,content)

from govern import install_govern
install_govern(app,rows,one,guard,field,audit,content)

import intake
intake.install(app,rows,guard,one,audit)
import page_locator,practice
for module in (page_locator,practice):
    module.install(app,one,rows,guard,field,audit,content)

if __name__=='__main__':
    if os.environ.get('PGDATABASE')=='zr_workbench' and os.environ.get('PGHOST')==str(Path.home()/'Library/Application Support/ZRLocalPG/socket'):
        import unified
        import team_accounts
        team_accounts.install(app,one,field,audit)
        unified.install(app,field)
    serve(app,host='127.0.0.1',port=19312,threads=5,max_request_body_size=54*1024**2,channel_timeout=30)

