"""Human-assigned project actions, file reviews and receipts."""
from hashlib import sha256
import json
from uuid import uuid4

import asset_alerts
import business
import managed_space
import review_anchor
from managed_workflow import project_cloud
from server import ApiError, key_values, same_version


def init(db):
    statements = (
        """CREATE TABLE IF NOT EXISTS case_nodes(
           id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
           title TEXT NOT NULL, dueDate TEXT NOT NULL, ownerId TEXT NOT NULL REFERENCES biz_users(id),
           ownerName TEXT NOT NULL, createdAt TEXT NOT NULL, requestId TEXT,
           UNIQUE(project,ownerId,requestId))""",
        """CREATE TABLE IF NOT EXISTS case_actions(
           id TEXT PRIMARY KEY, node TEXT NOT NULL REFERENCES case_nodes(id), title TEXT NOT NULL,
           kind TEXT NOT NULL CHECK(kind IN ('file','action')), dueDate TEXT NOT NULL,
           assigneeId TEXT NOT NULL REFERENCES biz_users(id), state TEXT NOT NULL DEFAULT 'pending'
           CHECK(state IN ('pending','returned','submitted','done')),
           generation INTEGER NOT NULL DEFAULT 1, version INTEGER NOT NULL DEFAULT 1,
           file TEXT, etag TEXT)""",
        """CREATE TABLE IF NOT EXISTS case_history(
           id INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES case_actions(id), generation INTEGER NOT NULL,
           actorId TEXT NOT NULL REFERENCES biz_users(id), actorName TEXT NOT NULL, at TEXT NOT NULL,
           action TEXT NOT NULL, note TEXT NOT NULL, file TEXT, etag TEXT)""",
        """CREATE TABLE IF NOT EXISTS case_updates(
           id INTEGER PRIMARY KEY, node TEXT NOT NULL REFERENCES case_nodes(id),
           actorId TEXT NOT NULL REFERENCES biz_users(id), actorName TEXT NOT NULL,
           at TEXT NOT NULL, note TEXT NOT NULL, requestId TEXT, UNIQUE(node,actorId,requestId))""",
        "CREATE INDEX IF NOT EXISTS case_action_node ON case_actions(node)",
        "CREATE INDEX IF NOT EXISTS case_history_task ON case_history(task,id)",
        """CREATE TABLE IF NOT EXISTS case_file_notes(
           id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
           file TEXT NOT NULL, etag TEXT NOT NULL, location TEXT NOT NULL, note TEXT NOT NULL,
           actorId TEXT NOT NULL REFERENCES biz_users(id), actorName TEXT NOT NULL,
           at TEXT NOT NULL, requestId TEXT NOT NULL, UNIQUE(project,actorId,requestId))""",
        "CREATE INDEX IF NOT EXISTS case_notes_file ON case_file_notes(project,file,at)",
        """CREATE TABLE IF NOT EXISTS case_note_tasks(
           task TEXT PRIMARY KEY REFERENCES case_actions(id), note TEXT NOT NULL REFERENCES case_file_notes(id),
           project TEXT NOT NULL REFERENCES biz_projects(id), actorId TEXT NOT NULL REFERENCES biz_users(id),
           requestId TEXT NOT NULL, requestHash TEXT NOT NULL, UNIQUE(project,actorId,requestId))""",
        "CREATE INDEX IF NOT EXISTS case_tasks_note ON case_note_tasks(note)",
        """CREATE TABLE IF NOT EXISTS case_action_requests(
           project TEXT NOT NULL,actor TEXT NOT NULL,requestId TEXT NOT NULL,
           fingerprint TEXT NOT NULL,PRIMARY KEY(project,actor,requestId))""",
    )
    for statement in statements:
        db.execute(statement)
    # Preserve original records and audit trails while excluding retired import examples.
    db.execute("""CREATE TABLE IF NOT EXISTS case_import_templates(
        node TEXT PRIMARY KEY REFERENCES case_nodes(id), archivedAt TEXT NOT NULL)""")
    db.execute("""CREATE VIEW IF NOT EXISTS active_case_nodes AS
        SELECT n.* FROM case_nodes n
        WHERE NOT EXISTS (SELECT 1 FROM case_import_templates x WHERE x.node=n.id)""")
    if "anchor" not in {row[1] for row in db.execute("PRAGMA table_info(case_file_notes)")}:
        db.execute("ALTER TABLE case_file_notes ADD COLUMN anchor TEXT NOT NULL DEFAULT ''")
    if "dueBasis" not in {row[1] for row in db.execute("PRAGMA table_info(case_note_tasks)")}:
        db.execute("ALTER TABLE case_note_tasks ADD COLUMN dueBasis TEXT NOT NULL DEFAULT ''")
    if "dueBasis" not in {row[1] for row in db.execute("PRAGMA table_info(case_actions)")}:
        db.execute("ALTER TABLE case_actions ADD COLUMN dueBasis TEXT NOT NULL DEFAULT ''")
    if "reviewerId" not in {row[1] for row in db.execute("PRAGMA table_info(case_actions)")}:
        db.execute("ALTER TABLE case_actions ADD COLUMN reviewerId TEXT REFERENCES biz_users(id)")


