from pathlib import Path
import sys,re,shutil
src=Path(__file__).resolve().parent.parent
out=Path(sys.argv[1])
out.mkdir(exist_ok=True,parents=True)
def write(f,s):
 p=out/f;p.parent.mkdir(exist_ok=True,parents=True)
 if p.suffix=='.py':compile(s,f,'exec')
 p.write_text(s)
def get(f):return (src/f).read_text()
for m in 'claims live_evidence desk_queue phase7 case_store bulk case_jobs center_worker form_export trace_api meeting_flow project_build local_project upload_tasks desk_refresh origins minutes_ai'.split():
 f=m+'.py';s=get(f)
 if m=='case_store':s=s.replace("if db!='zr_workbench'", "if db not in ('zr_workbench','zr_parity7')")
 if m=='case_jobs':
  s=s.replace("if db.startswith('zr_project_'):","if hasattr(pp_intake,'page_cache') and db.startswith('zr_project_'):")
  s=s.replace("user='zr_extract' if db=='zr_workbench' else None","user='zr_extract'").replace('if db!=\'zr_workbench\':side.execute("set session authorization zr_extract")','')
 if m=='center_worker':s=s.replace('pp_intake.page_cache(sha,1) if','pp_intake.page_cache(sha,1) if hasattr(pp_intake,"page_cache") and')
 if m=='local_project':
  s=s[:s.index('def create(')]+s[s.index('def prepare('):]
  s=s.replace("with psycopg.connect(dbname=name) as c:", "with psycopg.connect(dbname=name) as c:")
 if m=='upload_tasks':
  s=s.replace('where v.legacy_id is null and o.created_at>=%s', '''where ((v.legacy_id is null and o.created_at>=%s) or v.id in
             (select distinct on (d.sha256) d.id from zr.version d join desk.origin_record r on d.id=r.file
              where d.legacy_id is not null and r.data ? 'deadline_check' order by d.sha256,d.id))''')
  s=s[:s.rindex('            c.execute(',0,s.index('insert into desk.account'))]+s[s.index('            c.execute("insert into desk.task_node'):]
  s=s.replace("c.execute('set local session authorization zr_extract')","").replace("c.execute('reset session authorization')","")
 if m=='minutes_ai':
  s=s.replace("if new.actor in ('handler','admin') then","if exists(select from desk.account where login=new.actor and enabled and level in ('operator','admin')) then")
  s=s.replace('deepseek_local.answer(prompt(body))','__import__("minute_client").extract(body)').replace("if not facts:\n        facts=validate(deepseek_local.answer", "if not facts:\n        facts=validate(deepseek_local.answer")
  s=s[:s.index('    if not facts:\n        facts=validate')]+'''    if not facts:facts=validate(__import__("minute_client").extract(body,True),body)
'''+s[s.index('    with c.transaction():',s.index('def process')):]
 if m=='origins':
  s=s.replace("if not hasattr(g,'shadow') or g.user['level'] not in ('admin','operator')", "if g.user['level'] not in ('admin','operator','lawyer')")
  s=s.replace('select v.id,v.sha256,v.size_bytes,e.fragments,l.filename','select v.id,v.sha256,v.size_bytes,e.fragments,l.filename,l.path,v.legacy_id').replace('for file,sha,size,f,name in batch:', 'for file,sha,size,f,name,path,legacy in batch:')
  s=s.replace("        raw=''","""        if legacy and name.lower().endswith('.pdf'):
            import service,center_parse
            meta=dict(path=path,sha256=sha,size_bytes=size,filename=name)
            with service.verified_file(meta) as doc:
                f=list(center_parse.fragments(doc.read(),meta,{},[],False,{}))
        raw=''""")
  s=s.replace('with case_store.fetch(c.info.dbname,sha,size) as h','with (service.verified_file(meta) if legacy else case_store.fetch(c.info.dbname,sha,size)) as h')
  s=s.replace('result=ledger([dict(x',"""rows=list({x['sha256']:x for x in reversed(rows)}.values())
    result=ledger([dict(x""")
  s=s.replace("return ledger([dict(r,file=str(i)) for i,r in c.execute(","return ledger([dict(r,file=str(i)) for i,r in c.execute(").replace("select file,data from desk.origin_record where file=any(%s) and rev=%s and data ? %s","select distinct on (v.sha256) r.file,r.data from desk.origin_record r join zr.version v on v.id=r.file where r.file=any(%s) and r.rev=%s and data ? %s order by v.sha256,v.id")
  s=s.replace('select v.id,r.data,e.state','select distinct on (v.sha256) v.id,r.data,e.state')
  s=s.replace("n.prior=v.id)'''"+",(REV,ENGINE,pid)", "n.prior=v.id) order by v.sha256,v.id'''"+",(REV,ENGINE,pid)")
 if m=='desk_refresh':s=s.replace("if not hasattr(g,'shadow'):abort(403)","if g.user['level'] not in ('admin','operator','lawyer'):abort(403)")
 write(f,s)
