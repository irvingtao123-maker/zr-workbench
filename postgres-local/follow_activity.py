"""Internal progress notes, distinct from reviewed procedure records."""
from datetime import date
from uuid import UUID
from flask import abort, g

def updates(rows):
    if g.user['level']=='reader':
        return []
    data=rows("""select id,node,step,kind,day::text,title,source,note,actor,created::text as logged from desk.follow_activity
                 where project_id=%s order by day desc,created desc,id""",(g.p,))
    index={a['id']:a for a in data}
    for a in data:
        a['files']=[]
    if index:
        files=rows("""select s.activity,s.file,v.edition,d.title,
          exists(select from zr.version newer where newer.project_id=v.project_id and newer.prior=v.id) superseded
          from desk.follow_source s join zr.version v on (v.project_id,v.id)=(s.project_id,s.file)
          join zr.document d on (d.project_id,d.id)=(v.project_id,v.doc)
          where s.project_id=%s order by d.title,s.file""",(g.p,))
        for f in files:
            key=f.pop('activity')
            if key in index:index[key]['files'].append(f)
    return data

def history(rows):
    if g.user['level']=='reader':return []
    return rows("""select task,status,outcome,actor,rev,
        to_char(created at time zone 'Asia/Shanghai','YYYY-MM-DD HH24:MI') as at
        from desk.follow_log where project_id=%s order by created desc,rev desc""",(g.p,))

def install(app,one,rows,guard,field,audit,milestones):
    allowed={n['id']:{s['id'] for s in n['steps']} for n in milestones}

    required={s['id'] for n in milestones for s in n['steps'] if s['requiresEvidence']}

    @app.post('/api/follow-activity')
    def record_activity():
        guard('admin','operator')
        if set(g.body)-{'day','node','step','kind','title','source','note','files'}:abort(400)
        node,step=field('node'),field('step',128,True)
        if node not in allowed or step and step not in allowed[node]:
            abort(400,'请核对里程碑和办理步骤')
        kind=field('kind')
        if kind not in ('办理','沟通','外部'):abort(400)
        source=field('source',180,True).strip()
        title,note=field('title',180).strip(),field('note',2000,True).strip()
        try:
            day=date.fromisoformat(field('day',10))
            if day.isoformat()!=g.body['day']:raise ValueError
        except ValueError:abort(400,'请核对日期')
        if day>one("select (now() at time zone 'Asia/Shanghai')::date as today")['today']:
            abort(400,'进展只登记已发生的事项，未来安排请建立任务')
        files=g.body.get('files',[])
        if not isinstance(files,list) or len(files)>50:abort(400,'每次最多关联 50 份原件')
        try:ids={UUID(str(k)) for k in files}
        except ValueError:abort(400)
        if len(ids)!=len(files):abort(400)
        if step in required and not ids:abort(400,'该步骤需关联原件，请核对后再登记')
        if ids:
            one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
            if len(rows("""select v.id from zr.version v where v.project_id=%s and v.id=any(%s)
               and not exists(select from zr.version n where n.project_id=v.project_id and n.prior=v.id)""",
                        (g.p,list(ids))))!=len(ids):
                abort(409,'所选案卷已换版或不可用，请核对当前版本')
        item=one("""insert into desk.follow_activity(project_id,node,step,kind,day,title,source,note,actor)
            values(%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
            (g.p,node,step or None,kind,day,title,source or None,note or None,g.name))
        for file in ids:
            g.c.execute("insert into desk.follow_source(project_id,activity,file) values(%s,%s,%s)",(g.p,item['id'],file))
        audit('登记跟进进展',str(item['id']))
        return item
