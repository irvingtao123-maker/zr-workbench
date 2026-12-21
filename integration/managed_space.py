"""Access to the configured project root using the workbench's dedicated OAuth grant."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import errno
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
from urllib.parse import parse_qs, quote

import business
import case_redact
import file_classification
import material_intake
import managed_folders as folders
import space_sync
from server import ApiError, Cloud, CloudUnauthorized, key_values, same_version


UPLOAD_LIMIT_MIB = 100
ROUTES = {"managed-files": ("GET",), "managed-source": ("GET",), "managed-upload": ("POST",),
          "managed-preflight": ("POST",),
          "managed-redact": ("POST",), "managed-copy": ("GET",), "managed-unshare": ("POST",),
          "managed-archive-index": ("POST",),
          "managed-retry": ("POST",),
          "managed-folder": ("POST",),
          "managed-visibility": ("POST",), "managed-preview": ("GET",), "managed-page": ("GET",)}
_preview_slots = threading.BoundedSemaphore(2)


def _long_pdf_preview(body, warnings):
    """Read a larger local text layer without raising any model or OCR input limits."""
    import ocr
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder, "source.pdf")
        output = Path(folder, "pages.txt")
        source.write_bytes(body)
        try:
            ocr._run("pdftotext", ["-enc", "UTF-8", "-layout", str(source), str(output)], 15)
            if output.stat().st_size > 2 * 1024 * 1024:
                raise ApiError(413, "文字预览过长，请按页查看 PDF。")
            pages = output.read_text(encoding="utf-8").split("\f")
        except (ocr.OcrError, OSError, UnicodeError) as exc:
            raise ApiError(getattr(exc, "status", 422), "无法读取 PDF 文字层，请按页查看。") from None
    if pages and not pages[-1].strip():
        pages.pop()
    rows = {}
    for page, text in enumerate(pages, 1):
        if not text.strip() and not warnings:
            warnings.append("部分页面没有文字层，请按页查看 PDF。")
        for line, value in enumerate(text.splitlines(), 1):
            if not value.strip():
                continue
            if len(rows) >= 16000:
                raise ApiError(413, "文字预览过长，请按页查看 PDF。")
            rows[f"第 {page} 页 · 第 {line} 行"] = value.strip()
    if not rows:
        raise ApiError(422, "未取得 PDF 文字，请按页查看。")
    return rows


def _preview(handler, db, user, project, cloud, meta):
    from analysis import AnalysisError, _segments
    from office_ingest import size_limit

    name, file_id = meta["name"], meta["id"]
    if Path(name).suffix.lower() not in {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".csv", ".md"}:
        raise ApiError(415, "此格式请下载原件查阅。")
    limit = size_limit(name)
    if (meta.get("size") or 0) > limit:
        raise ApiError(413, "文件较大，请下载原件查阅。")
    if not _preview_slots.acquire(blocking=False):
        raise ApiError(503, "正在预览其他文件，请稍后重试。")
    try:
        with cloud.download(file_id, meta["etag"]) as response:
            body = response.read(limit + 1)
        if len(body) > limit:
            raise ApiError(413, "文件较大，请下载原件查阅。")
        warnings = []
        try:
            parts = _segments(name, body, warnings, allow_ocr=False, cell_locations=True)
        except AnalysisError as exc:
            if Path(name).suffix.lower() != ".pdf" or exc.status not in (413, 422):
                raise ApiError(exc.status, "此文件无法生成文字预览，请下载原件查阅。") from None
            parts = _long_pdf_preview(body, warnings)
        if not same_version(cloud.metadata(file_id)["etag"],meta["etag"]):
            raise ApiError(409,"文件版本已更新，请重新打开")
        with business._transaction(db, True):
            business.require_file_access(db, user, project)
            require_reference(db, user, project, file_id)
            business.append_audit(db, user, "cloud.preview", project, file_id, f'{name} · 版本 {meta["etag"]}')
        return handler.write_json(200, {"actorId":user["id"], "etag":meta["etag"], "warnings":warnings,
                                        "lines":[{"location":location, "text":text} for location,text in parts.items()]})
    finally:
        _preview_slots.release()


def _index_original(handler, db, user, project, cloud, meta):
    """Fill an empty version slot only. Existing manual choices always win."""
    from office_ingest import size_limit

    file_id,etag,name = meta["id"],meta["etag"],meta["name"]
    def authorize():
        access = business.require_file_access(db,user,project)
        if (business.session(db,user)["role"]=="client" or access["archived"] or
                access["access"] not in ("manager","editor")):
            raise ApiError(403,"仅项目办理团队中的编辑成员可识别原件")
        require_reference(db,user,project,file_id)

    def record():
        return db.execute("SELECT * FROM file_archive WHERE project=? AND file=? AND etag=?",
                          (project,file_id,etag)).fetchone()

    authorize()
    if handler.headers.get("Transfer-Encoding") or handler.headers.get("Content-Length","0")!="0":
        raise ApiError(400,"归档识别请求应为空")
    current=record()
    if not current:
        if not _preview_slots.acquire(blocking=False):
            raise ApiError(503,"原件读取繁忙，请稍后重试")
        try:
            limit=size_limit(name)
            with cloud.download(file_id,etag) as response:
                body=response.read(limit+1)
            import io
            suggestion=file_classification.classify_stream(name,io.BytesIO(body),len(body))
            if not same_version(cloud.metadata(file_id)["etag"],etag):
                raise ApiError(409,"原件版本已变化，请刷新目录")
            with business._transaction(db,True):
                authorize()
                if not record():
                    import case_catalog
                    file_classification.put_initial(db,project,file_id,etag,suggestion,
                                                    queue=case_catalog.enabled(db,project))
                    business.append_audit(db,user,"archive.index",project,file_id,
                                          f'版本 {etag} · {suggestion["code"] or "待确认"}')
                current=record()
        finally:
            _preview_slots.release()
    return handler.write_json(200,{"actorId":user["id"],"record":file_classification.state(current)})


def init(db):
    material_intake.init(db)
    case_redact.init(db)
    file_classification.init(db)
    folders.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS managed_file_access(
        project TEXT NOT NULL REFERENCES biz_projects(id), file TEXT NOT NULL,
        visibility TEXT NOT NULL DEFAULT 'internal' CHECK(visibility IN ('internal','submission','shared')),
        uploadedBy TEXT, uploadedAt TEXT, submitterId TEXT, displayName TEXT,
        CHECK(visibility!='submission' OR submitterId IS NOT NULL),
        PRIMARY KEY(project,file))""")
    db.execute("CREATE INDEX IF NOT EXISTS managed_file_id ON managed_file_access(file)")
    if "displayName" not in {r[1] for r in db.execute("PRAGMA table_info(managed_file_access)")}:
        db.execute("ALTER TABLE managed_file_access ADD COLUMN displayName TEXT")
    # Keep legacy uploads private. Retained audit history must not recreate retired demo access.
    db.execute("""INSERT OR IGNORE INTO managed_file_access(project,file,uploadedBy,uploadedAt)
                  SELECT projectId,entityId,actorName,at FROM biz_audit WHERE action='cloud.upload'
                  AND EXISTS(SELECT 1 FROM sync_bindings WHERE projectId=biz_audit.projectId AND id LIKE 'managed-%')
                  AND NOT EXISTS(SELECT 1 FROM biz_audit retired
                      WHERE retired.projectId=biz_audit.projectId AND retired.entityId=biz_audit.entityId
                        AND retired.action='case.retire.demo' AND retired.id>biz_audit.id)
                  ORDER BY id""")


