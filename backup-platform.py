"""Back up the stopped local platform and restore it into new, isolated Docker volumes."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib import error, request
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / ".local"
BACKUPS = PRIVATE / "backups"
VOLUMES = {"platform-data": ("integration", "/data"), "cloud-config": ("cloud", "/etc/opencloud"),
           "cloud-data": ("cloud", "/var/lib/opencloud")}
RUNTIME = ("compose.yaml", "Workbench.Dockerfile", "nginx.conf", "start-cloud.py", "prepare-workbench.py",
           "register-client.py", "backup-platform.py", ".dockerignore", "integration", "workbench",
           "overlay", "web-bridge", "README.md", "备份与恢复.md")
TAR_FLAGS = ["--numeric-owner", "--acls", "--xattrs", "--xattrs-include=*"]
COMPOSE = ["compose", "-f", str(ROOT / "compose.yaml")]


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, **kwargs)


def output(*args):
    return docker(*args, stdout=subprocess.PIPE).stdout.decode().strip()


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024**2), b""):
            sha.update(block)
    return sha.hexdigest()


def private_dir(path):
    if path.is_symlink():
        raise ValueError("备份目录不能是符号链接")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def current_containers():
    services = {}
    for name in ("integration", "cloud", "workbench", "portal"):
        cid = output(*COMPOSE, "ps", "--all", "-q", name)
        if not cid or "\n" in cid:
            raise ValueError("服务缺失或存在多个实例：" + name)
        # Select only non-secret inspection fields.
        spec = "{{json .State.Running}}|{{.Image}}|{{json .Mounts}}|{{.Config.Image}}"
        running, image, mounts, tag = output("inspect", "-f", spec, cid).split("|", 3)
        services[name] = {"id": cid, "running": json.loads(running), "image": image, "tag": tag,
                          "volumes": {m["Destination"]: m["Name"] for m in json.loads(mounts) if m["Type"] == "volume"}}
    return services


def helper(image, volume, command, *, writable=False, sqlite_scratch=False, stdin=None, stdout=None):
    binding = "type=volume,volume-nocopy,src=" + volume + ",dst=/volume" + ("" if writable else ",readonly")
    scratch = ["--mount", "type=volume,volume-nocopy,dst=/scratch"] if sqlite_scratch else []
    return docker("run", "--rm", "--pull=never", "--network", "none", "--read-only", "--user", "0",
                  "--mount", binding, *scratch, "-i", "--entrypoint", command[0], image, *command[1:],
                  stdin=stdin, stdout=stdout)


# Validate read-only volume contents without returning record values or filenames to the caller.
INVENTORY = """
import hashlib,json,os,shutil,sqlite3,sys
from pathlib import Path
p=Path('/volume')
role=sys.argv[1]
attrs=hashlib.sha256()
count=0
for directory, dirs, files in os.walk(p):
    dirs.sort()
    for name in sorted(dirs+files):
        path=Path(directory)/name
        count+=1
        for attr in sorted(os.listxattr(path,follow_symlinks=False)):
            value=os.getxattr(path,attr,follow_symlinks=False)
            for chunk in (os.fsencode(path.relative_to(p)),os.fsencode(attr),value):
                attrs.update(len(chunk).to_bytes(8,'big')+chunk)
