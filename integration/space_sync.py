"""Incremental space discovery and ingestion under the binding owner's delegated identity."""

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import PurePosixPath
import re
import sqlite3
import time
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET

import business
from office_ingest import size_limit

Error = business.BusinessError
GRAPH = "/graph/v1.0/me/drives"
GRAPH_BETA = "/graph/v1beta1/me/drives"
META_LIMIT = 16 * 1024 * 1024
FILE_LIMIT = 8 * 1024 * 1024
RESCAN = 60
LEASE = 600
MAX_ATTEMPTS = 3
LEGACY_NO_TEXT = "缺少可核验文字，须 OCR 或补交文字版"
NO_TEXT = "未提取到可核对的正文，请检查原件或提供文字版"
FORMATS = {".pdf", ".xlsx", ".docx", ".txt", ".md", ".csv", ".html", ".htm", ".pptx", ".png", ".jpg", ".jpeg"}
DAV, OC = "{DAV:}", "{http://owncloud.org/ns}"
PROPS = b'<d:propfind xmlns:d="DAV:" xmlns:o="http://owncloud.org/ns"><d:prop><o:fileid/><o:name/><d:resourcetype/><d:getetag/><d:getcontentlength/></d:prop></d:propfind>'
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS sync_bindings(
       id TEXT PRIMARY KEY,projectId TEXT NOT NULL REFERENCES biz_projects(id),spaceId TEXT NOT NULL,
       ownerId TEXT NOT NULL REFERENCES biz_users(id),name TEXT NOT NULL,rootId TEXT NOT NULL,
       enabled INTEGER NOT NULL,useModel INTEGER NOT NULL,state TEXT NOT NULL,error TEXT NOT NULL DEFAULT '',
       epoch INTEGER NOT NULL DEFAULT 0,lastScanAt TEXT NOT NULL DEFAULT '',nextAt REAL NOT NULL DEFAULT 0,
       lease TEXT NOT NULL DEFAULT '',leaseUntil REAL NOT NULL DEFAULT 0,UNIQUE(projectId,spaceId))""",
    """CREATE INDEX IF NOT EXISTS sync_owner ON sync_bindings(ownerId,enabled,nextAt)""",
    """CREATE TABLE IF NOT EXISTS sync_dirs(binding TEXT NOT NULL REFERENCES sync_bindings(id),
       id TEXT NOT NULL,path TEXT NOT NULL,state TEXT NOT NULL,PRIMARY KEY(binding,id))""",
    """CREATE TABLE IF NOT EXISTS sync_files(binding TEXT NOT NULL REFERENCES sync_bindings(id),
       id TEXT NOT NULL,path TEXT NOT NULL,name TEXT NOT NULL,etag TEXT NOT NULL,size INTEGER,
       seen INTEGER NOT NULL,state TEXT NOT NULL,error TEXT NOT NULL DEFAULT '',PRIMARY KEY(binding,id))""",
    """CREATE INDEX IF NOT EXISTS sync_work ON sync_files(binding,seen,state)""",
)


@contextmanager
def _write(db):
    # tick must release its transaction before calling the cloud/model.
    with business._transaction(db, True):
        yield


def init(db):
    from model_permissions import model as current_model
    db.row_factory = sqlite3.Row
    with _write(db):
        for statement in SCHEMA:
            db.execute(statement)
        if "accountingEntity" not in {r[1] for r in db.execute("PRAGMA table_info(sync_bindings)")}:
            db.execute("ALTER TABLE sync_bindings ADD COLUMN accountingEntity TEXT NOT NULL DEFAULT ''")
        if "modelTarget" not in {r[1] for r in db.execute("PRAGMA table_info(sync_bindings)")}:
            # Prior deployments sent only to OpenAI. A provider switch must
            # never transfer that standing authorization to a different API.
            db.execute("ALTER TABLE sync_bindings ADD COLUMN modelTarget TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE sync_bindings SET modelTarget=? WHERE useModel=1",
                       (os.environ.get("OPENAI_MODEL") or "gpt-4.1-mini",))
        db.execute("""UPDATE sync_bindings SET useModel=0,enabled=0,state='paused',
                      error='提取服务已更换，请重新确认空间同步设置',lease='',leaseUntil=0
                      WHERE useModel=1 AND modelTarget<>?""",(current_model(),))
        columns = {r[1] for r in db.execute("PRAGMA table_info(sync_files)")}
        for name in ("attempts", "retryAt"):
            if name not in columns:
                db.execute(f"ALTER TABLE sync_files ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")


def training_scope(project_id, space_id):
    # The deployment operator pins the two verified IDs. Uploaded text and names cannot enable training.
    from managed_workflow import is_training
    return bool(project_id and space_id and project_id == os.environ.get("WORKBENCH_TRAINING_PROJECT")
                and space_id == os.environ.get("WORKBENCH_TRAINING_SPACE")) or is_training(project_id, space_id)


def training_project(db, project_id):
    return any(training_scope(project_id, row[0]) for row in
               db.execute("SELECT spaceId FROM sync_bindings WHERE projectId=?", (project_id,)))


def _id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_!$:.~-]{1,512}", value) and value not in {".", ".."}


def _name(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value.isprintable() and "/" not in value and value not in {".", ".."}


def _read(cloud, method, path, depth=None):
    dav = depth is not None
    headers = {"Depth": str(depth), "Content-Type": "application/xml"} if dav else {}
    with cloud.response(method, path, PROPS if dav else None, headers, accepted=(207,) if dav else (200,)) as res:
        body = res.read(META_LIMIT + 1)
    if len(body) > META_LIMIT:
        raise Error(413, "目录元数据过大，请缩小空间规模")
    return body


def _drives(cloud):
    base = path = GRAPH
    seen, result = set(), {}
    while path:
        if path in seen or len(seen) >= 200:
            raise Error(502, "空间列表分页异常")
        seen.add(path)
        try:
            page = json.loads(_read(cloud, "GET", path))
        except (UnicodeError, ValueError):
            raise Error(502, "空间列表格式异常") from None
        except Exception as exc:
            if path == GRAPH and getattr(exc, "status", None) == 404:
                base = path = GRAPH_BETA
                continue
            raise
        if not isinstance(page, dict) or not isinstance(page.get("value"), list):
            raise Error(502, "空间列表格式异常")
        for drive in page["value"]:
            if not isinstance(drive, dict) or drive.get("driveType") not in ("personal", "project"):
                continue
            root = drive.get("root") or {}
            sid = drive.get("id")
            if not isinstance(root, dict) or "deleted" in root or "deleted" in drive:
                continue
            rid = root.get("id") or sid
            if _id(sid) and _id(rid) and _name(drive.get("name")):
                # OpenCloud Graph's webUrl identifies the private root permalink.
                # Return only the validated ID, never a URL supplied by the drive.
                prefix = "https://localhost:19200/f/"
                web_url = drive.get("webUrl") or root.get("webUrl")
                root_link = web_url in (prefix + rid, prefix + quote(rid, safe=""))
                alias = drive.get("driveAlias")
                slug = unquote(alias[8:]) if isinstance(alias, str) and alias.startswith("project/") else ""
                result[sid] = {"id": sid, "name": drive["name"], "type": drive["driveType"],
                               "rootId": rid, "rootLink": root_link, "slug": slug if _name(slug) else ""}
        path = None
        if page.get("@odata.nextLink"):
            link = urlsplit(page["@odata.nextLink"])
            if ((link.scheme or link.netloc) and (link.scheme, link.netloc) != ("https", "localhost:19200")
                    or link.path.rstrip("/") not in {base, base.removeprefix("/graph")} or link.fragment):
                raise Error(502, "空间列表分页地址无效")
            path = base + ("?" + link.query if link.query else "")
    return result


def options(cloud):
    return [{k: d[k] for k in ("id", "name", "type")} for d in _drives(cloud).values()]


def _dav(cloud, root, path, depth):
    # Only locally constructed paths are requested. DAV hrefs are never followed.
    endpoint = "/dav/spaces/" + quote(root, safe="") + "/" + "/".join(quote(p, safe="") for p in path.split("/") if p)
    raw = _read(cloud, "PROPFIND", endpoint, depth)
    if b"<!" in raw.upper():
        raise Error(502, "目录 XML 含无效声明")
    try:
        tree = ET.fromstring(raw)
    except ET.ParseError:
        raise Error(502, "目录 XML 格式异常") from None
    if tree.tag != DAV + "multistatus":
        raise Error(502, "目录响应格式异常")
    items = []
    for row in tree.findall(DAV + "response"):
        props = {}
        for stat in row.findall(DAV + "propstat"):
            if " 200 " in stat.findtext(DAV + "status", ""):
                props.update({p.tag: p for p in stat.findall(DAV + "prop/*")})
        def field(key):
            return props[key].text if key in props else None
        item_id = field(OC + "fileid")
        resource = props.get(DAV + "resourcetype")
        if not _id(item_id) or resource is None:
            continue
        href = urlsplit(row.findtext(DAV + "href", "")).path.rstrip("/")
        # Compare decoded segments individually. Encoded slashes cannot manufacture
        # a descendant or a directory's identity in a depth-one listing.
        actual = tuple(unquote(part) for part in href.split("/"))
        requested = tuple(unquote(part) for part in endpoint.rstrip("/").split("/"))
        name = field(OC + "name") or actual[-1]
        size = field(DAV + "getcontentlength")
        size = int(size) if size and re.fullmatch(r"[0-9]{1,19}", size) else None
        directory = resource.find(DAV + "collection") is not None
        items.append({"id": item_id, "dir": directory, "name": name,
                      "etag": field(DAV + "getetag") or "", "size": size,
                      "self": actual == requested,
                      "directChild": actual[:-1] == requested and actual[-1] == name})
    return items


def _owner(db, user, pid, write=True):
    project = business.require_project(db, user, pid, write)
    if project["access"] != "manager":
        raise Error(403, "需要项目负责人权限")
    return project


def reserved_space(db, space_id):
    from managed_space import configured_space
    return bool(space_id and (space_id == configured_space() or db.execute(
        "SELECT 1 FROM sync_bindings WHERE spaceId=? AND id LIKE 'managed-%'", (space_id,)).fetchone()))


def _binding(db, bid, uid, pid=None):
    row = db.execute("SELECT * FROM sync_bindings WHERE id=? AND ownerId=?", (bid, uid)).fetchone()
    if not row or (pid is not None and pid != row["projectId"]):
        raise Error(404, "未找到本人的空间绑定")
    return row


def _summary(db, b):
    counts = dict.fromkeys(("pending", "done", "failed", "skipped"), 0)
    for state, n in db.execute("SELECT state,count(*) FROM sync_files WHERE binding=? AND seen=? GROUP BY state",
                               (b["id"], b["epoch"])):
        counts[state] = n
    counts["failed"] += db.execute("SELECT count(*) FROM sync_dirs WHERE binding=? AND state='failed'", (b["id"],)).fetchone()[0]
    info = {k: b[k] for k in ("id", "projectId", "ownerId", "spaceId", "name", "state", "lastScanAt", "error", "accountingEntity")}
    issues = [{"reason": reason, "count": n} for reason, n in db.execute(
        """SELECT CASE error WHEN ? THEN ? ELSE error END AS reason,count(*) FROM sync_files
           WHERE binding=? AND seen=? AND state IN ('failed','skipped')
           GROUP BY reason ORDER BY count(*) DESC,reason""", (LEGACY_NO_TEXT, NO_TEXT, b["id"], b["epoch"]))]
    if info["error"] == LEGACY_NO_TEXT:
        info["error"] = NO_TEXT
    return dict(info, counts=counts, issues=issues, training=training_scope(b["projectId"], b["spaceId"]), enabled=bool(b["enabled"]), useModel=bool(b["useModel"]))


def _start(db, b):
    db.execute("DELETE FROM sync_dirs WHERE binding=?", (b["id"],))
    db.execute("INSERT INTO sync_dirs VALUES (?,?,'','pending')", (b["id"], b["rootId"]))
    db.execute("""UPDATE sync_bindings SET epoch=epoch+1,state='scanning',error='',nextAt=0,
                  lease='',leaseUntil=0 WHERE id=?""", (b["id"],))


def _set_project_account(db, pid, entity):
    # Cash direction has one perspective per project even when its files span multiple drives.
    other = db.execute("SELECT 1 FROM sync_bindings WHERE projectId=? AND accountingEntity<>?", (pid,entity)).fetchone()
    if not other:
        return
    db.execute("""UPDATE sync_files SET state='pending',attempts=0,retryAt=0,error='' WHERE state!='skipped'
                  AND binding IN (SELECT id FROM sync_bindings WHERE projectId=? AND accountingEntity<>?)""",(pid,entity))
    db.execute("""UPDATE sync_bindings SET accountingEntity=?,state=CASE WHEN enabled=1 THEN 'queued' ELSE 'paused' END,
                  nextAt=0,error='',lease='',leaseUntil=0 WHERE projectId=? AND accountingEntity<>?""",(entity,pid,entity))


def dispatch(db, cloud, user, operation, method, data):
    db.row_factory = sqlite3.Row
    pid, uid = data.get("projectId"), user["id"]
    if not isinstance(pid, str) or not pid:
        raise Error(400, "需要项目编号")
    import managed_space
    if (pid == managed_space.configured_project() or db.execute(
            "SELECT 1 FROM sync_bindings WHERE projectId=? AND id LIKE 'managed-%'", (pid,)).fetchone()):
        business.require_project(db, user, pid)
        if operation == "project-space":
            return {"spaces": [], "space": None}
        raise Error(409, "此项目的资料空间由工作台统一管理")
    if method == "POST" and isinstance(data.get("spaceId"), str) and reserved_space(db, data["spaceId"]):
        raise Error(403, "此空间已专用于工作台管理的项目")
    if operation == "project-space" and method == "GET":
        business.require_project(db, user, pid)
        bindings = db.execute("""SELECT spaceId,rootId FROM sync_bindings WHERE projectId=? AND enabled=1
                                 AND state!='revoked' ORDER BY name,spaceId""", (pid,)).fetchall()
        drives = _drives(cloud) if bindings else {}
        slug_counts = Counter(d["slug"] for d in drives.values())
        choices = []
        for binding in bindings:
            drive = drives.get(binding["spaceId"])
            if (drive and drive["type"] == "project" and drive["rootLink"] and drive["rootId"] == binding["rootId"]
                    and drive["slug"] and slug_counts[drive["slug"]] == 1):
                choices.append({k: drive[k] for k in ("name", "rootId", "slug")})
        business.require_project(db, user, pid)
        return {"spaces": choices, "space": choices[0] if len(bindings) == len(choices) == 1 else None}
    _owner(db, user, pid, method == "POST")
    if operation == "space-options" and method == "GET":
        return {"spaces": options(cloud)}
    if operation == "space-failures" and method == "GET":
        binding = _binding(db, data.get("id"), uid, pid)
        return _failed_files(db, cloud, user, binding)
    if operation == "space-bindings" and method == "GET":
        return {"bindings": [_summary(db, row) for row in db.execute(
            "SELECT * FROM sync_bindings WHERE projectId=? AND ownerId=? ORDER BY name,id", (pid, uid))]}
    if operation not in {"space-bindings", "space-sync"} or method != "POST":
        raise Error(405, "请求方式不支持")
    bid = data.get("id")
    create = operation == "space-bindings" and "id" not in data
    keys = {"projectId", "spaceId", "useModel","accountingEntity"} if create else (
        {"projectId", "id", "retry", "reanalyze", "fileId"} if operation == "space-sync" else {"projectId", "id", "enabled", "useModel","accountingEntity"})
    if data.keys() - keys or any(type(data[k]) is not bool for k in ("enabled", "useModel", "retry", "reanalyze") if k in data):
        raise Error(400, "绑定参数无效")
    entity = data.get("accountingEntity", "")
    if not isinstance(entity,str) or len(entity)>240 or (entity and not entity.isprintable()):
        raise Error(400, "记账主体应为 240 字以内的单位或个人全称")
    entity = entity.strip()
    if create:
        if not _id(data.get("spaceId")) or "useModel" not in data:
            raise Error(400, "请选择空间并明确模型使用设置")
        drive = _drives(cloud).get(data["spaceId"])
        if not drive:
            raise Error(403, "当前云盘账号无权绑定此空间")
        root = _dav(cloud, drive["rootId"], "", 0)
        if not any(x["dir"] and (x["id"] == drive["rootId"] or x["self"]) for x in root):
            raise Error(403, "无法读取空间根目录")
    elif not _id(bid):
        raise Error(400, "绑定编号无效")
    with _write(db):
        _owner(db, user, pid)
        if create:
            old = db.execute("SELECT * FROM sync_bindings WHERE projectId=? AND spaceId=?", (pid, drive["id"])).fetchone()
            if old and old["ownerId"] != uid:
                raise Error(409, "此空间已有项目绑定")
            if old:
                return {"binding": _summary(db, old)}
            account = db.execute("SELECT accountingEntity FROM sync_bindings WHERE projectId=? AND accountingEntity<>'' LIMIT 1",(pid,)).fetchone()
            if account and entity and account[0] != entity:
                raise Error(409, "本项目已有记账主体，关联新空间将沿用该主体；需要修改时请在空间设置统一更新")
            entity = account[0] if account else entity
            _set_project_account(db,pid,entity)
            bid = uuid4().hex
            from model_permissions import model as current_model
            db.execute("""INSERT INTO sync_bindings(id,projectId,spaceId,ownerId,name,rootId,enabled,useModel,state,accountingEntity,modelTarget)
                          VALUES (?,?,?,?,?,?,1,?,'queued',?,?)""", (bid, pid, drive["id"], uid, drive["name"], drive["rootId"], data["useModel"], entity,
                                                                    current_model() if data["useModel"] else ""))
            business.append_audit(db, user, "space.bind", pid, bid, drive["name"])
        else:
            b = _binding(db, bid, uid, pid)
            if operation == "space-sync":
                if not b["enabled"]:
                    raise Error(409, "请先启用绑定")
                file_id = data.get("fileId")
                if "fileId" in data and (not data.get("reanalyze") or not _id(file_id)):
                    raise Error(400, "单文件重分析需要有效的云盘文件标识")
                if data.get("reanalyze"):
                    updated = db.execute("""UPDATE sync_files SET attempts=0,retryAt=0,state='pending',error=''
                                  WHERE binding=? AND state!='skipped' AND (? IS NULL OR id=?)""", (bid,file_id,file_id))
                    if file_id and not updated.rowcount:
                        raise Error(404, "所选文件不在该空间当前可分析的文件清单内")
                    business.append_audit(db, user, "space.reanalyze", pid, bid, file_id or "整个空间")
                elif data.get("retry"):
                    db.execute("""UPDATE sync_files SET attempts=0,retryAt=0,state='pending',error=''
                                  WHERE binding=? AND state='failed'""", (bid,))
                if data.get("reanalyze") or b["state"] in ("idle", "error", "revoked"):
                    _start(db, b)
            else:
                enabled, model = data.get("enabled", bool(b["enabled"])), data.get("useModel", bool(b["useModel"]))
                entity = entity if "accountingEntity" in data else b["accountingEntity"]
                if entity != b["accountingEntity"]:
                    _set_project_account(db,pid,entity)
                if (enabled, model, entity) != (b["enabled"], b["useModel"], b["accountingEntity"]):
                    from model_permissions import model as current_model
                    target = (current_model() if model else "") if "useModel" in data else b["modelTarget"]
                    db.execute("""UPDATE sync_bindings SET enabled=?,useModel=?,modelTarget=?,accountingEntity=?,state=?,lease='',leaseUntil=0,
                                  nextAt=0,error='' WHERE id=?""", (enabled, model, target, entity, "queued" if enabled else "paused", bid))
                    if model != b["useModel"] or entity != b["accountingEntity"]:
                        db.execute("UPDATE sync_files SET state='pending',attempts=0,retryAt=0 WHERE binding=?", (bid,))
                    business.append_audit(db, user, "space.update", pid, bid, f"启用={enabled}，模型={model}，记账主体={entity}")
        return {"binding": _summary(db, _binding(db, bid, uid))}


def schedule_ids(db, user_id, now=None):
    clock = time.time() if now is None else now
    return [r[0] for r in db.execute("""SELECT id FROM sync_bindings WHERE ownerId=? AND enabled=1
            AND id NOT LIKE 'managed-%' AND nextAt<=? AND leaseUntil<=? ORDER BY nextAt,id""", (user_id, clock, clock))]


def source_current(db, binding_id, file_id, etag):
    if binding_id.startswith("asset-posted:"):
        # Official postings have immutable citations. readable() still checks live cloud etag and ACL.
        return bool(db.execute("""SELECT 1 FROM ai_drafts WHERE binding=? AND file=? AND etag=?
            AND project=? AND adopted IS NOT NULL LIMIT 1""",(binding_id,file_id,etag,binding_id.removeprefix("asset-posted:"))).fetchone())
    if binding_id.startswith("manual-version:"):
        return bool(db.execute("""SELECT 1 FROM manual_sources m JOIN project_files f USING(project,file)
            WHERE m.project=? AND m.file=? AND f.analyzed_etag=?""",
            (binding_id.removeprefix("manual-version:"),file_id,etag)).fetchone())
    return bool(db.execute("""SELECT 1 FROM sync_bindings b JOIN sync_files f ON f.binding=b.id
         JOIN biz_users u ON u.id=b.ownerId
         WHERE b.id=? AND f.id=? AND f.etag=? AND f.seen=b.epoch AND b.enabled=1
         AND u.status='active' AND (u.role='admin' OR (u.role='manager' AND EXISTS (
         SELECT 1 FROM biz_members m WHERE m.projectId=b.projectId AND m.userId=b.ownerId AND m.access='manager')))
         AND b.state NOT IN ('paused','revoked','error','queued') AND f.state='done'""", (binding_id, file_id, etag)).fetchone())


def _seen_dir(db, b, directory, items):
    if not any(x["dir"] and (x["id"] == directory["id"] or (not directory["path"] and x["self"])) for x in items):
        raise Error(404, "目录已移除或替换")
    for item in items:
        name = item["name"]
        if item["id"] == directory["id"] or item["self"] or not _name(name) or name == ".space":
            continue
        if b["id"].startswith("managed-"):
            # The managed connector already walks descendants of its pinned root.
            path = item.get("path", name)
        else:
            path = "/".join(filter(None, (directory["path"], name)))
        if len(path.encode()) > 8192 or path.count("/") > 100:
            raise Error(413, "目录路径超过扫描限制")
        if item["dir"]:
            db.execute("INSERT OR IGNORE INTO sync_dirs VALUES (?,?,?,'pending')", (b["id"], item["id"], path))
            continue
        reason = ""
        if not item["etag"] or len(item["etag"]) > 512:
            reason = "缺少有效文件版本"
        elif item["size"] is not None and item["size"] > size_limit(name):
            reason = f"文件超过 {size_limit(name)//(1024*1024)} MiB"
        elif PurePosixPath(name).suffix.lower() not in FORMATS:
            reason = "不支持的文件格式"
        old = db.execute("SELECT * FROM sync_files WHERE binding=? AND id=?", (b["id"], item["id"])).fetchone()
        state, attempts, retry_at = ("skipped" if reason else "pending"), 0, 0
        if not reason and old and old["etag"] == item["etag"] and old["name"] == name:
            attempts, retry_at = old["attempts"], old["retryAt"]
            if old["state"] == "done":
                state = "done"
            elif old["state"] == "failed" and (retry_at < 0 or retry_at > time.time() or attempts >= MAX_ATTEMPTS):
                state, reason = "failed", old["error"]
        db.execute("""INSERT INTO sync_files(binding,id,path,name,etag,size,seen,state,error,attempts,retryAt) VALUES (?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(binding,id) DO UPDATE SET path=excluded.path,name=excluded.name,size=excluded.size,seen=excluded.seen,
              state=excluded.state,etag=excluded.etag,error=excluded.error,attempts=excluded.attempts,retryAt=excluded.retryAt""",
              (b["id"], item["id"], path, name, item["etag"], item["size"], b["epoch"], state, reason, attempts, retry_at))


def _verify(cloud, b, f):
    if not b["id"].startswith("managed-"):
        rows = _dav(cloud, b["rootId"], f["path"], 0)
        if not any(x["id"] == f["id"] and x["etag"] == f["etag"] and not x["dir"] for x in rows):
            raise Error(409, "文件版本或位置已变化")
    current = cloud.check_read(f["id"])
    if current["etag"].strip('"') != f["etag"].strip('"') or current["name"] != f["name"]:
        raise Error(409, "文件版本或名称已变化")
    if current.get("size") is not None and current["size"] > size_limit(f["name"]):
        raise Error(413, "文件超过该格式大小上限")


def _failed_files(db, cloud, user, binding):
    drive = _drives(cloud).get(binding["spaceId"])
    if not drive or drive["rootId"] != binding["rootId"]:
        raise Error(403, "当前账号不能读取该云盘空间")
    rows = db.execute("""SELECT id,etag,name,path,error FROM sync_files
                         WHERE binding=? AND seen=? AND state='failed' ORDER BY path LIMIT 8""",
                      (binding["id"], binding["epoch"])).fetchall()
    files = []
    for row in rows:
        try:
            _verify(cloud, binding, row)
        except Exception as exc:
            if getattr(exc, "status", None) in (403, 404, 409, 413, 422):
                continue
            raise
        reason = row["error"]
        if reason in (LEGACY_NO_TEXT, NO_TEXT):
            reason = ("图片文字识别（OCR）未取得正文，请提供清晰原图或文字版"
                      if PurePosixPath(row["name"]).suffix.lower() in {".jpg", ".jpeg", ".png"} else NO_TEXT)
        files.append({"path": row["path"], "reason": reason})
    _owner(db, user, binding["projectId"], write=False)
    return {"files": files}


def _reason(exc):
    status = getattr(exc, "status", 500)
    # Messages from parsers or providers may contain input. Return only predefined labels.
    value = str(exc)
    http_code = re.fullmatch(r"(?:OpenAI|DeepSeek) 请求失败（HTTP ([0-9]{3})）。", value)
    if http_code:
        code = int(http_code[1])
        return f"模型服务返回 HTTP {code}", code in (408, 429) or 500 <= code <= 599
    for marker, label in (("疑似凭据", "资料疑似含凭据或私钥，已阻止发送至模型"),
                          ("无文字页，超过", "扫描 PDF 的无文字页数超过单份 OCR 上限，请拆分"),
                          ("OCR 尺寸上限", "图像超过本地 OCR 像素限制，请裁剪或缩小图片"),
                          ("OCR 达到时间上限", "本地 OCR 超时，请裁剪图片或按页拆分"),
                          ("未安装本地 OCR", "处理服务未安装所需 OCR 组件"),
                          ("OCR 文字超过", "单页 OCR 文字超过上限，请拆分图片"),
                          ("静态文字", "未取得静态正文，请提供可复制文字或可识别图片"),
                          ("扫描件", NO_TEXT),
                          ("OCR", "OCR 未能完成或识别出可靠正文，请检查原件"),
                          ("密钥未配置", "模型服务密钥未配置或无效"),
                          ("模型台账草稿格式", "模型返回的草稿格式无效"),
                          ("原文核验", "模型草稿与原文引用核验未通过"),
                          ("无法连接 OpenAI", "模型服务连接失败或超时"),
                          ("无法连接 DeepSeek", "模型服务连接失败或超时"),
                          ("DeepSeek 未返回完整可用", "模型返回的提取结果不完整"),
                          ("加密", "文件可能已加密、损坏或格式不受支持"),
                          ("字符", "文档正文超出可处理的字数或位置数")):
        if marker in value:
            return label, marker in ("模型台账草稿格式", "原文核验", "无法连接 OpenAI", "无法连接 DeepSeek", "DeepSeek 未返回完整可用")
    return {401: "云盘登录已到期", 403: "当前权限不足", 404: "文件或目录已移除",
            409: "文件版本或位置已变化", 413: "文件或目录超出处理限制",
            415: "不支持的文件格式", 422: "无法解析当前资料", 502: "云盘或模型服务请求未完成",
            503: "当前处理服务不可用"}.get(status, "处理失败，请检查服务后重试"), status in (408,429,500,502,503,504)


def tick(db, cloud, user, binding_id, prepare, commit):
    """Claim one directory or one file. prepare runs outside SQLite; commit must not commit its transaction."""
    if db.in_transaction:
        raise RuntimeError("space tick requires a dedicated connection without an open transaction")
    db.row_factory = sqlite3.Row
    uid, now = user["id"], time.time()
    mark = uuid4().hex
    with _write(db):
        b = _binding(db, binding_id, uid)
        try:
            _owner(db, user, b["projectId"])
        except Error as exc:
            if exc.status not in (403, 404):
                raise
            db.execute("""UPDATE sync_bindings SET state='revoked',error='项目权限已变更',
                          nextAt=?,lease='',leaseUntil=0 WHERE id=?""", (now+RESCAN, binding_id))
            return _summary(db, _binding(db, binding_id, uid))
        if not b["enabled"] or b["leaseUntil"] > now or b["nextAt"] > now:
            return _summary(db, b)
        if b["state"] in {"queued", "idle", "error", "revoked"}:
            _start(db, b)
            b = _binding(db, binding_id, uid)
        db.execute("UPDATE sync_bindings SET lease=?,leaseUntil=? WHERE id=?", (mark, now + LEASE, binding_id))
        directory = db.execute("SELECT * FROM sync_dirs WHERE binding=? AND state='pending' ORDER BY rowid LIMIT 1", (binding_id,)).fetchone()
        f = None if directory else db.execute("""SELECT * FROM sync_files WHERE binding=? AND seen=?
                 AND state='pending' ORDER BY rowid LIMIT 1""", (binding_id, b["epoch"])).fetchone()
        if f:
            db.execute("UPDATE sync_files SET attempts=attempts+1 WHERE binding=? AND id=?", (binding_id, f["id"]))
    phase = "space"
    try:
        managed = b["id"].startswith("managed-")
        if managed and (cloud.root_id != b["rootId"] or cloud.space_id != b["spaceId"]):
            raise Error(403, "项目空间已变更")
        if not managed and b["spaceId"] not in _drives(cloud):
            raise Error(403, "当前账号已失去空间权限")
        if directory:
            phase = "directory"
            if managed:
                items = [{"id": b["rootId"], "name": b["name"], "dir": True, "self": True}]
                items.extend(dict(file, dir=False, self=False) for file in cloud.list_files())
            else:
                items = _dav(cloud, b["rootId"], directory["path"], 1)
        elif f:
            phase = "file"
            if f["attempts"] >= MAX_ATTEMPTS:
                raise Error(423, "已达自动重试次数")
            _verify(cloud, b, f)
            source = {"bindingId": binding_id, "projectId": b["projectId"], "spaceId": b["spaceId"],
                      "fileId": f["id"], "name": f["name"], "path": f["path"], "etag": f["etag"],
                      "size": f["size"], "useModel": bool(b["useModel"]), "accountingEntity": b["accountingEntity"],
                      "training": training_scope(b["projectId"], b["spaceId"])}
            if managed:
                from managed_space import display_metadata
                source = display_metadata(db,b["projectId"],f["id"],source)
                source["path"] = str(PurePosixPath(f["path"]).with_name(source["name"]))
            result = prepare(cloud, user, source)
            phase = "space"
            if not managed and b["spaceId"] not in _drives(cloud):
                raise Error(403, "当前账号已失去空间权限")
            phase = "file"
            _verify(cloud, b, f)
        with _write(db):
            current = _binding(db, binding_id, uid)
            if current["lease"] != mark:
                return _summary(db, current)
            work_phase, phase = phase, "project"
            _owner(db, user, b["projectId"])
            phase = work_phase
            if directory:
                _seen_dir(db, b, directory, items)
                db.execute("UPDATE sync_dirs SET state='done' WHERE binding=? AND id=?", (binding_id, directory["id"]))
            elif f:
                commit(db, user, source, result)
                db.execute("UPDATE sync_files SET state='done',error='' WHERE binding=? AND id=?", (binding_id, f["id"]))
            has_dirs = db.execute("SELECT 1 FROM sync_dirs WHERE binding=? AND state='pending' LIMIT 1", (binding_id,)).fetchone()
            has_files = db.execute("SELECT 1 FROM sync_files WHERE binding=? AND seen=? AND state='pending' LIMIT 1",
                                   (binding_id, b["epoch"])).fetchone()
            if not has_dirs and not has_files:
                db.execute("DELETE FROM sync_files WHERE binding=? AND seen<>?", (binding_id, b["epoch"]))
                at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                db.execute("UPDATE sync_bindings SET state='idle',lastScanAt=?,nextAt=? WHERE id=?", (at, time.time()+RESCAN, binding_id))
            else:
                db.execute("UPDATE sync_bindings SET state=? WHERE id=?", ("scanning" if has_dirs else "processing", binding_id))
            db.execute("UPDATE sync_bindings SET lease='',leaseUntil=0 WHERE id=?", (binding_id,))
    except Exception as exc:
        # Do not persist or expose provider messages, file contents, tokens or URLs.
        status = getattr(exc, "status", 500)
        message, transient = _reason(exc)
        with _write(db):
            current = _binding(db, binding_id, uid)
            if current["lease"] == mark:
                scope = phase in ("space", "project") or (phase == "directory" and not directory["path"]) or status == 401
                if scope:
                    state = "revoked" if status in (403, 404) else "error"
                    db.execute("UPDATE sync_bindings SET state=?,nextAt=? WHERE id=?", (state, time.time()+RESCAN, binding_id))
                elif phase == "directory":
                    db.execute("UPDATE sync_dirs SET state='failed' WHERE binding=? AND id=?", (binding_id,directory["id"]))
                elif f:
                    attempts = f["attempts"] + 1
                    retry_at = int(time.time()) + 60 * 5 ** (attempts-1) if transient and attempts < MAX_ATTEMPTS else -1
                    db.execute("UPDATE sync_files SET state='failed',error=?,retryAt=? WHERE binding=? AND id=?",
                               (message,retry_at,binding_id,f["id"]))
                db.execute("UPDATE sync_bindings SET error=?,lease='',leaseUntil=0 WHERE id=?", (message,binding_id))
    return _summary(db, _binding(db, binding_id, uid))