def _access(db, user, data):
    access = business.require_file_access(db, user, data.get("projectId"))
    if not managed_space.managed_project(db, access["id"]):
        raise ApiError(404, "此项目尚未开通节点办理")
    if "expectedActorId" in data and data["expectedActorId"] != user["id"]:
        raise ApiError(409, "登录账号已变化，请刷新页面")
    return access, business.session(db, user)


def _manage(access):
    return not access["archived"] and access["access"] in ("manager", "editor")


def claim_workspace(db, project):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='claim_progress_projects'").fetchone()
                and db.execute("SELECT 1 FROM claim_progress_projects WHERE project=?", (project,)).fetchone())


def _members(db, project, actor):
    rows = db.execute("""SELECT u.id,u.name,u.role,m.access IN ('editor','manager') AND u.role!='client' AS canReview
                         FROM biz_members m JOIN biz_users u ON u.id=m.userId
                         WHERE m.projectId=? AND m.access IN ('submitter','editor','manager')
                         AND u.status='active' AND (u.role!='client' OR m.access='submitter') ORDER BY u.name,u.id""",
                      (project,))
    result = {row["id"]: dict(row) for row in rows}
    if actor["role"] == "admin":
        result[actor["id"]] = dict({key:actor[key] for key in ("id","name","role")},canReview=True)
    return result


def _assignee(members, data):
    identity = business._string(data.get("assigneeId"), "经办人", 200, True)
    if identity not in members:
        raise ApiError(400, "经办人须是本项目已获办理或交件权限的成员")
    return members[identity]


