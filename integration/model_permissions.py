"""Per-version authorization for managed project material sent to the configured model."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import sqlite3
import time
from uuid import uuid4

import business
import analysis
import managed_space
from managed_workflow import project_cloud
from server import ApiError, key_values, same_version

before_send = ContextVar("before_model_send", default=None)
PURPOSE = "提取待核台账与补证事项"


class InProgress(ApiError):
    def __init__(self):
        super().__init__(409,"当前版本正在提取，请稍后刷新")


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS model_extraction_locks(
        project TEXT, file TEXT, etag TEXT, model TEXT, token TEXT, expires REAL,
        PRIMARY KEY(project,file,etag,model))""")
    db.execute("""CREATE TABLE IF NOT EXISTS model_followups (
        draft TEXT PRIMARY KEY REFERENCES ai_drafts(id), task TEXT NOT NULL REFERENCES case_actions(id),
        assignee TEXT NOT NULL, due TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS model_grants (
        project TEXT NOT NULL REFERENCES biz_projects(id), file TEXT NOT NULL, etag TEXT NOT NULL,
        purpose TEXT NOT NULL, model TEXT NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL,
        actor TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(project,file,etag,purpose,model))""")


def model():
    # Existing OpenAI grants use the bare model name in their primary key.
    name = analysis.configured_model()
    provider = analysis.provider_id()
    return name if provider == "openai" else provider + ":" + name


def keys(project,file,etag):
    return (project,file,etag.strip('"'),PURPOSE,model())


def require(db,user,project,file,etag):
    business.require_project(db,user,project,True)
    managed_space.require_reference(db,user,project,file)
    grant = db.execute("""SELECT enabled,revision FROM model_grants
        WHERE project=? AND file=? AND etag=? AND purpose=? AND model=?""",keys(project,file,etag)).fetchone()
    if not grant or not grant["enabled"]:
        raise ApiError(403,"本版本尚未获准交给指定模型提取待核事项")
    return grant["revision"]


@contextmanager
def fence(db,user,project,file,etag,cloud,verify=None):
    def revision_in(connection):
        if verify is not None:
            return verify(connection,cloud)
        return require(connection,user,project,file,etag)
    revision=revision_in(db)
    path=db.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        raise ApiError(503,"不能核对独立的模型授权事务")
    def check():
        with closing(sqlite3.connect(path,timeout=10)) as fresh:
            fresh.row_factory=sqlite3.Row
            if not same_version(cloud.check_read(file)["etag"],etag):
                raise ApiError(409,"原件已换版，请重新核对分析授权")
            if revision_in(fresh)!=revision:
                raise ApiError(409,"处理期间授权已变化")
    token=before_send.set(check)
    try:
        check()
        yield revision
        check()
    finally:
        before_send.reset(token)


