"""Build a Linux overlay in a new directory. Never connect to a project or deploy."""
import ast
import identity
import json
from pathlib import Path
import subprocess
import sys
import textwrap

from package_sources import ROOT, COMMON, UI, BUILD, ADAPTERS, checked_text, digest, frontend_sources, shared_hash


def get(name):
    return checked_text(name)


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('适配入口已变化，请先核对 '+old[:55])
    return text.replace(old,new)


def adapt(name):
    """Only the listed environment boundaries can diverge from the preview."""
    s = get(name)
    if name in ('cloud_oidc.py','team_accounts.py','team_directory.py','hub_sync.py'):
        return identity.adapt_identity(name,s,once)
    if name=='case_store.py':
        return once(s, "if db!='zr_workbench'", "if db not in ('zr_workbench','zr_parity7')")
    if name=='case_jobs.py':
        s = once(s, "if db.startswith('zr_project_'):", "if hasattr(pp_intake,'page_cache') and db.startswith('zr_project_'):")
        s = once(s, "user='zr_extract' if db=='zr_workbench' else None", "user='zr_extract'")
        return once(s, """if db!='zr_workbench':side.execute("set session authorization zr_extract")""", '')
    if name=='center_worker.py':
        return once(s,'pp_intake.page_cache(sha,1) if','pp_intake.page_cache(sha,1) if hasattr(pp_intake,"page_cache") and')
    if name=='local_project.py':
        return s[:s.index('def create(')]+s[s.index('def prepare('):]
    if name=='upload_tasks.py':
        # Service account is provisioned with grants.sql. The restricted role cannot SET SESSION.
        start = s.rindex('            c.execute(',0,s.index('insert into desk.account'))
        s = s[:start]+s[s.index('            c.execute("insert into desk.task_node'):]
        # Match local zr_extract RLS even for a builder with history access.
        s = once(s,'where v.legacy_id is null and o.created_at',
                 'where v.legacy_id is null and v.id not in (select desk.inactive_sources()) and o.created_at')
        s = once(s,"c.execute('set local session authorization zr_extract')","")
        return once(s,"c.execute('reset session authorization')","")
    if name=='minutes_ai.py':
        s = once(s,'import deepseek_local','import minute_client')
        return once(s,'return request_events(deepseek_local.answer,body,retry)','return minute_client.extract(body,retry)')
    if name=='desk_http.py':
        s = once(s,"not in (host,'localhost:19200')","!=host")
        s=once(s,"request.host=='localhost:19200'\n","request.host==host\n")
        return once(s,"cloud_oidc.ORIGIN if request.host=='localhost:19200' else 'http://'+host","'https://'+host")
    if name=='service.py':
        s = once(s,"host='127.0.0.1:19312'","host=os.environ.get('ZR_DESK_HOST','8.160.173.196')")
        s=once(s,"cloud_oidc.ORIGIN+'/project-desk/'","cloud_oidc.WORKBENCH+'/'")
        return s[:s.index("if __name__=='__main__':")]+"""import unified,team_accounts
team_accounts.install(app,one,field,audit)
unified.install(app,field)
if __name__=='__main__':
    serve(app,host='0.0.0.0',port=19312,threads=5,max_request_body_size=54*1024**2,channel_timeout=30)
"""
    if name=='unified.py':
        route = once(s[s.index('def route'):s.index('def baseline')],'item=registry.get(name)','item=projects_map().get(name)')
        incoming = s[s.index('    import desk_refresh\n    app.add_url_rule'):s.index("    @app.get('/api/projects')")]
        return get('cloud7/web.py')+'\n'+route+"""def install(app,field):
    app.config['UNIFIED_LOCAL']=True
    install_projects(app,field)
    project_access.install(app,projects_map,authorized)
"""+incoming
    if name=='public_pages.py':
        return once(s,"Path(__file__).resolve().parent.parent","'/state/public8'")
    raise ValueError('未定义的发布适配 '+name)