def _event(db, task, generation, actor, action, note="", file=None, etag=None):
    return db.execute("""INSERT INTO case_history(task,generation,actorId,actorName,at,action,note,file,etag)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
               (task,generation,actor["id"],actor["name"],business._now(),action,note,file,etag)).lastrowid


def _date(data, fallback=""):
    value = business._date(data.get("dueDate") or fallback)
    if not value:
        raise ApiError(400, "请填写截止日期")
    return value


def _request_key(data):
    if "requestId" in data:
        return business._string(data["requestId"], "请求编号", 100, True)
    return None


def _create(db, access, actor, data):
    business._check_keys(data, {"projectId","expectedActorId","action","title","dueDate","tasks","requestId"})
    project = access["id"]
    request = _request_key(data)
    previous = db.execute("SELECT id FROM active_case_nodes WHERE project=? AND ownerId=? AND requestId=?",
                          (project,actor["id"],request)).fetchone()
    if previous:
        return {"ok":True,"nodeId":previous["id"]}
    title = business._string(data.get("title"), "节点名称", 200, True)
    date = business._date(data.get("dueDate",""))
    tasks = data.get("tasks")
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 100:
        raise ApiError(400, "每个节点需有 1 至 100 项动作")
    members = _members(db, project, actor)
    node_id = str(uuid4())
    db.execute("""INSERT INTO case_nodes(id,project,title,dueDate,ownerId,ownerName,createdAt,requestId)
                  VALUES (?,?,?,?,?,?,?,?)""", (node_id,project,title,date,actor["id"],actor["name"],business._now(),request))
    for task in tasks:
        if not isinstance(task, dict):
            raise ApiError(400, "办理动作格式无效")
        business._check_keys(task, {"title","kind","dueDate","dueBasis","assigneeId","reviewerId"})
        assignee = _assignee(members, task)
        kind = business._choice(task.get("kind"), {"action","file"}, "动作类型")
        subject = business._string(task.get("title"), "动作或所需材料", 200, True)
        task_id = str(uuid4())
        due = business._date(task.get("dueDate") or date)
        basis = business._string(task.get("dueBasis",""), "期限出处", 300)
        reviewer = business._string(task.get("reviewerId",""),"复核人",200)
        if reviewer and not members.get(reviewer,{}).get("canReview"):
            raise ApiError(400,"复核人须是本项目有编辑权限的成员")
        db.execute("""INSERT INTO case_actions(id,node,title,kind,dueDate,dueBasis,assigneeId,reviewerId)
                      VALUES (?,?,?,?,?,?,?,?)""", (task_id,node_id,subject,kind,due,basis,assignee["id"],reviewer or None))
        _event(db,task_id,1,actor,"create","指派给"+assignee["name"])
    business.append_audit(db,actor,"node.create",project,node_id,title)
    return {"ok":True,"nodeId":node_id}


def _publish(db, access, actor, data):
    business._check_keys(data, {"projectId","expectedActorId","action","nodeId","note","requestId"})
    node = business._string(data.get("nodeId"), "节点编号", 80, True)
    if not db.execute("SELECT 1 FROM active_case_nodes WHERE project=? AND id=?", (access["id"],node)).fetchone():
        raise ApiError(404, "项目中没有此节点")
    note = business._string(data.get("note"), "进展说明", 2000, True)
    request = _request_key(data)
    updated = db.execute("""INSERT INTO case_updates(node,actorId,actorName,at,note,requestId) VALUES (?,?,?,?,?,?)
                  ON CONFLICT(node,actorId,requestId) DO NOTHING""", (node,actor["id"],actor["name"],business._now(),note,request))
    if updated.rowcount:
        business.append_audit(db,actor,"node.publish",access["id"],node)
    return {"ok":True}


def _check_file(db, actor, project, file, etag, submit):
    key_values({"projectId":project,"fileId":file})
    etag = business._string(etag, "文件版本", 512, True)
    policy = managed_space._policy(db,project,file)
    if not managed_space._visible(actor,policy) or (submit and not managed_space.can_attach(actor,policy)):
        raise ApiError(404, "此材料不可用于该动作")
    meta = project_cloud(db,project,None).check_read(file)
    if not same_version(meta["etag"],etag):
        raise ApiError(409, "文件版本已变化，请重新选择原件后提交")
    return meta["etag"]


def _review_access(db, actor, project, file):
    if actor["role"] == "client" or not managed_space.can_reference(db, actor, project, file):
        raise ApiError(404, "项目中没有可访问的阅卷记录")


def _review_assignees(db, project, actor, file):
    return {uid: person for uid, person in _members(db, project, actor).items()
            if person["role"] != "client" and managed_space.can_reference(db, person, project, file)}


def _review_note(db, project, note_id):
    row = db.execute("SELECT * FROM case_file_notes WHERE id=? AND project=?", (note_id, project)).fetchone()
    if row is None or note_id in asset_alerts.hidden_notes(db,project):
        raise ApiError(404, "项目中没有此阅卷记录")
    return row


def _note_fields(row):
    return {"id": row["id"], "fileId": row["file"], **{k: row[k] for k in
            ("etag", "location", "note", "actorId", "actorName", "at")},
            **({"anchor": json.loads(row["anchor"])} if row["anchor"] else {})}


def _review_list(db, user, data):
    business._check_keys(data, {"projectId", "fileId", "expectedActorId"})
    file = data["fileId"]
    with business._transaction(db):
        access, actor = _access(db, user, data)
        project = access["id"]
        _review_access(db, actor, project, file)
        key_values({"projectId": project, "fileId": file})
    project_cloud(db, project, None).check_read(file)
    with business._transaction(db):
        access, actor = _access(db, user, data)
        _review_access(db, actor, project, file)
        linked = {}
        for row in db.execute("""SELECT l.note,t.id,t.node AS nodeId,t.title,t.state,u.name AS assigneeName
                                 FROM case_file_notes f JOIN case_note_tasks l ON l.note=f.id
                                 JOIN case_actions t ON t.id=l.task JOIN biz_users u ON u.id=t.assigneeId
                                 WHERE f.project=? AND f.file=? ORDER BY t.rowid""", (project,file)):
            linked.setdefault(row["note"], []).append({k:row[k] for k in ("id","nodeId","title","state","assigneeName")})
        hidden = asset_alerts.hidden_notes(db,project)
        notes = [dict(_note_fields(row), tasks=linked.get(row["id"], [])) for row in db.execute(
            "SELECT * FROM case_file_notes WHERE project=? AND file=? ORDER BY at DESC,rowid DESC", (project,file))
            if row["id"] not in hidden]
        manage = _manage(access)
        nodes = [dict(r) for r in db.execute("SELECT id,title FROM active_case_nodes WHERE project=? ORDER BY createdAt,id",
                                             (project,))] if manage else []
        return {"actorId":actor["id"], "canManage":manage, "notes":notes, "nodes":nodes,
                "assignees":list(_review_assignees(db, project, actor, file).values()) if manage else []}


def _review_write(db, user, data):
    op = data["action"]
    fields = {"projectId","expectedActorId","action","requestId"}
    fields.update({"fileId","etag","location","note","anchor"} if op == "add-note" else
                  {"noteId","nodeId","nodeTitle","title","dueDate","assigneeId","dueBasis"})
    business._check_keys(data, fields)
    request = business._string(data.get("requestId"), "请求编号", 100, True)
    with business._transaction(db):
        access, actor = _access(db, user, data)
        project = access["id"]
        if data.get("expectedActorId") != actor["id"]:
            raise ApiError(409, "请刷新当前工作台身份")
        if actor["role"] == "client" or not _manage(access):
            raise ApiError(403, "需要内部项目编辑权限")
        if op == "add-note":
            file = business._string(data.get("fileId"), "文件编号", 512, True)
        else:
            note_id = business._string(data.get("noteId"), "阅卷记录", 80, True)
            file = _review_note(db, project, note_id)["file"]
        _review_access(db, actor, project, file)
        key_values({"projectId":project, "fileId":file})
    cloud = project_cloud(db, project, None)
    meta = dict(cloud.check_read(file), id=file)
    anchor_json = ""
    if op == "add-note" and data.get("anchor") is not None:
        location = business._string(data.get("location"), "原件位置", 200, True)
        anchor = review_anchor.checked(data["anchor"], location)
        anchor_json = json.dumps(anchor, sort_keys=True, separators=(",",":"), ensure_ascii=False)
        if same_version(meta["etag"], data.get("etag", "")):
            name = managed_space.display_metadata(db, project, file, meta)["name"]
            if not managed_space._preview_slots.acquire(blocking=False):
                raise ApiError(503, "原件核验正忙，请稍后重试")
            try:
                import case_catalog
                review_anchor.verify(cloud, meta, name, location, anchor, masked=case_catalog.enabled(db,project))
            finally:
                managed_space._preview_slots.release()
    with business._transaction(db, True):
        access, actor = _access(db, user, data)
        if not _manage(access):
            raise ApiError(403, "需要项目编辑权限")
        _review_access(db, actor, project, file)
        if op == "note-task":
            return _create_note_task(db, project, actor, note_id, file, request, data)
        note = business._string(data.get("note"), "阅卷备注", 4000, True)
        location = business._string(data.get("location", ""), "页码或条款", 200)
        etag = business._string(data.get("etag"), "文件版本", 512, True)
        previous = db.execute("""SELECT * FROM case_file_notes WHERE project=? AND actorId=? AND requestId=?""",
                              (project,actor["id"],request)).fetchone()
        if previous:
            if ((previous["file"],previous["note"],previous["location"],previous["anchor"]) != (file,note,location,anchor_json)
                    or not same_version(previous["etag"],etag)):
                raise ApiError(409, "该请求编号已经用于另一条备注")
            return {"ok": True, "noteId": previous["id"]}
        if not same_version(meta["etag"], etag):
            raise ApiError(409, "文件版本已变化，请重新打开原件核对")
        note_id = str(uuid4())
        db.execute("""INSERT INTO case_file_notes(id,project,file,etag,location,note,actorId,actorName,at,requestId,anchor)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (note_id,project,file,meta["etag"],location,note,
                                                        actor["id"],actor["name"],business._now(),request,anchor_json))
        business.append_audit(db, actor, "review.note", project, note_id, "新增内部阅卷记录")
        return {"ok":True, "noteId":note_id}


