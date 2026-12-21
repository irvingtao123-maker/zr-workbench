"""Project-scoped, resumable queue. The immutable version and the next missing stage are the job key."""
from hub_sync import PROJECT
import relate
from semantic_worker import connect,run as model_run,enabled as permitted
def enabled():
    return permitted('increment')
def mark(c,k,stage,error=False):
    c.execute("""insert into desk.intake_status(project_id,file,stage,attempts,state,due,reason)
         values (%s,%s,%s,%s,%s,now()+interval '40 seconds',%s)
         on conflict(project_id,file,stage) do update set touched=now(),
         attempts=case when excluded.attempts=0 then 0 else desk.intake_status.attempts+1 end,
         state=case when excluded.attempts>0 and desk.intake_status.attempts>=3 then '需处理' else excluded.state end,
         due=now()+interval '40 seconds'*(1<<least(desk.intake_status.attempts+1,4)),reason=excluded.reason""",
         (PROJECT,k,stage,int(error),'待重试' if error else '完成','请核对版本、格式和运行依赖' if error else ''))
def allowed(c,k,stage):
    row=c.execute("""select state,due<=now() ready from desk.intake_status
       where file=%s and stage=%s and project_id=%s""",(k,stage,PROJECT)).fetchone()
    return not row or row['state']=='待重试' and row['ready']
def stage(c,k,key,fn):
    if not allowed(c,k,key):return False
    try:
        with c.transaction():
            fn()
            c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+PROJECT,))
            if c.execute("select from zr.version where prior=%s",(k,)).fetchone():raise ValueError('version')
            if not c.execute("select 1 from zr.version where id=%s",(k,)).fetchone():raise ValueError('removed')
            mark(c,k,key)
            if key=='解析':
                c.execute("""update desk.intake_status set state='需处理',reason='未识别到文字，请核对原件或补传清晰版本'
                  where file=%s and stage='解析' and exists(select from desk.extraction where file=%s and fragments='[]'::jsonb)""",(k,k))
        return True
    except Exception as exc:
        mark(c,k,key,True)
        print('retry',key,type(exc).__name__,flush=True)
        return False
def waiting(c,stage):
    return c.execute("""select v.id from zr.version v join desk.extraction e on e.file=v.id and v.sha256=e.sha
       left join desk.intake_status s on s.file=v.id and s.stage=%s
       where v.legacy_id is null and e.fragments<>'[]'::jsonb and v.project_id=%s
       and not exists(select from zr.location where file=v.id and lower(filename) like '%%.zip') and not exists(select from zr.version where prior=v.id)
       and (s.state is null or s.state='待重试' and s.due<=now())
       and (%s='关联' or (not exists(select from desk.member m where m.file=v.id)
        and not exists(select from zr.location l where l.file=v.id and l.filename ~* '[.]html?$')))
       and (%s='关联' or exists(select from desk.intake_status i where i.file=v.id and i.stage='关联' and i.state='完成'))""",(stage,PROJECT,stage,stage)).fetchall()
def process_queue(c,files,process):
    for row in files:
        stage(c,row['id'],'解析',lambda:process(c,row,{},{}))
    for r in waiting(c,'关联'):
        stage(c,r['id'],'关联',lambda:relate.build(c,r['id']))
def analyze():
    if not enabled():return
    with connect() as c:
        if c.info.dbname!='zr_workbench':return
        finish_pending(c,model_run)
def finish_pending(c,runner):
    rows=waiting(c,'判读')
    if not rows:return
    try:
        if runner(c,'watch')!=0:raise ValueError('pending')
    except Exception as exc:
        if str(exc) not in ('busy','version changed'):
            for r in rows:mark(c,r['id'],'判读',True)
        print('deferred',type(exc).__name__,flush=True)
        return
    for r in rows:mark(c,r['id'],'判读')
def install(app,rows,guard,one,audit):
    from flask import abort,g
    @app.get('/api/intake')
    def intake_view():
        guard('admin','operator','lawyer')
        # An absent extraction is a pending upload, not an empty document.
        items=rows("""select v.id as file,d.title,v.edition,e.state parsed,
           (select count(*) from desk.current_amount a where a.file=v.id) candidates,
           (select count(*) from desk.pp_page p where p.file=v.id) pages,
           (select count(*) from desk.cross_link l join desk.current_amount a on a.id=l.source where l.version='terms-2' and a.file=v.id) links,
           (select jsonb_object_agg(stage,jsonb_build_object('state',state,'tries',attempts,'reason',reason)) from desk.intake_status s
                where s.file=v.id) as steps
           from zr.version v join zr.document d on d.id=v.doc left join desk.extraction e on e.file=v.id and v.sha256=e.sha
           where v.legacy_id is null and not exists(select from zr.version where prior=v.id)
           order by d.title,v.edition desc""")
        from case_jobs import progress
        states=progress(rows)
        for item in items:
            s=states.get(item['file'],{})
            if s.get('localOnly'):
                item['steps']=item.get('steps') or {}
                item['steps']['判读']=dict(state='本地处理',tries=0,reason='')
            if s.get('packet'):
                item['parsed']=s['processing']
                item['steps']={key:dict(state='按包内文件处理',tries=0,reason='') for key in ['解析','判读','关联']}
        return dict(items=items,automatic=enabled() and g.c.info.dbname=='zr_workbench')
    @app.post('/api/intake/<uuid:k>/retry')
    def retry(k):
        guard('admin','operator')
        if not one('select desk.retry_intake(%s) as ok',(k,))['ok']:abort(409,'未找到待重试的当前版本')
        audit('重新排队',str(k))
        return dict(ok=True)
