"""Project milestones, lawyer time records and the operational summary."""
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asset_alerts
import business as biz
import milestone_casework
import project_work


STAGES = ("签约", "付款", "债权申报", "合同交付")
STATES = ("未开始", "办理中", "待确认", "已完成")
ACTIVITY = {
    "node.create": "建立节点", "node.publish": "发布进展", "node.submit": "提交办理",
    "node.return": "退回补正", "node.confirm": "确认办结", "node.reassign": "移交待办",
    "cloud.upload": "上传文件", "journal.create": "登记工时", "journal.update": "更正工时",
    "stage.update": "更新里程碑", "review.note": "填写阅卷备注", "review.task": "从备注建立待办",
    "milestone.save":"登记履约事项","milestone.event":"登记办理成果","milestone.focus":"调整本期重点",
    "milestone.publish":"发布履约进展","milestone.revoke":"撤回履约进展",
}


def init(db):
    milestone_casework.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS project_time (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
        actor TEXT NOT NULL REFERENCES biz_users(id), actorName TEXT NOT NULL, team TEXT NOT NULL,
        day TEXT NOT NULL, minutes INTEGER NOT NULL CHECK(minutes BETWEEN 1 AND 1440),
        description TEXT NOT NULL, task TEXT REFERENCES case_actions(id), requestId TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1, changedAt TEXT NOT NULL, UNIQUE(project,actor,requestId))""")
    db.execute("CREATE INDEX IF NOT EXISTS project_time_day ON project_time(project,day)")
    db.execute("CREATE INDEX IF NOT EXISTS lawyer_time_day ON project_time(actor,day)")
    project_work.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS project_stages (
        project TEXT NOT NULL REFERENCES biz_projects(id), stage TEXT NOT NULL, status TEXT NOT NULL,
        day TEXT NOT NULL, note TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 0,
        version INTEGER NOT NULL, PRIMARY KEY(project,stage))""")
    db.execute("""CREATE TABLE IF NOT EXISTS project_stage_versions(
        project TEXT NOT NULL, stage TEXT NOT NULL, version INTEGER NOT NULL,
        status TEXT NOT NULL,day TEXT NOT NULL,note TEXT NOT NULL,published INTEGER NOT NULL,
        actorName TEXT NOT NULL,at TEXT NOT NULL,PRIMARY KEY(project,stage,version))""")
    # Older installations have a current registration but no reliable edit timestamp.
    db.execute("""INSERT OR IGNORE INTO project_stage_versions
                  SELECT project,stage,version,status,day,note,published,'','' FROM project_stages""")


def _tasks(db, pid, actor, files):
    import managed_space
    query = """SELECT t.id,t.node,t.kind,t.title,t.state,t.dueDate,t.assigneeId,t.reviewerId,u.name AS assigneeName,
               n.title AS nodeTitle,f.file AS origin,f.id AS originNote,COALESCE(l.dueBasis,t.dueBasis) AS dueBasis
               FROM case_actions t JOIN active_case_nodes n ON n.id=t.node
               JOIN biz_users u ON u.id=t.assigneeId
               LEFT JOIN case_note_tasks l ON l.task=t.id
               LEFT JOIN case_file_notes f ON f.id=l.note WHERE n.project=?"""
    params = [pid]
    if actor["role"] == "client":
        query += " AND t.assigneeId=? AND NOT EXISTS(SELECT 1 FROM case_note_tasks a WHERE a.task=t.id)"
        params.append(actor["id"])
    hidden = asset_alerts.hidden_tasks(db,pid)
    return [dict(row) for row in db.execute(query+" ORDER BY t.dueDate,t.id",params) if row["id"] not in hidden
            and (not row["origin"] or (row["origin"] in files and managed_space.can_reference(db,actor,pid,row["origin"])))]


def _offset(value, label, maximum):
    raw=str(value)
    if not raw.isascii() or not raw.isdigit() or len(raw)>9 or int(raw)>maximum:
        raise biz.BusinessError(400,label+"无效")
    return int(raw)