def _create_note_task(db, project, actor, note_id, file, request, data):
    subject = business._string(data.get("title"), "待办事项", 200, True)
    date = business._date(data.get("dueDate",""))
    node = business._string("" if data.get("nodeId") is None else data["nodeId"], "项目节点", 80)
    node_title = business._string(data.get("nodeTitle") or "阅卷跟进", "节点名称", 200, True)
    assignee = business._string(data.get("assigneeId"), "经办人", 200, True)
    basis = business._string(data.get("dueBasis", ""), "截止依据", 300)
    identity = [note_id,subject,date,node,node_title,assignee]
    if basis:
        identity.append(basis)
    fingerprint = sha256(json.dumps(identity).encode()).hexdigest()
    previous = db.execute("""SELECT l.task,t.node,l.requestHash FROM case_note_tasks l
                             JOIN case_actions t ON t.id=l.task WHERE l.project=? AND l.actorId=? AND l.requestId=?""",
                          (project,actor["id"],request)).fetchone()
    if previous:
        if previous["requestHash"] != fingerprint:
            raise ApiError(409, "该请求编号已经用于另一项待办")
        return {"ok":True, "taskId":previous["task"], "nodeId":previous["node"]}
    member = _assignee(_review_assignees(db, project, actor, file), data)
    if node:
        if not db.execute("SELECT 1 FROM active_case_nodes WHERE project=? AND id=?", (project,node)).fetchone():
            raise ApiError(404, "项目中没有此节点")
    else:
        node = str(uuid4())
        db.execute("""INSERT INTO case_nodes(id,project,title,dueDate,ownerId,ownerName,createdAt)
                      VALUES(?,?,?,?,?,?,?)""", (node,project,node_title,date,actor["id"],actor["name"],business._now()))
    task = str(uuid4())
    db.execute("INSERT INTO case_actions(id,node,title,kind,dueDate,assigneeId) VALUES(?,?,?,'action',?,?)",
               (task,node,subject,date,member["id"]))
    db.execute("INSERT INTO case_note_tasks(task,note,project,actorId,requestId,requestHash,dueBasis) VALUES(?,?,?,?,?,?,?)",
               (task,note_id,project,actor["id"],request,fingerprint,basis))
    _event(db, task, 1, actor, "create", "指派给"+member["name"])
    business.append_audit(db, actor, "review.task", project, task, "从内部阅卷记录建立待办")
    return {"ok": True, "nodeId": node, "taskId": task}