def blank_sql():
    """Reuse local-only delivery, complete-edition and recycling guards verbatim."""
    s = get('local_project.py')
    body = s[s.index('            c.execute("alter table desk.delivery'):s.index('        # Local-only')]
    ddl = ['set local role zr_owner;']
    for line in ast.parse(textwrap.dedent(body)).body:
        ddl.append(ast.literal_eval(line.value.args[0])+';')
    replacements = []
    literals = {}
    tree = ast.parse(s)
    fn = next(f for f in tree.body if isinstance(f,ast.FunctionDef) and f.name=='prepare')
    for line in ast.walk(fn):
        if isinstance(line,ast.Assign) and isinstance(line.targets[0],ast.Name) and isinstance(line.value,ast.Constant):
            literals[line.targets[0].id] = line.value.value
        if isinstance(line,ast.Call) and isinstance(line.func,ast.Attribute) and line.func.attr=='replace':
            replacements.append(line)
    if len(replacements)!=3:
        raise ValueError('本机回收保护已变更，请重新核对')
    def literal(node):
        value = literals[node.id] if isinstance(node,ast.Name) else ast.literal_eval(node)
        return "'"+value.replace("'","''")+"'"
    ddl.extend(['do $$ declare d text;', 'begin',
        " d=pg_get_functiondef('desk.bin_action(jsonb,text,uuid)'::regprocedure);"])
    for node in sorted(replacements,key=lambda v:v.lineno):
        a,b = map(literal,node.args)
        ddl.append(f' d=replace(d,{a},{b});')
    return '\n'.join(ddl+[' execute d;','end$$;',''])


def build(out):
    if out.is_symlink() or (out.exists() and any(out.iterdir())):
        raise ValueError('只能构建到新建空目录')
    frontend_sources()
    subprocess.run(['npm','run','check'],cwd=ROOT/'frontend',check=True)
    out.mkdir(mode=0o700,exist_ok=True,parents=True)
    out = out.resolve()
    manifest = {}
    def write(name, text, kind):
        if name.endswith('.py'):
            compile(text,name,'exec')
        dest = out/name
        dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with dest.open('x') as f:
            f.write(text)
        manifest[name] = dict(type=kind,sha256=digest(out,name))
    for name in (*COMMON,*UI,*BUILD,*frontend_sources()):
        write(name,get(name),'shared')
    for name,reason in ADAPTERS.items():
        write(name,adapt(name),reason)
        manifest[name]['source_sha256'] = digest(ROOT,name)
    s = get('minutes_ai.py')
    prompt = 'import re,json\n'+'\n'.join(l for l in s.splitlines() if l.startswith(('DATE=','BLOCK=','KIND=')))
    write('minute_prompt.py',prompt+'\n'+s[s.index('def prompt'):s.index('def relevant')],'共享提示词')
    write('team_upgrade.sql',identity.team_sql(get),'主库团队权限')
    write('blank.sql',blank_sql(),'空库初始化')
    for name in ('grants.sql','reviewer.sql'):
        write(name,get('cloud7/'+name),'cloud7/'+name)
    for name,source in {'model.py':'model.py','runner.py':'runner.py','minute_client.py':'minute_client.py',
                        'cloud_smoke.py':'smoke.py','compare7.py':'parity.py','replay7.py':'replay.py'}.items():
        write(name,get('cloud7/'+source),'cloud7/'+source)
    fingerprint = shared_hash(out)
    if fingerprint != shared_hash(ROOT):
        raise ValueError('共享业务与前端产物不一致')
    report = {'format':1,'shared_sha256':fingerprint,'files':manifest}
    (out/'package-sources.json').write_text(json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2)+'\n')
    print('业务和前端指纹',fingerprint,'文件数',len(manifest),'环境适配',len(ADAPTERS))


if __name__=='__main__':
    build(Path(sys.argv[1]))