s=get('desk_http.py').replace("not in (host,'localhost:19200')","!=host").replace("cloud_oidc.ORIGIN if request.host=='localhost:19200' else 'http://'+host","'https://'+host")
write('desk_http.py',s)
s=get('service.py').replace("host='127.0.0.1:19312'","host=__import__('os').environ.get('ZR_DESK_HOST','8.160.173.196:18436')").replace("hasattr(g,'shadow')","g.user['level'] in ('operator','admin','lawyer')")
s=s[:s.index("if __name__=='__main__':")]+"""import unified
unified.install(app,field)
if __name__=='__main__':
    serve(app,host='0.0.0.0',port=19312,threads=5,max_request_body_size=54*1024**2,channel_timeout=30)
"""
write('service.py',s)
s=get('unified.py')
route=s[s.index('def route'):s.index('def baseline')].replace('item=registry.get(name)','item=projects_map().get(name)')
incoming=s[s.index('    import desk_refresh\n    app.add_url_rule'):s.index("    @app.get('/api/projects')")]
write('unified.py',get('cloud7/web.py')+'\n'+route+"""def install(app,field):
    app.config['UNIFIED_LOCAL']=True
    install_projects(app,field)
"""+incoming)
desk='frontend/src/desk/'
result=''
for f in sorted((src/desk).glob('*.js')):
 s=f.read_text().replace("location.pathname.startsWith('/project-desk/')?'/project-desk':''","'/workbench'").replace('专户全号','专户（本机核对）').replace('收款全号','收款账号（本机核对）')
 s=s.replace("selectedProject&&canReadFile()", "catalog&&['admin','operator'].includes(user.level)&&canReadFile()")
 s=s.replace("if(key==='trace')h.origin.research", "if(key==='trace'&&!selectedProject)h.origin.research")
 s=s.replace('!selectedProject||!token||!user?.independent', "!catalog||!token||!['operator','admin','lawyer'].includes(user?.level)").replace("liveProject=''","liveProject=null")
 s=s.replace("!user.cloud&&!user.independent","!user.cloud&&!user.independent")
 write(desk+f.name,s);result+=s
write('desk.js',result)
s=get('minutes_ai.py')
write('minute_prompt.py','import re\n'+'\n'.join(l for l in s.splitlines() if l.startswith(('DATE=','BLOCK=','KIND=')))+'\n'+s[s.index('def prompt'):s.index('def relevant')])
for f in ['minute_client.py','model.py','runner.py']:write(f,get('cloud7/'+f))
s=get('local_project.py')
blank='set local role zr_owner;\n'+s[s.index('            c.execute("alter table desk.delivery'):s.index('        # Local-only')]
import ast,textwrap
sql='set local role zr_owner;\n'
for line in ast.parse(textwrap.dedent(blank.split('\n',1)[1])).body:
 sql+=line.value.args[0].value+';\n'
write('blank.sql',sql+"""do $$
declare d text;
begin
 d=pg_get_functiondef('desk.bin_action(jsonb,text,uuid)'::regprocedure);
 d=replace(d,'IF u.level=''operator'' AND NOT EXISTS(SELECT FROM hub.signin','IF current_database() !~ ''^zr_project_[a-f0-9]{12}$'' AND u.level=''operator'' AND NOT EXISTS(SELECT FROM hub.signin');
 execute d;
end$$;
""")
write('cloud_smoke.py',get('cloud7/smoke.py'))
write('compare7.py',get('cloud7/parity.py'))
write('replay7.py',get('cloud7/replay.py'));s=(out/'minutes_ai.py').read_text()
s=s.replace('    facts=old[\'facts\'] if old else validate(__import__("minute_client").extract(body),body)\n    if not facts:facts=validate(__import__("minute_client").extract(body,True),body)',"""    facts=old['facts'] if old else []
    if not facts:
        try:facts=validate(__import__('minute_client').extract(body),body)
        except (KeyError,ValueError,TypeError,AttributeError):facts=[]
    if not facts:
        facts=validate(__import__('minute_client').extract(body,True),body)""")
s=s.replace("where desk.minutes_ai.generation in (3,4,5) and", "where desk.minutes_ai.generation in (3,4,5,6) and")
write('minutes_ai.py',s)
