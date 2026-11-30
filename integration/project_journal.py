"""Project milestones, lawyer time records and the operational summary."""
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import business as biz


STAGES = ("签约", "付款", "债权申报", "合同交付")
STATES = ("未开始", "办理中", "待确认", "已完成")
ACTIVITY = {
    "node.create": "建立节点", "node.publish": "发布进展", "node.submit": "提交办理",
    "node.return": "退回补正", "node.confirm": "确认办结", "node.reassign": "移交待办",
    "cloud.upload": "上传文件", "journal.create": "登记工时", "journal.update": "更正工时",
    "stage.update": "更新里程碑", "review.note": "填写阅卷备注", "review.task": "从备注建立待办",
}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS project_time (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
        actor TEXT NOT NULL REFERENCES biz_users(id), actorName TEXT NOT NULL, team TEXT NOT NULL,
        day TEXT NOT NULL, minutes INTEGER NOT NULL CHECK(minutes BETWEEN 1 AND 1440),
        description TEXT NOT NULL, task TEXT REFERENCES case_actions(id), requestId TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1, changedAt TEXT NOT NULL, UNIQUE(project,actor,requestId))""")
    db.execute("CREATE INDEX IF NOT EXISTS project_time_day ON project_time(project,day)")
    db.execute("CREATE INDEX IF NOT EXISTS lawyer_time_day ON project_time(actor,day)")
    db.execute("""CREATE TABLE IF NOT EXISTS project_stages (
        project TEXT NOT NULL REFERENCES biz_projects(id), stage TEXT NOT NULL, status TEXT NOT NULL,
        day TEXT NOT NULL, note TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 0,
        version INTEGER NOT NULL, PRIMARY KEY(project,stage))""")


def _tasks(db, pid, actor, files):
    import managed_space
    query = """SELECT t.id,t.title,t.state,t.dueDate,t.assigneeId,n.title AS nodeTitle,f.file AS origin,f.id AS originNote
               FROM case_actions t JOIN case_nodes n ON n.id=t.node
               LEFT JOIN case_note_tasks l ON l.task=t.id
               LEFT JOIN case_file_notes f ON f.id=l.note WHERE n.project=?"""
    params = [pid]
    if actor["role"] == "client":
        query += " AND t.assigneeId=? AND NOT EXISTS(SELECT 1 FROM case_note_tasks a WHERE a.task=t.id)"
        params.append(actor["id"])
    return [dict(row) for row in db.execute(query+" ORDER BY t.dueDate,t.id",params)
            if not row["origin"] or (row["origin"] in files and managed_space.can_reference(db,actor,pid,row["origin"]))]


def _snapshot(db, actor, project, files):
    from managed_space import managed_project
    pid = project["id"]
    tasks = _tasks(db, pid, actor, files) if managed_project(db, pid) else []
    scope = " AND published=1" if actor["role"] == "client" else ""
    stages = [dict(r) for r in db.execute("SELECT * FROM project_stages WHERE project=?"+scope, (pid,))]
    return {"project":pid, "stages":stages, "tasks":tasks}


def _set_stage(db, project, actor, data):
    biz._check_keys(data, {"projectId","expectedActorId","stage","status","day","note","published","version"})
    stage = biz._choice(data.get("stage"), STAGES, "里程碑")
    state = biz._choice(data.get("status"), STATES, "状态")
    day = biz._date(data.get("day",""))
    note = biz._string(data.get("note",""), "进展说明", 600)
    public = data.get("published")
    if type(public) is not bool:
        raise biz.BusinessError(400,"请选择发布范围")
    row = db.execute("SELECT version FROM project_stages WHERE project=? AND stage=?", (project,stage)).fetchone()
    biz._check_version(data,row[0] if row else 0)
    db.execute("""INSERT INTO project_stages VALUES(?,?,?,?,?,?,1)
        ON CONFLICT(project,stage) DO UPDATE SET status=excluded.status,day=excluded.day,note=excluded.note,
        published=excluded.published,version=project_stages.version+1""", (project,stage,state,day,note,public))
    biz._audit(db, actor, "stage.update", project, stage, state)


def _write_time(db, project, actor, data, files):
    biz._check_keys(data, {"projectId","expectedActorId","requestId","id","version","day","team","minutes","description","task"})
    day = biz._date(data.get("day",""))
    if not day or day > datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat():
        raise biz.BusinessError(400,"请选择今天或过去的工作日期")
    team = biz._string(data.get("team",""),"团队",80,True)
    description = biz._string(data.get("description",""),"工作内容",1000,True)
    minutes = data.get("minutes")
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise biz.BusinessError(400,"工时须为 1 至 1440 分钟")
    task = biz._string(data.get("task",""),"关联待办",100) or None
    if task and task not in {t["id"] for t in _tasks(db,project,actor,files)}:
        raise biz.BusinessError(400,"关联待办不存在或已不可访问")
    values = (team,day,minutes,description,task)
    if "id" in data:
        row = db.execute("SELECT * FROM project_time WHERE project=? AND actor=? AND id=?",
                         (project,actor["id"],biz._string(data["id"],"记录",80,True))).fetchone()
        if not row:
            raise biz.BusinessError(404,"没有可更正的工时记录")
        biz._check_version(data,row["version"])
        identity = row["id"]
    else:
        try:
            key = str(UUID(biz._string(data.get("requestId"),"请求编号",40,True)))
        except ValueError:
            raise biz.BusinessError(400,"请求编号无效") from None
        row = db.execute("SELECT id,team,day,minutes,description,task FROM project_time WHERE project=? AND actor=? AND requestId=?",
                         (project,actor["id"],key)).fetchone()
        if row:
            if tuple(row)[1:] != values:
                raise biz.BusinessError(409,"请求编号已用于其他记录")
            return {"id":row["id"]}
        identity = str(uuid4())
    used = db.execute("SELECT COALESCE(sum(minutes),0) FROM project_time WHERE actor=? AND day=? AND id<>?",
                      (actor["id"],day,identity)).fetchone()[0]
    if used+minutes > 1440:
        raise biz.BusinessError(400,"本人当日累计工时超过 24 小时")
    if "id" in data:
        db.execute("""UPDATE project_time SET team=?,day=?,minutes=?,description=?,task=?,version=version+1,
                      changedAt=? WHERE id=?""", (*values,biz._now(),identity))
        change = "journal.update"
    else:
        db.execute("""INSERT INTO project_time(id,project,actor,actorName,team,day,minutes,description,task,requestId,changedAt)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(identity,project,actor["id"],actor["name"],*values,key,biz._now()))
        change = "journal.create"
    biz._audit(db,actor,change,project,identity,f"{day} · {minutes} 分钟")
    return {"id":identity}


