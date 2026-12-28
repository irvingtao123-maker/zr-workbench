"""Rebuild a Linux overlay twice from explicit sources. Offline. No database or service."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from package_sources import (ROOT, BUILD, UI, GENERATED, COMMON, LOCAL, ADAPTERS,
                             TOOLS, NODE_TESTS, checked_text, frontend_sources, digest)


def require(value, message):
    if not value:
        raise ValueError(message)


def safety_checks(root):
    """Check shell syntax and migration scope. Never invoke the deployment entry points."""
    for name in TOOLS:
        if name.endswith('.sh'):
            subprocess.run(['bash','-n',str(root/name)],check=True)
    migration=(root/'cloud7/reviewer.sql').read_text()
    ops=(root/'cloud7/ops.sh').read_text()
    pool=(root/'cloud7/pool.sh').read_text()
    root_part,children = ops.split('while IFS= read -r name; do')
    require('[[ $db == zr_workbench || $db == zr_parity7 ]]' in root_part
            and 'cat schema.sql patch/grants.sql | pg -1 -q -f -' in root_part
            and 'cat patch/reviewer.sql' not in root_part, '主库不应添加子库角色')
    require('select id from desk.project_catalog union select id from desk.project_pool' in root_part
            and 'if [[ $db == zr_parity7 && -n $children ]]' in root_part
            and '^zr_project_[a-f0-9]{12}$' in children
            and children.index('== "$root"') < children.index('cat patch/reviewer.sql')
            and '</dev/null' in children
            and 'pg -1 -q -v root_project="$root" -f -' in children,'子库范围或事务发生变化')
    require("('reviewer','!',:'pid','lawyer',true)" in pool,'空槽缺少受限复核角色')
    for guard in ("current_database() !~ '^zr_project_[a-f0-9]{12}$'",'count(*) from zr.project',
                  'id=root_id and project_id=root_id',"status='本地独立项目'",
                  "values('reviewer','!',root_id,'lawyer',true)",'on conflict(login) do nothing',
                  "login='reviewer' and project_id=root_id","level='lawyer' and enabled is true for share",
                  "if not found then","raise exception 'incompatible child reviewer"):
        require(guard in migration,'缺失子库复核保护')
    require('do update' not in migration.lower() and 'desk.session' not in migration,'禁止更改旧账号或植入会话')
    simulate_init(root,ops,migration)


def simulate_init(root,ops,migration):
    """Feed mock shell output to the upgrade loop without Docker, PostgreSQL or network."""
    stage=root.parent/'simulation'
    stage.mkdir()
    (stage/'patch').mkdir()
    (stage/'patch/reviewer.sql').write_text(migration)
    (stage/'patch/grants.sql').write_text('GRANTS\n')
    (stage/'child.sql').write_text('CHILD\n')
    (stage/'schema.sql').write_text('SCHEMA\n')
    script = '''set -euo pipefail
db=$1
children_mock=$2
root_mock=00000000-0000-0000-0000-000000000001
pg(){
 case "$*" in
  *"select id from zr.project where"*) echo "${child_override:-$root_mock}" ;;
  *"select id from zr.project"*) echo "$root_mock" ;;
  *"select id from desk.project_catalog"*) printf '%s' "$children_mock" ;;
  *"-1 "*) echo "db=$db"; cat ;;
  *) return 1 ;;
 esac
}
'''
    guard=ops.split('init(){\n',1)[1].split(' for scope in root child;',1)[0]
    loop=ops.split(' test -s patch/grants.sql',1)[1].split(' run runner.py once',1)[0]
    script+='init(){\n'+guard+' test -s patch/grants.sql'+loop+' echo done\n}\ninit\n'
    require(all(token not in script for token in ('docker run','docker exec -i -u','psql ','source ',
            'ssh ','curl ','python ','runner.py')), '无法隔离部署命令')
    a,b='zr_project_a00000000000','zr_project_b00000000000'
    for main,names,override,success in (
        ('zr_workbench',[],False,True),('zr_workbench',[a,b],False,True),
        ('zr_parity7',[],False,True),('zr_parity7',[a],False,False),
        ('zr_workbench',[a],True,False),('zr_workbench',['invalid'],False,False),
        ('invalid',[a],False,False)):
        trial=subprocess.run(['bash','-c',script,'init',main,'\n'.join(names)],cwd=stage,
            env=dict(PATH='/usr/bin:/bin',child_override='wrong' if override else ''),check=False,
            capture_output=True,text=True,timeout=6)
        require((trial.returncode==0)==success,'隔离模拟未得到预期返回码')
        expected=names if success else []
        require(trial.stdout.count('insert into desk.account(')==len(expected)
                and ('done\n' in trial.stdout)==success
                and all(('db='+name+'\n') in trial.stdout for name in expected),'子库模拟范围不正确')


def source_names():
    return sorted(set(COMMON+UI+BUILD+LOCAL+TOOLS+NODE_TESTS+tuple(ADAPTERS)+
                      tuple(frontend_sources()))-set(GENERATED))


def capture():
    files={}
    for name in source_names():
        content=checked_text(name)
        if name.endswith('.py'):
            compile(content,name,'exec')
        files[name]=content.encode()
    return files


def signature(files):
    return hashlib.sha256(''.join(name+' '+hashlib.sha256(files[name]).hexdigest()+'\n'
                                  for name in sorted(files)).encode()).hexdigest()


def rebuild(stage,files):
    root=stage/'postgres-local'
    for name,content in files.items():
        path=root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(content)
    safety_checks(root)
    cache=Path(os.environ.get('npm_config_cache', Path.home()/'.npm')).resolve()
    require((cache/'_cacache').is_dir(),'请通过 npm_config_cache 指定已缓存锁定依赖的本机目录')
    # No inherited service, database, model or registry credentials. npm's
    # dependency cache is a shared input, never copied into the patch.
    settings=dict(PATH=os.environ['PATH'],HOME=str(stage),TMPDIR=str(stage),TZ='UTC',
                  LC_ALL='en_US.UTF-8',npm_config_cache=str(cache),npm_config_logs_dir=str(stage/'logs'),
                  npm_config_offline='true',npm_config_userconfig=os.devnull,npm_config_audit='false',
                  npm_config_fund='false',npm_config_update_notifier='false',PYTHONDONTWRITEBYTECODE='1')
    def run(*args,cwd=root):
        subprocess.run(args,cwd=cwd,env=settings,check=True,stdout=subprocess.DEVNULL,timeout=180)
    for command in (('ci','--offline','--ignore-scripts'),('run','build'),('test',)):
        run('npm',*command,cwd=root/'frontend')
    patch=stage/'patch'
    run(sys.executable,'-B','cloud7/build.py',str(patch))
    manifest=json.loads((patch/'package-sources.json').read_text())
    result={str(path.relative_to(patch)):path.read_bytes() for path in patch.rglob('*') if path.is_file()}
    require(set(result)==set(manifest['files'])|{'package-sources.json'},'发布文件与清单不一致')
    require(set(manifest['files'])==set(COMMON+BUILD+UI+tuple(frontend_sources())+tuple(ADAPTERS))|
            {'team_upgrade.sql','minute_prompt.py','blank.sql','grants.sql','reviewer.sql','model.py','runner.py',
             'minute_client.py','cloud_smoke.py','compare7.py','replay7.py'},'发布边界异常')
    for name,entry in manifest['files'].items():
        require(entry['sha256']==digest(patch,name),'文件内容不符 '+name)
        if entry['type']=='shared':
            require(digest(root,name)==entry['sha256'],'共享文件发生分歧 '+name)
        if name in ADAPTERS:
            require(entry['source_sha256']==digest(root,name),'环境适配来源异常 '+name)
    for name in ('grants.sql','reviewer.sql'):
        require(result[name]==files['cloud7/'+name],'迁移文件与源码不符')
    return result,manifest


def main():
    os.umask(0o077)
    sources=capture()
    for turn in (1,2):
        with tempfile.TemporaryDirectory(prefix='desk-release-') as temp:
            files,manifest=rebuild(Path(temp).resolve(),sources)
            if turn==1:
                first=files
            else:
                require(first==files,'两次构建有差异')
    require(capture()==sources,'构建期间源文件发生变化，需重跑')
    print(json.dumps(dict(builds=2,inputs=len(sources),published=len(manifest['files']),
        adapted=len(ADAPTERS),source_signature=signature(sources),overlay_signature=signature(files),
        shared_sha256=manifest['shared_sha256'],workspace_assets_match=all(
            (ROOT/f).is_file() and (ROOT/f).read_bytes()==files[f] for f in GENERATED)),
        sort_keys=True))


if __name__=='__main__':
    main()
