"""Install and verify repository-owned workbench sources in an existing local runtime."""
import argparse, ast, re
from package_sources import ROOT, COMMON, UI, BUILD, LOCAL, ADAPTERS, READ_ONLY, NODE_TESTS, digest, frontend_sources, shared_hash
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

root = ROOT
parser = argparse.ArgumentParser()
parser.add_argument("runtime", type=Path)
parser.add_argument("--install", action="store_true")
args = parser.parse_args()
runtime = args.runtime.resolve()
if runtime == root or not (runtime / "release_manifest.py").is_file():
    parser.error("请选择已安装的本地工作台运行目录")
paths = list(BUILD+COMMON+LOCAL+UI+NODE_TESTS) + frontend_sources()
paths.extend(name for name in ADAPTERS if name != 'public_pages.py')
for folder in (root, runtime):
    found={str(p.relative_to(folder)) for p in (folder/'frontend/test').glob('*.test.mjs')}
    if found-set(NODE_TESTS) or (folder==root and found!=set(NODE_TESTS)):
        raise SystemExit('前端验收用例与测试清单不一致，请检查测试目录')
if args.install and not (runtime/'deployment.py').exists() and not (runtime/'local_roots.py').exists():
    # Upgrade a prior installation without putting customer directory names in source control.
    legacy=(runtime/'disaster.py').read_text()
    names=ast.literal_eval(re.search(r"^ORIGINALS = (.+)$",legacy,re.M)[1])
    if not isinstance(names,tuple) or not all(isinstance(x,str) and Path(x).name==x for x in names):
        raise SystemExit('请先核对受控的原始案卷目录')
    old_path=re.search(r"'labels':Path.home\(\)/'([^']+)/data/ocr-models/",legacy)
    with (runtime/'local_roots.py').open('x') as out:
        os.fchmod(out.fileno(),0o600)
        out.write('from pathlib import Path\nORIGINALS = '+repr(names)+'\n')
        if old_path:out.write('OCR_ROOT = Path.home() / '+repr(old_path[1])+'\n')
if args.install and not (runtime/'deployment.py').exists() and not (runtime/'local_project_id.py').exists():
    # Keep the existing local binding outside of the source checkout.
    match=re.search(r"^PROJECT='([a-f0-9-]{36})'$",(runtime/'hub_sync.py').read_text(),re.M)
    if not match:raise SystemExit('请核对本机既有项目绑定')
    from uuid import UUID
    with (runtime/'local_project_id.py').open('x') as out:
        os.fchmod(out.fileno(),0o600)
        out.write("PROJECT="+repr(str(UUID(match[1])))+"\n")
if args.install:
    subprocess.run(["npm", "run", "build"], cwd=root / "frontend", check=True)
subprocess.run(["npm", "run", "check"], cwd=root / "frontend", check=True)
subprocess.run(["npm", "test"], cwd=root / "frontend", check=True)
for name in READ_ONLY:
    if digest(root,name)!=digest(runtime,name):
        # This existing base module has one known pre-batch local revision.
        # Only upgrade that exact file, never overwrite local customizations.
        if args.install and name=='live_evidence.py':
            old=subprocess.run(['git','show','39ec453ed758fb7a06e1017467e35755f735b469:postgres-local/live_evidence.py'],
                               cwd=root,capture_output=True,timeout=10)
            if old.returncode==0 and old.stdout==(runtime/name).read_bytes():
                continue
        raise SystemExit("环境基础程序有差异，需单独核对 "+name)
# Validate all source files and all destination paths before replacing the first one.
changes=[]
for name in paths:
    source, target = root / name, runtime / name
    if source.resolve()!=source or not source.is_file() or target.resolve()!=target:
        raise SystemExit('不接受链接文件 '+name)
    if name.endswith('.py'):compile(source.read_bytes(),name,'exec')
    if target.is_file() and digest(root,name) == digest(runtime,name):
        continue
    if not args.install:
        raise SystemExit("本地预览与仓库源码或构建产物不一致 " + name)
    changes.append(name)
for name in changes:
    source, target = root / name, runtime / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        with source.open("rb") as stream:
            shutil.copyfileobj(stream, tmp)
    os.replace(tmp.name, target)
subprocess.run(["npm", "run", "check"], cwd=runtime / "frontend", check=True)
subprocess.run(["npm", "test"], cwd=runtime / "frontend", check=True)
if args.install:
    subprocess.run([str(runtime/'db'),'py','release_manifest.py','--build'],cwd=runtime,check=True)
subprocess.run([str(runtime/'db'),'py','release_manifest.py','--check'],cwd=runtime,check=True)
if any(digest(root,name)!=digest(runtime,name) for name in paths):
    raise SystemExit("核对期间程序发生变化")
print("本地工作台已与仓库核对", len(paths), "个文件，业务和前端指纹", shared_hash(runtime))