def _scope(db, actor, operation, data, write):
    if operation == "overview" and not write and not data.get("projectId"):
        from space_sync import training_project
        return [p for p in biz._projects(db,actor) if not p["archived"] and not training_project(db,p["id"])]
    return [biz._project(db, actor, data.get("projectId"), write)]


def dispatch(db, user, operation, method, data):
    from managed_workflow import project_cloud
    from managed_space import can_reference, managed_project
    from server import ApiError

    write = method == "POST"
    principal = biz._active(biz.session(db,user))
    if data.get("expectedActorId") != principal["id"]:
        raise biz.BusinessError(409,"账号已变化，请刷新工作台")
    if not write:
        biz._check_keys(data, {"projectId","expectedActorId"})
    files = {}
    if principal["role"] != "client" and (not write or data.get("task")):
        # Only source-linked notes require checking OpenCloud; never hold a SQLite write lock during I/O.
        for p in _scope(db,principal,operation,data,write):
            pid = p["id"]
            if managed_project(db,pid) and db.execute("SELECT 1 FROM case_file_notes WHERE project=? LIMIT 1",(pid,)).fetchone():
                try:
                    files[pid] = {f["id"] for f in project_cloud(db,pid,None).list_files()}
                except (ApiError,biz.BusinessError):
                    files[pid] = set()
    with biz._transaction(db,write):
        actor = biz._active(biz._user(db,principal["id"]))
        projects = _scope(db,actor,operation,data,write)
        if operation == "overview" and not write:
            return {"projects":[_snapshot(db,actor,p,files.get(p["id"],set())) for p in projects]}
        project = projects[0]
        pid = project["id"]
        if operation == "overview":
            if write:
                _set_stage(db,pid,actor,data)
            return {"ok":True}
        if actor["role"] == "client":
            raise biz.BusinessError(403,"工时台账仅向项目团队开放")
        if write:
            return _write_time(db,pid,actor,data,files.get(pid,set()))
        logs = [dict(r) for r in db.execute("SELECT id,actor,actorName,team,day,minutes,description,task,version FROM project_time WHERE project=? ORDER BY day DESC,changedAt DESC,id",(pid,))]
        marks = ",".join("?" for _ in ACTIVITY)
        actions = db.execute(f"""SELECT a.action,a.at,a.actorName,a.entityId,f.file AS noteFile,
                                        COALESCE(t.title,n.title,'') AS subject
                                 FROM biz_audit a
                                 LEFT JOIN case_file_notes f ON a.action='review.note' AND f.id=a.entityId AND f.project=a.projectId
                                 LEFT JOIN case_actions t ON t.id=a.entityId AND (a.action LIKE 'node.%' OR a.action='review.task')
                                 LEFT JOIN case_nodes n ON n.id=a.entityId AND a.action IN ('node.publish','node.create')
                                 WHERE a.projectId=? AND a.action IN ({marks})
                                 ORDER BY a.id DESC LIMIT 60""",(pid,*ACTIVITY))
        tasks = _tasks(db,pid,actor,files.get(pid,set()))
        visible = {t["id"] for t in tasks}
        activity = [dict(row,label=ACTIVITY[row["action"]]) for row in actions
                    if (not row["noteFile"] or (row["noteFile"] in files.get(pid,set()) and can_reference(db,actor,pid,row["noteFile"])))
                    and (row["action"] not in {"review.task","node.submit","node.return","node.confirm","node.reassign"} or row["entityId"] in visible)]
        for log in logs:
            if log["task"] not in visible:
                log["task"] = None
        return {"logs":logs,"activity":activity,"tasks":tasks}
