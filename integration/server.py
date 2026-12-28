"""项目文件记录。由业务会话代理提供当前用户的 OpenCloud 访问令牌。"""

import hashlib
import hmac
import http.client
import json
import logging
import os
import re
import socket
import sqlite3
import ssl
import xml.etree.ElementTree as ET
from contextlib import closing, contextmanager
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
import business
import ai_drafts
import space_sync


API = "/workbench-api/"
DATABASE = os.environ.get("WORKBENCH_DB", "/data/platform.sqlite3")
META_LIMIT = 128 * 1024
DAV_INFO = b'''<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
<d:prop><oc:fileid/><oc:name/><d:getetag/><d:getcontentlength/><d:resourcetype/></d:prop></d:propfind>'''


class ApiError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


class CloudUnauthorized(ApiError):
    """A 401 response from OpenCloud itself."""
    def __init__(self):
        super().__init__(401, "登录已失效")


@lru_cache(maxsize=1)
def tls_config():
    path = os.environ.get("CLOUD_CA_FILE")
    context = ssl.create_default_context(cafile=path)
    pin = None
    if path:
        pem = Path(path).read_text(encoding="ascii").strip()
        if pem.count("-----BEGIN CERTIFICATE-----") == 1:
            pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).digest()
    return context, pin


class CloudConnection(http.client.HTTPConnection):
    """固定 Docker 服务名连接；OpenCloud 的对外主机名和 SNI 均为 localhost。"""

    def connect(self):
        context, pin = tls_config()
        try:
            with socket.create_connection(("cloud", 19200), timeout=self.timeout) as sock:
                self.sock = context.wrap_socket(sock, server_hostname="localhost")
        except ssl.SSLCertVerificationError:
            if pin is None:
                raise
            # 独立容器自签名叶证书可缺少 localhost SAN。仅接受预置的精确证书。
            pinned = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            pinned.check_hostname = False
            pinned.verify_mode = ssl.CERT_NONE
            with socket.create_connection(("cloud", 19200), timeout=self.timeout) as sock:
                peer = pinned.wrap_socket(sock, server_hostname="localhost")
            if not hmac.compare_digest(hashlib.sha256(peer.getpeercert(binary_form=True)).digest(), pin):
                peer.close()
                raise ApiError(502, "云盘服务证书与联调配置不一致")
            self.sock = peer


def read_limited(response, limit):
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, "文件或响应超过允许的大小")
    return data


