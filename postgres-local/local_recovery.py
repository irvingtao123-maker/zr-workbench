"""Local Mac only. Use the existing OpenCloud volume tools with encrypted storage."""
from contextlib import contextmanager
from pathlib import Path
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from uuid import uuid4

import disaster as d
import disaster_db as pg
import retention
from disaster_db import require

ROLES=('cloud-config','platform-data','space-grants','cloud-data')
LABEL='zr.restore.run'


def platform_tools():
    # Pin the engine to this Mac. A remote Docker context must never be used.
    sock=Path.home()/'.docker/run/docker.sock'
    require(sock.is_socket() and sock.stat().st_uid==os.getuid(),'local_docker_unavailable')
    script=d.WORK/'OpenCloud联调'/'backup-platform.py'
    require(script.resolve()==script and script.is_file(),'missing_platform_tools')
    spec=importlib.util.spec_from_file_location('oc_backup',script)
    tools=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tools)
    def local(*args,**kw):
        env={k:v for k,v in os.environ.items() if not k.startswith(('DOCKER_','COMPOSE_'))}
        kw.setdefault('stderr',subprocess.DEVNULL)
        return subprocess.run(['/usr/local/bin/docker','--host','unix://'+str(sock),*args],
                              env=env,check=True,**kw)
    tools.docker=local
    return tools


def volumes(b):
    # The retired UI is no longer a Compose service. Do not start it.
    services={'workbench':dict(running=False,image=None)}
    for service in ('integration','cloud','portal'):
        cid=b.output(*b.COMPOSE,'ps','--all','-q',service)
        require(re.fullmatch(r'[a-f0-9]{12,64}',cid),'unexpected_container')
        state,image,mounts=b.output('inspect','-f','{{.State.Running}}|{{.Image}}|{{json .Mounts}}',cid).split('|',2)
        services[service]=dict(id=cid,image=image,running=state=='true',
            volumes={m['Destination']:m['Name'] for m in json.loads(mounts) if m['Type']=='volume'})
    roles={**b.VOLUMES,'space-grants':('integration','/grants')}
    sources={r:services[s]['volumes'][p] for r,(s,p) in roles.items()}
    require(set(sources)==set(ROLES) and all(v=='zhongrong-opencloud-pilot_'+k for k,v in sources.items()),
            'unexpected_local_volumes')
    require(all(services[s]['running'] for s in ('cloud','integration','portal')), 'services_offline')
    return services,sources


def capture(repo,b,services,sources):
    image=services['integration']['image']
    result=dict(authorization=pg.authorization_version(repo.base),image=image,objects={},inventory={},
                images={k:s['image'] for k,s in services.items()})
    def store(name,f):
        f.flush()
        item=d.describe(f)
        repo.store(item,f)
        result['objects'][name]=item
    with tempfile.TemporaryDirectory(dir=repo.root) as folder:
        path=Path(folder)/'runtime.tar.gz'
        b.runtime_tar(path)
        with path.open('rb') as f:store('runtime',f)
    # Only the two local binding files, not the host password or model credentials.
    for leaf in ('bootstrap.env','managed.env'):
        d.regular(b.PRIVATE/leaf)
        with d.source(b.PRIVATE,leaf) as f:store(leaf,f)
    with b.quiesce(services,sources):
        for role in ROLES:
            volume=sources[role]
            result['inventory'][role]=b.inventory(image,volume,role)
            with tempfile.TemporaryFile(dir=repo.root) as f:
                b.helper(image,volume,['tar',*b.TAR_FLAGS,'--sparse','-czf','-','-C','/volume','.'],stdout=f)
                store(role,f)
        return repo._backup(0,result)


def full(repo):
    import ops_watch as ops
    b=platform_tools()
    services,sources=volumes(b)
    require(not ops.monitoring() and not ops.occupied(ops.BASE),'stop_workbench_first')
    d.check_space(repo.base,4*1024**3)
    with ops.exclusive(b.PRIVATE/'backup.lock') as lock:
        require(lock,'platform_busy')
        return capture(repo,b,services,sources)