def managed_project(db, pid):
    return pid == configured_project() or bool(db.execute(
        "SELECT 1 FROM sync_bindings WHERE projectId=? AND id LIKE 'managed-%'", (pid,)).fetchone())


def _policy(db, project, file_id):
    return db.execute("SELECT * FROM managed_file_access WHERE project=? AND file=?", (project,file_id)).fetchone()


def _visible(actor, row):
    if actor["role"] != "client":
        return True
    return bool(row and (row["visibility"] == "shared" or
                         (row["visibility"] == "submission" and row["submitterId"] == actor["id"])))


def can_reference(db, actor, project, file_id):
    """Caller must also authorize project membership. Old evidence routes share this file boundary."""
    if managed_project(db, project):
        return _visible(actor, _policy(db, project, file_id))
    # A manually linked copy of a managed ID in a different project cannot waive its scope.
    space_id = file_id.split("!", 1)[0]
    reserved = space_sync.reserved_space(db, space_id) or db.execute(
        "SELECT 1 FROM managed_file_access WHERE file=?", (file_id,)).fetchone()
    return not reserved


def require_reference(db, user, project, file_id):
    if not can_reference(db, business.session(db,user), project,file_id):
        raise ApiError(404, "项目中没有可访问的此文件")


def can_attach(actor, row):
    return actor["role"] != "client" or bool(row and row["submitterId"] == actor["id"] and _visible(actor, row))


def _file_info(meta, row):
    return dict({k:meta[k] for k in ("id","etag","size")}, name=row["displayName"] if row and row["displayName"] else meta["name"],
                visibility=row["visibility"] if row else "internal",
                uploadedBy=row["uploadedBy"] if row else None, uploadedAt=row["uploadedAt"] if row else None,
                canReturnToSubmitter=bool(row and row["submitterId"]))


def display_metadata(db, project, file_id, meta):
    row = _policy(db,project,file_id)
    return dict(meta, name=row["displayName"]) if row and row["displayName"] else meta


def _submission_name(name,token=None):
    # Different clients routinely submit files with the same original name.
    # A unique storage name also prevents probing somebody else's private names by uploading.
    stem = token or secrets.token_hex(24)
    suffix = os.path.splitext(name)[1]
    return stem + suffix if len((stem+suffix).encode()) <= 255 else stem


def _digest(body):
    digest=hashlib.sha256()
    while block:=body.read(1024*1024):
        digest.update(block)
    return digest.hexdigest()


def _upload_scope(actor, requested):
    client = actor["role"] == "client"
    visibility = requested or ("submission" if client else "internal")
    allowed = {"submission"} if client else {"internal", "shared"}
    if visibility not in allowed:
        raise ApiError(403, "当前账号无权以此范围交件")
    return visibility


def configured_project():
    return os.environ.get("WORKBENCH_MANAGED_PROJECT") or None


def configured_space():
    return os.environ.get("WORKBENCH_MANAGED_SPACE") or None


def service_cloud():
    from gateway import TokenExchangeRejected, managed_access
    space_id = configured_space()
    service_user = os.environ.get("WORKBENCH_MANAGED_SERVICE_USER")
    folder_id = os.environ.get("WORKBENCH_MANAGED_ROOT")
    folder_name = os.environ.get("WORKBENCH_MANAGED_FOLDER_NAME")
    if not configured_project() or not space_sync._id(space_id) or not service_user:
        raise ApiError(503, "工作台资料空间未配置完整")
    if folder_id is not None or folder_name is not None:
        if (not space_sync._id(folder_id) or not valid_name(folder_name)
                or not folder_id.startswith(space_id + "!") or not folder_id.split("!", 1)[1]):
            raise ApiError(503, "项目资料目录配置不完整")
    stage = "access"
    def verify(access):
        nonlocal stage
        cloud = Cloud(access)
        stage = "identity"
        if cloud.identity()["id"] != service_user:
            raise ApiError(503, "工作台资料空间的授权账号不一致")
        stage = "drives"
        drives = space_sync._drives(cloud)
        drive = drives.get(space_id)
        if not drive or drive["type"] != "project" or drive["rootId"] != space_id:
            raise ApiError(503, "工作台服务账号无法访问指定项目空间")
        if any(d["type"] == "project" and d["id"] != space_id for d in drives.values()):
            raise ApiError(503, "工作台服务账号已获其他项目空间权限，请核对授权")
        if folder_id:
            stage = "bound-folder"
            folder = space_sync._dav(cloud, space_id, folder_name, 0)
            if not any(e["dir"] and e["self"] and e["id"] == folder_id and e["name"] == folder_name for e in folder):
                raise ApiError(503, "项目资料目录已变更，请核对绑定")
        return ProjectSpace(cloud, space_id, folder_id or drive["rootId"])

    try:
        access = managed_access()
        try:
            return verify(access)
        except CloudUnauthorized:
            logging.info("资料空间检查 stage=%s HTTP=401，尝试续期", stage)
            stage = "renew-rejected-access"
            return verify(managed_access(rejected=access))
    except (ValueError, OSError, http.client.HTTPException) as exc:
        if isinstance(exc, TokenExchangeRejected):
            logging.warning("资料空间检查失败 stage=%s token_endpoint_http=%d", stage, exc.status)
        else:
            logging.warning("资料空间检查失败 stage=%s exception=%s", stage, type(exc).__name__)
        raise ApiError(503, "工作台资料空间的连接授权暂不可用") from None
    except (ApiError, business.BusinessError) as exc:
        logging.warning("资料空间检查失败 stage=%s status=%d", stage, exc.status)
        if exc.status in (401, 403, 404):
            raise ApiError(503, "工作台资料空间的连接授权暂不可用") from None
        raise


