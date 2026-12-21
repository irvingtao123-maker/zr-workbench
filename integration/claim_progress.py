"""Creditor-side project activity. File grants and task lifecycles remain authoritative."""
from datetime import datetime
from hashlib import sha256
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

import asset_alerts
import business as biz
import case_catalog
import case_nodes
import claim_steps
import managed_space
import project_scope
from managed_workflow import project_cloud
from server import same_version


STAGES = {"preparation": "案卷与申报准备", "filing": "债权申报", "followup": "申报后跟进", "distribution": "分配与受偿"}
KINDS = ("沟通", "办理", "外部")
ZONE = ZoneInfo("Asia/Shanghai")
POSITIONS = ("phase", "milestone", "stepId")
TASK_LABELS = {"create":"建立待办", "confirm":"办结", "return":"退回补正", "submit":"提交办理",
               "reassign":"移交经办", "start":"开始办理", "reopen":"重新开启", "edit":"调整待办"}


def task_event(row):
    """任务历史与办理动态共用事件编号，同一动作只能计一次。"""
    when = datetime.fromisoformat(row["at"].replace("Z", "+00:00")).astimezone(ZONE)
    return dict(id="task-log-"+str(row["id"]), day=when.date().isoformat(), at=row["at"],
                task=row["task"], actor=row["actorId"], actorName=row["actorName"],
                label=TASK_LABELS.get(row["action"], "办理"), action=row["action"], note=row["note"])


def task_gaps(task):
    gaps = []
    if task.get("stepId") in ("filing-request", "filing-proof") and not task.get("evidence"):
        gaps.extend(["正式提交件待核", "收件回执待核"])
    if not task["dueDate"] and task["state"] != "done":
        gaps.append("办理期限待核")
    return gaps