def same_version(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.strip('"') == b.strip('"')


class Cloud:
    def __init__(self, token):
        self.token = token

    @contextmanager
    def response(self, method, path, body=None, headers=None, accepted=(200, 206, 207)):
        conn = CloudConnection("cloud", 19200, timeout=20)
        try:
            conn.request(method, path, body, {
                "Host": "localhost:19200", "Authorization": "Bearer " + self.token, **(headers or {}),
            })
            response = conn.getresponse()
            if response.status == 401:
                raise CloudUnauthorized()
            if response.status in (403, 404):
                raise ApiError(response.status, "当前用户无法读取此文件")
            if response.status in (409, 412):
                raise ApiError(409, "原文版本已变化，请刷新记录")
            if response.status not in accepted:
                logging.warning("OpenCloud %s 返回未预期的 HTTP 状态 %d", method, response.status)
                raise ApiError(502, "云盘请求失败")
            yield response
        except (OSError, http.client.HTTPException) as error:
            raise ApiError(502, "无法连接云盘服务") from error
        finally:
            conn.close()

    def identity(self):
        with self.response("GET", "/graph/v1.0/me") as response:
            me = json.loads(read_limited(response, META_LIMIT))
        if not isinstance(me.get("id"), str) or not me["id"]:
            raise ApiError(401, "云盘身份无效")
        return {"id": me["id"], "name": me.get("displayName", ""), "username": me.get("onPremisesSamAccountName", "")}

    def create_user(self, data):
        if set(data) != {"name", "username", "email", "password"} or not all(isinstance(v, str) for v in data.values()):
            raise ApiError(400, "请填写姓名、账号、邮箱和初始密码")
        name, username, email = (data[k].strip() for k in ("name", "username", "email"))
        password = data["password"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,62}", username):
            raise ApiError(400, "账号需为 2 至 63 个字母、数字、点、下划线或短横线")
        if not name or len(name)>120 or not name.isprintable() or len(email)>254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):
            raise ApiError(400, "姓名或邮箱格式无效")
        if not 12 <= len(password) <= 256:
            raise ApiError(400, "初始密码长度需为 12 至 256 个字符")
        payload = {"displayName": name, "onPremisesSamAccountName": username, "mail": email,
                   "passwordProfile": {"password": password}}
        try:
            with self.response("POST", "/graph/v1.0/users", json.dumps(payload).encode(),
                               {"Content-Type": "application/json"}, accepted=(200, 201)) as res:
                new = json.loads(read_limited(res, META_LIMIT))
        except ApiError as error:
            if error.status == 403:
                raise ApiError(403, "当前云盘账号没有创建目录用户的权限") from None
            if error.status == 409:
                raise ApiError(409, "该云盘账号或邮箱已存在") from None
            raise
        if not new.get("id") or new.get("onPremisesSamAccountName") != username:
            raise ApiError(502, "请核对云盘目录中新账号的创建结果")
        return {"id": new["id"], "name": new.get("displayName") or name, "username": username}

    def metadata(self, file_id):
        path = "/dav/spaces/" + quote(file_id, safe="")
        with self.response("PROPFIND", path, DAV_INFO, {"Depth": "0", "Content-Type": "application/xml"}) as response:
            root = ET.fromstring(read_limited(response, META_LIMIT))
        props = {}
        for propstat in root.findall("./{DAV:}response/{DAV:}propstat"):
            if " 200 " in propstat.findtext("{DAV:}status", ""):
                props.update({p.tag: p for p in propstat.findall("{DAV:}prop/*")})
        fileid = props.get("{http://owncloud.org/ns}fileid")
        name = props.get("{http://owncloud.org/ns}name")
        etag = props.get("{DAV:}getetag")
        if fileid is None or fileid.text != file_id or name is None or not name.text or etag is None or not etag.text:
            raise ApiError(422, "云盘文件缺少标识、名称或版本")
        resource = props.get("{DAV:}resourcetype")
        if resource is not None and resource.find("{DAV:}collection") is not None:
            raise ApiError(422, "请选择文件")
        length = props.get("{DAV:}getcontentlength")
        size = length.text if length is not None else None
        return {"name": name.text, "etag": etag.text, "size": int(size) if size and size.isdigit() else None}

    @contextmanager
    def download(self, file_id, etag, first_byte=False):
        headers = {"If-Match": etag}
        if first_byte:
            headers["Range"] = "bytes=0-0"
        with self.response("GET", "/dav/spaces/" + quote(file_id, safe=""), headers=headers) as response:
            observed = response.getheader("ETag")
            if observed and not same_version(observed, etag):
                raise ApiError(409, "原文版本已变化，请刷新记录")
            yield response

    def check_read(self, file_id):
        meta = self.metadata(file_id)
        # 元数据可见与可下载原文是独立权限；每次只探读一个字节。
        with self.download(file_id, meta["etag"], first_byte=bool(meta["size"])) as response:
            response.read(1)
        return meta


def init_db():
    Path(DATABASE).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        business.init(db)
        db.execute("""CREATE TABLE IF NOT EXISTS project_files(
            project TEXT NOT NULL REFERENCES biz_projects(id), file TEXT NOT NULL,
            bound_etag TEXT NOT NULL, analyzed_etag TEXT, analysis TEXT, requested_model INTEGER,
            PRIMARY KEY(project, file))""")
        db.execute("""CREATE TABLE IF NOT EXISTS auto_sources(project TEXT NOT NULL,file TEXT NOT NULL,
                   binding TEXT NOT NULL,PRIMARY KEY(project,file,binding))""")
        db.execute("""CREATE TABLE IF NOT EXISTS manual_sources(project TEXT NOT NULL,file TEXT NOT NULL,
                   PRIMARY KEY(project,file))""")
        db.execute("""INSERT OR IGNORE INTO manual_sources SELECT project,file FROM project_files p
                   WHERE NOT EXISTS (SELECT 1 FROM auto_sources a WHERE a.project=p.project AND a.file=p.file)""")
        space_sync.init(db)
        ai_drafts.init(db)
        from managed_space import init as init_file_access
        init_file_access(db)
        import case_catalog, claim_progress, asset_parity
        asset_parity.init(db)
        case_catalog.init(db)
        claim_progress.init(db)
        import case_nodes
        case_nodes.init(db)
        import project_journal
        project_journal.init(db)
        import investigation, reconciliation, deliveries, model_permissions, asset_agent, folder_extraction
        for module in (investigation, reconciliation, deliveries, model_permissions, asset_agent, folder_extraction):
            module.init(db)
        case_catalog.seed_progress(db)
        db.commit()