@contextmanager
def isolated_volume(b,role):
    token=uuid4().hex
    volume='zr-restore-'+token+'-'+role
    require(not b.output('volume','ls','-q','--filter','name=^'+volume+'$'),'volume_exists')
    b.docker('volume','create','--label',LABEL+'='+token,volume,stdout=subprocess.DEVNULL)
    def ours():
        return b.output('volume','inspect','-f','{{index .Labels "'+LABEL+'"}}',volume)==token
    require(ours(),'volume_not_owned')
    try:
        yield volume
    finally:
        require(ours(),'volume_not_owned')
        b.docker('volume','rm',volume,stdout=subprocess.DEVNULL)


def drill(repo,sid,digest):
    data,_=repo.read(sid,digest)
    saved=data.get('platform')
    require(saved and set(saved['inventory'])==set(ROLES) and
            saved['authorization']==data['auth_version'],'not_a_joint_snapshot')
    b=platform_tools()
    image=saved['image']
    require(re.fullmatch(r'sha256:[0-9a-f]{64}',image),'wrong_image')
    b.docker('image','inspect','-f','{{.Id}}',image,stdout=subprocess.DEVNULL)
    repo.check(data)
    result=repo.restore(sid,digest)
    with tempfile.TemporaryDirectory(dir=repo.root) as tmp:
        root=Path(tmp)
        archive=root/'runtime.tar.gz'
        repo.unpack(saved['objects']['runtime'],archive)
        b.restore_runtime(archive,root/'runtime')
        for leaf in ('integration/business.py','integration/server.py','nginx.conf','compose.yaml'):
            require((root/'runtime'/leaf).is_file(),'missing_runtime_file')
        for role in ROLES:
            with isolated_volume(b,role) as v, tempfile.TemporaryFile(dir=repo.root) as f:
                item=saved['objects'][role]
                require(d.decrypt(repo.key,repo.object(item).name,repo.object(item),f)==item['sha'],'bad_archive')
                for mode in ('-xzf','-dzf'):
                    f.seek(0)
                    b.helper(image,v,['tar',*b.TAR_FLAGS,mode,'-','-C','/volume'],
                             writable=mode=='-xzf',stdin=f,stdout=subprocess.DEVNULL)
                require(b.inventory(image,v,role)==saved['inventory'][role],'volume_mismatch_'+role)
                if role=='cloud-data':
                    b.helper(image,v,['test','-s','/volume/idm/idm.boltdb'])
                if role=='space-grants':
                    b.helper(image,v,['test','-s','/volume/managed-refresh'])
    retention.receipt(repo,sid,digest)
    result.update(verified_volumes=len(ROLES),team_accounts=data['tables']['hub.team'][0],
                  primary_files=len(data['originals']),claims=data['tables']['zr.line'][0],
                  gateway_tables=len(saved['inventory']['platform-data']['tables']))
    return result


def main():
    args=sys.argv[1:]
    os.umask(0o077)
    for key in tuple(os.environ):
        if key.startswith('PG'):os.environ.pop(key)
    with d.Repository().opened(args!=['plan']) as repo:
        if args==['full']:return full(repo)
        if len(args)==3 and args[0]=='reactivate':return retention.recover_manifest(repo,*args[1:])
        if len(args)==3 and args[0]=='drill':return drill(repo,*args[1:])
        if args in (['plan'],['rotate']):return retention.rotate(repo,args==['rotate'])
        raise d.Failure('usage: full | drill ID DIGEST | reactivate ID DIGEST | plan | rotate')


if __name__=='__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False))
    except Exception as exc:
        print(json.dumps(dict(error=str(exc) if isinstance(exc,d.Failure) else type(exc).__name__,
              line=__import__('traceback').extract_tb(exc.__traceback__)[-1].lineno)))
        sys.exit(1)
