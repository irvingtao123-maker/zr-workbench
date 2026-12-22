"""Offline application-level upload in the isolated child only."""
import runner,service,psycopg,secrets,os,io,sys,hashlib,json,uuid
from pathlib import Path
from flask import g
from psycopg.rows import dict_row
assert runner.main=='zr_parity7'
name,=runner.projects()[1:]
runner.local_project.check(name)
def submit(n,raw,prior=None):
 with service.app.test_request_context('/api/upload',method='POST',data={'relative':n,'file':(io.BytesIO(raw),n)}):
    from flask import request;request.max_content_length=53*1024**2
    with service.db(name) as c:
        g.c=c;g.req_id=secrets.token_hex(12);g.name='handler';g.cloud=True;g.body={}
        token=secrets.token_hex(32)
        c.execute("insert into desk.session(digest,login,expires) values(%s,%s,now()+interval '1 minute')",(token,g.name))
        c.execute("select set_config('desk.session',%s,true)",(token,))
        g.user=service.one("select * from desk.identity()");g.p=g.user['project_id']
        key=service.app.url_map.bind('localhost').match('/api/upload',method='POST')[0]
        result=service.app.view_functions[key]()
        c.execute("delete from desk.session where digest=%s",(token,))
        return result
if sys.argv[1]=='load':
 for p in Path('/sample').glob('*.txt'):print(p.stat().st_size,submit(p.name,p.read_bytes())['status'])
 with runner.connect(runner.main) as c:
    for row in c.cursor(row_factory=dict_row).execute("""select distinct on(r.data->>'kind') l.filename,l.path,v.sha256,v.size_bytes from desk.origin_record r join zr.version v on v.id=r.file join zr.location l on l.file=v.id where r.data->>'kind' in ('合同','付款','份额') order by r.data->>'kind',v.id"""):
        with service.verified_file(row) as f:print(submit(row['filename'],f.read())['status'])
else:
 import center_worker
 with psycopg.connect(dbname=name,user='zr_extract',row_factory=dict_row,autocommit=True) as c:center_worker.ingest(c)
 runner.refresh(name)
 runner.minutes_ai.tick(name)
