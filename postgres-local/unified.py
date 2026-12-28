"""One authenticated HTTP entry point. Database names come only from the private registry."""
import os, re, secrets, threading, time, json, logging
import psycopg
from flask import g, request, abort
from local_project import BASE,create,prepare
import project_runner,upload_tasks,origins,project_access

lock=threading.Lock()
registry={}
def preferred():
    marker=BASE/'active-project'
    return marker.read_text().strip() if marker.is_file() else ''

def authorized(item):
    return g.user['level']=='admin' or (
        (g.user['level']=='operator' or g.get('team_work')) and item['owner']==g.name and g.cloud==item['cloud'])

def register(name,owner,cloud):
    prepare(name)
    with psycopg.connect(dbname=name) as c:
        project_access.prepare(c)
        origins.prepare(c)
        import desk_refresh
        desk_refresh.prepare(c)
        import investigation
        investigation.prepare(c)
        title=c.execute('select name from zr.project').fetchone()[0]
        c.execute('delete from desk.session where expires<now()')
    baseline(name)
    registry[name]=dict(owner=owner,cloud=cloud,title=title)

def route(db,one):
    name=request.headers.get('X-Desk-Project','')
    if request.endpoint in ('logout','change_password','team_display','team_password','projects','new_project','project_reviewers','accounts','manage'):return
    if not name:return
    if not re.fullmatch('zr_project_[0-9a-f]{12}',name):abort(403)
    item=registry.get(name)
    if not item or not (authorized(item) or project_access.granted(name,item)):abort(403,'请核对项目权限')
    if request.path.startswith(('/api/cloud','/api/opencloud','/api/admin')):abort(403)
    if authorized(item):project_access.lock_grants(name)
    owner=authorized(item)
    g.team_work=False
    g.primary_pid,g.project_name,g.project_owner=g.p,name,item['owner']
    g.primary=g.c
    g.c=db(name)
    # The primary session is revalidated on every request. Never persist a second bearer.
    g.principal_login=g.name
    local={'admin':'admin','operator':'handler','lawyer':'reviewer'}[g.user['level']]
    if owner and local=='reviewer':local='handler'
    digest=secrets.token_hex(32)
    g.c.execute("insert into desk.session(digest,login,expires) values(%s,%s,now()+interval '1 minute')",(digest,local))
    g.shadow=digest
    one("select set_config('desk.session',%s,true)",(digest,))
    actor=one("select * from desk.identity()")
    if not actor or actor['level']!=('operator' if local=='handler' else g.user['level']):abort(403)
    g.user=actor
    g.name=local
    g.p=actor['project_id']

def baseline(name):
    path=BASE/(name+'.since')
    if not path.exists():
        with psycopg.connect(dbname=name) as c:
            marker=c.execute('select now()').fetchone()[0].isoformat()
        path.write_text(marker)
    return path.read_text()

def run():
    previous={}
    while True:
        for name in ["zr_workbench",*registry.copy()]:
            try:
                if name!='zr_workbench':
                    previous[name]=project_runner.tick(name,previous.get(name))
                else:
                    import project_build
                    previous[name]=project_build.advance(name,previous.get(name))
            except Exception as exc:
                logging.warning('project intake %s %s',name,type(exc).__name__)
            try:
                upload_tasks.sync(name,baseline(name))
            except Exception as exc:
                logging.warning('project worker %s %s',name,type(exc).__name__)
        time.sleep(3)

def install(app,field):
    if (BASE.parent/'authorization-hold').exists():
        raise RuntimeError('恢复副本尚未核对最新项目授权，禁止开放访问')
    app.config['UNIFIED_LOCAL']=True
    BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
    import investigation,desk_refresh
    with psycopg.connect(dbname='zr_workbench') as c:
        origins.prepare(c)
        desk_refresh.prepare(c)
        investigation.prepare(c)
        project_access.prepare(c)
    project_access.install(app,lambda:registry,authorized)
    baseline('zr_workbench')
    for path in BASE.glob('zr_project_*'):
        if path.is_symlink() or not re.fullmatch('zr_project_[0-9a-f]{12}',path.name):continue
        if preferred() and path.name!=preferred() and not (path/'work-project').exists():continue
        marker=path/'owner.json'
        try:
            if marker.is_file():
                who=json.loads(marker.read_text())
                register(path.name,who['login'],who['cloud'])
        except (OSError,ValueError,KeyError,psycopg.Error) as exc:
            logging.error('project unavailable %s %s',path.name,type(exc).__name__)

    import minutes_ai
    import investigation
    app.add_url_rule("/api/investigation","investigation",investigation.api,methods=["GET","POST"])
    threading.Thread(target=investigation.watch,args=(preferred,registry),daemon=True,name="research").start()
    threading.Thread(target=minutes_ai.watch,args=(preferred,registry),daemon=True,name="local-minutes").start()
    import desk_refresh
    app.add_url_rule('/api/revision','revision',desk_refresh.tick)
    app.add_url_rule('/api/origins','origins',origins.endpoint,methods=['GET','POST'])
    app.add_url_rule('/api/minutes/retry','retry_minutes',__import__('meeting_flow').retry,methods=['POST'])
    @app.get('/api/incoming')
    def incoming():
        if g.user['level'] not in ('operator','admin','lawyer'):abort(403)
        from live_evidence import project
        def rows(q,args=()):return g.c.execute(q,args).fetchall()
        items,_=project(rows,g.p,rows('select seq,label,principal,amount from zr.line'))
        allowed={'contracts':{'合同','份额'},'payments':{'付款'},'trace':{'合同','份额','付款'},
            'checks':{'合同','份额','付款','金额','回执','补正'},'disposal':{'处置'},
            'valuation':{'估值'},'opinion':{'意见'},'procedure':{'程序','回执','补正'}}
        view=request.args.get('view')
        return dict(items=[i for i in items if view=='review' or i['kind'] in allowed.get(view,())])

    @app.get('/api/projects')
    def projects():
        items=[dict(id='',title=g.c.execute('select name from zr.project where id=%s',(g.p,)).fetchone()['name'])]
        for name,item in sorted(registry.copy().items()):
            if authorized(item) or project_access.granted(name,item):items.append(dict(id=name,title=item['title'],canGrant=authorized(item),trial=(BASE/name/'trial').exists()))
        return dict(items=items,primary='',primaryAutomation=True,create=bool(g.get('team_work') or g.user['level'] in ('admin','operator')))

    @app.post('/api/projects')
    def new_project():
        if g.user['level'] not in ('admin','operator') and not g.get('team_work'):abort(403)
        title=field('title',80).strip()
        if not title or not title.isprintable():abort(400)
        with lock:
            if title==g.c.execute('select name from zr.project where id=%s',(g.p,)).fetchone()['name'] or any(i['title']==title for i in registry.values()):abort(409,'项目名称已使用')
            name=create(title)
            marker=BASE/name/'owner.json'
            tmp=marker.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(login=g.name,cloud=g.cloud)))
            os.replace(tmp,marker)
            (BASE/name/'work-project').touch(mode=0o600)
            register(name,g.name,g.cloud)
        return dict(id=name)
    threading.Thread(target=run,daemon=True,name='local-projects').start()