def _change_task(db, access, actor, op, data):
    fields = {"projectId","expectedActorId","taskId","version","action","requestId"}
    fields.update({"submit":{"note","fileId","etag"}, "return":{"note"}, "confirm":{"note","releasedText"}, "start":set(), "reopen":{"note","releasedText"},
                   "reassign":{"assigneeId","note"}}[op])
    business._check_keys(data, fields)
    task_id = business._string(data.get("taskId"), "动作编号", 80, True)
    project = access["id"]
    task = db.execute("""SELECT t.* FROM case_actions t JOIN active_case_nodes n ON n.id=t.node
                         WHERE t.id=? AND n.project=?""", (task_id,project)).fetchone()
    if not task or task_id in asset_alerts.hidden_tasks(db,project) or (actor["role"]=="client" and task["assigneeId"]!=actor["id"]):
        raise ApiError(404, "当前项目中没有可办理的此项动作")
    source = db.execute("""SELECT f.file FROM case_note_tasks l JOIN case_file_notes f ON f.id=l.note
                           WHERE l.task=? AND f.project=?""", (task_id,project)).fetchone()
    if source:
        _review_access(db, actor, project, source["file"])
    claim = claim_workspace(db, project)
    if op in {"reopen","start"} and not claim:
        raise ApiError(400,"此项目不支持该办理操作")
    if op in {"submit","start"}:
        if actor["id"] != task["assigneeId"] or not access["canUpload"]:
            raise ApiError(403, "需要本人办理权限")
    elif not _manage(access):
        raise ApiError(403, "需要项目办理团队的编辑权限")
    elif op in {"confirm","return","reopen"} and task["reviewerId"] and task["reviewerId"]!=actor["id"]:
        raise ApiError(403,"请由指定复核人办理")
    if access["archived"]:
        raise ApiError(403, "项目已归档")
    key=_request_key(data)
    if key:
        fingerprint=sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
        replay=db.execute("SELECT fingerprint FROM case_action_requests WHERE project=? AND actor=? AND requestId=?",
                          (project,actor["id"],key)).fetchone()
        if replay:
            if replay["fingerprint"]!=fingerprint:
                raise ApiError(409,"此请求编号已用于另一项办理")
            return {"ok":True}
    business._check_version(data,task["version"])
    if source:
        project_cloud(db,project,None).check_read(source["file"])
    research = bool(source and task_id in asset_alerts.research_tasks(db,project))
    note = business._string(data.get("note",""), "办理说明", 2000,
        required=op in ("return","reopen") or ((claim or research) and op=="submit" and task["kind"]=="action"))
    release=business._string(data.get("releasedText",""),"对外办理结果",1000)
    if release and (not claim or not db.execute("SELECT 1 FROM claim_progress_tasks WHERE task=? AND disclosed=1",(task_id,)).fetchone()):
        raise ApiError(400,"仅已披露的待办可发布办理结果")
    file,etag = task["file"],task["etag"]
    assignee,generation = task["assigneeId"],task["generation"]
    if op == "start":
        last = db.execute("SELECT action FROM case_history WHERE task=? AND generation=? AND action!='edit' ORDER BY id DESC LIMIT 1",
                          (task_id,generation)).fetchone()
        if task["state"]!="pending" or (last and last["action"]=="start"):
            raise ApiError(409,"请刷新后核对当前办理状态")
        state = "pending"
    elif op == "reopen":
        if task["state"]!="done":
            raise ApiError(409,"只有已办结的事项可以重新开启")
        state,generation,file,etag = "pending",generation+1,None,None
    elif op == "submit":
        if task["state"] not in ("pending","returned"):
            raise ApiError(409, "当前动作已提交，请刷新状态")
        if task["kind"] == "file" or (research and ("fileId" in data or "etag" in data)):
            file = data.get("fileId")
            etag = _check_file(db,actor,project,file,data.get("etag"),True)
        elif research:
            file,etag = None,None
        elif "fileId" in data or "etag" in data:
            raise ApiError(400, "普通待办不接收原件")
        state = "submitted"
    elif op == "reassign":
        if task["state"] == "done":
            raise ApiError(409, "已完成的动作不能移交")
        candidates = (_review_assignees(db,project,actor,source["file"]) if source
                      else _members(db,project,actor))
        member = _assignee(candidates,data)
        if member["id"] == assignee:
            raise ApiError(400, "请选择另一位经办人")
        if claim and member["role"]=="client" and db.execute(
                "SELECT 1 FROM claim_progress_tasks WHERE task=? AND disclosed=0", (task_id,)).fetchone():
            raise ApiError(400, "内部待办不能直接移交给委托人，请单独建立可披露的协助事项")
        state,assignee,generation,file,etag = "pending",member["id"],generation+1,None,None
        note = "移交给"+member["name"]+("。"+note if note else "")
    else:
        if task["state"] != "submitted":
            raise ApiError(409, "只有已提交的动作可以确认或退补")
        if op == "confirm" and (task["kind"] == "file" or (research and file)):
            _check_file(db,actor,project,file,etag,False)
        elif op == "confirm" and claim:
            from claim_progress import require_completion_evidence
            require_completion_evidence(db, project, task_id, actor)
        state = "done" if op == "confirm" else "returned"
    db.execute("""UPDATE case_actions SET state=?,assigneeId=?,generation=?,file=?,etag=?,version=version+1
                  WHERE id=?""", (state,assignee,generation,file,etag,task_id))
    history=_event(db,task_id,generation,actor,op,note,file,etag)
    if release:
        client=db.execute("SELECT 1 FROM biz_users WHERE id=? AND role='client'",(assignee,)).fetchone()
        db.execute("INSERT INTO claim_progress_publications VALUES(?,?,?)",(history,assignee if client else "",release))
    if key:
        db.execute("INSERT INTO case_action_requests VALUES(?,?,?,?)",(project,actor["id"],key,fingerprint))
    business.append_audit(db,actor,"node."+op,project,task_id)
    return {"ok":True}