def _snapshot(db, actor, project, files, options, source_unavailable=False):
    from managed_space import managed_project
    import case_nodes
    import managed_space
    pid = project["id"]
    tasks = _tasks(db, pid, actor, files) if managed_project(db, pid) else []
    access=biz.require_file_access(db,actor,pid)
    can_manage=case_nodes._manage(access)
    by_id={t["id"]:t for t in tasks}
    for task in tasks:
        task["canSubmit"]=bool(access["canUpload"] and task["assigneeId"]==actor["id"] and task["state"] in {"pending","returned"})
        task["canReview"]=can_manage and task["state"]=="submitted" and task["reviewerId"] in (None,actor["id"])
    mine=sorted((t for t in tasks if t["canSubmit"] or t["canReview"]),
                key=lambda t:(not bool(t["dueDate"]),t["dueDate"],t["id"]))
    calendar=[]
    for task in tasks:
        if task["dueDate"] and task["state"]!="done":
            calendar.append({"id":"due:"+task["id"],"kind":"deadline","day":task["dueDate"],"title":task["title"],
                             "label":"办理期限","taskId":task["id"],"caseId":"","actorName":task["assigneeName"],
                             "basis":task["dueBasis"] or "项目办理安排"})
    for hist in case_nodes._history(db,pid,actor):
        task=by_id.get(hist["task"])
        if not task:
            continue
        occurred=datetime.fromisoformat(hist["at"].replace("Z","+00:00")).astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
        calendar.append({"id":"actual:"+str(hist["id"]),"kind":"actual","day":occurred,"taskId":task["id"],"caseId":"",
                         "title":task["title"],"label":ACTIVITY.get("node."+hist["action"],"建立待办"),
                         "actorName":hist["actorName"],"basis":"办理记录"})
    milestones=milestone_casework.snapshot(db,pid,actor,files,set(by_id))
    for obj in milestones["objects"]:
        if obj["dueDate"] and obj["status"]!="已完成":
            calendar.append({"id":"case-due:"+obj["id"],"kind":"deadline","day":obj["dueDate"],"taskId":"","caseId":obj["id"],
                             "title":obj["nextAction"] or obj["title"],"label":"事项期限","actorName":obj["waitingFor"],"basis":obj["dueBasis"]})
        for event in obj["history"]:
            if event["day"] and event["kind"] not in {"发布","撤回","重点"}:
                calendar.append({"id":"case-event:"+str(event["seq"]),"kind":"actual","day":event["day"],
                                 "taskId":"","caseId":obj["id"],"title":obj["title"],"label":event["kind"],
                                 "actorName":event["actorName"],"basis":"事项办理记录"})
        if actor["role"]=="client" and obj["day"]:
            calendar.append({"id":"published:"+obj["id"],"kind":"actual","day":obj["day"],"taskId":"","caseId":obj["id"],
                             "title":obj["title"],"label":"已发布进展","actorName":"","basis":"获准通报"})
    visible_nodes={t["node"] for t in tasks}
    updates=[dict(r) for r in db.execute("""SELECT u.node,n.title,u.at,u.note,u.actorName FROM case_updates u
               JOIN active_case_nodes n ON n.id=u.node WHERE n.project=? ORDER BY u.at DESC,u.rowid DESC""",(pid,))
             if r["node"] in visible_nodes]
    scope = " AND published=1" if actor["role"] == "client" else ""
    stages = [dict(r) for r in db.execute("SELECT * FROM project_stages WHERE project=?"+scope, (pid,))]
    if actor["role"]!="client":
        for stage in stages:
            stage["history"]=[dict(r) for r in db.execute("""SELECT version,status,day,note,published,actorName,at
                             FROM project_stage_versions WHERE project=? AND stage=? ORDER BY version DESC""",
                             (pid,stage["stage"]))]
    candidates=[]
    if options.get("includeFiles") in ("1",True) and can_manage:
        for fid,meta in files.items():
            if meta.get("etag") and managed_space.can_reference(db,actor,pid,fid):
                info=managed_space.display_metadata(db,pid,fid,meta)
                candidates.append({"id":fid,"name":info.get("name",fid),"etag":info["etag"]})
    start=_offset(options.get("personalOffset",0),"分页位置",999999999)
    limit=_offset(options["personalLimit"],"每页笔数",500) if "personalLimit" in options else max(1,len(mine))
    if not limit:
        raise biz.BusinessError(400,"每页笔数须大于零")
    return {"project":pid,"stages":stages,"tasks":tasks,**milestones,
            "personal":{"total":len(mine),"preview":mine[:5],"items":mine[start:start+limit],"offset":start,
                        "nextOffset":start+limit if start+limit<len(mine) else None},
            "calendar":sorted(calendar,key=lambda x:(x["day"],x["id"])),"updates":updates,
            "files":candidates,"recipients":milestone_casework.recipients(db,pid) if project["access"]=="manager" else [],
            "sourceUnavailable":source_unavailable}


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
    db.execute("""INSERT INTO project_stage_versions SELECT project,stage,version,status,day,note,published,?,?
                  FROM project_stages WHERE project=? AND stage=?""",(actor["name"],biz._now(),project,stage))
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
    if operation == "journal" and ("view" in data or "action" in data):
        return project_work.dispatch(db, principal, method, data)
    if not write:
        biz._check_keys(data, {"projectId","expectedActorId","includeFiles","personalOffset","personalLimit"} if operation=="overview" else {"projectId","expectedActorId"})
    include_files=data.get("includeFiles") in ("1",True)
    files = {}
    unavailable=set()
    for p in _scope(db,principal,operation,data,write):
        pid=p["id"]
        if not managed_project(db,pid):
            continue
        need_files=bool(data.get("evidence")) or (include_files and p["access"] in {"editor","manager"})
        if not need_files and principal["role"]!="client" and (not write or data.get("task") or data.get("taskIds")):
            need_files=db.execute("SELECT 1 FROM case_file_notes WHERE project=? LIMIT 1",(pid,)).fetchone() is not None
        if not write and (operation=="overview" or (operation=="journal" and principal["role"]!="client")) and not need_files:
            need_files=milestone_casework.needs_files(db,pid,principal)
        if need_files:
            try:
                files[pid]={f["id"]:f for f in project_cloud(db,pid,None).list_files()}
            except (ApiError,biz.BusinessError):
                if write and data.get("evidence"):
                    raise biz.BusinessError(503,"资料暂不可用，无法核对凭据") from None
                unavailable.add(pid)
    with biz._transaction(db,write):
        actor = biz._active(biz._user(db,principal["id"]))
        projects = _scope(db,actor,operation,data,write)
        if operation == "overview" and not write:
            return {"projects":[_snapshot(db,actor,p,files.get(p["id"],{}),data,p["id"] in unavailable) for p in projects]}
        project = projects[0]
        pid = project["id"]
        if operation == "overview":
            if write:
                if "action" in data:
                    visible={t["id"] for t in _tasks(db,pid,actor,files.get(pid,{}))}
                    return milestone_casework.write(db,project,actor,data,files.get(pid,{}),visible)
                _set_stage(db,pid,actor,data)
            return {"ok":True}
        if actor["role"] == "client":
            raise biz.BusinessError(403,"工时台账仅向项目团队开放")
        if write:
            return _write_time(db,pid,actor,data,files.get(pid,set()))
        logs = [dict(r) for r in db.execute("SELECT id,actor,actorName,team,day,minutes,description,task,version FROM project_time WHERE project=? ORDER BY day DESC,changedAt DESC,id",(pid,))]
        marks = ",".join("?" for _ in ACTIVITY)
        actions = db.execute(f"""SELECT a.action,a.at,a.actorName,a.entityId,f.file AS noteFile,
                                        COALESCE(t.title,n.title,json_extract(mo.body,'$.title'),'') AS subject
                                 FROM biz_audit a
                                 LEFT JOIN case_file_notes f ON a.action='review.note' AND f.id=a.entityId AND f.project=a.projectId
                                 LEFT JOIN case_actions t ON t.id=a.entityId AND (a.action LIKE 'node.%' OR a.action='review.task')
                                 LEFT JOIN active_case_nodes n ON n.id=a.entityId AND a.action IN ('node.publish','node.create')
                                 LEFT JOIN milestone_objects mo ON a.action LIKE 'milestone.%' AND mo.id=a.entityId AND mo.project=a.projectId
                                 WHERE a.projectId=? AND a.action IN ({marks})
                                 AND (a.action NOT IN ('node.publish','node.create') OR n.id IS NOT NULL)
                                 ORDER BY a.id DESC LIMIT 60""",(pid,*ACTIVITY))
        tasks = _tasks(db,pid,actor,files.get(pid,set()))
        visible = {t["id"] for t in tasks}
        activity = [dict(row,label=ACTIVITY[row["action"]]) for row in actions
                    if (not row["noteFile"] or (row["noteFile"] in files.get(pid,set()) and can_reference(db,actor,pid,row["noteFile"])))
                    and (row["action"] not in {"review.task","node.submit","node.return","node.confirm","node.reassign"} or row["entityId"] in visible)]
        outcomes={}
        for case in milestone_casework.snapshot(db,pid,actor,files.get(pid,{}),visible)["objects"]:
            for task_id in case["taskIds"]:
                outcomes.setdefault(task_id,[]).append({key:case[key] for key in ("id","stage","title","evidence")})
        for log in logs:
            if log["task"] not in visible:
                log["task"] = None
            log["outcomes"]=outcomes.get(log["task"],[])
        return {"logs":logs,"activity":activity,"tasks":tasks}
