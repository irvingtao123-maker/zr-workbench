import runner,service,psycopg,os,hashlib,secrets
from flask import g
from psycopg.rows import dict_row
from pathlib import Path
def check(name):
 with runner.connect(name) as c:
    login=c.execute("select login from desk.account where enabled and level='operator'").fetchone()[0]
 with service.app.test_request_context('/api/home'):
    with service.db(name) as c:
        g.c=c
        token=secrets.token_hex(32)
        c.execute("insert into desk.session(digest,login,expires) values(%s,%s,now()+interval '20 seconds')",(token,login))
        c.execute("select set_config('desk.session',%s,true)",(token,))
        g.user=service.one("select * from desk.identity()")
        g.name=login;g.p=g.user['project_id'];g.cloud=True
        a=service.home()
        print(a['stats']['docs'],a['stats']['lines'],len(a['milestones']))
        for path in ('/api/origins','/api/checks','/api/trace','/api/revision','/api/incoming','/api/projects'):
            if name!=runner.main and path=='/api/projects':continue
            k=service.app.url_map.bind('localhost').match(path)[0]
            result=service.app.view_functions[k]()
            print(path,len(result.get('rows',[])),len(result.get('lines',[])))
        c.rollback()
for n in runner.projects():check(n)