def linked_source(db, project, file_id, etag):
    bindings = db.execute("SELECT binding FROM auto_sources WHERE project=? AND file=?", (project,file_id)).fetchall()
    return (not bindings or any(space_sync.source_current(db, b[0], file_id, etag) for b in bindings)
            or bool(db.execute("SELECT 1 FROM manual_sources WHERE project=? AND file=?", (project,file_id)).fetchone()))


def key_values(data):
    project = data.get("projectId")
    file_id = data.get("fileId")
    # 新建项目支持自动递增编号和用户自定编号，编号仅作为参数化数据库键。
    if not isinstance(project, str) or not project.strip() or len(project) > 128 or not project.isprintable():
        raise ApiError(400, "项目编号应为 1 至 128 个可显示字符")
    if not isinstance(file_id, str) or not re.fullmatch(r"[A-Za-z0-9_$!:.~-]{1,512}", file_id) or file_id in (".", ".."):
        raise ApiError(400, "文件标识无效")
    return project, file_id


def lookup(db, key):
    return db.execute("SELECT * FROM project_files WHERE project=? AND file=?", key).fetchone()


def record_for(row, meta):
    stale = not same_version(row["analyzed_etag"] or row["bound_etag"], meta["etag"])
    data = {"summary": "", "findings": [], "tasks": [], "method": ""}
    if row["analysis"] and not stale:
        data.update(json.loads(row["analysis"]))
    # A disclosed document can live under a private folder. Its storage path belongs to the folder browser.
    original={k:meta[k] for k in ("id","name","etag","size") if k in meta}
    return dict(data, fileId=row["file"], projectId=row["project"], **original, stale=stale)


def prepare_analysis(result, previous):
    # 同版本升级分析方法时保留任务顺序及已确认状态，前端的 index 仍指向原任务。
    tasks = list(previous.get("tasks", []))
    keys = {(t["text"], t["quote"], t["location"]) for t in tasks}
    for t in result["tasks"]:
        key = t["text"], t["quote"], t["location"]
        if key not in keys:
            keys.add(key)
            tasks.append(dict(t, done=False))
    return {k: result[k] for k in ("summary", "findings", "method")} | {"tasks": tasks, "warnings": result.get("warnings", [])}


def analyze(name, body, use_model):
    from analysis import AnalysisError, analyze_document
    try:
        return analyze_document(name, body, use_model)
    except AnalysisError as error:
        raise ApiError(error.status, str(error)) from error


def needs_analysis(row, etag, use_model):
    return (not row["analysis"] or not same_version(row["analyzed_etag"], etag)
            or (use_model and not row["requested_model"]))


