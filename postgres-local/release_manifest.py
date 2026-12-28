"""Local release integrity checks. A checksum detects drift, not a trusted signature."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
from disaster import runtime

ROOT=Path(__file__).resolve().parent
MANIFEST='release-v6.json'

def inventory(root=ROOT):
    out={}
    for item in runtime(root.parent):
        if item=='postgres-local/'+MANIFEST:continue
        path=root.parent/item
        if path.resolve()!=path or not stat.S_ISREG(path.lstat().st_mode):
            raise RuntimeError('发布文件类型异常')
        out[item]=hashlib.sha256(path.read_bytes()).hexdigest()
    from schema_release import MIGRATIONS
    return {'format':1,'schema':MIGRATIONS[-1][0],'files':out}

def ensure_release(root=ROOT):
    try:
        path=root/MANIFEST
        if path.is_symlink() or json.loads(path.read_bytes())!=inventory(root):
            raise RuntimeError('发布校验失败，请在启动前核对版本清单')
    except (OSError,ValueError,TypeError) as error:
        raise RuntimeError('无法校验本机发布清单') from error

def build():
    import subprocess
    os.umask(0o077)
    for key in ('check','test'):
        subprocess.run(['npm','run',key],cwd=ROOT/'frontend',check=True)
    content=inventory()
    for path in content['files']:
        if path.endswith('.py'):compile((ROOT.parent/path).read_bytes(),path,'exec')
    target=ROOT/MANIFEST
    import tempfile
    with tempfile.NamedTemporaryFile(dir=ROOT,mode='w',delete=False) as f:
        json.dump(content,f,sort_keys=True,indent=2,ensure_ascii=False)
        f.write('\n')
    os.replace(f.name,target)

if __name__=='__main__':
    if sys.argv[1:]==['--build']:build()
    elif sys.argv[1:]!=['--check']:raise SystemExit('release_manifest.py --build | --check')
    ensure_release()
    print('PASS',len(inventory()['files']),'files',hashlib.sha256((ROOT/MANIFEST).read_bytes()).hexdigest())