def _visible_tasks(db, project, actor):
    return db.execute("""SELECT t.*,u.name AS assigneeName FROM case_actions t JOIN active_case_nodes n ON n.id=t.node
                         JOIN biz_users u ON u.id=t.assigneeId WHERE n.project=?
                         AND (?!='client' OR (t.assigneeId=? AND NOT EXISTS
                             (SELECT 1 FROM case_note_tasks l WHERE l.task=t.id))) ORDER BY t.rowid""",
                      (project,actor["role"],actor["id"])).fetchall()


def _history(db, project, actor):
    return db.execute("""SELECT h.* FROM case_history h JOIN case_actions t ON t.id=h.task
                         JOIN active_case_nodes n ON n.id=t.node WHERE n.project=?
                         AND (?!='client' OR (t.assigneeId=? AND h.generation=t.generation AND NOT EXISTS
                             (SELECT 1 FROM case_note_tasks l WHERE l.task=t.id)))
                         ORDER BY h.id""", (project,actor["role"],actor["id"]))


def _attachment(db, project, actor, file, etag, files):
    meta = files.get(file)
    if not meta or not same_version(etag,meta["etag"]):
        return None
    policy = managed_space._policy(db,project,file)
    if not managed_space._visible(actor,policy):
        return None
    return {"id":file,"etag":etag,"name":policy["displayName"] if policy and policy["displayName"] else meta["name"],
            "uploadedBy":policy["uploadedBy"] if policy else None,"uploadedAt":policy["uploadedAt"] if policy else None}


