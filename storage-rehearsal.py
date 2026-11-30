"""独立的本机 OpenCloud 存储演练。只上传本次提案的四份经核对样本。"""
import argparse
import base64
import fcntl
import hashlib
import http.client
import json
import os
import secrets
import ssl
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote,unquote,urlsplit
from xml.etree import ElementTree as ET


PROJECT = "zr-evidence-storage-rehearsal"
PORT = 19271
ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / ".local" / "storage-rehearsal"
MATERIALS = ROOT / "openspec/changes/add-evidence-investigation-desk/演练材料"
FILES = {
    "01_演练产品投资合同.pdf": "33dc856afec9eb3d9b856d42aa3b2cd1925b45790171203d9b13db67b27575db",
    "02_银行交易明细.xlsx": "6c7b2270a4651d7c29e67b0fed047e8ac69c9ac3e78ac17eea49cbac32fd06b0",
    "03_银行回款回单.pdf": "4d25138ce8f3d548e2a05cd7aa3ae10b9bc882a9cdd63019166a5078ed67765a",
    "04_申报后续办理说明.docx": "ff01032491f44f8a0042ac20e2ce263cdc89fa129e8cbbf3f967ecc0bf1c97ca",
}
IMAGE = "opencloudeu/opencloud-rolling:9.2.0@sha256:99698aea6bd88cf28004c773941cf69e2d24da136a3a45f9819b90b60506d14d"
COMPOSE = ["docker","compose","-p",PROJECT,"-f",str(PRIVATE/"compose.json")]
FOLDER = "中融工作台隔离演练"


def output(args):
    return subprocess.check_output(args,text=True).strip()


def initialize():
    PRIVATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    os.chmod(PRIVATE,0o700)
    credential = PRIVATE/"admin-password"
    if not credential.exists():
        for kind in ("volume","ps"):
            args=["docker","volume","ls"] if kind=="volume" else ["docker","ps","-a"]
            if output([*args,"-q","--filter","label=com.docker.compose.project="+PROJECT]):
                raise RuntimeError("同名演练实例已存在，请恢复其原演练凭据")
        with credential.open("x") as f:
            f.write(secrets.token_urlsafe(28))
    os.chmod(credential,0o600)
    config={"services":{"cloud":{"image":IMAGE,"pull_policy":"never",
            "environment":{"OC_URL":f"https://localhost:{PORT}","OC_INSECURE":"true",
                           "PROXY_HTTP_ADDR":f"0.0.0.0:{PORT}","PROXY_ENABLE_BASIC_AUTH":"true"},
            "ports":[f"127.0.0.1:{PORT}:{PORT}"],"volumes":["config:/etc/opencloud","data:/var/lib/opencloud"]}},
            "volumes":{"config":{},"data":{}}}
    (PRIVATE/"compose.json").write_text(json.dumps(config))
    password=credential.read_text().strip()
    subprocess.run([*COMPOSE,"run","--rm","--no-deps","-T","-e","IDM_ADMIN_PASSWORD","--entrypoint","/bin/sh",
                    "cloud","-ec","if [ ! -s /etc/opencloud/opencloud.yaml ]; then opencloud init --insecure true --quiet; fi"],
                   env={**os.environ,"IDM_ADMIN_PASSWORD":password},stdout=subprocess.DEVNULL,check=True)
    subprocess.run([*COMPOSE,"up","-d","--no-build","cloud"],check=True)
    return password


class LoopbackCloud:
    def __init__(self, password,cert,username="admin"):
        self.auth="Basic "+base64.b64encode((username+":"+password).encode()).decode()
        self.pinned=ssl.PEM_cert_to_DER_cert(cert)
        self.ctx=ssl.create_default_context(cadata=cert)
        # OpenCloud issues a leaf from its own CA. Trust exactly that leaf as a local anchor.
        self.ctx.verify_flags |= getattr(ssl,"VERIFY_X509_PARTIAL_CHAIN",0x80000)
        # Self-generated service certificates can name the container. Pin its exact leaf before sending credentials.
        self.ctx.check_hostname=False

    @contextmanager
    def response(self,method,path,body=None,headers=None,accepted=None):
        headers=dict(headers or {})
        if method=="MOVE":
            # The production ProjectSpace supplies a Destination at its own gateway.
            # A test upload must stay inside this loopback DAV realm.
            target=urlsplit(headers.get("Destination",""))
            if (target.scheme!="https" or target.netloc!="localhost:19200" or
                    not target.path.startswith("/dav/spaces/") or target.query or target.fragment):
                raise ValueError("演练上传目标无效")
            headers["Destination"]=f"https://localhost:{PORT}"+target.path
        connection=http.client.HTTPSConnection("127.0.0.1",PORT,context=self.ctx,timeout=15)
        try:
            connection.connect()
            if connection.sock.getpeercert(binary_form=True)!=self.pinned:
                raise RuntimeError("演练服务证书与指定容器不匹配")
            connection.request(method,path,body=body,headers={"Authorization":self.auth,**headers})
            response=connection.getresponse()
            if accepted is not None and response.status not in accepted:
                from server import ApiError
                raise ApiError(response.status, f"演练云盘返回 HTTP {response.status}")
            yield response
        finally:
            connection.close()

    def request(self,method,path,body=None,headers=None):
        with self.response(method,path,body,headers) as response:
            return response.status,response.read()