result={'entries':count,'xattrSha256':attrs.hexdigest()}
if not count: raise RuntimeError('源卷为空')
if role=='cloud-config' and not (p/'opencloud.yaml').is_file(): raise RuntimeError('缺少 OpenCloud 配置')
if role=='cloud-data' and not (p/'proxy/server.crt').is_file(): raise RuntimeError('缺少 OpenCloud 运行数据')
if role=='platform-data':
    result['tables']={}
    original=p/'platform.sqlite3'
    journals=[path for suffix in ('-wal','-journal') if (path:=p/(original.name+suffix)).is_file() and path.stat().st_size]
    if journals:
        # SQLite can need a writable directory to recover WAL or rollback journals.
        # This anonymous, container-scoped volume is removed with the helper.
        copy=Path('/scratch')/original.name
        for path in [original,*journals]:
            shutil.copyfile(path, copy.parent/path.name)
        con=sqlite3.connect(copy)
        con.execute('PRAGMA query_only=ON')
    else:
        # The service is stopped and the main file is complete; do not create WAL sidecars.
        con=sqlite3.connect(original.as_uri()+'?mode=ro&immutable=1',uri=True)
    if con.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or con.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('SQLite 一致性验证失败')
    legacy=('biz_users','biz_projects','biz_members','biz_audit','biz_entries','project_files')
    tables=legacy if sys.argv[2]=='1' else [
        row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name")]
    if not set(legacy).issubset(tables):
        raise RuntimeError('业务表不完整')
    for table in tables:
        h=hashlib.sha256()
        n=0
        ident='"'+table.replace('"','""')+'"'
        for row in con.execute('SELECT * FROM '+ident+' ORDER BY rowid'):
            h.update(json.dumps(row,ensure_ascii=False,separators=(',',':')).encode()+b'\\n')
            n+=1
        result['tables'][table]={'rows':n,'sha256':h.hexdigest()}
print(json.dumps(result))
"""


def inventory(image, volume, role, version=2):
    return json.loads(helper(image, volume, ["python3", "-B", "-c", INVENTORY, role, str(version)],
                             sqlite_scratch=role=="platform-data", stdout=subprocess.PIPE).stdout)


def verify_gateway():
    ctx = ssl.create_default_context(cafile=str(PRIVATE / "tls" / "localhost-leaf.crt"))
    client = request.build_opener(request.ProxyHandler({}), request.HTTPSHandler(context=ctx))
    deadline = time.monotonic() + 60
    checks = [("/.well-known/openid-configuration", 200), ("/workbench/", 200), ("/workbench-api/session", 401)]
    for path, expected in checks:
        while True:
            try:
                with client.open("https://localhost:19200"+path, timeout=3) as response:
                    status = response.status
            except error.HTTPError as e:
                status = e.code
            except OSError:
                status = 0
            if status == expected:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(f"服务恢复检查未通过：{path} HTTP {status}")
            time.sleep(1)


@contextmanager
def quiesce(services, volumes):
    planned = [services[s]["id"] for s in ("integration", "cloud") if services[s]["running"]]
    try:
        for cid in planned:
            docker("stop", "--time", "30", cid, stdout=subprocess.DEVNULL)
        for source in volumes.values():
            if output("ps", "-q", "--filter", "volume="+source):
                raise RuntimeError("仍有运行中容器挂载待备份卷，已中止备份")
        yield
    finally:
        failures = []
        for cid in reversed(planned):
            try:
                if output("inspect", "-f", "{{.State.Running}}", cid) != "true":
                    docker("start", cid, stdout=subprocess.DEVNULL)
            except subprocess.CalledProcessError:
                failures.append(cid)
        if failures:
            raise RuntimeError("原服务启动失败：" + ", ".join(failures))
        if planned and services["portal"]["running"]:
            docker("exec", services["portal"]["id"], "nginx", "-s", "reload", stdout=subprocess.DEVNULL)
            if all(s["running"] for s in services.values()):
                verify_gateway()


# Named browser sources and notices needed when rebuilding from the runtime bundle.
# Do not broaden the extension list to arbitrary local scripts or text files.
BROWSER_FILES = {
    "overlay/case-claim-reference.js", "overlay/case-views-reference.js",
    "overlay/workboard-reference.js", "overlay/case-card.LICENSE.txt",
    "overlay/case-icons.LICENSE.txt", "overlay/asset-chart/sankey.d.mts",
    "overlay/asset-chart/sankey.mjs.LICENSE.txt", "overlay/asset-chart/rebuild.cjs",
    "overlay/asset-chart/LICENSE-d3", "overlay/asset-chart/LICENSE-echarts",
    "overlay/asset-chart/LICENSE-tslib", "overlay/asset-chart/LICENSE-zrender",
    "overlay/asset-chart/NOTICE-echarts",
}


def runtime_tar(path):
    with tarfile.open(path, "x:gz") as arc:
        for name in RUNTIME:
            base = ROOT / name
            if not base.exists():
                raise FileNotFoundError(base)
            files = sorted(base.rglob("*")) if base.is_dir() else [base]
            for source in files:
                relative = source.relative_to(ROOT)
                if any(part.startswith(".") for part in relative.parts) and name != ".dockerignore":
                    continue
                if any(part in {"__pycache__", "node_modules", "dist"} for part in relative.parts):
                    continue
                if (base.is_dir() and source.suffix not in {".py", ".tsx", ".css", ".json", ".mjs", ".ts"}
                        and source.name != "Dockerfile" and relative.as_posix() not in BROWSER_FILES):
                    continue
                if source.is_symlink():
                    raise ValueError("运行配置包含符号链接：" + str(source.relative_to(ROOT)))
                if source.is_file():
                    arc.add(source, arcname=str(source.relative_to(ROOT)), recursive=False)


def backup():
    services = current_containers()
    sources = {role: services[svc]["volumes"][dest] for role, (svc, dest) in VOLUMES.items()}
    image = services["integration"]["image"]
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=BACKUPS) as stage:
        out = Path(stage)
        runtime_tar(out / "runtime.tar.gz")
        inventory_data = {}
        with quiesce(services, sources):
            for role, volume in sources.items():
                inventory_data[role] = inventory(image, volume, role)
                with (out / (role+".tar.gz")).open("xb") as archive:
                    helper(image, volume, ["tar", *TAR_FLAGS, "--sparse", "-czf", "-", "-C", "/volume", "."], stdout=archive)
        files = {p.name: digest(p) for p in sorted(out.iterdir())}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        manifest = {"format": 2, "createdUtc": stamp, "files": files, "inventory": inventory_data,
                    "images": {k: {"id": v["image"], "tag": v["tag"]} for k,v in services.items()}}
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n")
        dest = BACKUPS / ("platform-"+stamp+"-"+uuid4().hex[:6])
        out.rename(dest)
    print("备份已保存", dest)
    return dest


def load_manifest(archive):
    manifest = json.loads((archive/"manifest.json").read_text())
    expected = {f"{key}.tar.gz" for key in VOLUMES} | {"runtime.tar.gz"}
    if manifest.get("format") not in (1,2) or set(manifest["files"]) != expected:
        raise ValueError("备份格式或清单不完整")
    for name in expected:
        path = archive/name
        if path.is_symlink() or digest(path) != manifest["files"][name]:
            raise ValueError("SHA-256 校验失败：" + name)
    return manifest


def restore_runtime(src, dest):
    with tarfile.open(src, "r:gz") as arc:
        for item in arc:
            rel = Path(item.name)
            if not item.isfile() or rel.is_absolute() or ".." in rel.parts:
                raise ValueError("运行配置包含不受支持的路径或类型")
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out, arc.extractfile(item) as data:
                shutil.copyfileobj(data, out)
            if rel.parts[0] == "web-bridge":
                target.chmod(0o644)
                for folder in target.parents:
                    if folder == dest:
                        break
                    folder.chmod(0o755)


def restore(archive, prefix):
    if not re.fullmatch(r"zr-restore-[a-z0-9][a-z0-9-]{0,38}",prefix):
        raise ValueError("隔离卷前缀必须以 zr-restore- 开头，仅使用小写字母、数字和短横线")
    manifest = load_manifest(archive)
    image = manifest["images"]["integration"]["id"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}",image):
        raise ValueError("清单中的镜像 ID 无效")
    # This harness is for local recovery; require the actual backup image to be present.
    docker("image","inspect","-f","{{.Id}}",image,stdout=subprocess.DEVNULL)
    out = private_dir(PRIVATE/"restores") / prefix
    names = {key: prefix+"_"+key for key in VOLUMES}
    if out.exists() or set(names.values()).intersection(output("volume","ls","-q").splitlines()):
        raise ValueError("恢复目标已存在；请选择全新的卷前缀")
    out.mkdir(mode=0o700)
    created = []
    label = "zr.restore.run"
    token = uuid4().hex
    try:
        restore_runtime(archive/"runtime.tar.gz",out)
        for role, volume in names.items():
            docker("volume","create","--label",label+"="+token,volume,stdout=subprocess.DEVNULL)
            if output("volume","inspect","-f",'{{index .Labels "'+label+'"}}',volume) != token:
                raise ValueError("隔离卷所有权验证失败")
            created.append(volume)
            tar = archive/(role+".tar.gz")
            with tar.open("rb") as data:
                helper(image,volume,["tar",*TAR_FLAGS,"-xzf","-","-C","/volume"],writable=True,stdin=data)
            with tar.open("rb") as data:
                helper(image,volume,["tar",*TAR_FLAGS,"-dzf","-","-C","/volume"],stdin=data,stdout=subprocess.DEVNULL)
            if inventory(image,volume,role,manifest["format"]) != manifest["inventory"][role]:
                raise ValueError("恢复内容、扩展属性或业务记录摘要不一致："+role)
        override = {"name":prefix,"volumes":{k:{"external":True,"name":v} for k,v in names.items()}}
        (out/"restored-volumes.json").write_text(json.dumps(override,indent=2)+"\n")
    except BaseException:
        # Only discard outputs created by this failed attempt.
        for vol in created:
            if output("volume","inspect","-f",'{{index .Labels "'+label+'"}}',vol) == token:
                docker("volume","rm",vol,stdout=subprocess.DEVNULL)
        shutil.rmtree(out)
        raise
    print("恢复验证通过；未启动服务。隔离卷前缀",prefix)
    print("运行文件目录",out)
    print("校验业务表",", ".join(f"{k}={v['rows']}" for k,v in manifest["inventory"]["platform-data"]["tables"].items()))


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command", required=True)
    sub.add_parser("backup", help="短暂停止本机写入服务，完成一致性备份并恢复服务")
    verify=sub.add_parser("verify", help="核对全部备份包的 SHA-256")
    verify.add_argument("backup",type=Path)
    new=sub.add_parser("restore", help="只恢复到全新隔离卷并核验；不接管当前平台")
    new.add_argument("backup",type=Path)
    new.add_argument("--prefix", default="zr-restore-"+uuid4().hex[:10])
    args=parser.parse_args()
    private_dir(PRIVATE)
    private_dir(BACKUPS)
    with (PRIVATE/"backup.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.command=="backup":
            backup()
        elif args.command=="verify":
            load_manifest(args.backup)
            print("全部 SHA-256 一致")
        else:
            restore(args.backup,args.prefix)


if __name__=="__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"失败：{exc}",file=sys.stderr)
        sys.exit(1)
