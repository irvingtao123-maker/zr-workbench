"""项目内部工作记录及其可见的任务依据。普通工作不会创建工时或申报事件。"""
import json
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asset_alerts
import business as biz
import case_catalog
import case_nodes
import claim_progress
import claim_steps
import managed_space
from case_redact import mask_aliases
from server import ApiError, same_version

ZONE = ZoneInfo("Asia/Shanghai")
BASE = {"projectId", "expectedActorId"}
FIELDS = {"day", "description", "outcome", "blocker", "nextStep", "collaborators",
          "task", "file", "etag", "product", "stepId", "timeId"}


def init(db):
    import project_reports
    db.execute("""CREATE TABLE IF NOT EXISTS project_work_versions (
        id TEXT NOT NULL, version INTEGER NOT NULL, project TEXT NOT NULL REFERENCES biz_projects(id),
        actor TEXT NOT NULL REFERENCES biz_users(id), actorName TEXT NOT NULL,
        day TEXT NOT NULL, createdAt TEXT NOT NULL, changedAt TEXT NOT NULL, body TEXT NOT NULL,
        requestId TEXT NOT NULL, fingerprint TEXT NOT NULL,
        PRIMARY KEY(id,version), UNIQUE(project,actor,requestId))""")
    db.execute("CREATE INDEX IF NOT EXISTS work_by_day ON project_work_versions(project,day,changedAt)")
    project_reports.init(db)


def _members(db, pid, actor):
    return {uid: {"id": uid, "name": m["name"]} for uid, m in case_nodes._members(db, pid, actor).items()
            if m["canReview"]}


def _request_id(data):
    try:
        return str(UUID(biz._string(data.get("requestId"), "请求编号", 40, True)))
    except ValueError:
        raise biz.BusinessError(400, "请求编号无效") from None


def _work_evidence(body, files):
    if not body.get("file"):
        return []
    f = files.get(body["file"])
    if not f or not same_version(f["etag"], body.get("etag")):
        return None
    return [dict(fileId=body["file"], etag=f["etag"], name=f["name"], location="")]


def _visible(body, files, tasks):
    return (not body["task"] or body["task"] in tasks) and _work_evidence(body, files) is not None


