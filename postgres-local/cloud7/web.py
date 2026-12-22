import origins
import secrets,re,json,socket
from flask import g,request,abort
def preferred():return ''
def authorized(item):
    return g.user['level']=='admin' or (g.user['level']=='operator' and item['owner']==g.name and item['cloud']==g.cloud)
def projects_map():
    return {i['id']:i for i in g.c.execute('select * from desk.project_catalog where ready')}
def install_projects(app,field):
    @app.get('/api/projects')
    def projects():
        items=[dict(id='',title='中融信托')]
        if g.user['level'] in ('admin','operator'):
            items.extend(dict(id=k,title=v['title']) for k,v in projects_map().items() if authorized(v))
        return dict(items=items,primary='',create=g.user['level'] in ('admin','operator'))
    @app.post('/api/projects')
    def new_project():
        if g.user['level'] not in ('admin','operator'):abort(403)
        title=field('title',80).strip()
        if not title or title=='中融信托':abort(400)
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(45)
            s.connect('/state/desk-create.sock')
            s.sendall(json.dumps([title,g.name,g.cloud]).encode()+b'\n')
            code=s.recv(64).decode()
        if not re.fullmatch('zr_project_[a-f0-9]{12}',code):abort(409,'创建未完成，请检查项目名或重试')
        return dict(id=code)
    @app.route('/api/investigation',methods=['GET','POST'])
    def product_investigation():
        if hasattr(g,'shadow'):abort(403)
        import investigation
        return investigation.api(cloud=True)