def operate(db, cloud, user, operation, data):
    project, file_id = key_values(data)
    key = (project, file_id)
    business.require_project(db, user, project, write=True)
    from managed_space import require_reference, display_metadata
    require_reference(db, user, project, file_id)
    from managed_workflow import project_cloud
    cloud = project_cloud(db, project, cloud)
    etag = data.get("etag")
    if not isinstance(etag, str) or not etag or len(etag) > 512:
        raise ApiError(400, "操作需要当前文件版本")
    meta = display_metadata(db,project,file_id,cloud.check_read(file_id))
    if not same_version(etag, meta["etag"]):
        raise ApiError(409, "原文版本已变化，请重新选择或刷新")
    if operation == "records":
        db.execute("BEGIN IMMEDIATE")
        business.require_project(db, user, project, write=True)
        require_reference(db, user, project, file_id)
        db.execute("""INSERT INTO project_files(project,file,bound_etag) VALUES (?,?,?)
            ON CONFLICT(project,file) DO UPDATE SET bound_etag=excluded.bound_etag""", (*key, meta["etag"]))
        db.execute("INSERT OR IGNORE INTO manual_sources VALUES (?,?)", key)
        business.append_audit(db, user, "cloud.bind", project, file_id)
        return record_for(lookup(db, key), meta)
    row = lookup(db, key)
    if row is None or not linked_source(db, project, file_id, meta["etag"]):
        raise ApiError(404, "请先将当前版本的文件关联到项目")
    if operation == "analyze":
        model = data.get("useModel")
        if type(model) is not bool:
            raise ApiError(400, "分析方式无效")
        from managed_space import managed_project
        if model and managed_project(db, project):
            import model_permissions
            model_permissions.dispatch(db,user,"POST",dict(data,action="run",expectedActorId=user["id"]))
            return record_for(lookup(db,key),meta)
        if not needs_analysis(row, meta["etag"], model):
            return record_for(row, meta)
        from office_ingest import size_limit
        with cloud.download(file_id, meta["etag"]) as response:
            body = read_limited(response, size_limit(meta["name"]))
        business.require_project(db, user, project, write=True)
        require_reference(db, user, project, file_id)
        result = analyze(meta["name"], body, model)
        after = cloud.check_read(file_id)
        if not same_version(meta["etag"], after["etag"]):
            raise ApiError(409, "分析期间原文版本发生变化，请重新分析")
        meta = display_metadata(db,project,file_id,after)
        db.execute("BEGIN IMMEDIATE")
        business.require_project(db, user, project, write=True)
        require_reference(db, user, project, file_id)
        row = lookup(db, key)
        if not linked_source(db, project, file_id, meta["etag"]):
            raise ApiError(409, "空间绑定或文件状态已变化")
        if not needs_analysis(row, meta["etag"], model):
            return record_for(row, meta)
        if row["bound_etag"] != meta["etag"]:
            current = cloud.check_read(file_id)
            if not same_version(current["etag"], meta["etag"]):
                raise ApiError(409, "已有新版本，请刷新记录")
        previous = record_for(row, meta)
        payload = prepare_analysis(result, previous)
        db.execute("""UPDATE project_files SET bound_etag=?, analyzed_etag=?, analysis=?, requested_model=?
            WHERE project=? AND file=?""", (meta["etag"], meta["etag"], json.dumps(payload), int(model), *key))
        business.append_audit(db, user, "cloud.analyze", project, file_id, payload["method"])
    elif operation == "task":
        index, done = data.get("index"), data.get("done")
        db.execute("BEGIN IMMEDIATE")
        business.require_project(db, user, project, write=True)
        require_reference(db, user, project, file_id)
        row = lookup(db, key)
        if not linked_source(db, project, file_id, meta["etag"]):
            raise ApiError(409, "空间绑定或文件状态已变化")
        if not same_version(meta["etag"], row["analyzed_etag"]):
            raise ApiError(409, "请先分析当前文件版本")
        payload = json.loads(row["analysis"])
        if type(done) is not bool or type(index) is not int or not 0 <= index < len(payload["tasks"]):
            raise ApiError(400, "任务序号或状态无效")
        payload["tasks"][index]["done"] = done
        db.execute("UPDATE project_files SET analysis=? WHERE project=? AND file=?", (json.dumps(payload), *key))
        business.append_audit(db, user, "cloud.task", project, file_id, "完成" if done else "重新打开")
    return record_for(lookup(db, key), meta)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def cloud_client(self):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or not auth[7:].strip():
            raise ApiError(401, "请先登录云盘")
        return Cloud(auth[7:].strip())

    def write_json(self, status, data):
        import case_redact
        data = case_redact.response_payload(data, self._case_output, self._case_projects)
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        import managed_space, case_redact
        self._case_output, self._case_projects = False, frozenset()
        url = urlsplit(self.path)
        operation = url.path.removeprefix(API)
        methods = {"records": ("GET", "POST"), "source": ("GET",), "task": ("POST",), "analyze": ("POST",),
                   "directory-users": ("POST",), "space-options": ("GET",), "space-bindings": ("GET","POST"),
                   "space-sync": ("POST",), "space-failures": ("GET",), "project-space": ("GET",), "ai-adopt": ("POST",)}
        business_routes = {"session", "users", "projects", "members", "entries", "audit"}
        methods.update(managed_space.ROUTES)
        methods["service-config"] = ("GET",)
        methods.update({"journal": ("GET", "POST"), "overview": ("GET", "POST")})
        methods["case-nodes"] = ("GET", "POST")
        methods["file-archive"] = ("GET", "POST")
        methods["case-catalog"] = ("GET",)
        methods["asset-parity"] = ("GET", "POST")
        methods["claim-progress"] = ("GET", "POST")
        for route in ("investigation", "reconciliation", "deliveries", "model-permissions", "asset-agent", "folder-extraction"):
            methods[route] = ("GET","POST")
        if not url.path.startswith(API) or (operation not in business_routes and self.command not in methods.get(operation, ())):
            raise ApiError(404, "接口不存在")
        cloud = self.cloud_client()
        user = cloud.identity()
        with closing(sqlite3.connect(DATABASE, timeout=20)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            # Full-case readers may read only this project's managed files.
            principal = business._user(db, user["id"])
            if principal and principal["role"] == "case_reader" and (
                    self.command != "GET" or operation not in {"session","projects","managed-files",
                                                               "managed-source","managed-page","managed-preview"}):
                raise ApiError(403, "全卷只读账号不能办理业务")
            if operation in managed_space.ROUTES:
                pid = parse_qs(url.query, keep_blank_values=True).get("projectId", [""])[0]
                self._case_output, self._case_projects = case_redact.response_scope(db,user,operation,pid)
                return managed_space.handle(self, operation, url, db, user)
            if self.command == "POST":
                size = self.headers.get("Content-Length", "")
                if not size.isdigit() or len(size) > 8 or int(size) > 131072:
                    raise ApiError(400, "请求大小无效")
                try:
                    data = json.loads(self.rfile.read(int(size)))
                except (ValueError, UnicodeError):
                    raise ApiError(400, "请求正文应为 JSON 对象")
                if not isinstance(data, dict):
                    raise ApiError(400, "请求正文应为 JSON 对象")
            else:
                params = parse_qs(url.query, keep_blank_values=True)
                if any(len(v) != 1 for v in params.values()):
                    raise ApiError(400, "查询参数重复")
                data = {k: v[0] for k, v in params.items()}
            self._case_output, self._case_projects = case_redact.response_scope(db,user,operation,data.get("projectId"))
            if operation in {"investigation", "reconciliation", "deliveries", "model-permissions", "asset-agent", "folder-extraction"}:
                import investigation, reconciliation, deliveries, model_permissions, asset_agent, folder_extraction
                module = {"investigation":investigation, "reconciliation":reconciliation,
                          "deliveries":deliveries, "model-permissions":model_permissions, "asset-agent":asset_agent, "folder-extraction":folder_extraction}[operation]
                result = module.dispatch(db, user, self.command, data)
            elif operation in ("file-archive","case-catalog","claim-progress","asset-parity"):
                import file_classification, case_catalog, claim_progress, asset_parity
                module = {"file-archive":file_classification,"case-catalog":case_catalog,"claim-progress":claim_progress,"asset-parity":asset_parity}[operation]
                result = module.dispatch(db,user,self.command,data)
            elif operation == "case-nodes":
                import case_nodes
                result = case_nodes.dispatch(db, user, self.command, data)
            elif operation in {"journal", "overview"}:
                import project_journal
                result = project_journal.dispatch(db, user, operation, self.command, data)
            elif operation == "directory-users":
                db.execute("BEGIN IMMEDIATE")
                actor = business.session(db, user)
                if actor["status"] != "active" or actor["role"] != "admin":
                    raise ApiError(403, "仅启用的系统管理员可创建账号")
                created = cloud.create_user(data)
                result = {"user": business.session(db, created)}
                business.append_audit(db, actor, "user.provision", "", created["id"], created["username"])
            elif operation in {"space-options","space-bindings","space-sync","space-failures","project-space"}:
                result = space_sync.dispatch(db,cloud,user,operation,self.command,data)
                if self.command == "POST" and hasattr(self, "space_authorization"):
                    self.space_authorization(user, db)
            elif operation == "service-config":
                actor = business.session(db, user)
                if actor["status"] != "active" or actor["role"] != "admin":
                    raise ApiError(403, "需要系统管理员权限")
                from analysis import service_configuration
                result = service_configuration()
            elif operation == "ai-adopt":
                result = ai_drafts.adopt(db,cloud,user,data)
            elif operation in business_routes:
                history=operation=="entries" and self.command=="GET" and data.pop("caseHistory","")=="1"
                result = business.dispatch(db, user, operation, self.command, data)
                if operation == "entries" and self.command == "GET":
                    result["entries"] = ai_drafts.with_evidence(db,cloud,user,data,result["entries"],historical=history)
                if operation == "projects":
                    from case_catalog import enabled as case_enabled
                    projects = result["projects"] if "projects" in result else [result["project"]]
                    for project in projects:
                        project["caseWorkbench"] = case_enabled(db,project["id"])
                        project["training"] = space_sync.training_project(db,project["id"])
                        project["managedFiles"] = project["id"] == os.getenv("WORKBENCH_MANAGED_PROJECT") or bool(
                            db.execute("SELECT 1 FROM sync_bindings WHERE projectId=? AND id LIKE 'managed-%'",
                                       (project["id"],)).fetchone())
            elif self.command == "POST":
                result = {"record": operate(db, cloud, user, operation, data)}
                business.require_project(db, user, data["projectId"], write=True)
                managed_space.require_reference(db, user, data["projectId"], data["fileId"])
            elif operation == "records":
                result = []
                actor = business.session(db,user)
                for project in business.visible_projects(db, user):
                    if data.get("projectId") and project["id"] != data["projectId"]:
                        continue
                    rows = db.execute("SELECT * FROM project_files WHERE project=? ORDER BY file", (project["id"],)).fetchall()
                    from managed_workflow import project_cloud
                    reader = project_cloud(db, project["id"], cloud) if rows else None
                    for row in rows:
                        if not managed_space.can_reference(db,actor,project["id"],row["file"]):
                            continue
                        try:
                            meta = reader.check_read(row["file"])
                            if linked_source(db, row["project"], row["file"], meta["etag"]):
                                result.append(record_for(row, managed_space.display_metadata(db,row["project"],row["file"],meta)))
                        except ApiError as error:
                            if error.status not in (403, 404):
                                raise
                # A membership may have been withdrawn while WebDAV verified a large list.
                with business._transaction(db):
                    actor = business.session(db,user)
                    allowed = {p["id"] for p in business.visible_projects(db, user)}
                    visible = [r for r in result if r["projectId"] in allowed
                               and managed_space.can_reference(db,actor,r["projectId"],r["fileId"])
                               and linked_source(db,r["projectId"],r["fileId"],r["etag"])]
                if actor["role"] == "client":
                    for record in visible:
                        record.update(summary="", findings=[], tasks=[], method="", warnings=[])
                result = {"records": visible, "user": user}
            else:
                project, file_id = key_values(data)
                business.require_project(db, user, project)
                managed_space.require_reference(db, user, project,file_id)
                if lookup(db, (project, file_id)) is None:
                    raise ApiError(404, "该文件未关联当前项目")
                from managed_workflow import project_cloud
                cloud = project_cloud(db, project, cloud)
                meta = managed_space.display_metadata(db,project,file_id,cloud.metadata(file_id))
                if not linked_source(db,project,file_id,meta["etag"]):
                    raise ApiError(404,"原件已移出项目空间或已更新")
                if "etag" in data and not same_version(data["etag"],meta["etag"]):
                    raise ApiError(409,"原件已更新，请刷新后查看最新分析")
                with cloud.download(file_id, meta["etag"]) as response:
                    business.require_project(db, user, project)
                    managed_space.require_reference(db, user, project,file_id)
                    name = case_redact.display_text(meta["name"]) if self._case_output else meta["name"]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name, safe=""))
                    self.send_header("Cache-Control", "private, no-store")
                    length = response.getheader("Content-Length", "")
                    if length.isdigit():
                        self.send_header("Content-Length", length)
                    self.end_headers()
                    self._source_started = True
                    while chunk := response.read(65536):
                        self.wfile.write(chunk)
                return
        self.write_json(200, result)

    def do_GET(self):
        try:
            self._source_started = False
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (ApiError, business.BusinessError) as error:
            if self._source_started:
                self.close_connection = True
            else:
                self.write_json(error.status, {"error": str(error)})
        except Exception as error:
            logging.error("工作台请求异常 (%s)", type(error).__name__)
            if self._source_started:
                self.close_connection = True
            else:
                self.write_json(500, {"error": "工作台服务暂不可用"})

    do_POST = do_GET


def run(handler=Handler):
    init_db()
    with ThreadingHTTPServer(("0.0.0.0", 8080), handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    run()