def _followups(db,user,project,file,etag,data,write):
    from ai_drafts import adopt, display, readable
    import case_nodes
    cloud=project_cloud(db,project,None)
    if not same_version(cloud.check_read(file)["etag"],etag):
        raise ApiError(409,"原件已换版，请刷新候选")
    with business._transaction(db,write):
        access=business.require_project(db,user,project,write)
        actor=business.session(db,user)
        managed_space.require_reference(db,user,project,file)
        if actor["role"]=="client" or access["access"] not in ("manager","editor") or access["archived"]:
            raise ApiError(403,"需要项目编辑权限")
        rows=db.execute("""SELECT * FROM ai_drafts WHERE project=? AND file=? AND etag=? AND kind='followup'
                        ORDER BY id""",(project,file,etag)).fetchall()
        cache={(project,file):etag}
        visible={r["id"]:display(r) for r in rows if readable(db,cloud,actor,r,cache)}
        members=case_nodes._review_assignees(db,project,actor,file)
        if not write:
            for item in visible.values():
                linked=db.execute("SELECT task FROM model_followups WHERE draft=?",(item["id"],)).fetchone()
                item["taskId"]=linked["task"] if linked else None
            return {"followups":list(visible.values()),"assignees":[{"id":m["id"],"name":m["name"]} for m in members.values()]}
        draft=visible.get(data.get("draftId"))
        if not draft: raise ApiError(404,"未找到本版原件上的待办候选")
        assignee=business._string(data.get("assigneeId"),"经办人",200,True)
        due=case_nodes._date(data)
        if assignee not in members: raise ApiError(403,"经办人没有该项目原件的办理权限")
        existing=db.execute("SELECT * FROM model_followups WHERE draft=?",(draft["id"],)).fetchone()
        if existing:
            if (assignee,due)!=(existing["assignee"],existing["due"]):
                raise ApiError(409,"此候选已派工，请到项目跟进办理修改")
            return {"taskId":existing["task"]}
        request=draft["id"]
        base={"projectId":project,"expectedActorId":actor["id"],"requestId":request}
        note=case_nodes.dispatch(db,user,"POST",dict(base,action="add-note",fileId=file,etag=etag,
            location=draft["location"],note=draft["quote"]))
        basis=("原文期限 · "+draft["location"] if draft["dueDate"]==due else "经办人核定的办理日期")
        result=case_nodes.dispatch(db,user,"POST",dict(base,action="note-task",noteId=note["noteId"],
            title=draft["title"][:200],nodeTitle="补证办理",assigneeId=assignee,dueDate=due,dueBasis=basis))
        adopt(db,cloud,user,{"projectId":project,"id":draft["id"]})
        db.execute("INSERT INTO model_followups VALUES(?,?,?,?)",(draft["id"],result["taskId"],assignee,due))
        return result


def _processed_count(db, p, file, etag, selected_model):
    row = db.execute("SELECT analyzed_etag,requested_model,analysis FROM project_files WHERE project=? AND file=?", (p,file)).fetchone()
    if not row or not row["requested_model"] or not same_version(row["analyzed_etag"],etag):
        return None
    method = json.loads(row["analysis"] or "{}").get("method")
    if selected_model != model() or method not in (analysis.provider_id()+":"+analysis.configured_model(), "local:source-check"):
        return None
    return db.execute("SELECT count(*) FROM ai_drafts WHERE project=? AND file=? AND trim(etag,?)=?",
                      (p,file,'"',etag.strip('"'))).fetchone()[0]


@contextmanager
def _claim(db, project, file, etag):
    """Single-file and folder actions share one current-version execution claim."""
    identity = (project,file,etag.strip('"'),model())
    token = uuid4().hex
    condition = "project=? AND file=? AND etag=? AND model=?"
    with business._transaction(db,True):
        cached = _processed_count(db,*identity)
        if cached is None:
            now = time.time()
            claimed = db.execute("""INSERT INTO model_extraction_locks VALUES(?,?,?,?,?,?)
                ON CONFLICT(project,file,etag,model) DO UPDATE SET token=excluded.token,expires=excluded.expires
                WHERE model_extraction_locks.expires<=?""",(*identity,token,now+900,now)).rowcount
            if not claimed:
                raise InProgress()
    def check(conn):
        row = conn.execute("SELECT token FROM model_extraction_locks WHERE "+condition,identity).fetchone()
        if not row or row[0] != token:
            raise InProgress()
    try:
        yield cached,check
    finally:
        if cached is None:
            with business._transaction(db,True):
                db.execute("DELETE FROM model_extraction_locks WHERE "+condition+" AND token=?",(*identity,token))