def valid_name(name):
    return (isinstance(name, str) and name and name == name.strip() and not name.startswith(".")
            and name.isprintable() and len(name.encode("utf-8")) <= 255 and "/" not in name
            and "\\" not in name and not re.search(r"%[0-9a-fA-F]{2}", name))


@contextmanager
def _upload_body(reader, size):
    from server import DATABASE
    # The data volume is disk-backed. The container's default temp directory is a tmpfs.
    try:
        with tempfile.TemporaryFile(dir=Path(DATABASE).parent) as staged:
            remaining = size
            while remaining:
                chunk = reader.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise ApiError(400, "上传文件不完整")
                staged.write(chunk)
                remaining -= len(chunk)
            staged.seek(0)
            yield staged
    except OSError as error:
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            raise ApiError(507, "工作台暂存空间不足，请联系管理员") from error
        raise


class ProjectSpace:
    # Cache routes, never permissions. Opening a cached folder verifies each
    # ancestor again so moving an item cannot keep an old breadcrumb/ACL alive.
    _folder_hints = OrderedDict()
    _file_hints = OrderedDict()
    _hint_lock = threading.Lock()

    def __init__(self, cloud, space_id, root_id):
        self._cloud = cloud
        self.space_id = space_id
        self.root_id = root_id
        self._root_path = "/dav/spaces/" + quote(root_id, safe="") + "/"
        self._file_locations = {}
        self.approved = None

    def _remember(self, crumbs):
        key=(self.space_id,self.root_id,crumbs[-1][0])
        with self._hint_lock:
            self._folder_hints[key]=crumbs
            self._folder_hints.move_to_end(key)
            if len(self._folder_hints)>2048:
                self._folder_hints.popitem(last=False)

    @staticmethod
    def _relative(crumbs):
        return "/".join(name for _, name in crumbs)

    def _entries(self, crumbs):
        if not crumbs:
            return self._root_entries()
        folder_id, name = crumbs[-1]
        return self._listed_folder(self._relative(crumbs), folder_id, name)

    def _listed_folder(self, relative, folder_id, name):
        items = space_sync._dav(self._cloud, self.root_id, relative, 1)
        if not any(e["self"] and e["dir"] and e["id"] == folder_id and e["name"] == name for e in items):
            raise ApiError(404, "目录已移动或已移除，请刷新")
        return items

    def _root_entries(self):
        entries = space_sync._dav(self._cloud, self.root_id, "", 1)
        root_ids = {self.root_id}
        if self.root_id == self.space_id and "$" in self.root_id:
            root_ids.add(self.root_id + "!" + self.root_id.rsplit("$", 1)[1])
        if not any(e["dir"] and e["self"] and e["id"] in root_ids for e in entries):
            raise ApiError(503, "云盘返回了不同的项目根目录")
        return entries

    def _children(self, crumbs, entries, publishing=None):
        folders, files = [], []
        for e in entries:
            if e["self"] or not e.get("directChild", True) or not valid_name(e["name"]):
                continue
            if self.approved is not None:
                # 已复审的交付包只有生成的安全文件名，不继承旧目录或未经核对的换版。
                if e["dir"] or crumbs or ((e["id"],e["etag"],e["name"]) not in self.approved
                                          and (e["id"],e["name"])!=publishing):
                    continue
            if e["dir"]:
                child = crumbs + ((e["id"], e["name"]),)
                folders.append(child)
            elif e["etag"]:
                file = {k:e[k] for k in ("id","name","etag","size")}
                if crumbs:
                    file.update(parentId=crumbs[-1][0],path=self._relative(crumbs)+"/"+e["name"])
                self._file_locations[e["id"]] = crumbs
                key=(self.space_id,self.root_id,e["id"])
                with self._hint_lock:
                    self._file_hints[key]=crumbs
                    self._file_hints.move_to_end(key)
                    if len(self._file_hints)>4096:
                        self._file_hints.popitem(last=False)
                files.append(file)
        return folders, files

    def _walk(self, start=()):
        pending = [start]
        visited = {self.root_id, self.space_id}
        while pending:
            crumbs = pending.pop()
            try:
                entries = self._entries(crumbs)
            except (ApiError,business.BusinessError) as exc:
                if crumbs and exc.status in (403,404):
                    continue
                raise
            folders,files = self._children(crumbs,entries)
            yield crumbs,folders,files
            for child in reversed(folders):
                folder_id=child[-1][0]
                if folder_id not in visited:
                    visited.add(folder_id)
                    pending.append(child)

    def subtree(self, folder):
        """Resolve a folder ID and enumerate descendants, including nested uploads."""
        start = self._folder(folder)[0] if folder != "root" else ()
        crumbs = [{"id": "root", "name": "项目资料"}] + [dict(id=i,name=n) for i,n in start]
        return crumbs, [item for _,_,files in self._walk(start) for item in files]

    def list_files(self):
        return [f for _,_,files in self._walk() for f in files]

    def find_files(self, file_ids):
        """Resolve a set of IDs under the project root in one traversal."""
        remaining = set(file_ids)
        for _, _, files in self._walk():
            for item in files:
                if item["id"] in remaining:
                    remaining.remove(item["id"])
                    yield item
            if not remaining:
                break

    def find_files_at(self,file_ids,hints):
        """Imported paths are hints. Re-read actual parent and child identities under this root."""
        remaining=set(file_ids)
        folders={}
        for fid,parent,path in (() if self.approved is not None else hints):
            parts=path.split("/")
            if fid in remaining and len(parts)>=2 and all(valid_name(name) for name in parts):
                folders.setdefault(("/".join(parts[:-1]),parent),set()).add(fid)
        def list_parent(item):
            (relative,parent),ids=item
            try:
                rows=self._listed_folder(relative,parent,relative.rsplit("/",1)[-1])
            except (ApiError,business.BusinessError) as exc:
                if exc.status in (403,404,409):
                    return []
                raise
            return [dict(id=r["id"],name=r["name"],etag=r["etag"],size=r["size"],parentId=parent,path=relative+"/"+r["name"])
                    for r in rows if not r["self"] and r.get("directChild",True) and not r["dir"] and
                    r["id"] in ids and r["etag"] and valid_name(r["name"])]
        if folders:
            with ThreadPoolExecutor(max_workers=min(4,len(folders))) as pool:
                for matches in pool.map(list_parent,folders.items()):
                    for meta in matches:
                        if meta["id"] in remaining:
                            remaining.remove(meta["id"])
                            yield meta
        if remaining:
            yield from self.find_files(remaining)

    def _folder(self, folder_id):
        if folder_id == "root":
            return (), self._root_entries()
        if self.approved is not None:
            raise ApiError(404,"受保护的项目资料仅开放复审目录。")
        key=(self.space_id,self.root_id,folder_id)
        with self._hint_lock:
            known=self._folder_hints.get(key)
        if known:
            try:
                for i,(child_id,name) in enumerate(known):
                    parent=self._entries(known[:i])
                    if not any(e["dir"] and not e["self"] and e.get("directChild",True) and
                               e["id"]==child_id and e["name"]==name for e in parent):
                        break
                else:
                    return known,self._entries(known)
            except (ApiError,business.BusinessError) as exc:
                if exc.status not in (403,404): raise
        for _, folders, _ in self._walk():
            for child in folders:
                if child[-1][0] == folder_id:
                    self._remember(child)
                    return child,self._entries(child)
        raise ApiError(404,"当前项目中没有此目录")

    def list_folder(self,folder_id="root"):
        crumbs,entries=self._folder(folder_id)
        folders,files=self._children(crumbs,entries)
        for child in folders:
            self._remember(child)
        return {"folders":[dict(id=c[-1][0],name=c[-1][1]) for c in folders],
                "files":files,"breadcrumbs":[{"id":"root","name":"项目资料"}] +
                [dict(id=i,name=n) for i,n in crumbs]}

    def metadata(self, file_id):
        known=self._file_locations.get(file_id)
        if known is None:
            with self._hint_lock:
                known=self._file_hints.get((self.space_id,self.root_id,file_id))
        if known is not None:
            try:
                _,files=self._children(known,self._entries(known))
                for item in files:
                    if item["id"] == file_id: return item
            except (ApiError,business.BusinessError) as exc:
                if exc.status not in (403,404): raise
        for _,_,files in self._walk():
            for item in files:
                if item["id"] == file_id: return item
        raise ApiError(404, "当前项目目录中没有此文件")

    def _path(self, name, crumbs=()):
        if not valid_name(name) or not all(valid_name(n) for _,n in crumbs):
            raise ApiError(400, "请提供有效的单个文件名")
        return self._root_path + "/".join([quote(n,safe="") for _,n in crumbs]+[quote(name,safe="")])

    def mkdir(self,folder_id,name,exist_ok=False):
        if self.approved is not None:
            raise ApiError(403,"受保护项目不接收原始目录。")
        crumbs,entries=self._folder(folder_id)
        path=self._path(name,crumbs)
        def lookup(rows):
            return next((e for e in rows if not e["self"] and e.get("directChild",True) and e["name"]==name),None)
        existing=lookup(entries)
        if existing:
            if exist_ok and existing["dir"]:
                return dict(id=existing["id"],name=name,created=False)
            raise ApiError(409,"此目录已有同名文件或文件夹")
        try:
            with self._cloud.response("MKCOL",path,accepted=(201,405)) as res:
                created=res.status==201
        except ApiError as exc:
            if exc.status not in (409,502,503): raise
            existing=lookup(self._entries(crumbs))
            if existing and exist_ok and existing["dir"]:
                return dict(id=existing["id"],name=name,created=False)
            if existing: raise ApiError(409,"此目录已有同名文件或文件夹") from None
            raise
        existing=lookup(self._entries(crumbs))
        if not existing or not existing["dir"]:
            raise ApiError(409 if existing or not created else 502,"未能确认云盘目录，请刷新")
        if not created and not exist_ok:
            raise ApiError(409,"此目录已有同名文件夹")
        return dict(id=existing["id"],name=name,created=created)

    @contextmanager
    def _open(self, meta, etag, first_byte=False):
        if self.approved is not None and (meta.get("parentId") or
                (meta["id"],meta["etag"],meta["name"]) not in self.approved):
            raise ApiError(404,"资料不存在或未通过复审。")
        if not same_version(meta["etag"], etag):
            raise ApiError(409, "原件已更新，请刷新资料列表")
        headers = {"If-Match": meta["etag"]}
        if first_byte:
            headers["Range"] = "bytes=0-0"
        accepted = (200, 206) if first_byte else (200,)
        path = meta.get("path",meta["name"]).split("/")
        if path[-1] != meta["name"] or not all(valid_name(part) for part in path):
            raise ApiError(409,"文件路径已变化，请刷新")
        endpoint = self._root_path + "/".join(quote(part,safe="") for part in path)
        with self._cloud.response("GET", endpoint, headers=headers, accepted=accepted) as res:
            if not same_version(res.getheader("ETag"), meta["etag"]):
                raise ApiError(409, "无法确认原件版本，请刷新资料列表")
            actual_id=res.getheader("OC-FileId")
            if space_sync._id(actual_id) and actual_id!=meta["id"]:
                raise ApiError(409,"原件已被替换，请刷新资料列表")
            yield res

    @contextmanager
    def download(self, file_id, etag, first_byte=False):
        with self._open(self.metadata(file_id), etag, first_byte) as res:
            yield res

    def check_read(self, file_id):
        return self.check_listed(self.metadata(file_id))

    def check_listed(self, meta):
        """Verify access to a member of the current root listing without listing it again."""
        with self._open(meta, meta["etag"], bool(meta["size"])) as res:
            res.read(1)
        return meta

    def _publish(self, stage, name, created_id, size, crumbs=()):
        target_path=self._path(name,crumbs)
        source_path = target_path.rsplit("/",1)[0]+"/"+stage
        headers = {"Destination": "https://localhost:19200" + target_path, "Overwrite":"F"}
        def move():
            with self._cloud.response("MOVE",source_path,headers=headers,accepted=(201,)) as res:
                return res.getheader("ETag")
        try:
            return move()
        except ApiError as error:
            if error.status not in (502,503) or not created_id:
                raise
            # A lost response can mean either a committed MOVE or a surviving staging file.
            # Verify the stable ID before acknowledging success or retrying the create-only MOVE.
            entries = {e["name"]:e for e in self._entries(crumbs) if not e["self"] and e.get("directChild",True)}
            final = entries.get(name)
            if final:
                if final["dir"] or final["id"] != created_id:
                    raise ApiError(409,"同名资料已存在，请更换文件名") from None
                if final["size"] == size and final["etag"]:
                    return final["etag"]
                raise
            staged = entries.get(stage)
            if not staged or staged["dir"] or staged["id"] != created_id or staged["size"] != size or not staged["etag"]:
                raise
            headers["If-Match"] = staged["etag"]
            return move()

    def upload(self, name, body, size, folder_id="root", *, approval=None):
        if self.approved is not None:
            if folder_id!="root" or not approval or approval["version"]!=_digest(body) or size!=approval["size"]:
                raise ApiError(403,"受保护项目仅接受已复审副本。")
            body.seek(0)
        crumbs,entries=self._folder(folder_id)
        target_path=self._path(name,crumbs)
        if any(not e["self"] and e.get("directChild",True) and e["name"]==name for e in entries):
            raise ApiError(409, "同名资料已存在，请更换文件名")
        # This OpenCloud ignores If-None-Match on PUT. MOVE Overwrite:F is atomic.
        stage = ".workbench-upload-" + secrets.token_hex(24) + ".tmp"
        stage_path = target_path.rsplit("/",1)[0]+"/"+stage
        try:
            with self._cloud.response("PUT", stage_path, body,
                                      {"Content-Type": "application/octet-stream", "Content-Length": str(size)},
                                      accepted=(201,)) as res:
                created_id = res.getheader("OC-FileId")
            if crumbs:
                self._entries(crumbs)
            moved_etag = self._publish(stage,name,created_id,size,crumbs)
        except ApiError as exc:
            # Conditional DELETE is ignored by this server. Leave an uncertain staging
            # file hidden from users/ingestion for the operator to inspect by its random name.
            logging.warning("未确认云盘暂存文件已转交，请核查 %s (%d)", stage, exc.status)
            if exc.status == 409:
                raise ApiError(409, "同名资料已存在，请更换文件名") from None
            raise
        _,files=self._children(crumbs,self._entries(crumbs),publishing=(created_id,name))
        for f in files:
            if (f["name"] == name and f["size"] == size and f["id"] == created_id
                    and (not moved_etag or same_version(f["etag"], moved_etag))):
                return f
        raise ApiError(502, "已提交上传，但未能确认原件版本，请刷新资料列表")