def scoped_project():
    """Construct the standard workbench file interface for this verified, private test realm."""
    from managed_space import ProjectSpace
    manifest=json.loads((PRIVATE/"verified.json").read_text())
    if (manifest.get("project")!=PROJECT or manifest.get("endpoint")!=f"https://localhost:{PORT}"
            or manifest.get("directory")!=FOLDER):
        raise RuntimeError("独立演练空间标识错误")
    client=LoopbackCloud((PRIVATE/"admin-password").read_text().strip(),(PRIVATE/"opencloud-peer.crt").read_text())
    return ProjectSpace(client,manifest["driveId"],manifest["rootId"])


class InteractiveProject:
    """Read the two verified roots and write only to the separate submission folder."""
    def __init__(self,source,submissions):
        self.source=source
        self.submissions=submissions
        self.space_id=source.space_id
        self.root_id=source.root_id

    def _originals(self):
        return [f for f in self.source.list_folder("root")["files"] if f["name"] in FILES]

    def list_files(self):
        return self._originals()+self.submissions.list_files()

    def list_folder(self,folder_id="root"):
        listing=self.submissions.list_folder(folder_id)
        if folder_id=="root":
            return dict(listing,files=self._originals()+listing["files"])
        return listing

    def _folder(self,file_id):
        from server import ApiError
        if any(f["id"]==file_id for f in self._originals()):
            return self.source
        if any(f["id"]==file_id for f in self.submissions.list_files()):
            return self.submissions
        raise ApiError(404,"演练项目中没有此文件")

    def metadata(self,file_id):
        return self._folder(file_id).metadata(file_id)

    def check_read(self,file_id):
        return self._folder(file_id).check_read(file_id)

    def check_listed(self,meta):
        return self._folder(meta["id"]).check_listed(meta)

    def download(self,file_id,etag,first_byte=False):
        return self._folder(file_id).download(file_id,etag,first_byte)

    def _check_target(self,folder_id,name):
        from server import ApiError
        if folder_id=="root" and name in FILES:
            raise ApiError(409,"四份演练原件只读，请使用其他文件名")

    def mkdir(self,folder_id,name,exist_ok=False):
        self._check_target(folder_id,name)
        return self.submissions.mkdir(folder_id,name,exist_ok)

    def upload(self,name,body,size,folder_id="root"):
        self._check_target(folder_id,name)
        return self.submissions.upload(name,body,size,folder_id)