def _write(db, pid, actor, data, files, tasks):
    biz._check_keys(data, BASE | FIELDS | {"action", "requestId", "id", "version"})
    key = _request_id(data)
    uid = actor["id"]
    fingerprint = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    replay = db.execute("""SELECT id,version,fingerprint FROM project_work_versions
                           WHERE project=? AND actor=? AND requestId=?""", (pid, uid, key)).fetchone()
    if replay:
        if replay["fingerprint"] != fingerprint:
            raise biz.BusinessError(409, "请求编号已用于其他内容")
        return {"id": replay["id"], "version": replay["version"]}

    now = biz._now()
    body = {}
    previous = None
    if "id" in data:
        rid = biz._string(data["id"], "工作记录", 80, True)
        previous = db.execute("""SELECT * FROM project_work_versions WHERE id=? AND project=? AND actor=?
                                 ORDER BY version DESC LIMIT 1""", (rid, pid, uid)).fetchone()
        if not previous or not _visible(json.loads(previous["body"]), files, tasks):
            raise biz.BusinessError(404, "没有可更正的工作记录")
        biz._check_version(data, previous["version"])
        body = json.loads(previous["body"])
    else:
        if "version" in data:
            raise biz.BusinessError(400, "新增工作请勿指定版本")
        rid = str(uuid4())
    body.update({k: data[k] for k in FIELDS if k in data})
    day = biz._date(body.get("day", ""))
    if not day or day > datetime.now(ZONE).date().isoformat():
        raise biz.BusinessError(400, "请选择今天或过去的工作日期")
    body["day"] = day
    for field, label, limit in (("description", "工作内容", 2000), ("outcome", "成果", 1000),
                                ("blocker", "阻碍", 1000), ("nextStep", "下一步", 1000), ("product", "产品", 300)):
        body[field] = mask_aliases(biz._string(body.get(field, ""), label, limit, field == "description"))
    for field in ("task", "file", "etag", "timeId", "stepId"):
        body[field] = biz._string(body.get(field, ""), "关联标识", 512)

    people = body.get("collaborators", [])
    if not isinstance(people, list) or len(people) > 100 or any(not isinstance(i, str) for i in people):
        raise biz.BusinessError(400, "协作人列表无效")
    members = _members(db, pid, actor)
    if any(i == uid or i not in members for i in people):
        raise biz.BusinessError(400, "请选择本人以外的项目办理成员")
    body["collaborators"] = list(dict.fromkeys(people))
    body["collaboratorNames"] = [members[i]["name"] for i in body["collaborators"]]
    if body["stepId"] and body["stepId"] not in claim_steps.BY_STEP:
        raise biz.BusinessError(400, "程序步骤不存在")
    if body["timeId"] and not db.execute("""SELECT 1 FROM project_time
             WHERE project=? AND actor=? AND day=? AND id=?""", (pid, uid, day, body["timeId"])).fetchone():
        raise biz.BusinessError(400, "仅可关联本人在本项目同日登记的工时")
    if bool(body["file"]) != bool(body["etag"]) or not _visible(body, files, tasks):
        raise biz.BusinessError(409, "关联待办或资料不可见、版本已变化，请刷新重选")
    version = previous["version"] + 1 if previous else 1
    created = previous["createdAt"] if previous else now
    author = previous["actorName"] if previous else actor["name"]
    db.execute("""INSERT INTO project_work_versions
        (id,version,project,actor,actorName,day,createdAt,changedAt,body,requestId,fingerprint)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (rid, version, pid, uid, author, day, created, now,
                                            json.dumps(body, ensure_ascii=False), key, fingerprint))
    biz._audit(db, actor, "work.correct" if previous else "work.create", pid, rid, f"{day} · 第 {version} 版")
    return {"id": rid, "version": version}


def _record(row, files, tasks):
    body = json.loads(row["body"])
    if not _visible(body, files, tasks):
        return None
    return {**body, **{k: row[k] for k in ("id", "version", "actor", "actorName", "createdAt", "changedAt")},
            "evidence": _work_evidence(body, files)}


def records(db, pid, files, tasks, start, end, member="", task="", state=""):
    # Always choose the current version before date and visibility filtering.
    rows = db.execute("""SELECT * FROM project_work_versions w WHERE project=? AND day BETWEEN ? AND ?
            AND NOT EXISTS(SELECT 1 FROM project_work_versions n WHERE n.id=w.id AND n.version>w.version)
            ORDER BY day DESC,changedAt DESC,id""", (pid, start, end))
    for row in rows:
        item = _record(row, files, tasks)
        if not item or (member and member != item["actor"] and member not in item["collaborators"]):
            continue
        if task and item["task"] != task:
            continue
        if state and tasks.get(item["task"], {}).get("state") != state:
            continue
        yield item


def _adopted_progress_refs(db, pid):
    sources = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_drafts'").fetchone():
        for row in db.execute("""SELECT d.adopted,d.file,d.etag FROM ai_drafts d JOIN biz_entries b
            ON b.id=d.adopted AND b.projectId=d.project WHERE d.project=? AND b.deleted=0
            AND b.type IN ('event','followup') AND b.date<>'' ORDER BY d.file,d.etag""", (pid,)):
            sources.setdefault(row["adopted"], []).append(dict(fileId=row["file"], etag=row["etag"]))
    return sources


def progress(db, pid, files, tasks, scope):
    """按原始编号读取项目进展。任务流转已有 case_history，不能再把 task-log 当成一次进展。"""
    result = []
    by_event, by_node = {}, {}
    for task in tasks.values():
        by_node.setdefault(task["node"], []).append(task["id"])
        if task["eventId"]:
            by_event.setdefault(task["eventId"], []).append(task["id"])
    # 旧事件仅保留署名。按审计日志找回提交人，不能用可重名的姓名反推成员编号。
    actors = {row["entityId"]: row for row in db.execute("""
        SELECT entityId,actorId,actorName FROM biz_audit WHERE projectId=?
        AND action IN ('claim_progress.event','entry.create','entry.update') ORDER BY id""", (pid,))}
    for row in db.execute("SELECT * FROM active_claim_events WHERE project=?", (pid,)):
        evidence = _evidence(json.loads(row["evidence"]), files)
        if evidence is None:
            continue
        rid = row["id"]
        result.append(dict(id=rid, day=row["date"], at=row["changedAt"], revision=row["revision"],
                           actor=actors[rid]["actorId"] if rid in actors else "", actorName=row["actorName"],
                           title=row["title"], note=row["note"], source=row["source"], kind=row["kind"],
                           evidence=evidence, taskIds=by_event.get(rid, [])))
    for row in db.execute("""SELECT u.*,n.title FROM case_updates u JOIN active_case_nodes n
                            ON n.id=u.node WHERE n.project=?""", (pid,)):
        linked = by_node.get(row["node"])
        if not linked:
            continue
        day = datetime.fromisoformat(row["at"].replace("Z", "+00:00")).astimezone(ZONE).date().isoformat()
        result.append(dict(id="node-log-"+str(row["id"]), day=day, at=row["at"],
                           actor=row["actorId"], actorName=row["actorName"], title=row["title"],
                           note=row["note"], source="派工进展", kind="办理", evidence=[], taskIds=linked))
    # 原台账手工登记的外部事项与跟进记录也出现在项目跟进页。只取当前项目、仍可见的记录。
    old = db.execute("""SELECT * FROM biz_entries WHERE projectId=? AND deleted=0
                        AND type IN ('event','followup') AND date<>''""", (pid,)).fetchall()
    if old:
        active = case_catalog.scope_entries(db, pid, scope) if scope is not None else None
        sources = _adopted_progress_refs(db, pid)
        for row in old:
            rid = row["id"]
            if active is not None and rid not in active:
                continue
            evidence = _evidence(sources.get(rid, []), files)
            if evidence is None:
                continue
            result.append(dict(id="register-"+rid, day=row["date"], at=row["updatedAt"], revision=row["version"],
                               actor=actors[rid]["actorId"] if rid in actors else "",
                               actorName=actors[rid]["actorName"] if rid in actors else "",
                               title=row["title"], note=row["notes"], source=row["source"],
                               kind="外部" if row["type"]=="event" else "办理", evidence=evidence, taskIds=[]))
    return sorted(result, key=lambda e: (e["day"], e["at"], e["id"]), reverse=True)


def page(items, data):
    from project_journal import _offset
    offset = _offset(data.get("offset", 0), "起始位置", 999999999)
    limit = _offset(data.get("limit", 100), "每页笔数", 500)
    if not limit:
        raise biz.BusinessError(400, "每页笔数须大于零")
    result, total = [], 0
    for total, item in enumerate(items, 1):
        if offset < total <= offset + limit:
            result.append(item)
    return dict(items=result, total=total, nextOffset=offset+limit if total > offset+limit else None)


def _list(db, project, actor, data, files, tasks, updates):
    biz._check_keys(data, BASE | {"view", "member", "from", "to", "task", "state", "limit", "offset"})
    pid = project["id"]
    start = biz._date(data.get("from", "")) or "0001-01-01"
    end = biz._date(data.get("to", "")) or "9999-12-31"
    if end < start:
        raise biz.BusinessError(400, "结束日期不能早于开始日期")
    member = biz._string(data.get("member", ""), "成员编号", 200)
    task = biz._string(data.get("task", ""), "任务编号", 80)
    state = biz._choice(data.get("state", ""), {"", "pending", "returned", "submitted", "done"}, "状态")
    result = page(records(db, pid, files, tasks, start, end, member, task, state), data)
    result["progress"] = [e for e in updates if start <= e["day"] <= end and (not member or member == e["actor"])
                          and (not (task or state) or any(
                              (not task or i == task) and (not state or tasks[i]["state"] == state)
                              for i in e["taskIds"]))]
    for item in result["items"]:
        history = db.execute("""SELECT * FROM project_work_versions
            WHERE project=? AND id=? AND version<? ORDER BY version DESC""", (pid, item["id"], item["version"]))
        item["history"] = [old for row in history if (old := _record(row, files, tasks))]
    return dict(**result, members=list(_members(db, pid, actor).values()), tasks=list(tasks.values()),
                canWrite=case_nodes._manage(project), canReview=project["access"] == "manager" and not project["archived"])


def _file_ids(db, pid, data):
    """只核对实际引用的文件。独立登记不依赖网络及云盘状态。"""
    ids = set()
    if data.get("action") == "work":
        if data.get("file"):
            ids.add(biz._string(data["file"], "资料", 512, True))
        if not data.get("task") and not data.get("id"):
            return ids
    else:
        ids.update(row["fileId"] for row in asset_alerts.jobs(db,pid))
        ids.update(r[0] for r in db.execute("""SELECT json_extract(e.value,'$.fileId')
            FROM active_claim_events c,json_each(c.evidence) e WHERE c.project=?""", (pid,)))
        ids.update(r["fileId"] for refs in _adopted_progress_refs(db, pid).values() for r in refs)
    for row in db.execute("""SELECT DISTINCT json_extract(body,'$.file') FROM project_work_versions
            WHERE project=? AND json_extract(body,'$.file')<>''
            UNION SELECT f.file FROM case_file_notes f JOIN case_note_tasks l ON l.note=f.id WHERE f.project=?
            UNION SELECT h.file FROM case_history h JOIN case_actions t ON t.id=h.task
                JOIN active_case_nodes n ON n.id=t.node WHERE n.project=? AND h.file IS NOT NULL
            UNION SELECT json_extract(e.value,'$.fileId') FROM claim_progress_tasks c
                JOIN case_actions t ON t.id=c.task JOIN active_case_nodes n ON n.id=t.node, json_each(c.evidence) e
                WHERE n.project=?""", (pid, pid, pid, pid)):
        ids.add(row[0])
    if data.get("view") == "report" or data.get("action") == "export-report":
        for row in db.execute("SELECT refs FROM project_work_reports WHERE project=?", (pid,)):
            ids.update(ref["fileId"] for ref in json.loads(row[0]))
    return ids


def _check_files(db, pid, data, *, ids=None):
    from managed_workflow import project_cloud
    if not managed_space.managed_project(db, pid):
        return {}, False
    if ids is None:
        ids = _file_ids(db, pid, data)
    if not ids:
        return {}, False
    try:
        cloud = project_cloud(db, pid, None)
        if not cloud:
            return {}, True
        rows = case_catalog.find_current_files(db, pid, cloud, ids) if case_catalog.enabled(db, pid) else cloud.find_files(ids)
        checked = {}
        for f in rows:
            if not f.get("etag") or f["id"] not in ids:
                continue
            try:
                if hasattr(type(cloud), "check_listed"):
                    current = cloud.check_listed(f)
                    if not current or not same_version(current["etag"],f["etag"]):
                        continue
                checked[f["id"]] = f
            except (ApiError, biz.BusinessError) as denied:
                if denied.status not in (403,404,409):
                    raise
        return checked, False
    except (ApiError, biz.BusinessError):
        return {}, True


def _evidence(refs, files):
    result = []
    for ref in refs:
        meta = files.get(ref["fileId"])
        if not meta or not same_version(meta["etag"], ref["etag"]):
            return None
        item = dict(fileId=ref["fileId"], etag=ref["etag"], name=meta["name"], location=ref.get("location", ""))
        if item not in result:
            result.append(item)
    return result


def _tasks(db, pid, actor, files, scope):
    leads, hidden = asset_alerts.research_tasks(db,pid), asset_alerts.hidden_tasks(db,pid)
    recent = None
    if scope is not None:
        recent = {r[0] for r in db.execute("""SELECT entityId FROM biz_audit WHERE projectId=:p AND action='node.create'
              AND id>(SELECT MIN(id) FROM biz_audit WHERE projectId=:p
                      AND action IN ('case.import.original','case.import.complete'))""", {"p": pid})}
    rows = db.execute("""SELECT t.*,u.name AS assigneeName,coalesce(v.name,'') AS reviewerName,
              c.stage, c.stepId, c.note, c.evidence, c.eventId, f.file AS origin, f.etag AS originEtag,
              f.location, f.note AS originNote, l.dueBasis AS originBasis
              FROM case_actions t JOIN active_case_nodes n ON n.id=t.node JOIN biz_users u ON u.id=t.assigneeId
              LEFT JOIN biz_users v ON v.id=t.reviewerId LEFT JOIN claim_progress_tasks c ON c.task=t.id
              LEFT JOIN case_note_tasks l ON l.task=t.id LEFT JOIN case_file_notes f ON f.id=l.note AND f.project=n.project
              WHERE n.project=? ORDER BY t.dueDate,t.id""", (pid,))
    tasks = {}
    for row in rows:
        if row["id"] in hidden:
            continue
        if recent is not None and not row["origin"] and row["stage"] is None and row["node"] not in recent:
            continue
        refs = json.loads(row["evidence"] or "[]")
        if row["origin"]:
            refs.append(dict(fileId=row["origin"], etag=row["originEtag"], location=row["location"]))
        if row["file"]:
            refs.append(dict(fileId=row["file"], etag=row["etag"]))
        evidence = _evidence(refs, files)
        if evidence is None:
            continue
        task = {k: row[k] for k in ("id", "title", "version", "node", "kind", "state", "assigneeId",
                                    "assigneeName", "reviewerId", "reviewerName", "dueDate")}
        task.update(note=row["note"] or row["originNote"] or "", evidence=evidence, events=[],
                    dueBasis=row["dueBasis"] or row["originBasis"] or "", stage=row["stage"] or "",
                    stepId=row["stepId"] or "", eventId=row["eventId"] or "", lead=row["id"] in leads)
        task["gaps"] = claim_progress.task_gaps(task)
        tasks[task["id"]] = task
    for row in case_nodes._history(db, pid, actor):
        task = tasks.get(row["task"])
        if not task:
            continue
        evidence = _evidence([dict(fileId=row["file"], etag=row["etag"])], files) if row["file"] else task["evidence"]
        if evidence is not None:
            task["events"].append(dict(**claim_progress.task_event(row), title=task["title"], evidence=evidence))
    return tasks


def _authorize(db, principal, data, write):
    actor = biz._active(biz._user(db, principal["id"]))
    project = biz._project(db, actor, data.get("projectId"), write)
    if actor["role"] == "client":
        raise biz.BusinessError(403, "工作记录及内部汇报仅限项目团队")
    if write and data.get("action") in ("approve-report", "export-report"):
        biz._project_manager(project)
    return actor, project


def visible_files(db, pid, actor, live, scope):
    return {fid: managed_space.display_metadata(db, pid, fid, {"name": "关联资料", **meta}) for fid, meta in live.items()
            if (scope is None or fid in scope) and managed_space.can_reference(db, actor, pid, fid)}


def dispatch(db, principal, method, data):
    import project_reports
    write = method == "POST"
    mode = (biz._choice(data.get("action"), {"work", "approve-report", "export-report"}, "操作") if write
            else biz._choice(data.get("view"), {"work", "report"}, "视图"))
    principal_actor, project = _authorize(db, principal, data, write)
    pid = project["id"]
    live, unavailable = _check_files(db, pid, data)
    if mode != "work":
        fund_catalog, fund_error = project_reports.fund_catalog(db,pid,principal_actor)
        unavailable = unavailable or fund_error
    with biz._transaction(db, write):
        actor, project = _authorize(db, principal, data, write)
        scope = case_catalog.scope_files(db, pid)
        files = visible_files(db, pid, actor, live, scope)
        if write and mode == "work":
            if unavailable and (data.get("task") or data.get("file")):
                raise biz.BusinessError(503, "无法核实关联资料，请稍后重试")
            tasks = _tasks(db, pid, actor, files, scope) if data.get("task") or data.get("id") else {}
            return _write(db, pid, actor, data, files, tasks)
        tasks = _tasks(db, pid, actor, files, scope)
        updates = progress(db, pid, files, tasks, scope)
        # 关联只从有权查看的进展指向可见任务，不在任务中暴露失权事件编号。
        for task in tasks.values():
            task.pop("eventId")
        alerts = asset_alerts.events(db,pid,files,tasks) if case_nodes._manage(project) else []
        if mode == "work":
            result = _list(db, project, actor, data, files, tasks, updates)
            result["alerts"] = [a for a in alerts if not a["superseded"] or a["taskId"]]
        else:
            result = project_reports.dispatch(db, project, actor, mode, data, files, tasks, unavailable, alerts, fund_catalog, updates)
        return dict(result, sourceUnavailable=unavailable)