def dispatch(db,user,method,data,*,folder_guard=None):
    project,file=key_values(data)
    etag=business._string(data.get("etag"),"原件版本",512,True)
    access=business.require_project(db,user,project)
    actor=business.session(db,user)
    if (actor["role"]=="client" or not managed_space.managed_project(db,project)
            or data.get("expectedActorId")!=actor["id"]):
        raise ApiError(403,"当前账号不可办理文件分析")
    managed_space.require_reference(db,user,project,file)
    if (method=="GET" and data.get("action")=="followups") or (method=="POST" and data.get("action")=="assign"):
        return _followups(db,user,project,file,etag,data,method=="POST")
    key=keys(project,file,etag)
    def status():
        row=db.execute("""SELECT enabled,revision FROM model_grants WHERE project=? AND file=? AND etag=? AND purpose=? AND model=?""",key).fetchone()
        return {"enabled":bool(row and row["enabled"]),"revision":row["revision"] if row else 0,
                "canGrant":access["access"]=="manager" and not access["archived"],"canRun":access["access"] in ("editor","manager") and not access["archived"],
                "model":model(),"purpose":PURPOSE}
    if method=="GET":
        return status()
    action=data.get("action")
    business.require_project(db,user,project,True)
    if action != "revoke":
        cloud=project_cloud(db,project,None)
        meta=cloud.check_read(file)
        if not same_version(etag,meta["etag"]):
            raise ApiError(409,"请打开最新版本")
    if action in ("grant","revoke"):
        with business._transaction(db,True):
            business._project_manager(business.require_project(db,user,project,True))
            managed_space.require_reference(db,user,project,file)
            curr=status()
            if curr["revision"]!=data.get("revision"):
                raise ApiError(409,"授权状态已变化，请刷新")
            db.execute("""INSERT INTO model_grants VALUES(?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(project,file,etag,purpose,model) DO UPDATE SET enabled=excluded.enabled,
                       revision=excluded.revision, actor=excluded.actor,at=excluded.at""",
                       (*key,int(action=="grant"),curr["revision"]+1,actor["id"],business._now()))
            business.append_audit(db,actor,"model."+action,project,file,PURPOSE+" · "+model())
            return status()
    if action!="run":
        raise ApiError(400,"分析操作无效")
    etag = meta["etag"]
    def resolve_permission(conn,storage):
        if folder_guard is not None:
            return folder_guard(conn,storage)
        return require(conn,user,project,file,etag)
    resolve_permission(db,cloud)
    with _claim(db,project,file,etag) as (cached,check_claim):
        if cached is not None:
            return status()|{"count":cached}
        def verify(conn,storage):
            check_claim(conn)
            return resolve_permission(conn,storage)
        count = _extract(db,user,actor,access,project,file,etag,meta,cloud,verify)
        return status()|{"count":count}


def _extract(db,user,actor,access,project,file,etag,meta,cloud,verify):
    from server import read_limited, prepare_analysis
    from office_ingest import size_limit
    from ledger_extract import extract_ledger_drafts
    from analysis import AnalysisError
    import ai_drafts, space_sync
    name=managed_space.display_metadata(db,project,file,meta)["name"]
    with fence(db,user,project,file,etag,cloud,verify) as authorized_revision:
        with cloud.download(file,etag) as response:
            body=read_limited(response,size_limit(name))
        try:
            result=extract_ledger_drafts(name,body,training=space_sync.training_project(db,project),
                                         accounting_entity=access["name"])
        except AnalysisError as error:
            raise ApiError(error.status,str(error)) from error
    if not same_version(etag,cloud.check_read(file)["etag"]):
        raise ApiError(409,"分析期间原件已换版")
    if verify(db,cloud) != authorized_revision:
        raise ApiError(409,"分析期间授权已变化，请重新处理")
    with business._transaction(db,True):
        current_revision = verify(db,None)
        if current_revision != authorized_revision:
            raise ApiError(409, "分析期间授权已变化，请重新处理")
        old=db.execute("SELECT analysis,analyzed_etag FROM project_files WHERE project=? AND file=?",(project,file)).fetchone()
        prev=json.loads(old["analysis"]) if old and old["analysis"] and same_version(old["analyzed_etag"],etag) else {}
        payload=prepare_analysis(result,prev)
        db.execute("""INSERT INTO project_files(project,file,bound_etag,analyzed_etag,analysis,requested_model)
            VALUES(?,?,?,?,?,1) ON CONFLICT(project,file) DO UPDATE SET bound_etag=excluded.bound_etag,
            analyzed_etag=excluded.analyzed_etag,analysis=excluded.analysis,requested_model=1""",
            (project,file,etag,etag,json.dumps(payload,ensure_ascii=False)))
        db.execute("INSERT OR IGNORE INTO manual_sources VALUES(?,?)",(project,file))
        ai_drafts.store(db,{"projectId":project,"fileId":file,"bindingId":"manual-version:"+project,"etag":etag},result)
        business.append_audit(db,actor,"model.extract",project,file,PURPOSE+" · "+model())
        return len(result.get("drafts",[]))