def interactive_project():
    from managed_space import ProjectSpace
    from space_sync import _dav
    source=scoped_project()
    pin=PRIVATE/"submission-folder.json"
    name="中融演练交件"
    with (PRIVATE/"submission-folder.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        recorded=json.loads(pin.read_text()) if pin.exists() else None
        if recorded is None:
            path="/dav/spaces/"+quote(source.space_id,safe="")+"/"+quote(name,safe="")
            status,_=source._cloud.request("MKCOL",path)
            if status not in (201,405):
                raise RuntimeError(f"创建演练交件目录失败 HTTP {status}")
        rows=_dav(source._cloud,source.space_id,name,0)
        if len(rows)!=1 or not rows[0]["self"] or not rows[0]["dir"] or rows[0]["name"]!=name:
            raise RuntimeError("无法确定演练交件目录")
        fid=rows[0]["id"]
        identity={"spaceId":source.space_id,"id":fid,"name":name}
        if (not fid.startswith(source.space_id+"!") or fid==source.root_id or
                (recorded is not None and recorded!=identity)):
            raise RuntimeError("演练交件目录标识已变化")
        if recorded is None:
            with pin.open("x") as file:
                os.fchmod(file.fileno(),0o600)
                json.dump(identity,file,ensure_ascii=False)
    return InteractiveProject(source,ProjectSpace(source._cloud,source.space_id,fid))


def verify():
    contents={}
    for name,digest in FILES.items():
        contents[name]=(MATERIALS/name).read_bytes()
        if hashlib.sha256(contents[name]).hexdigest()!=digest:
            raise RuntimeError(f"演练样本与基准不一致：{name}")
    password=initialize()
    started=time.monotonic()
    while time.monotonic()-started<100:
        cert=subprocess.run([*COMPOSE,"exec","-T","cloud","cat","/var/lib/opencloud/proxy/server.crt"],
                            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        if cert.returncode==0:
            service=LoopbackCloud(password,cert.stdout)
            try:
                status,raw=service.request("GET","/graph/v1.0/me/drives")
            except (ConnectionError,TimeoutError):
                status=503
            if status==200: break
            if status not in (500,502,503,504): raise RuntimeError(f"演练空间认证失败 HTTP {status}")
        time.sleep(1)
    else: raise RuntimeError("演练服务尚未就绪")
    drive=next((x for x in json.loads(raw)["value"] if x["driveType"]=="personal"),None)
    if not drive: raise RuntimeError("没有可用的演练专用个人空间")
    base="/dav/spaces/"+quote(drive["id"],safe="")+"/"+quote(FOLDER,safe="")
    status,_=service.request("MKCOL",base)
    if status not in (201,405): raise RuntimeError(f"无法创建演练目录 HTTP {status}")
    results=[]
    for name,body in contents.items():
        path=base+"/"+quote(name,safe="")
        status,data=service.request("GET",path)
        if status==404:
            status,_=service.request("PUT",path,body,{"If-None-Match":"*","Content-Type":"application/octet-stream"})
            if status not in (201,204): raise RuntimeError(f"演练上传失败 {name} HTTP {status}")
            status,data=service.request("GET",path)
        if status!=200 or hashlib.sha256(data).hexdigest()!=FILES[name]:
            raise RuntimeError(f"演练回读未通过 {name} HTTP {status}；保留已有版本")
        results.append({"name":name,"bytes":len(data),"sha256":FILES[name]})
    query=b'<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop><oc:fileid/><oc:name/><d:resourcetype/><d:getetag/></d:prop></d:propfind>'
    status,listing=service.request("PROPFIND",base+"/",query,{"Depth":"1","Content-Type":"application/xml"})
    if status!=207:
        raise RuntimeError(f"无法核对演练目录 HTTP {status}")
    resources=ET.fromstring(listing).findall("{DAV:}response")
    if len(resources)!=len(FILES)+1:
        raise RuntimeError("演练目录实际文件数量与四份样本不一致")
    indexed={}
    root_id=None
    for item in resources:
        properties=item.find("{DAV:}propstat/{DAV:}prop")
        file_id=properties.findtext("{http://owncloud.org/ns}fileid")
        if not file_id:
            raise RuntimeError("演练目录返回了缺少稳定标识的条目")
        if properties.find("{DAV:}resourcetype/{DAV:}collection") is not None:
            root_id=file_id
        else:
            path=urlsplit(item.findtext("{DAV:}href","")).path.rstrip("/")
            name=properties.findtext("{http://owncloud.org/ns}name") or unquote(path.rsplit("/",1)[-1])
            indexed[name]={"id":file_id,"etag":properties.findtext("{DAV:}getetag")}
    if not root_id or set(indexed)!=set(FILES) or any(not f["etag"] for f in indexed.values()):
        raise RuntimeError("无法核对演练文件标识和版本")
    for item in results:
        item.update(indexed[item["name"]])
    container=output([*COMPOSE,"ps","-q","cloud"])
    mounts=json.loads(output(["docker","inspect","--format","{{json .Mounts}}",container]))
    volumes=sorted(m["Name"] for m in mounts if m["Type"]=="volume")
    if volumes!=sorted([PROJECT+"_config",PROJECT+"_data"]):
        raise RuntimeError("演练存储卷与预期不一致")
    report=dict(project=PROJECT,endpoint=f"https://localhost:{PORT}",directory=FOLDER,driveId=drive["id"],rootId=root_id,
                volumes=volumes,files=results,verifiedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()))
    (PRIVATE/"verified.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    (PRIVATE/"opencloud-peer.crt").write_text(cert.stdout)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("verify","stop"),nargs="?",default="verify")
    if parser.parse_args().action=="stop":
        subprocess.run([*COMPOSE,"stop","cloud"],check=True)
    else:
        verify()