def _listing(db,user,project,cloud,folder,only_id=None):
    actor=business.session(db,user)
    tree=None
    if only_id:
        require_reference(db,user,project,only_id)
        files=[cloud.metadata(only_id)]
    elif folder is None:
        files=cloud.list_files()
    else:
        folders.require_known(actor,folder,folders.policies(db,project))
        tree=cloud.list_folder(folder)
        files=tree["files"]
        # A file can be shared without disclosing the internal or other client's folder containing it.
        if folder==folders.ROOT and actor["role"]=="client":
            files=cloud.list_files()
    copy_files = files
    if not only_id and folder==folders.ROOT and actor["role"]!="client":
        nested = {r[0] for r in db.execute("SELECT file FROM managed_reading_copies WHERE project=?",(project,))}
        nested.difference_update(f["id"] for f in files)
        if nested:
            copy_files = [*files, *cloud.find_files(nested)]
    with business._transaction(db):
        access=business.require_file_access(db,user,project)
        actor=business.session(db,user)
        directories=folders.policies(db,project)
        policies={r["file"]:r for r in db.execute("SELECT * FROM managed_file_access WHERE project=?",(project,))}
        archives={} if actor["role"]=="client" else {
            (r["file"],r["etag"]):file_classification.state(r)
            for r in db.execute("SELECT * FROM file_archive WHERE project=?",(project,))}
        import case_catalog
        case_files=case_catalog.scope_files(db,project)
        describe=material_intake.processing(db,project) if case_files is not None else None
        visible=[]
        copies={r["file"]:r["id"] for r in db.execute(
            "SELECT file,id FROM managed_reading_copies WHERE project=?", (project,))} if actor["role"]!="client" else {}
        for meta in files:
            row=policies.get(meta["id"])
            if not _visible(actor,row):
                continue
            file=_file_info(meta,row)
            if meta["id"] in copies:
                file["readingCopy"]=copies[meta["id"]]
            if case_files is not None:
                file["caseSource"]=meta["id"] in case_files
            archive=archives.get((meta["id"],meta["etag"]))
            if archive:
                file["archive"]=archive
            if describe and file.get("caseSource"):
                if actor["role"]!="client":
                    file["processing"]=describe(file,archive)
                elif row and row["visibility"]=="submission" and row["submitterId"]==actor["id"]:
                    # 外部交件人只能看到自己这份交件的状态，不能读取分类或调查内容。
                    status=db.execute("""SELECT manual,category,suggestion FROM file_archive
                        WHERE project=? AND file=? AND etag=?""",(project,file["id"],file["etag"])).fetchone()
                    filing=None if not status else {"status":"classified" if status["category"] else
                        "pending" if not status["manual"] and json.loads(status["suggestion"]).get("pending") else "review"}
                    file["processing"]=describe(file,filing)
            location=folders.file_location(meta,actor,directories,file["name"])
            if tree and folder==folders.ROOT and actor["role"]=="client" and location.get("parentId"):
                continue
            visible.append(dict(file,**location,canAttachToTask=access["canUpload"] and can_attach(actor,row)))
        result={"managed":True,"files":visible,"actorId":actor["id"],"canUpload":access["canUpload"],
                "canUploadInternal":access["canUpload"] and actor["role"]!="client",
                "canManageVisibility":access["access"]=="manager" and not access["archived"]}
        if material_intake.protected(db,project):
            result["protectedIntake"]=True
        if not only_id and (folder is None or folder==folders.ROOT):
            result["readingCopies"]=case_redact.listing(db, project, copy_files,
                result["canManageVisibility"] and actor["role"]!="client")
        if folder is None and not only_id and actor["role"]!="client":
            result["archiveGroups"]=[dict(code=g["code"],name=g["name"],
                 children=[dict(code=c["code"],name=c["name"]) for c in g["children"]])
                 for g in file_classification.TAXONOMY["groups"]]
            result["canIndex"]=not access["archived"] and access["access"] in ("manager","editor")
            if case_files is not None and not access["archived"]:
                result["archiveProgress"]={"pending":sum(1 for f in visible if f["id"] in case_files
                    and f.get("archive",{}).get("status","pending")=="pending")}
        if tree:
            folders.check_chain(actor,tree["breadcrumbs"],directories)
            result.update(folderId=folder,canCreateFolder=access["canUpload"] and not result.get("protectedIntake"),
                breadcrumbs=[folders.entry(m,directories) for m in tree["breadcrumbs"]],
                folders=[folders.entry(m,directories) for m in tree["folders"]
                    if actor["role"]!="client" or (m["id"] in directories and directories[m["id"]]["owner"]==actor["id"]
                        and directories[m["id"]]["parent"]==folder)])
        return result