# Migration signatures only. No task or event is ever created from these constants.
LEGACY_NOTES = {
    "filing-request": "取得实际提交版本、提交日期及收件凭证。",
    "scope-compare": "按诉讼文书逐项核对请求对象及其依据。",
    "filing-reconcile": "核对本金、利息及费用，记录采用版本和分差。",
    "feedback-check": "收到意见后核对送达日及办理期限。",
    "meeting-check": "核实最新会议通知、参会安排及授权要求。",
}
LEGACY_POSITIONS = {
    "向申报团队补取正式提交件及回执": ("filing", "s3", "claim-filing", "filing-request"),
    "对照既有诉讼请求与本次申报范围": ("preparation", "s1", "M11", "scope-compare"),
    "将金额说明与实际提交版本对照": ("filing", "s3", "claim-filing", "filing-reconcile"),
    "核实管理人是否已反馈补正或审查意见": ("followup", "s3", "claim-feedback", "feedback-check"),
    "核实第一次债权人会议通知": ("followup", "s3", "claim-meeting", "meeting-check"),
}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS claim_progress_projects(
        project TEXT PRIMARY KEY REFERENCES biz_projects(id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS claim_progress_events(
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES claim_progress_projects(project),
        title TEXT NOT NULL, stage TEXT NOT NULL, kind TEXT NOT NULL, date TEXT NOT NULL,
        source TEXT NOT NULL, note TEXT NOT NULL, scheduled TEXT NOT NULL,
        currentStage TEXT NOT NULL, disclosed INTEGER NOT NULL, evidence TEXT NOT NULL,
        actorName TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, changedAt TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS claim_events_order ON claim_progress_events(project,date DESC,changedAt DESC)")
    db.execute("""CREATE TABLE IF NOT EXISTS claim_progress_tasks(
        task TEXT PRIMARY KEY REFERENCES case_actions(id),stage TEXT NOT NULL,note TEXT NOT NULL,
        eventId TEXT REFERENCES claim_progress_events(id),evidence TEXT NOT NULL,disclosed INTEGER NOT NULL)""")
    project_scope.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS claim_progress_requests(
        project TEXT NOT NULL REFERENCES claim_progress_projects(project),actor TEXT NOT NULL,
        request TEXT NOT NULL,fingerprint TEXT NOT NULL,result TEXT NOT NULL,PRIMARY KEY(project,actor,request))""")
    db.execute("""CREATE TABLE IF NOT EXISTS claim_progress_publications(
        history INTEGER PRIMARY KEY REFERENCES case_history(id),recipient TEXT NOT NULL,summary TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS claim_event_revisions(
        event TEXT NOT NULL REFERENCES claim_progress_events(id), revision INTEGER NOT NULL,
        snapshot TEXT NOT NULL, PRIMARY KEY(event,revision))""")
    for table, extra in (("claim_progress_tasks", ("triggerDocs",)),
                         ("claim_progress_events", ("currentPhase","filedAmount"))):
        existing = {r[1] for r in db.execute("PRAGMA table_info("+table+")")}
        for column in (*POSITIONS, *extra):
            if column not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if "phase" not in existing and table == "claim_progress_events":
            db.execute("""UPDATE claim_progress_events SET phase='s3',milestone='claim-filing',currentPhase='s3'
                           WHERE actorName='案卷导入' AND stage='filing' AND revision=1""")
        if "phase" not in existing and table == "claim_progress_tasks" and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_actions'").fetchone():
            # Only tag untouched imported tasks. Hand-created records may have the same title.
            for title,(stage,phase,node,step) in LEGACY_POSITIONS.items():
                db.execute("""UPDATE claim_progress_tasks SET phase=?,milestone=?,stepId=? WHERE stage=?
                    AND task IN (SELECT id FROM case_actions WHERE title=?)
                    AND NOT EXISTS (SELECT 1 FROM biz_audit WHERE entityId=task
                                    AND action IN ('claim_progress.task','claim_progress.task-edit'))""",
                           (phase,node,step,stage,title))
    db.execute("""CREATE TABLE IF NOT EXISTS claim_import_templates(
        event TEXT PRIMARY KEY REFERENCES claim_progress_events(id), archivedAt TEXT NOT NULL)""")
    db.execute("""CREATE VIEW IF NOT EXISTS active_claim_events AS
        SELECT e.* FROM claim_progress_events e
        WHERE NOT EXISTS (SELECT 1 FROM claim_import_templates x WHERE x.event=e.id)""")
    db.execute("CREATE INDEX IF NOT EXISTS claim_event_steps ON claim_progress_events(project,stepId,date,title)")
    db.execute("CREATE INDEX IF NOT EXISTS claim_task_event ON claim_progress_tasks(eventId)")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _event(db, pid, actor, fields, previous=None):
    cols = ("title","stage","kind","date","source","note","scheduled","currentStage","disclosed","evidence",
            *POSITIONS,"currentPhase","filedAmount")
    values = [fields.get(k,"") if k!="evidence" else _json(fields[k]) for k in cols]
    when = biz._now()
    if previous:
        old=db.execute("SELECT * FROM active_claim_events WHERE project=? AND id=?", (pid,previous)).fetchone()
        db.execute("INSERT INTO claim_event_revisions VALUES(?,?,?)", (previous,old["revision"],_json(dict(old))))
        db.execute("UPDATE claim_progress_events SET "+",".join(k+"=?" for k in cols)+
                   ",changedAt=?,actorName=?,revision=revision+1 WHERE id=?", (*values,when,actor,previous))
        return previous
    eid = str(uuid4())
    db.execute("INSERT INTO claim_progress_events (id,project,"+",".join(cols)+",actorName,changedAt) VALUES ("+
               ",".join("?" for _ in range(len(cols)+4))+")", (eid,pid,*values,actor,when))
    return eid


def _task(db, pid, actor, fields):
    # The existing case-action pipeline owns assignment, handover, submission and review.
    assignee = fields["assigneeId"]
    title = fields["title"]
    created = case_nodes._create(db, {"id":pid},actor,{
        "title":title, "tasks":[{"title":title,"kind":fields.get("kind","action"),"assigneeId":assignee,"reviewerId":fields.get("reviewerId",""),
            "dueDate":fields.get("dueDate",""),"dueBasis":fields.get("dueBasis","")}]})
    task = db.execute("SELECT id FROM case_actions WHERE node=?", (created["nodeId"],)).fetchone()[0]
    db.execute("""INSERT INTO claim_progress_tasks
            (task,stage,note,eventId,evidence,disclosed,phase,milestone,stepId,triggerDocs)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",(task,fields["stage"],fields["note"],
               fields.get("eventId") or None,_json(fields["evidence"]),fields["disclosed"],
               *(fields.get(k,"") for k in POSITIONS),fields.get("triggerDocs","")))
    return task


def enable(db, project):
    """Importing files enables progress recording, it never creates or assigns work."""
    db.execute("INSERT OR IGNORE INTO claim_progress_projects VALUES (?)", (project,))


def quarantine_import_templates(db):
    """Archive untouched legacy examples only. Never delete or rewrite source records."""
    if not db.execute("INSERT OR IGNORE INTO biz_meta VALUES('case:archive-import-templates:v1','1')").rowcount:
        return
    archived_at = biz._now()
    # Only old _task() imports have an unrequested, one-action node, no user request
    # or subsequent action, and this exact title, stage, milestone, step and note.
    rows = db.execute("""SELECT n.id,t.title,c.stage,c.phase,c.milestone,c.stepId,c.note
        FROM case_nodes n JOIN case_actions t ON t.node=n.id
        JOIN claim_progress_tasks c ON c.task=t.id
        JOIN case_catalog_packs p ON p.project=n.project
        WHERE n.title=t.title AND n.requestId IS NULL AND n.dueDate=''
          AND t.state='pending' AND t.generation=1 AND t.version=1 AND t.kind='action'
          AND t.dueDate='' AND t.dueBasis='' AND t.reviewerId IS NULL AND t.file IS NULL
          AND c.disclosed=0 AND c.triggerDocs=''
          AND NOT EXISTS (SELECT 1 FROM case_actions a WHERE a.node=n.id AND a.id<>t.id)
          AND NOT EXISTS (SELECT 1 FROM case_updates u WHERE u.node=n.id)
          AND (SELECT count(*) FROM case_history h WHERE h.task=t.id)=1
          AND EXISTS (SELECT 1 FROM case_history h WHERE h.task=t.id AND h.action='create' AND h.actorId=n.ownerId)
          AND NOT EXISTS (SELECT 1 FROM biz_audit a WHERE a.projectId=n.project AND a.entityId=t.id)
          AND NOT EXISTS (SELECT 1 FROM claim_progress_requests r WHERE r.project=n.project AND json_extract(r.result,'$.id')=t.id)
          AND NOT EXISTS (SELECT 1 FROM project_time w WHERE w.project=n.project AND w.task=t.id)
          AND NOT EXISTS (SELECT 1 FROM project_work_versions w WHERE w.project=n.project AND json_extract(w.body,'$.task')=t.id)
          AND NOT EXISTS (SELECT 1 FROM milestone_objects o, json_each(o.body,'$.taskIds') j
                          WHERE o.project=n.project AND j.value=t.id)
          AND NOT EXISTS (SELECT 1 FROM biz_entries b WHERE b.projectId=n.project AND json_extract(b.legalDetails,'$.taskId')=t.id)
          AND NOT EXISTS (SELECT 1 FROM project_work_reports r WHERE r.project=n.project AND instr(r.snapshot,t.id)>0)""")
    nodes = [(node, archived_at) for node, title, stage, phase, milestone, step, note in rows
             if LEGACY_POSITIONS.get(title) == (stage, phase, milestone, step)
             and note == LEGACY_NOTES.get(step)]
    db.executemany("INSERT OR IGNORE INTO case_import_templates VALUES (?,?)", nodes)
    # The old pack's own provenance is required. Keep any edited, disclosed,
    # referenced or otherwise ambiguous event intact.
    db.execute("""INSERT OR IGNORE INTO claim_import_templates(event,archivedAt)
        SELECT e.id,? FROM claim_progress_events e JOIN case_catalog_packs p ON p.project=e.project
        WHERE e.actorName='案卷导入' AND e.revision=1 AND e.kind='沟通' AND e.stage='filing'
          AND e.currentStage='followup' AND e.currentPhase='s3' AND e.disclosed=0
          AND e.evidence='[]' AND e.scheduled='' AND e.filedAmount=''
          AND e.title=json_extract(p.facts,'$.briefing.title') AND e.date=json_extract(p.facts,'$.briefing.date')
          AND e.note=coalesce(json_extract(p.facts,'$.briefing.note'),'')
          AND e.source=json_extract(p.facts,'$.briefing.source')
          AND NOT EXISTS (SELECT 1 FROM claim_progress_tasks c JOIN case_actions a ON a.id=c.task
                          JOIN active_case_nodes n ON n.id=a.node WHERE c.eventId=e.id)
          AND NOT EXISTS (SELECT 1 FROM claim_event_revisions r WHERE r.event=e.id)
          AND NOT EXISTS (SELECT 1 FROM biz_audit a WHERE a.projectId=e.project AND a.entityId=e.id)
          AND NOT EXISTS (SELECT 1 FROM biz_entries b WHERE b.projectId=e.project AND json_extract(b.legalDetails,'$.caseEvent')=e.id)
          AND NOT EXISTS (SELECT 1 FROM project_work_reports r WHERE r.project=e.project AND instr(r.snapshot,e.id)>0)""",
               (archived_at,))


def _context(db,user,data):
    actor=biz._active(biz.session(db,user))
    if data.get("expectedActorId")!=actor["id"]:
        raise biz.BusinessError(409,"账号已变化，请刷新工作台")
    project=biz.require_file_access(db,user,data.get("projectId"))
    if not db.execute("SELECT 1 FROM claim_progress_projects WHERE project=?",(project["id"],)).fetchone():
        raise biz.BusinessError(404,"项目尚未启用债权申报跟进")
    return actor,project


def _file_index(db,pid):
    files={r["id"]:dict(r) for r in db.execute("""SELECT f.id,f.etag,f.name,f.path AS sourcePath FROM sync_bindings b
        JOIN sync_files f ON f.binding=b.id AND f.seen=b.epoch
        WHERE b.projectId=? AND b.id LIKE 'managed-%'""",(pid,))}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_catalog_files'").fetchone():
        for r in db.execute("""SELECT f.file AS id,f.etag,f.name,f.sourcePath FROM case_catalog_files f
                JOIN case_catalog_members m ON m.project=f.project AND m.sourceKey=f.sourceKey WHERE f.project=?""",(pid,)):
            previous=files.get(r["id"])
            files[r["id"]]=dict(r)
            if previous:
                files[r["id"]]["etag"]=previous["etag"]
    for r in db.execute("""SELECT u.file AS id,u.etag,COALESCE(a.displayName,json_extract(u.fingerprint,'$[1]')) AS name
         FROM managed_upload_requests u JOIN managed_file_access a ON u.project=a.project AND u.file=a.file
         WHERE u.project=? AND (a.displayName IS NOT NULL OR json_valid(u.fingerprint)) ORDER BY u.rowid DESC""",(pid,)):
        files.setdefault(r["id"],dict(r))
    # The original single-file uploader can omit a request ID. Its receipt still binds the filename and captured ETag.
    for r in db.execute("""SELECT a.entityId AS id,a.detail,f.bound_etag AS etag,m.displayName FROM biz_audit a
        JOIN project_files f ON f.project=a.projectId AND f.file=a.entityId
        JOIN managed_file_access m ON m.project=f.project AND m.file=f.file
        WHERE a.projectId=? AND a.action='cloud.upload' ORDER BY a.id DESC""",(pid,)):
        parts=r["detail"].rpartition(" · 版本 ")
        if parts[1] and same_version(parts[2],r["etag"]):
            files.setdefault(r["id"],dict(id=r["id"],etag=r["etag"],name=r["displayName"] or parts[0]))
    return files


def _visible_refs(db,pid,actor,stored,files,live=None):
    result=[]
    for ref in json.loads(stored):
        fid=ref["fileId"]
        if fid not in files:
            continue
        if live is not None and (fid not in live or not same_version(live[fid],ref["etag"])):
            continue
        policy=managed_space._policy(db,pid,fid)
        if not managed_space._visible(actor,policy):
            continue
        meta=files.get(fid) or {}
        name=(policy["displayName"] if policy else "") or meta.get("name") or ref.get("name")
        if name:
            result.append(dict(ref,name=name,stale=bool(meta.get("etag") and not same_version(ref["etag"],meta["etag"]))))
    return result


def _review_inbox(db,pid,actor,can_manage,active_entries,by_event,files):
    """Read the legal register directly so changing a review never creates a second task."""
    if actor["role"] not in ("lawyer","admin"):
        return []
    def records(kind):
        for entry in biz._entries(db,actor,"GET",{"projectId":pid,"type":kind})["entries"]:
            if active_entries is None or entry["id"] in active_entries:
                yield entry
    opinions={r["id"]:r.get("legalDetails",{}) for r in records("opinion")}
    inbox=[]
    for row in records("review"):
        detail=row.get("legalDetails",{})
        reviewer=detail.get("reviewerId")
        opinion_id=detail.get("opinionId")
        if not reviewer or opinion_id not in opinions:
            continue
        opinion=opinions[opinion_id]
        event=by_event.get(opinion.get("caseEvent"))
        if event:
            position={k:event[k] for k in ("phase","milestone","stage")}
            refs=event["evidence"]
        elif opinion.get("caseDoc"):
            position=dict(phase="s3",milestone="claim-filing",stage="filing")
            ref=dict(fileId=opinion["caseDoc"],etag=opinion["caseEtag"],location="原表第 "+opinion["caseLine"]+" 笔")
            refs=_visible_refs(db,pid,actor,_json([ref]),files)
        else:
            position=dict(phase="",milestone="",stage="")
            refs=[]
        done=row["status"]!="待审查"
        state="done" if done else "submitted"
        inbox.append(dict(**position,id="legal-review-"+row["id"],node="",stepId="",kind="legal-review",
            title="复核 · "+row["title"],state=state,displayState=state,version=row["version"],
            assigneeId=reviewer,assigneeName=row["assignee"],reviewerId=reviewer,
            dueDate=row["dueDate"],dueBasis="复核期限" if row["dueDate"] else "",
            eventId=event["id"] if event else "",note=detail.get("reviewNote",""),evidence=refs,
            editable=False,canOpenBoard=False,needsClient=False,disclosed=False,canSubmit=False,
            canReview=not done and can_manage and actor["id"]==reviewer,
            review=dict(id=row["id"],opinionId=opinion_id,version=detail.get("submittedVersion",""),
                        text=detail.get("submittedText",""),status=row["status"],decision=detail.get("decision",""))))
    return inbox


def _snapshot(db,p,actor,include_files,live=None,scope_live=None):
    pid=p["id"]; client=actor["role"]=="client"
    can_manage=not client and case_nodes._manage(p)
    files=_file_index(db,pid)
    scope=case_catalog.scope_files(db,pid)
    if scope is not None:
        files={fid:meta for fid,meta in files.items() if fid in scope}
    recent_nodes={r[0] for r in db.execute("""SELECT entityId FROM biz_audit WHERE projectId=:pid AND action='node.create'
        AND id>(SELECT MIN(id) FROM biz_audit WHERE projectId=:pid AND action IN ('case.import.original','case.import.complete'))""",{"pid":pid})}
    rows=db.execute("""SELECT * FROM active_claim_events WHERE project=? AND (?=0 OR disclosed=1)
                        ORDER BY date DESC,changedAt DESC,id""",(pid,client))
    events=[]
    for row in rows:
        e=dict(row)
        e.update(evidence=_visible_refs(db,pid,actor,e["evidence"],files,live),taskIds=[],editable=can_manage)
        events.append(e)
    by_event={e["id"]:e for e in events}
    if not client:
        for old in db.execute("""SELECT r.* FROM claim_event_revisions r
                JOIN active_claim_events e ON e.id=r.event WHERE e.project=? ORDER BY r.revision DESC""",(pid,)):
            snapshot=json.loads(old["snapshot"])
            snapshot["evidence"]=_visible_refs(db,pid,actor,snapshot["evidence"],files,live)
            by_event[old["event"]].setdefault("revisions",[]).append(snapshot)
    stage=next((e["currentStage"] for e in events if e["currentStage"]),"")
    phase=next((e["currentPhase"] for e in events if e["currentPhase"]),"")
    tasks=[]
    research_tasks=asset_alerts.research_tasks(db,pid) if not client else set()
    hidden=asset_alerts.hidden_tasks(db,pid)
    rows=db.execute("""SELECT t.*,u.name AS assigneeName,u.role AS assigneeRole,c.stage,c.note,c.eventId,c.evidence,c.disclosed,
            c.phase,c.milestone,c.stepId,c.triggerDocs,
            f.file AS origin,f.etag AS originEtag,f.location AS originLocation,f.note AS originNote,l.dueBasis AS originBasis,
            (SELECT h.action FROM case_history h WHERE h.task=t.id AND h.generation=t.generation
             AND h.action!='edit' ORDER BY h.id DESC LIMIT 1) AS lastAction
        FROM case_actions t JOIN active_case_nodes n ON n.id=t.node JOIN biz_users u ON u.id=t.assigneeId
        LEFT JOIN claim_progress_tasks c ON c.task=t.id LEFT JOIN case_note_tasks l ON l.task=t.id
        LEFT JOIN case_file_notes f ON f.id=l.note AND f.project=n.project
        WHERE n.project=? ORDER BY (t.state='done'),(t.dueDate=''),t.dueDate,t.title,t.id""",(pid,))
    for r in rows:
        if r["id"] in hidden:
            continue
        mine=r["assigneeId"]==actor["id"]
        if scope is not None:
            if r["origin"] and r["origin"] not in scope:
                continue
            if not r["origin"] and r["stage"] is None and r["node"] not in recent_nodes:
                continue
        if client and (r["origin"] or (not mine and (r["assigneeRole"]=="client" or not r["disclosed"]))):
            continue
        if r["origin"] and not managed_space.can_reference(db,actor,pid,r["origin"]):
            continue
        t={k:r[k] for k in ("id","title","node","state","assigneeId","assigneeName","dueDate","dueBasis","version","kind","reviewerId")}
        t.update({k:r[k] or "" for k in POSITIONS})
        if t["id"] in research_tasks and not t["phase"]:
            t.update(phase="s3",milestone="property-evidence")
        if not client:
            t["autoAssigned"]=bool(r["triggerDocs"])
        refs=json.loads(r["evidence"] or "[]")
        if r["origin"]:
            refs.append(dict(fileId=r["origin"],etag=r["originEtag"],location=r["originLocation"]))
        if r["file"] and not any(i["fileId"]==r["file"] and i["etag"]==r["etag"] for i in refs):
            refs.append(dict(fileId=r["file"],etag=r["etag"],location=""))
        t.update(stage=r["stage"] or ("followup" if r["id"] in research_tasks else ""),note=r["note"] or r["originNote"] or "",eventId=r["eventId"] if r["eventId"] in by_event else "",
                 displayState="working" if r["state"]=="pending" and r["lastAction"]=="start" else r["state"],
                 needsClient=r["assigneeRole"]=="client",
                 dueBasis=r["dueBasis"] or r["originBasis"] or "",disclosed=bool(r["disclosed"]),
                 claimTask=r["stage"] is not None,
                 editable=bool(can_manage and r["stage"] is not None and r["state"] in ("pending","returned")),
                 evidence=_visible_refs(db,pid,actor,_json(refs),files,live),canOpenBoard=not client or mine,
                 canSubmit=bool(mine and p["canUpload"] and r["state"] in ("pending","returned")),
                 canReview=bool(can_manage and r["state"]=="submitted" and r["reviewerId"] in (None,actor["id"])))
        if not client:
            t["gaps"] = task_gaps(t)
        tasks.append(t)
        if t["eventId"]: by_event[t["eventId"]]["taskIds"].append(t["id"])
    by_task={t["id"]:t for t in tasks}
    visible_nodes={t["node"] for t in tasks if t["canOpenBoard"]}
    for u in db.execute("""SELECT u.*,n.title FROM case_updates u JOIN active_case_nodes n ON n.id=u.node
        WHERE n.project=? ORDER BY u.id DESC""",(pid,)):
        if u["node"] in visible_nodes:
            date=datetime.fromisoformat(u["at"].replace("Z","+00:00")).astimezone(ZONE).date().isoformat()
            events.append(dict(id="node-log-"+str(u["id"]),title=u["title"],date=date,kind="办理",stage="",source="派工进展",
                note=u["note"],actorName=u["actorName"],scheduled="",evidence=[],editable=False,currentStage="",
                taskIds=[t["id"] for t in tasks if t["node"]==u["node"] and t["canOpenBoard"]],disclosed=False))
    for h in case_nodes._history(db,pid,actor):
        t=by_task.get(h["task"])
        if not t or h["action"] not in TASK_LABELS or h["action"]=="create":
            continue
        event=task_event(h)
        evidence=t["evidence"][:]
        if h["file"] and not any(ref["fileId"]==h["file"] and ref["etag"]==h["etag"] for ref in evidence):
            evidence+=_visible_refs(db,pid,actor,_json([dict(fileId=h["file"],etag=h["etag"],location="")]),files,live)
        events.append(dict(id=event["id"],stage=t["stage"],title=event["label"]+" · "+t["title"],
            date=event["day"],kind="办理",source="任务办理记录",note=h["note"],actorName=h["actorName"],scheduled="",
            taskIds=[t["id"]],evidence=evidence,editable=False,currentStage="",disclosed=False))
    if client:
        by_id={e["id"]:e for e in events}
        for h in db.execute("""SELECT h.*,p.summary FROM claim_progress_publications p JOIN case_history h ON h.id=p.history
                JOIN case_actions a ON a.id=h.task JOIN active_case_nodes n ON n.id=a.node
                WHERE n.project=? AND p.recipient IN ('',?)""",(pid,actor["id"])):
            t=by_task.get(h["task"])
            if not t or not t["disclosed"]: continue
            eid="task-log-"+str(h["id"])
            if eid in by_id:
                by_id[eid].update(note=h["summary"],disclosed=True)
                continue
            date=datetime.fromisoformat(h["at"].replace("Z","+00:00")).astimezone(ZONE).date().isoformat()
            events.append(dict(id=eid,stage=t["stage"],title=("办结" if h["action"]=="confirm" else "重新开启")+" · "+t["title"],
                date=date,kind="办理",source="经办团队发布",note=h["summary"],actorName=h["actorName"],scheduled="",
                taskIds=[t["id"]],evidence=t["evidence"],editable=False,currentStage="",disclosed=True))
    # Retain events registered through the historical module under the same access rules.
    closed={"已完成","已办结","已关闭","已结束","已撤销","已取消","办结","已解除"}
    active_entries=case_catalog.scope_entries(db,pid,scope) if scope is not None else None
    for kind in ("event","followup"):
        for r in biz._entries(db,actor,"GET",{"projectId":pid,"type":kind})["entries"]:
            if active_entries is not None and r["id"] not in active_entries:
                continue
            events.append(dict(id="register-"+r["id"],title=r["title"],date=r["date"],
                scheduled="" if r["status"] in closed else r["dueDate"],kind="外部" if kind=="event" else "办理",
                stage="",source=r["source"],note=r["notes"],actorName=r["assignee"],evidence=[],
                taskIds=[],editable=False,currentStage="",disclosed=r["clientVisible"]))
    for e in events:
        linked=by_task.get(e["taskIds"][0],{}) if e["taskIds"] else {}
        for k in POSITIONS:
            e.setdefault(k,linked.get(k,""))
        e.setdefault("filedAmount","")
        e.setdefault("currentPhase","")
    if client:
        # A publication may disclose the outcome. It is not a grant to read the
        # team task, its internal instructions or its evidence list.
        tasks=[t for t in tasks if t["assigneeId"]==actor["id"]]
        own={t["id"] for t in tasks}
        for e in events:
            if not e["id"].startswith("task-log-"):
                e["taskIds"]=[tid for tid in e["taskIds"] if tid in own]
    events.sort(key=lambda e:e["date"],reverse=True)
    choices=[]
    if can_manage and include_files:
        for meta in files.values():
            if managed_space.can_reference(db,actor,pid,meta["id"]):
                choices.append(managed_space.display_metadata(db,pid,meta["id"],meta))
    return dict(project=pid,actorId=actor["id"],actorName=actor["name"],client=client,currentStage=stage,stages=STAGES,
                **({} if client else {"progressScope":project_scope.snapshot(db,p,actor,files,scope_live,include_files)}),
                canAdvise=actor["role"] in ("lawyer","admin") and can_manage,
                reviews=_review_inbox(db,pid,actor,can_manage,active_entries,by_event,files),
                currentPhase=phase,phases=claim_steps.PHASES,nodes=claim_steps.visible_nodes(client,events+tasks),
                canManage=can_manage,events=events,tasks=tasks,files=choices,
                people=list(case_nodes._members(db,pid,actor).values()) if can_manage else [])


def _request(db,pid,actor,data):
    req=biz._string(data.get("requestId",""),"请求编号",100,True)
    fingerprint=sha256(_json(data).encode()).hexdigest()
    replay=db.execute("SELECT fingerprint,result FROM claim_progress_requests WHERE project=? AND actor=? AND request=?",
                      (pid,actor["id"],req)).fetchone()
    if replay:
        if replay[0]!=fingerprint: raise biz.BusinessError(409,"请求编号已用于其他记录")
        return req,fingerprint,json.loads(replay[1])
    return req,fingerprint,None


def _notice_conflict(db, pid, fields, eid):
    """Distinct notices may be in one PDF. Retrying the same receipt must not issue work twice."""
    file_ids={r["fileId"] for r in fields["evidence"]}
    for old in db.execute("""SELECT * FROM active_claim_events WHERE project=? AND stepId='meeting-receive'
               AND date=? AND title=? AND id<>?""",(pid,fields["date"],fields["title"],eid or "")):
        if {r["fileId"] for r in json.loads(old["evidence"])} != file_ids:
            continue
        if not eid and all(old[k]==v for k,v in fields.items() if k!="evidence") and _json(fields["evidence"])==old["evidence"]:
            return old["id"]
        raise biz.BusinessError(409,"已有同名通知收件记录，请编辑原记录。若属同日不同会议，请在标题中注明文号。")
    return None


def _meeting_tasks(db, pid, actor, eid, fields, first):
    originals = fields["evidence"]
    if first:
        for step_id in ("meeting-authority","meeting-agenda"):
            step=claim_steps.BY_STEP[step_id]
            _task(db,pid,actor,dict(stage="followup",phase="s3",milestone="claim-meeting",
                  stepId=step_id,title=step["title"],note=step["action"],assigneeId=actor["id"],
                  eventId=eid,evidence=originals,triggerDocs=_json(originals),disclosed=False))
        return
    for task in db.execute("""SELECT c.*,a.generation FROM claim_progress_tasks c JOIN case_actions a ON c.task=a.id
                        WHERE c.eventId=? AND c.triggerDocs!='' AND a.state!='done'""",(eid,)).fetchall():
        previous=json.loads(task["triggerDocs"])
        added=[r for r in originals if r not in previous]
        if not added:
            continue
        evidence=json.loads(task["evidence"])
        evidence.extend(r for r in added if r not in evidence)
        if len(evidence)>50:
            raise biz.BusinessError(400,"关联待办的原件超过 50 份，请先整理该待办的引用")
        db.execute("UPDATE claim_progress_tasks SET evidence=?,triggerDocs=? WHERE task=?",
                   (_json(evidence),_json(previous+added),task["task"]))
        db.execute("UPDATE case_actions SET version=version+1 WHERE id=?", (task["task"],))
        case_nodes._event(db,task["task"],task["generation"],actor,"edit","通知补充了原件依据")


def require_completion_evidence(db, project, task_id, actor):
    row=db.execute("SELECT stepId,evidence FROM claim_progress_tasks WHERE task=?", (task_id,)).fetchone()
    if not row or not claim_steps.BY_STEP.get(row["stepId"],{}).get("requiresEvidence"):
        return
    refs=json.loads(row["evidence"])
    if not refs:
        raise biz.BusinessError(400,"请退回补正并关联本步骤的办理依据后再确认办结")
    scope=case_catalog.scope_files(db,project)
    for ref in refs:
        fid=ref["fileId"]
        if (scope is not None and fid not in scope) or not managed_space.can_reference(db,actor,project,fid):
            raise biz.BusinessError(403,"办理依据不在当前案卷的可访问范围")
        case_nodes._check_file(db,actor,project,fid,ref["etag"],False)


def _write(db,p,actor,data,cloud_refs):
    pid=p["id"];action=data["action"]
    base={"projectId","expectedActorId","action","requestId","title","stage","note","evidence","disclosed","kind",*POSITIONS}
    if action=="event":
        biz._check_keys(data,base|{"id","revision","date","scheduled","currentStage","source","currentPhase","filedAmount"})
    else:
        extra={"id","version","transfer"} if action=="task-edit" else set()
        biz._check_keys(data,base|{"eventId","assigneeId","dueDate","dueBasis","reviewerId","reuseStepTask","transition","outcome","scopeItemIds"}|extra)
    req,fingerprint,replay=_request(db,pid,actor,data)
    if replay is not None:
        return replay
    disclosed=data.get("disclosed",False)
    if not isinstance(disclosed,bool): raise biz.BusinessError(400,"披露范围无效")
    from case_redact import mask_aliases
    fields=dict(title=mask_aliases(biz._string(data.get("title",""),"标题",160,True)),
                stage=biz._choice(data.get("stage"),{"",*STAGES},"所属节点"),
                note=mask_aliases(biz._string(data.get("note",""),"办理说明",1500)),disclosed=disclosed,
                evidence=[])
    scope=case_catalog.scope_files(db,pid) if cloud_refs else None
    for ref in cloud_refs:
        ref={**ref, "location":mask_aliases(ref.get("location",""))}
        if (scope is not None and ref["fileId"] not in scope) or not managed_space.can_reference(db,actor,pid,ref["fileId"]):
            raise biz.BusinessError(403,"原件不在当前案卷的可访问范围")
        fields["evidence"].append(ref)
    if action=="event":
        eid=biz._string(data.get("id",""),"进展编号",100)
        prior=db.execute("SELECT * FROM active_claim_events WHERE project=? AND id=?",(pid,eid)).fetchone() if eid else None
        if eid and not prior: raise biz.BusinessError(404,"进展不存在")
        if prior and (type(data.get("revision"))!=int or data["revision"]!=prior["revision"]):
            raise biz.BusinessError(409,"进展已更新，请刷新后核对")
        fields.update(claim_steps.position(data,prior))
        current_phase=biz._choice(data.get("currentPhase",prior["currentPhase"] if prior else ""),
                                  {"",fields["phase"]},"当前项目阶段")
        amount=data.get("filedAmount",prior["filedAmount"] if prior else "")
        fields.update(filedAmount=claim_steps.filed_amount(amount,fields["stepId"]),currentPhase=current_phase,
                      date=biz._date(data.get("date","")),scheduled=biz._date(data.get("scheduled","")),
                      currentStage=biz._choice(data.get("currentStage",""),{"",*STAGES},"当前节点"),
                      source=mask_aliases(biz._string(data.get("source",""),"消息来源",400,True)),
                      kind=biz._choice(data.get("kind"),KINDS,"进展类型"))
        if not fields["date"] or fields["date"]>datetime.now(ZONE).date().isoformat():
            raise biz.BusinessError(400,"请核对实际发生日期")
        if fields["scheduled"] and fields["scheduled"]<fields["date"]:
            raise biz.BusinessError(400,"预定日期应在发生日当天或之后")
        # An oral briefing imported from the pack can be disclosed without inventing an attachment.
        new_stage=fields["currentStage"] and (not prior or prior["currentStage"]!=fields["currentStage"])
        new_phase=current_phase and (not prior or prior["currentPhase"]!=current_phase)
        dropping_proof=prior and (current_phase or fields["currentStage"]) and json.loads(prior["evidence"])
        if (new_stage or new_phase or dropping_proof or fields["scheduled"]) and not cloud_refs:
            raise biz.BusinessError(400,"登记预定日期或变更里程碑须关联依据")
        if claim_steps.BY_STEP.get(fields["stepId"],{}).get("requiresEvidence") and not cloud_refs:
            raise biz.BusinessError(400,"请关联能核对本步骤的原件后再登记进展")
        notice=fields["stepId"]=="meeting-receive"
        if prior and prior["stepId"]=="meeting-receive" and not notice:
            raise biz.BusinessError(409,"会议通知已关联参会待办，请保留原办理步骤")
        existing=_notice_conflict(db,pid,fields,eid) if notice else None
        key=existing or _event(db,pid,actor["name"],fields,eid)
        if notice and not existing:
            _meeting_tasks(db,pid,actor,key,fields,not prior or prior["stepId"]!="meeting-receive")
    else:
        owner=case_nodes._assignee(case_nodes._members(db,pid,actor),data)
        if owner["role"]=="client" and not disclosed:
            raise biz.BusinessError(400,"指派给委托人的事项须确认对委托人披露")
        event_id=biz._string(data.get("eventId",""),"关联进展",100) or None
        origin=db.execute("SELECT * FROM active_claim_events WHERE project=? AND id=?",(pid,event_id)).fetchone()
        if event_id and not origin:
            raise biz.BusinessError(404,"关联进展不存在")
        prior=None
        if action=="task-edit":
            prior=db.execute("""SELECT c.* FROM claim_progress_tasks c JOIN case_actions a ON a.id=c.task
                    JOIN active_case_nodes n ON n.id=a.node WHERE n.project=? AND a.id=?""",
                    (pid,biz._string(data.get("id"),"待办编号",100,True))).fetchone()
        fields.update(claim_steps.position(data,prior or origin))
        if prior and prior["triggerDocs"] and (event_id!=prior["eventId"] or fields["stepId"]!=prior["stepId"]):
            raise biz.BusinessError(409,"通知派生的待办需保留原会议通知及办理步骤")
        step=claim_steps.BY_STEP.get(fields["stepId"])
        if step and step["trigger"] and not cloud_refs:
            raise biz.BusinessError(400,"请关联可核验的依据或进展，办理条件为"+step["trigger"])
        reviewer=biz._string(data.get("reviewerId",""),"复核人",200)
        if reviewer and not case_nodes._members(db,pid,actor).get(reviewer,{}).get("canReview"):
            raise biz.BusinessError(400,"请指定本项目可复核的成员")
        fields.update(eventId=event_id,assigneeId=owner["id"],reviewerId=reviewer,kind=biz._choice(data.get("kind","action"),{"action","file"},"事项类型"),
                      dueDate=biz._date(data.get("dueDate","")),dueBasis=mask_aliases(biz._string(data.get("dueBasis",""),"期限依据",300)))
        if fields["dueDate"] and not fields["dueBasis"]:
            raise biz.BusinessError(400,"请填写办理期限的依据")
        existing=[]
        if action=="task-edit":
            key=biz._string(data.get("id"),"待办编号",100,True)
            t=db.execute("""SELECT a.* FROM case_actions a JOIN active_case_nodes n ON n.id=a.node
                JOIN claim_progress_tasks c ON c.task=a.id WHERE n.project=? AND a.id=?""",(pid,key)).fetchone()
            if not t: raise biz.BusinessError(404,"未找到可调整的待办")
            biz._check_version(data,t["version"])
            if t["state"] not in ("pending","returned"): raise biz.BusinessError(409,"已送复核或办结的待办不能直接改写")
            if t["assigneeId"]!=owner["id"] and data.get("transfer") is True:
                case_nodes._change_task(db,p,actor,"reassign",dict(taskId=key,version=t["version"],assigneeId=owner["id"]))
            elif t["assigneeId"]!=owner["id"]:
                raise biz.BusinessError(409,"经办人变更请使用移交经办")
            if t["kind"]!=fields["kind"]:
                raise biz.BusinessError(409,"经办人变更请使用移交经办")
            db.execute("UPDATE case_actions SET title=?,dueDate=?,dueBasis=?,reviewerId=?,version=version+1 WHERE id=?",
                       (fields["title"],fields["dueDate"],fields["dueBasis"],reviewer or None,key))
            db.execute("""UPDATE claim_progress_tasks SET stage=?,note=?,eventId=?,evidence=?,disclosed=?,
                          phase=?,milestone=?,stepId=? WHERE task=?""",
                       (fields["stage"],fields["note"],event_id,_json(fields["evidence"]),disclosed,
                        *(fields[k] for k in POSITIONS),key))
            case_nodes._event(db,key,t["generation"]+int(t["assigneeId"]!=owner["id"]),actor,"edit","更新办理要求")
        else:
            if step and data.get("reuseStepTask") is True:
                existing=db.execute("""SELECT c.task FROM claim_progress_tasks c
                    JOIN case_actions a ON a.id=c.task JOIN active_case_nodes n ON n.id=a.node
                    WHERE n.project=? AND c.stepId=? AND a.state!='done' AND (? IS NULL OR c.eventId=?)""",
                    (pid,fields["stepId"],event_id,event_id)).fetchall()
                if len(existing)>1:
                    raise biz.BusinessError(409,"该步骤有多个待办，请打开相应记录")
            key=existing[0][0] if existing else _task(db,pid,actor,fields)
        if "scopeItemIds" in data:
            project_scope.link_task(db,pid,key,data["scopeItemIds"],reused=bool(existing))
        # Keep the form and task lifecycle in one transaction. Reusing a step never
        # changes another record, and every transition uses the usual permission checks.
        transition=biz._choice(data.get("transition",""),{"","start","submit","complete"},"办理状态")
        if transition and not existing:
            outcome=mask_aliases(biz._string(data.get("outcome",""),"办理结果",1000,transition=="complete"))
            version=db.execute("SELECT version FROM case_actions WHERE id=?",(key,)).fetchone()[0]
            if transition=="start":
                case_nodes._change_task(db,p,actor,"start",dict(taskId=key,version=version))
            else:
                case_nodes._change_task(db,p,actor,"submit",dict(taskId=key,version=version,note=outcome or fields["note"]))
                if transition=="complete":
                    case_nodes._change_task(db,p,actor,"confirm",dict(taskId=key,version=version+1,
                        note=outcome,releasedText=outcome if disclosed else ""))
    biz.append_audit(db,actor,"claim_progress."+action,pid,key,"向项目委托人披露" if disclosed else "内部办理")
    result={"id":key,"ok":True}
    db.execute("INSERT INTO claim_progress_requests VALUES(?,?,?,?,?)",(pid,actor["id"],req,fingerprint,_json(result)))
    return result


def dispatch(db,user,method,data):
    write=method=="POST"
    if write and isinstance(data.get("action"),str) and data["action"] in project_scope.ACTIONS:
        return project_scope.dispatch(db,user,data)
    if not write:
        biz._check_keys(data,{"projectId","expectedActorId","includeFiles"})
        with biz._transaction(db):
            actor,p=_context(db,user,data)
            if actor["role"]=="client":
                snapshot=_snapshot(db,p,actor,False)
                ids={r["fileId"] for row in snapshot["events"]+snapshot["tasks"] for r in row["evidence"]}
                if not ids:
                    return snapshot
        if actor["role"]!="client":
            # Keep cloud reads out of the snapshot transaction. Recheck access
            # before projecting either the internal work log or its evidence.
            import project_task_data
            pid=p["id"]
            current,unavailable=project_task_data.sources(db,pid,project_scope.file_ids(db,pid))
            with biz._transaction(db):
                actor,p=_context(db,user,data)
                if actor["role"]=="client" or p["id"]!=pid:
                    raise biz.BusinessError(409,"项目权限已变化，请刷新工作台")
                live={fid:meta["etag"] for fid,meta in current.items()}
                snapshot=_snapshot(db,p,actor,data.get("includeFiles") in ("1",True),
                                   scope_live=None if unavailable else live)
                project_task_data.enrich(db,actor,snapshot,current,unavailable)
                project_scope.enrich_tasks(db,snapshot)
                return snapshot
        cloud=project_cloud(db,p["id"],None)
        if not cloud: raise biz.BusinessError(503,"当前无法核对原件范围")
        live={m["id"]:m["etag"] for m in cloud.find_files(ids)}
        with biz._transaction(db):
            actor,p=_context(db,user,data)
            return _snapshot(db,p,actor,False,live)
    with biz._transaction(db):
        actor,p=_context(db,user,data)
        if actor["role"]=="client" or not case_nodes._manage(p):
            raise biz.BusinessError(403,"当前成员无权登记项目进展")
        biz._choice(data.get("action"),{"event","task","task-edit"},"操作")
        _,_,replay=_request(db,p["id"],actor,data)
        if replay is not None:
            return replay
        raw=data.get("evidence",[])
        if data.get("action")=="task" and raw==[] and data.get("eventId"):
            source=db.execute("SELECT * FROM active_claim_events WHERE project=? AND id=?",
                              (p["id"],biz._string(data["eventId"],"关联进展",100))).fetchone()
            if source and claim_steps.BY_STEP.get(claim_steps.position(data,source)["stepId"],{}).get("trigger"):
                raw=json.loads(source["evidence"])
    if not isinstance(raw,list) or len(raw)>50: raise biz.BusinessError(400,"每条记录最多可关联 50 份原件")
    refs=[]
    if raw:
        cloud=project_cloud(db,p["id"],None)
        if not cloud: raise biz.BusinessError(503,"当前无法核对原件范围")
        for item in raw:
            if not isinstance(item,dict): raise biz.BusinessError(400,"原件引用格式无效")
            fid=biz._string(item.get("fileId",""),"文件编号",500,True)
            tag=biz._string(item.get("etag",""),"文件版本",500,True)
            meta=cloud.check_read(fid)
            if not same_version(meta["etag"],tag): raise biz.BusinessError(409,"文件版本已变化，请重新选择")
            ref=dict(fileId=fid,etag=meta["etag"],name=meta.get("name",fid),location=biz._string(item.get("location",""),"原件位置",300))
            if ref not in refs: refs.append(ref)
    with biz._transaction(db,True):
        actor,p=_context(db,user,data)
        if actor["role"]=="client" or not case_nodes._manage(p): raise biz.BusinessError(403,"编辑权限已变更")
        return _write(db,p,actor,data,refs)
