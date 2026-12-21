"""项目核查范围与逐项凭证。人工界定分母，按当前可核对的凭证计入已核。"""
import json
import unicodedata
from uuid import uuid4

import business as biz
import case_catalog
import case_nodes
import managed_space
from case_redact import mask_aliases
from server import ApiError, same_version

TRACKS = {"product", "claim", "asset", "delivery"}
ACTIONS = {
    "scope-add": {"track", "batch", "code", "title", "next"},
    "scope-submit": {"id", "version", "evidence", "note", "next"},
    "scope-confirm": {"id", "version", "note"},
    "scope-return": {"id", "version", "note", "next"},
    "scope-withdraw": {"id", "version", "note"},
}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS project_scope_items(
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES claim_progress_projects(project),
        track TEXT NOT NULL, batch TEXT NOT NULL, batchKey TEXT NOT NULL, code TEXT NOT NULL,
        codeKey TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL
          CHECK(status IN ('pending','submitted','confirmed','returned','withdrawn')),
        version INTEGER NOT NULL, note TEXT NOT NULL, next TEXT NOT NULL,
        recorderId TEXT REFERENCES biz_users(id), recorderName TEXT NOT NULL, evidence TEXT NOT NULL)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS project_scope_unique
        ON project_scope_items(project,track,batchKey,codeKey) WHERE status!='withdrawn'""")
    db.execute("""CREATE INDEX IF NOT EXISTS project_scope_project ON project_scope_items(project)""")
    db.execute("""CREATE TABLE IF NOT EXISTS project_scope_history(
        item TEXT NOT NULL REFERENCES project_scope_items(id), version INTEGER NOT NULL,
        action TEXT NOT NULL, actor TEXT NOT NULL REFERENCES biz_users(id), actorName TEXT NOT NULL,
        at TEXT NOT NULL, note TEXT NOT NULL, next TEXT NOT NULL, evidence TEXT NOT NULL,
        PRIMARY KEY(item,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS project_scope_tasks(
        task TEXT NOT NULL REFERENCES claim_progress_tasks(task),
        item TEXT NOT NULL REFERENCES project_scope_items(id),
        position INTEGER NOT NULL, PRIMARY KEY(task,item))""")


def link_task(db, pid, task, selected, reused):
    """在待办写事务内更新关联。省略字段时由调用方保留关联，显式空列表表示解除。"""
    if not isinstance(selected, list):
        raise biz.BusinessError(400, "请提交核查对象编号列表")
    keys = list(dict.fromkeys(biz._string(k, "核查对象编号", 100, True) for k in selected))
    active = {r[0] for r in db.execute(
        "SELECT id FROM project_scope_items WHERE project=? AND status!='withdrawn'", (pid,))}
    if not set(keys).issubset(active):
        raise biz.BusinessError(409, "核查对象已移出或不属于当前项目，请刷新后重新选择")
    if reused:
        before = {r[0] for r in db.execute(
            "SELECT item FROM project_scope_tasks WHERE task=?", (task,)) if r[0] in active}
        if set(keys) != before:
            raise biz.BusinessError(409, "该步骤已有待办，调整核查对象请打开原待办修改")
        return
    db.execute("DELETE FROM project_scope_tasks WHERE task=?", (task,))
    db.executemany("INSERT INTO project_scope_tasks(task,item,position) VALUES(?,?,?)",
                   ((task, key, n) for n,key in enumerate(keys)))


def enrich_tasks(db, feed):
    """仅投影当前可见事项和未移出对象。已有工作记录与财产核查的产品名称保留。"""
    if feed["client"]:
        return
    tasks = {t["id"]: t for t in feed["tasks"] + feed.get("reviews", [])}
    for task in tasks.values():
        task["scopeItemIds"] = []
    items = {i["id"]:i for i in feed["progressScope"]["items"] if i["status"] != "withdrawn"}
    if not tasks or not items:
        return
    for tid, key in db.execute("""SELECT l.task,l.item FROM project_scope_tasks l
                JOIN project_scope_items i ON i.id=l.item WHERE i.project=? ORDER BY l.task,l.position""",
                (feed["project"],)):
        if tid not in tasks or key not in items:
            continue
        task, item = tasks[tid], items[key]
        task["scopeItemIds"].append(key)
        if item["track"] == "product" and item["title"] not in task.setdefault("products", []):
            task["products"].append(item["title"])


def file_ids(db, pid):
    rows = db.execute("""SELECT evidence FROM project_scope_items WHERE project=? AND status IN
                         ('submitted','confirmed','returned')""", (pid,))
    return {r["fileId"] for row in rows for r in json.loads(row["evidence"])}


def _eligible_files(db, pid, actor, files=None):
    """只接受当前项目范围内的受管原件，云端校验另在事务外进行。"""
    if files is None:
        import claim_progress
        files = claim_progress._file_index(db, pid)
    scope = case_catalog.scope_files(db, pid)
    bound = db.execute("""SELECT p.file,p.bound_etag,a.displayName FROM project_files p
                          JOIN managed_file_access a ON a.project=p.project AND a.file=p.file
                          WHERE p.project=?""", (pid,))
    restricted = set()
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('intake_approved','discovery_versions')")}
    if "intake_approved" in tables:
        restricted.update(tuple(r) for r in db.execute(
            "SELECT file,etag FROM intake_approved WHERE project=? AND review='masked'", (pid,)))
    if "discovery_versions" in tables:
        import asset_discovery
        restricted.update(tuple(r) for r in db.execute("""SELECT fileId,etag FROM discovery_versions
            WHERE project=? AND format=? AND (state='restricted' OR json_extract(payload,'$.coverage.restricted'))""",
            (pid, asset_discovery.FORMAT)))
    result = {}
    for fid, tag, label in bound:
        if ((scope is not None and fid not in scope) or fid not in files or not tag or
                not same_version(tag, files[fid]["etag"]) or (fid, tag) in restricted or
                not managed_space.can_reference(db, actor, pid, fid)):
            continue
        result[fid] = dict(name=label or files[fid]["name"], etag=tag)
    return result


def _current(refs, files, live):
    return bool(refs) and all(r["fileId"] in files
        and same_version(files[r["fileId"]]["etag"], r["etag"])
        and same_version((live or {}).get(r["fileId"]), r["etag"]) for r in refs)


def snapshot(db, project, actor, files, live, include_files=False):
    pid = project["id"]
    edit = actor["role"] != "client" and case_nodes._manage(project)
    result = dict(canDefine=edit and project["access"] == "manager", canRecord=edit, items=[], unavailable=False)
    if actor["role"] == "client":
        return result
    rows = db.execute("SELECT * FROM project_scope_items WHERE project=? ORDER BY rowid", (pid,)).fetchall()
    if not rows and not (include_files and edit):
        return result
    visible = _eligible_files(db, pid, actor, files)
    if include_files and edit:
        result["files"] = [dict(id=fid, **meta) for fid, meta in visible.items()]
    result["unavailable"] = live is None and any(row["status"] in ("submitted","confirmed") for row in rows)
    logs = {}
    for row in db.execute("""SELECT h.item,h.version,h.action,h.actorName,h.at,h.note,h.next
        FROM project_scope_history h JOIN project_scope_items i ON i.id=h.item
        WHERE i.project=? ORDER BY h.item,h.version DESC""", (pid,)):
        logs.setdefault(row["item"], []).append(dict(row))
    for row in rows:
        item = {k:row[k] for k in ("id","track","batch","code","title","status","version",
                                    "note","next","recorderId","recorderName")}
        item["recorderId"] = item["recorderId"] or ""
        refs = json.loads(row["evidence"])
        current = _current(refs, visible, live)
        if item["status"] in ("submitted", "confirmed") and not current and live is not None:
            item["status"] = "stale"
        item["evidence"] = [dict(r, name=visible[r["fileId"]]["name"]) for r in refs] if current else []
        item["history"] = logs.get(item["id"], [])
        item["canRecord"] = edit and item["status"] in ("pending","returned","stale")
        item["canReview"] = edit and current and item["status"] == "submitted" and actor["id"] != item["recorderId"]
        result["items"].append(item)
    return result


def _text(data, key, label, limit, required=True):
    return mask_aliases(biz._string(data.get(key, ""), label, limit, required))


def _canonical(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _item(db, pid, data):
    key = biz._string(data.get("id"), "核查对象编号", 100, True)
    row = db.execute("SELECT * FROM project_scope_items WHERE project=? AND id=?", (pid, key)).fetchone()
    if not row:
        raise biz.BusinessError(404, "核查对象不存在")
    biz._check_version(data, row["version"])
    if row["status"] == "withdrawn":
        raise biz.BusinessError(409, "该对象已退出核查范围")
    return row


def _authority(db, user, data):
    import claim_progress
    actor, project = claim_progress._context(db, user, data)
    if actor["role"] == "client" or not case_nodes._manage(project):
        raise biz.BusinessError(403, "没有核查登记权限")
    if data["action"] in ("scope-add", "scope-withdraw"):
        biz._project_manager(project)
    return actor, project["id"], claim_progress._request(db, project["id"], actor, data)


def _validate_files(refs, files):
    for r in refs:
        meta = files.get(r["fileId"])
        if not meta:
            raise biz.BusinessError(403, "凭证不在当前项目可核查的原件范围内")
        if not same_version(r["etag"], meta["etag"]):
            raise biz.BusinessError(409, "凭证版本已变化，请重新选择")


def _attachments(data):
    raw = data.get("evidence")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 50:
        raise biz.BusinessError(400, "请关联 1 至 50 份核查凭证")
    refs = []
    for ref in raw:
        if not isinstance(ref, dict):
            raise biz.BusinessError(400, "凭证引用格式无效")
        item = dict(fileId=biz._string(ref.get("fileId"), "凭证编号", 500, True),
                    etag=biz._string(ref.get("etag"), "凭证版本", 500, True),
                    location=_text(ref, "location", "凭证位置", 300))
        if item not in refs:
            refs.append(item)
    return refs


def _add(db, pid, data):
    track = biz._choice(data.get("track"), TRACKS, "核查专项")
    batch = _text(data, "batch", "批次", 80)
    code = _text(data, "code", "对象编号", 80)
    title = _text(data, "title", "核查对象", 160)
    next_step = _text(data, "next", "下一步", 400, False)
    rows = db.execute("""SELECT batch,codeKey FROM project_scope_items
                          WHERE project=? AND track=? AND batchKey=? AND status!='withdrawn'""",
                      (pid, track, _canonical(batch)))
    key = str(uuid4())
    for r in rows:
        if r["codeKey"] == _canonical(code):
            raise biz.BusinessError(409, "该批次已纳入相同编号的核查对象")
        batch = r["batch"]
    db.execute("""INSERT INTO project_scope_items
                  (id,project,track,batch,batchKey,code,codeKey,title,status,version,note,next,
                   recorderId,recorderName,evidence)
                  VALUES (?,?,?,?,?,?,?,?,'pending',1,'',?,NULL,'','[]')""",
               (key, pid, track, batch, _canonical(batch), code, _canonical(code), title, next_step))
    return key, 1


def _change(db, pid, actor, data, refs, live):
    action = data["action"]
    row = _item(db, pid, data)
    note = _text(data, "note", "办理说明", 1500)
    next_step = _text(data, "next", "下一步", 400, False)
    recorder, name, evidence = row["recorderId"], row["recorderName"], row["evidence"]
    if action == "scope-withdraw":
        status = "withdrawn"
    elif action == "scope-submit":
        files = _eligible_files(db, pid, actor)
        _validate_files(refs, files)
        if row["status"] in ("confirmed","submitted") and _current(json.loads(evidence), files, live):
            raise biz.BusinessError(409, "该项已提交或已核，不能直接覆盖")
        status = "submitted"
        recorder, name = actor["id"], actor["name"]
        evidence = json.dumps(refs, ensure_ascii=False)
    else:
        _can_review(row, actor)
        if action == "scope-confirm":
            _validate_files(refs, _eligible_files(db, pid, actor))
        status = "confirmed" if action == "scope-confirm" else "returned"
    db.execute("""UPDATE project_scope_items SET status=?,version=version+1,note=?,next=?,
                  recorderId=?,recorderName=?,evidence=? WHERE id=? AND project=?""",
               (status,note,next_step,recorder,name,evidence,row["id"],pid))
    return row["id"], row["version"] + 1


def _can_review(row, actor):
    if row["status"] != "submitted":
        raise biz.BusinessError(409, "请先补录凭证并提交复核")
    if row["recorderId"] == actor["id"]:
        raise biz.BusinessError(403, "请由补录人以外的项目成员复核")


def _cloud_versions(db, pid, refs, previous):
    """云端逐项核验放在写事务外。只能用已失效或退回的记录重新补证。"""
    import claim_progress
    if not refs:
        return {}
    cloud = claim_progress.project_cloud(db, pid, None)
    if not cloud:
        raise biz.BusinessError(503, "当前无法核对凭证")
    live = {}
    for r in refs:
        fid = r["fileId"]
        if fid not in live:
            live[fid] = cloud.check_read(fid)["etag"]
        if not same_version(live[fid], r["etag"]):
            raise biz.BusinessError(409, "凭证版本已变化，请重新选择")
    for r in previous:
        fid = r["fileId"]
        if fid not in live:
            try:
                live[fid] = cloud.check_read(fid)["etag"]
            except (ApiError, biz.BusinessError) as exc:
                if exc.status != 404:
                    raise
    return live


def dispatch(db, user, data):
    action = data["action"]
    biz._check_keys(data, {"projectId","expectedActorId","requestId","action"} | ACTIONS[action])
    refs, previous = [], []
    with biz._transaction(db):
        actor, pid, (_, _, replay) = _authority(db, user, data)
        if replay is not None:
            return replay
        if action != "scope-add":
            item = _item(db, pid, data)
            if action in ("scope-confirm","scope-return"):
                _can_review(item, actor)
            if action == "scope-confirm":
                refs = json.loads(item["evidence"])
            if action == "scope-submit":
                refs = _attachments(data)
                if item["status"] in ("confirmed","submitted"):
                    previous = json.loads(item["evidence"])
            if refs:
                files = _eligible_files(db, pid, actor)
                _validate_files(refs, files)
                previous = [r for r in previous if r["fileId"] in files]
    live = _cloud_versions(db, pid, refs, previous)
    with biz._transaction(db, True):
        actor, pid, (req, fingerprint, replay) = _authority(db, user, data)
        if replay is not None:
            return replay
        key, version = (_add(db, pid, data) if action == "scope-add"
                        else _change(db, pid, actor, data, refs, live))
        db.execute("""INSERT INTO project_scope_history
                   (item,version,action,actor,actorName,at,note,next,evidence)
                   SELECT id,version,?,?,?,?,note,next,evidence FROM project_scope_items WHERE id=?""",
                   (action, actor["id"], actor["name"], biz._now(), key))
        biz.append_audit(db, actor, "claim_progress."+action, pid, key, "核查对象版本 "+str(version))
        result = dict(id=key, version=version, ok=True)
        db.execute("INSERT INTO claim_progress_requests VALUES(?,?,?,?,?)",
                   (pid,actor["id"],req,fingerprint,json.dumps(result)))
        return result