def handle(handler, operation, url, db, user):
    from managed_workflow import project_cloud
    expected = {"projectId"}
    file_operations={"managed-source","managed-visibility","managed-preview","managed-page","managed-redact","managed-archive-index","managed-retry"}
    if operation in file_operations:
        expected.update(("id", "etag"))
    if operation in ("managed-copy","managed-unshare","managed-redact","managed-archive-index"):
        expected.add("expectedActorId")
    if operation in ("managed-copy","managed-unshare"):
        expected.add("copy")
    if operation=="managed-copy":
        expected.add("mode")
    if operation == "managed-page":
        expected.add("page")
    if operation == "managed-visibility":
        expected.update(("visibility", "previous"))
    if operation=="managed-retry":
        expected.update(("step","expectedActorId"))
    if operation=="managed-preflight":
        expected.add("expectedActorId")
    if operation in ("managed-upload","managed-folder"):
        expected.add("name")
    if operation=="managed-folder":
        expected.update(("folderId","expectedActorId"))
    params = parse_qs(url.query, keep_blank_values=True)
    if "expectedActorId" in params:
        expected.add("expectedActorId")
    if operation == "managed-upload" and "visibility" in params:
        expected.add("visibility")
    if operation in ("managed-files","managed-upload") and "folderId" in params:
        expected.add("folderId")
    if operation=="managed-files" and "fileId" in params and "folderId" not in params:
        expected.add("fileId")
    if operation=="managed-folder" and "existOk" in params:
        expected.add("existOk")
    if operation=="managed-upload" and "requestId" in params:
        expected.add("requestId")
    if set(params) != expected or any(len(v) != 1 or not v[0] for v in params.values()):
        raise ApiError(400, "项目资料请求参数无效")
    data = {key: values[0] for key, values in params.items()}
    folder=data.get("folderId")
    if folder is not None and not space_sync._id(folder):
        raise ApiError(400,"文件夹编号无效")
    if "requestId" in data and not re.fullmatch(r"[A-Za-z0-9_-]{8,100}",data["requestId"]):
        raise ApiError(400,"上传请求编号无效")
    if "expectedActorId" in data and data["expectedActorId"] != user["id"]:
        raise ApiError(409, "当前登录账号已变化，请刷新资料列表")
    access = business.require_file_access(db, user, data["projectId"], upload=operation in ("managed-upload","managed-folder","managed-preflight"))
    project = access["id"]
    proof=handler.headers.get("X-Workbench-Review")
    approval=None
    protected=material_intake.protected(db,project)
    if operation=="managed-folder" and protected:
        raise ApiError(403,"受保护项目不接收原始目录。")
    if operation in ("managed-upload","managed-preflight") and (protected or proof or operation=="managed-preflight"):
        if not protected:
            raise ApiError(403,"请将脱敏包提交到签发时指定的受保护项目。")
        actor=business.session(db,user)
        scope=_upload_scope(actor,data.get("visibility"))
        approval=material_intake.verify(proof,project,user["id"],scope)
        safe_name="脱敏副本-"+approval["request"]+".pdf"
        if operation=="managed-preflight":
            if handler.headers.get("Transfer-Encoding") or handler.headers.get("Content-Length","0")!="0":
                raise ApiError(400,"预检不接收文件正文。")
            return handler.write_json(200,{"actorId":user["id"],"requestId":approval["request"],
                                           "name":safe_name,"sha256":approval["sha256"],"visibility":scope})
        if (folder not in (None,"root") or data.get("requestId")!=approval["request"]
                or data.get("name")!=safe_name or data.get("expectedActorId")!=actor["id"]):
            raise ApiError(403,"请选择复审通过的当前项目副本包。")
    if operation == "managed-visibility" and (access["access"] != "manager" or access["archived"]):
        raise ApiError(403, "需由可编辑项目的负责人调整可见范围")
    if operation in file_operations:
        _, file_id = key_values({"projectId": project, "fileId": data["id"]})
        require_reference(db, user, project, file_id)
    cloud = project_cloud(db, project, None)
    if cloud is None:
        if operation != "managed-files":
            raise ApiError(404, "当前项目未启用工作台云盘接口")
        return handler.write_json(200, {"managed": False})
    if operation == "managed-files":
        if "fileId" in data:
            key_values({"projectId":project,"fileId":data["fileId"]})
        return handler.write_json(200,_listing(db,user,project,cloud,folder,data.get("fileId")))
    if operation in ("managed-copy","managed-unshare"):
        if operation=="managed-copy" and data["mode"] not in ("preview","download"):
            raise ApiError(400,"副本操作无效")
        return case_redact.access_copy(handler,db,user,project,cloud,data["copy"],data.get("mode","revoke"))
    if operation=="managed-folder":
        if (not valid_name(data["name"]) or data.get("existOk","0") not in ("0","1") or
                handler.headers.get("Transfer-Encoding") or handler.headers.get("Content-Length","0")!="0"):
            raise ApiError(400,"文件夹名称或请求无效")
        with business._transaction(db,True):
            business.require_file_access(db,user,project,upload=True)
            result=folders.make(db,cloud,project,business.session(db,user),folder,data["name"],
                                data.get("existOk")=="1",folders.policies(db,project))
        return handler.write_json(201 if result["created"] else 200,result)
    if operation == "managed-upload":
        _upload_scope(business.session(db,user), data.get("visibility"))
        if not valid_name(data["name"]):
            raise ApiError(400, "请提供有效的单个文件名")
        if handler.headers.get("Content-Type", "").lower() != "application/octet-stream":
            raise ApiError(415, "请通过工作台上传文件原文")
        length = handler.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,12}", length) or handler.headers.get("Transfer-Encoding"):
            raise ApiError(400, "上传文件长度无效")
        size = int(length)
        if size > UPLOAD_LIMIT_MIB * 1024 * 1024:
            raise ApiError(413, f"单份资料不能超过 {UPLOAD_LIMIT_MIB} MiB")
        with _upload_body(handler.rfile, size) as body:
            if approval:
                routes=material_intake.unpack(body,approval)
                size=approval["size"]
            filing=file_classification.classify_stream(data["name"],body,size)
            body.seek(0)
            request_id=data.get("requestId")
            parent=folder or folders.ROOT
            if request_id:
                digest=_digest(body)
                body.seek(0)
            with business._transaction(db, True):
                business.require_file_access(db, user, project, upload=True)
                actor = business.session(db,user)
                scope = _upload_scope(actor, data.get("visibility"))
                if approval:
                    material_intake.verify(proof,project,actor["id"],scope)
                submission = scope == "submission"
                if parent!=folders.ROOT:
                    rows=folders.policies(db,project)
                    folders.require_known(actor,parent,rows)
                    folders.check_chain(actor,cloud.list_folder(parent)["breadcrumbs"],rows)
                if request_id:
                    request_key=(project,actor["id"],request_id)
                    fingerprint=json.dumps([parent,data["name"],scope,size,digest],ensure_ascii=False)
                    replay=db.execute("""SELECT fingerprint,file,etag FROM managed_upload_requests
                        WHERE project=? AND actor=? AND request=?""",request_key).fetchone()
                    if replay:
                        if replay["fingerprint"]!=fingerprint:
                            raise ApiError(409,"此上传请求已用于其他内容")
                        require_reference(db,user,project,replay["file"])
                        saved=cloud.metadata(replay["file"])
                        if not same_version(saved["etag"],replay["etag"]) or saved.get("parentId",folders.ROOT)!=parent:
                            raise ApiError(409,"原件位置或版本已变化，请刷新资料列表")
                        policy=_policy(db,project,replay["file"])
                        stored=dict(_file_info(saved,policy),canAttachToTask=can_attach(actor,policy))
                        return handler.write_json(200,{"file":stored,"actorId":actor["id"]})
                name=data["name"]
                if submission:
                    token=folders.private_token(db,"upload",*request_key) if request_id else None
                    name=_submission_name(name,token)
                elif request_id:
                    # 同名材料可能由不同的律师分别提交。保留原显示名，不覆盖其他来源。
                    import case_catalog
                    if case_catalog.enabled(db,project) and db.execute("""SELECT 1 FROM managed_upload_requests
                        WHERE project=? AND actor<>? AND json_extract(fingerprint,'$[0]')=?
                        AND json_extract(fingerprint,'$[1]')=? AND json_extract(fingerprint,'$[2]')<>'submission'
                        LIMIT 1""",(project,actor["id"],parent,name)).fetchone():
                        name=_submission_name(name,folders.private_token(db,"upload",*request_key))
                business.append_audit(db,user,"cloud.upload.request",project,"",data["name"])
                if approval:
                    file=cloud.upload(name,body,size,approval=approval)
                    db.execute("INSERT INTO intake_approved VALUES(?,?,?,?,?,?,?)",
                               (project,file["id"],file["etag"],name,digest,approval["review"],routes))
                else:
                    file=cloud.upload(name,body,size,parent) if parent!=folders.ROOT else cloud.upload(name,body,size)
                db.execute("""INSERT INTO managed_file_access(project,file,visibility,uploadedBy,uploadedAt,submitterId,displayName)
                              VALUES (?,?,?,?,?,?,?)""", (project,file["id"],scope,actor["name"],business._now(),
                                  actor["id"] if submission else None,data["name"] if submission or name!=data["name"] else None))
                db.execute("""INSERT INTO project_files(project,file,bound_etag) VALUES (?,?,?)
                              ON CONFLICT(project,file) DO UPDATE SET bound_etag=excluded.bound_etag""",
                           (project,file["id"],file["etag"]))
                db.execute("INSERT OR IGNORE INTO manual_sources(project,file) VALUES (?,?)", (project,file["id"]))
                import case_catalog
                file_classification.put_initial(db,project,file["id"],file["etag"],filing,
                                                queue=case_catalog.enabled(db,project))
                business.append_audit(db, user, "cloud.upload", project, file["id"], f'{data["name"]} · 版本 {file["etag"]}')
                if request_id:
                    db.execute("INSERT INTO managed_upload_requests VALUES(?,?,?,?,?,?)",
                               (*request_key,fingerprint,file["id"],file["etag"]))
                file = dict(_file_info(file, _policy(db, project, file["id"])), canAttachToTask=True)
                db.execute("UPDATE sync_bindings SET nextAt=0 WHERE projectId=? AND spaceId=? AND state='idle'",
                           (project, cloud.space_id))
        from asset_agent import wake
        wake()
        return handler.write_json(201, {"file":file,"actorId":user["id"]})
    meta = dict(display_metadata(db,project,file_id,cloud.metadata(file_id)), id=file_id)
    if not same_version(meta["etag"], data["etag"]):
        raise ApiError(409, "原件已更新，请刷新资料列表")
    if operation=="managed-redact":
        return case_redact.generate(handler,db,user,project,cloud,meta)
    if operation=="managed-archive-index":
        return _index_original(handler,db,user,project,cloud,meta)
    if operation=="managed-retry":
        if handler.headers.get("Transfer-Encoding") or handler.headers.get("Content-Length","0")!="0":
            raise ApiError(400,"重试请求应为空")
        material_intake.retry(db,user,project,meta,data["step"])
        return handler.write_json(202,{"actorId":user["id"],"queued":True})
    if operation == "managed-preview":
        import case_catalog
        if not case_catalog.enabled(db,project):
            return _preview(handler, db, user, project, cloud, meta)
        key=project,file_id,meta["etag"]
        with business._transaction(db,True):
            token=material_intake.lease(db,key,"preview")
        state="failed"
        try:
            result=_preview(handler,db,user,project,cloud,meta)
            state="ready"
            return result
        finally:
            with business._transaction(db,True):
                material_intake.finish(db,key,"preview",token,state)
    if operation == "managed-page":
        import review_anchor
        if not re.fullmatch(r"[1-9][0-9]{0,4}|100000", data["page"]) or Path(meta["name"]).suffix.lower() != ".pdf":
            raise ApiError(400, "请指定有效的 PDF 页码")
        if not _preview_slots.acquire(blocking=False):
            raise ApiError(503, "原页预览正忙，请稍后重试")
        try:
            result = review_anchor.version_page(cloud, meta, int(data["page"]), render=True)
            with business._transaction(db, True):
                business.require_file_access(db, user, project)
                require_reference(db, user, project, file_id)
                business.append_audit(db, user, "cloud.preview", project, file_id, f'原页 {data["page"]} · 版本 {meta["etag"]}')
            return handler.write_json(200, dict(result, actorId=user["id"], etag=meta["etag"]))
        finally:
            _preview_slots.release()
    if operation == "managed-visibility":
        if handler.headers.get("Transfer-Encoding") or handler.headers.get("Content-Length", "0") != "0":
            raise ApiError(400, "权限请求正文应为空")
        scope = data["visibility"]
        with business._transaction(db, True):
            access = business.require_file_access(db, user, project)
            if access["access"] != "manager" or access["archived"]:
                raise ApiError(403, "需由可编辑项目的负责人调整可见范围")
            row = _policy(db,project,file_id)
            current = row["visibility"] if row else "internal"
            if current != data["previous"]:
                raise ApiError(409, "文件权限已变化，请刷新后重试")
            if scope not in {"internal","shared","submission"} or (scope == "submission" and not (row and row["submitterId"])):
                raise ApiError(400, "此文件不支持所选范围")
            if scope != current:
                if row:
                    db.execute("UPDATE managed_file_access SET visibility=? WHERE project=? AND file=?", (scope,project,file_id))
                else:
                    db.execute("INSERT INTO managed_file_access(project,file,visibility) VALUES (?,?,?)", (project,file_id,scope))
                business.append_audit(db, user, "cloud.visibility", project, file_id, f'{meta["name"]} · {current} → {scope}')
            result = dict(_file_info(meta,_policy(db,project,file_id)), canAttachToTask=True)
        return handler.write_json(200, {"file":result})
    with cloud.download(file_id, meta["etag"]) as res:
        with business._transaction(db, True):
            business.require_file_access(db, user, project)
            require_reference(db, user, project, file_id)
            business.append_audit(db, user, "cloud.download", project, file_id, f'{meta["name"]} · 版本 {meta["etag"]}')
        name = case_redact.display_text(meta["name"]) if getattr(handler,"_case_output",False) is True else meta["name"]
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name, safe=""))
        handler.send_header("Cache-Control", "private, no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        if res.getheader("Content-Length", "").isdigit():
            handler.send_header("Content-Length", res.getheader("Content-Length"))
        handler.end_headers()
        handler._source_started = True
        while chunk := res.read(65536):
            handler.wfile.write(chunk)