def _milestones_by_task(db, project, actor):
    # Clients receive separate, explicitly published milestone snapshots, without internal task links.
    if actor["role"] == "client":
        return {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='milestone_objects'").fetchone():
        return {}
    result = {}
    for row in db.execute("SELECT id, stage, body FROM milestone_objects WHERE project=? ORDER BY rowid", (project,)):
        item = json.loads(row["body"])
        for tid in item.get("taskIds", []):
            result.setdefault(tid, []).append({"id": row["id"], "stage": row["stage"], "title": item["title"]})
    return result


def _snapshot(db, user, data):
    business._check_keys(data, {"projectId","expectedActorId"})
    with business._transaction(db):
        access,actor = _access(db,user,data)
        need_files = any(t["file"] and managed_space.can_reference(db,actor,access["id"],t["file"])
                         for t in _history(db,access["id"],actor) if t["action"]=="submit")
        if not need_files and actor["role"] != "client":
            need_files = bool(db.execute("SELECT 1 FROM case_note_tasks WHERE project=? LIMIT 1",
                                         (access["id"],)).fetchone())
    # Authorize again after the network read so an intervening reassignment or revocation is respected.
    files = {}
    source_unavailable = False
    if need_files:
        try:
            files = {f["id"]:f for f in project_cloud(db,access["id"],None).list_files()}
        except (ApiError,business.BusinessError):
            # Node information remains available; an unverified source cannot be linked or approved.
            source_unavailable = True
    with business._transaction(db):
        access,actor = _access(db,user,data)
        project = access["id"]
        can_manage = _manage(access)
        claim = claim_workspace(db,project)
        disclosed={r[0] for r in db.execute("""SELECT c.task FROM claim_progress_tasks c JOIN case_actions t ON t.id=c.task
            JOIN active_case_nodes n ON n.id=t.node WHERE n.project=? AND c.disclosed=1""",(project,))} if claim and can_manage else set()
        sources = {}
        investigation_edges = {}
        if actor["role"] != "client":
            from investigation import task_edges
            investigation_edges = task_edges(db, actor, project, files)
            sources = {row["task"]:row for row in db.execute(
                """SELECT l.task,l.dueBasis,f.* FROM case_note_tasks l JOIN case_file_notes f ON l.note=f.id
                   WHERE l.project=? AND f.project=l.project""", (project,))}
        events = {}
        for row in _history(db,project,actor):
            event = {k:row[k] for k in ("action","actorName","at","note")}
            event["attachment"] = (_attachment(db,project,actor,row["file"],row["etag"],files)
                                   if row["action"] == "submit" else None)
            events.setdefault(row["task"], []).append(event)
        milestones = _milestones_by_task(db, project, actor)
        visible = {}
        hidden = asset_alerts.hidden_tasks(db,project)
        research = asset_alerts.research_tasks(db,project)
        for task in _visible_tasks(db,project,actor):
            if task["id"] in hidden:
                continue
            entry = {k:task[k] for k in ("id","title","kind","dueDate","dueBasis","assigneeId","assigneeName","state","version")}
            if task["id"] in milestones:
                entry["milestones"] = milestones[task["id"]]
            source = sources.get(task["id"])
            if source:
                meta = files.get(source["file"])
                if not meta or not managed_space.can_reference(db,actor,project,source["file"]):
                    continue
                info = managed_space.display_metadata(db,project,source["file"],meta)
                entry["sourceNote"] = dict(_note_fields(source), currentEtag=info["etag"], name=info["name"])
                if task["id"] in research:
                    entry["acceptsEvidence"] = True
                    entry["evidenceUnavailable"] = bool(task["file"] and not _attachment(db,project,actor,task["file"],task["etag"],files))
                entry["dueBasis"] = source["dueBasis"]
            if task["id"] in investigation_edges:
                entry["investigationEdge"] = investigation_edges[task["id"]]
            entry["canSubmit"] = bool(access["canUpload"] and task["assigneeId"] == actor["id"] and task["state"] in ("pending","returned"))
            entry["canReview"] = can_manage and task["state"] == "submitted" and task["reviewerId"] in (None,actor["id"])
            entry["attachment"] = _attachment(db,project,actor,task["file"],task["etag"],files)
            entry["events"] = events.get(task["id"], [])
            last=next((e["action"] for e in reversed(entry["events"]) if e["action"]!="edit"),"")
            entry["working"]=claim and task["state"]=="pending" and last=="start"
            entry["canStart"]=claim and entry["canSubmit"] and task["state"]=="pending" and not entry["working"]
            entry["canReopen"]=claim and can_manage and task["state"]=="done" and task["reviewerId"] in (None,actor["id"])
            entry["canShareResult"]=task["id"] in disclosed
            visible.setdefault(task["node"], []).append(entry)
        nodes = []
        for n in db.execute("SELECT * FROM active_case_nodes WHERE project=? ORDER BY dueDate,createdAt,id",(project,)):
            if n["id"] not in visible:
                continue
            entry = {k:n[k] for k in ("id","title","dueDate","ownerName")}
            entry["tasks"] = visible[n["id"]]
            unfinished = db.execute("""SELECT 1 FROM case_actions t WHERE node=? AND state!='done'
                                       AND NOT EXISTS(SELECT 1 FROM case_note_tasks l WHERE l.task=t.id)
                                       LIMIT 1""", (n["id"],)).fetchone()
            unfinished = unfinished or any(task["state"] != "done" for task in entry["tasks"])
            entry["state"] = "active" if unfinished else "done"
            entry["updates"] = [dict(r) for r in db.execute("SELECT at,actorName,note FROM case_updates WHERE node=? ORDER BY id",(n["id"],))]
            nodes.append(entry)
        return {"actorId":actor["id"], "canManage":can_manage,"nodes":nodes,"claimWorkspace":claim,
                "sourceUnavailable":source_unavailable,
                "assignees":list(_members(db,project,actor).values()) if can_manage else []}


def dispatch(db, user, method, data):
    if method == "GET":
        if "fileId" in data:
            return _review_list(db,user,data)
        return _snapshot(db,user,data)
    if data.get("action") in ("add-note", "note-task"):
        return _review_write(db, user, data)
    with business._transaction(db,True):
        access,actor = _access(db,user,data)
        if data.get("expectedActorId") != actor["id"]:
            raise ApiError(409, "请刷新当前工作台身份")
        op = business._choice(data.get("action"), {"create","publish","submit","return","confirm","reassign","start","reopen"}, "操作")
        if op in ("create","publish"):
            if not _manage(access):
                raise ApiError(403, "需要项目办理团队的编辑权限")
            return _create(db,access,actor,data) if op=="create" else _publish(db,access,actor,data)
        return _change_task(db,access,actor,op,data)
