"""Durable folder-scoped consent and queue for source-backed ledger candidates."""
from contextlib import closing
import hashlib
import json
import logging
from pathlib import PurePosixPath
import sqlite3
import threading
import time
from uuid import uuid4

import business
import managed_folders
import managed_space
import model_permissions
import space_sync
from managed_workflow import project_cloud
from office_ingest import size_limit
from server import ApiError, same_version

STATES = ("queued", "running", "done", "failed", "skipped", "cancelled")
RESCAN = 60
LEASE = 900


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS extraction_folders(
        project TEXT, folder TEXT, enabled INTEGER NOT NULL, revision INTEGER NOT NULL,
        owner TEXT NOT NULL, model TEXT NOT NULL, space TEXT NOT NULL,
        nextAt REAL NOT NULL, error TEXT NOT NULL DEFAULT '', PRIMARY KEY(project,folder))""")
    db.execute("""CREATE TABLE IF NOT EXISTS extraction_seen(
        project TEXT, folder TEXT, file TEXT, etag TEXT, PRIMARY KEY(project,folder,file))""")
    db.execute("""CREATE TABLE IF NOT EXISTS extraction_jobs(
        project TEXT, file TEXT, etag TEXT, model TEXT, folder TEXT NOT NULL, owner TEXT NOT NULL,
        space TEXT NOT NULL, autoRevision INTEGER NOT NULL, state TEXT NOT NULL, error TEXT NOT NULL,
        count INTEGER NOT NULL DEFAULT 0, token TEXT NOT NULL DEFAULT '', leaseUntil REAL NOT NULL DEFAULT 0,
        PRIMARY KEY(project,file,etag,model))""")
    db.execute("CREATE INDEX IF NOT EXISTS extraction_ready ON extraction_jobs(state,leaseUntil)")
    db.execute("""CREATE VIEW IF NOT EXISTS extraction_authorities AS
        SELECT p.id AS project,u.id AS owner FROM biz_projects p JOIN biz_users u
        LEFT JOIN biz_members m ON m.projectId=p.id AND m.userId=u.id
        WHERE p.archived=0 AND u.status='active' AND
              (u.role='admin' OR (u.role='manager' AND m.access='manager'))""")
    # Revocation survives restoring a manager or unarchiving a project between worker checks.
    for label, event, selection in (
        ("owner", "UPDATE OF role,status ON biz_users", "owner=NEW.id"),
        ("member", "UPDATE OF access ON biz_members", "owner=OLD.userId AND project=OLD.projectId"),
        ("removed", "DELETE ON biz_members", "owner=OLD.userId AND project=OLD.projectId"),
        ("archive", "UPDATE OF archived ON biz_projects", "project=NEW.id"),
    ):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS extraction_revoke_{label} AFTER {event} BEGIN
            UPDATE extraction_folders SET enabled=0,revision=revision+1,error='权限已变化，请重新开启'
            WHERE {selection} AND enabled=1 AND NOT EXISTS (SELECT 1 FROM extraction_authorities a
                WHERE a.project=extraction_folders.project AND a.owner=extraction_folders.owner);
            UPDATE extraction_jobs SET state='cancelled',token='',leaseUntil=0,error='权限已变化，请重新授权'
            WHERE {selection} AND state IN ('queued','running') AND NOT EXISTS (SELECT 1 FROM extraction_authorities a
                WHERE a.project=extraction_jobs.project AND a.owner=extraction_jobs.owner);
            END""")



def _actor(db, user, project, write):
    access = business.require_project(db,user,project,write)
    actor = business.session(db,user)
    if actor["role"] == "client" or not managed_space.managed_project(db,project):
        raise ApiError(403,"当前账号不可查看资料处理记录")
    if write:
        business._project_manager(access)
    return actor, access["access"] == "manager" and not access["archived"]


def _principal(db, uid):
    row = db.execute("SELECT id,username,name FROM biz_users WHERE id=?", (uid,)).fetchone()
    if not row:
        raise ApiError(403, "负责人账号已停用")
    return dict(row)


def _rule(db, project, folder):
    return db.execute("SELECT * FROM extraction_folders WHERE project=? AND folder=?", (project,folder)).fetchone()


def _tree(db, project, cloud, folder, actor):
    crumbs, files = cloud.subtree(folder)
    policies = managed_folders.policies(db,project)
    tree = {}
    for item in files:
        fid = item["id"]
        if not managed_space.can_reference(db,actor,project,fid):
            continue
        meta = managed_space.display_metadata(db,project,fid,item)
        name = meta["name"]
        tree[fid] = dict(meta,path=managed_folders.file_location(item,actor,policies,name).get("path",name))
    return [managed_folders.entry(c,policies) for c in crumbs], tree


def _unsupported(meta):
    name = meta["name"]
    if PurePosixPath(name).suffix.lower() not in space_sync.FORMATS:
        return "不支持的文件格式"
    if (meta.get("size") or 0) > size_limit(name):
        return f"文件超过 {size_limit(name)//(1024*1024)} MiB，请拆分后处理"
    return ""


def _digest(project,folder,purpose,versions):
    payload = [project,managed_space.configured_space(),folder,purpose,model_permissions.model(),versions]
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False).encode()).hexdigest()


def _batch_digest(project,folder,files):
    return _digest(project,folder,"ledger",sorted((f["id"],f["etag"]) for f in files.values()))


def _asset_selection(db, project, folder, files):
    # A revoked version needs a new individual decision. Bulk actions never restore it.
    model = model_permissions.model()
    known = set(tuple(row) for row in db.execute(
        "SELECT file,etag FROM asset_model_jobs WHERE project=? AND (model=? OR enabled=0)", (project,model)))
    candidates = sorted((f["id"],f["etag"]) for f in files.values()
                        if (f["id"],f["etag"]) not in known and not _unsupported(f))
    return candidates,_digest(project,folder,"assets",candidates)


def _snapshot(db, project, folder, crumbs, files, actor, can_manage):
    opts = db.execute("SELECT * FROM extraction_folders WHERE project=?", (project,))
    rules = {r["folder"]:r for r in opts}
    rule = rules.get(folder)
    inherited = next((c["name"] for c in reversed(crumbs[:-1]) if c["id"] in rules and rules[c["id"]]["enabled"]), None)
    counts = dict.fromkeys(STATES,0)
    jobs = []
    rows = db.execute("""SELECT file,etag,state,error,count FROM extraction_jobs
                         WHERE project=? AND model=? AND space=? ORDER BY rowid""",
                      (project,model_permissions.model(),managed_space.configured_space()))
    for row in rows:
        item = files.get(row["file"])
        if item and same_version(item["etag"],row["etag"]):
            jobs.append(dict(fileId=row["file"], etag=item["etag"], name=item["name"], path=item["path"],
                             state=row["state"], error=row["error"], count=row["count"]))
            counts[row["state"]] += 1
    candidates,digest = _asset_selection(db,project,folder,files) if can_manage else ([],"")
    return dict(actorId=actor["id"],folderId=folder,canManage=can_manage,counts=counts,jobs=jobs,
                assetCandidateCount=len(candidates),assetSnapshot=digest,
                batchSnapshot=_batch_digest(project,folder,files) if can_manage else "",batchVersionCount=len(files),
                autoEnabled=bool(rule and rule["enabled"]),revision=rule["revision"] if rule else 0,
                inheritedFrom=inherited,scanError=rule["error"] if rule else "")


def _consider(db, project, folder, meta, owner, auto_revision, action):
    file, etag = meta["id"], meta["etag"].strip('"')
    model = model_permissions.model()
    identity = (project,file,etag,model)
    current = db.execute("SELECT state FROM extraction_jobs WHERE project=? AND file=? AND etag=? AND model=?",identity).fetchone()
    if current:
        if (action, current["state"]) in {("retry","failed"),("batch","cancelled")}:
            db.execute("""UPDATE extraction_jobs SET state='queued',error='',folder=?,owner=?,autoRevision=?,space=?
                          WHERE project=? AND file=? AND etag=? AND model=?""",
                       (folder,owner,auto_revision,managed_space.configured_space(),*identity))
        return
    if action == "retry":
        return
    reason = _unsupported(meta)
    state = "skipped" if reason else "queued"
    db.execute("""INSERT INTO extraction_jobs(project,file,etag,model,folder,owner,space,autoRevision,state,error)
                  VALUES(?,?,?,?,?,?,?,?,?,?)""", (*identity,folder,owner,managed_space.configured_space(),auto_revision,state,reason))


def dispatch(db, user, method, data):
    project = business._string(data.get("projectId"),"项目",128,True)
    folder = business._string(data.get("folderId"),"目录",512,True)
    if user["id"] != data.get("expectedActorId"):
        raise ApiError(409,"当前身份已变化")
    write = method == "POST"
    actor, can_manage = _actor(db,user,project,write)
    action = data.get("action")
    if write:
        if action not in ("batch","enable","disable","retry","cancel","asset-batch") or type(data.get("revision")) is not int:
            raise ApiError(400,"处理操作无效")
        if action in ("batch","enable","retry","asset-batch") and data.get("consent") is not True:
            raise ApiError(400,"请先确认将本范围资料的正文交给外部服务提取待核事项")
    # Revocation must remain available if the storage service cannot be reached.
    if action == "disable" and write:
        crumbs, files = [], {}
    else:
        cloud = project_cloud(db,project,None)
        crumbs, files = _tree(db,project,cloud,folder,actor)
    granted = 0
    with business._transaction(db,write):
        actor, can_manage = _actor(db,user,project,write)
        if write:
            rule = _rule(db,project,folder)
            revision = rule["revision"] if rule else 0
            if revision != data["revision"]:
                raise ApiError(409,"资料处理设置已更新，请刷新")
            if action in ("enable","disable"):
                enabled = int(action == "enable")
                model = model_permissions.model()
                if not rule or enabled != rule["enabled"] or enabled and rule["model"] != model:
                    db.execute("""INSERT OR REPLACE INTO extraction_folders(project,folder,enabled,revision,owner,model,space,nextAt)
                        VALUES(?,?,?,?,?,?,?,?)""", (project,folder,enabled,revision+1,actor["id"],model,
                                                     managed_space.configured_space(),time.time()+RESCAN))
                    db.execute("DELETE FROM extraction_seen WHERE project=? AND folder=?", (project,folder))
                    if enabled:
                        db.executemany("INSERT INTO extraction_seen VALUES(?,?,?,?)",
                                       ((project,folder,f["id"],f["etag"].strip('"')) for f in files.values()))
                    db.execute("""UPDATE extraction_jobs SET state='cancelled',error='文件夹自动提取授权已变化',token='',leaseUntil=0
                        WHERE project=? AND folder=? AND autoRevision>0 AND state IN ('queued','running')""",(project,folder))
            elif action == "asset-batch":
                import asset_model
                candidates,digest = _asset_selection(db,project,folder,files)
                if data.get("assetSnapshot") != digest:
                    raise ApiError(409,"目录内容或资产调查授权已变化，请刷新后重新确认")
                for fid, _ in candidates:
                    asset_model.set_grant(db,user,project,files[fid],True,expected_revision=0)
                granted = len(candidates)
            else:
                if action == "batch" and data.get("batchSnapshot") != _batch_digest(project,folder,files):
                    raise ApiError(409,"所选目录的资料版本已变化，请刷新后重新确认")
                for item in files.values():
                    if data.get("fileId") and item["id"] != data["fileId"]:
                        continue
                    if action == "cancel":
                        db.execute("""UPDATE extraction_jobs SET state='cancelled',error='负责人已停止处理',token='',leaseUntil=0
                            WHERE project=? AND file=? AND etag=? AND state IN ('queued','running')""",
                                   (project,item["id"],item["etag"].strip('"')))
                    else:
                        _consider(db,project,folder,item,actor["id"],0,action)
            purpose = "资产调查" if action=="asset-batch" else "台账候选"
            business.append_audit(db,actor,"extraction."+action,project,folder,
                                  f"{purpose} · {model_permissions.model()} · {granted if action=='asset-batch' else len(files)} 份")
        result = _snapshot(db,project,folder,crumbs,files,actor,can_manage)
    if granted:
        from asset_agent import wake
        wake()
    return result | {"assetGranted":granted}


def _scan(db, rule):
    p, folder = rule["project"], rule["folder"]
    user = _principal(db,rule["owner"])
    actor, _ = _actor(db,user,p,True)
    if rule["model"] != model_permissions.model() or rule["space"] != managed_space.configured_space():
        raise ApiError(403,"处理服务或资料空间已变化，请重新开启")
    _, files = _tree(db,p,project_cloud(db,p,None),folder,actor)
    with business._transaction(db,True):
        _actor(db,user,p,True)
        current = _rule(db,p,folder)
        if not current["enabled"] or current["revision"] != rule["revision"]:
            return
        seen = dict(db.execute("SELECT file,etag FROM extraction_seen WHERE project=? AND folder=?", (p,folder)))
        for f in files.values():
            etag = f["etag"].strip('"')
            if seen.get(f["id"]) != etag:
                _consider(db,p,folder,f,actor["id"],rule["revision"],"auto")
                db.execute("INSERT OR REPLACE INTO extraction_seen VALUES(?,?,?,?)", (p,folder,f["id"],etag))
        db.execute("UPDATE extraction_folders SET error='' WHERE project=? AND folder=?", (p,folder))


def _run(db, job, token):
    p, file, etag = job["project"], job["file"], job["etag"]
    user = _principal(db,job["owner"])
    def verify(conn, cloud):
        # Do remote I/O before the last permission read. During the commit the
        # storage check has just completed and only local guards belong under the write lock.
        if cloud is not None:
            meta = cloud.metadata(file)
            if not same_version(meta["etag"],etag):
                raise ApiError(409,"原件版本已更新")
            if job["folder"] != "root":
                parent = meta.get("parentId","root")
                if parent != job["folder"] and (parent == "root" or job["folder"] not in
                        {c["id"] for c in cloud.list_folder(parent)["breadcrumbs"]}):
                    raise ApiError(409,"原件已移出授权文件夹")
        _actor(conn,user,p,True)
        managed_space.require_reference(conn,user,p,file)
        if job["space"] != managed_space.configured_space() or job["model"] != model_permissions.model():
            raise ApiError(403,"资料空间或处理服务已变化")
        row = conn.execute("SELECT token,state FROM extraction_jobs WHERE rowid=?", (job["jobId"],)).fetchone()
        if not row or row["token"] != token or row["state"] != "running":
            raise ApiError(409,"处理已停止或已由其他任务接手")
        if job["autoRevision"]:
            rule = _rule(conn,p,job["folder"])
            if not rule or not rule["enabled"] or rule["revision"] != job["autoRevision"]:
                raise ApiError(403,"文件夹自动提取已停用")
        # An explicit exclusion of this file version has priority over its folder.
        grant = conn.execute("""SELECT enabled,revision FROM model_grants WHERE project=? AND file=? AND etag=? AND purpose=? AND model=?""",
                             model_permissions.keys(p,file,etag)).fetchone()
        # A bulk grant for another service cannot reinstate an individually
        # excluded file. An explicit grant to the new service can do so.
        revoked = grant is None and conn.execute("""SELECT 1 FROM model_grants
            WHERE project=? AND file=? AND etag=? AND purpose=? AND enabled=0 LIMIT 1""",
            (p,file,etag,model_permissions.PURPOSE)).fetchone()
        if revoked or (grant and not grant["enabled"]):
            raise ApiError(403,"此版本的外部处理授权已撤回")
        return grant["revision"] if grant else 0
    result = model_permissions.dispatch(db,user,"POST",dict(projectId=p,fileId=file,etag=etag,
                    expectedActorId=user["id"],action="run"),folder_guard=verify)
    return result["count"]


def tick(db):
    now = time.time()
    with business._transaction(db,True):
        rule = db.execute("SELECT * FROM extraction_folders WHERE enabled=1 AND nextAt<=? ORDER BY nextAt LIMIT 1",(now,)).fetchone()
        if rule:
            db.execute("UPDATE extraction_folders SET nextAt=? WHERE project=? AND folder=?",(now+RESCAN,rule["project"],rule["folder"]))
    if rule:
        try:
            _scan(db,rule)
        except (ApiError,business.BusinessError,OSError) as exc:
            permission = getattr(exc,"status",503) == 403
            with business._transaction(db,True):
                db.execute("""UPDATE extraction_folders SET enabled=?,revision=revision+?,error=?
                              WHERE project=? AND folder=? AND revision=?""",
                           (int(not permission),int(permission),"授权已变化，请重新开启" if permission else "读取文件夹失败，稍后重试",
                            rule["project"],rule["folder"],rule["revision"]))
    with business._transaction(db,True):
        db.execute("""UPDATE extraction_jobs SET state='cancelled',error='提取服务已更换，请重新确认处理范围',
                      token='',leaseUntil=0 WHERE model<>? AND state IN ('queued','running')""",
                   (model_permissions.model(),))
        job = db.execute("""SELECT rowid AS jobId,* FROM extraction_jobs WHERE state='queued'
                            OR (state='running' AND leaseUntil<=?) ORDER BY rowid LIMIT 1""",(time.time(),)).fetchone()
        if not job:
            return bool(rule)
        token = uuid4().hex
        db.execute("UPDATE extraction_jobs SET state='running',token=?,leaseUntil=? WHERE rowid=?",(token,time.time()+LEASE,job["jobId"]))
    try:
        count = _run(db,job,token)
        state, error = "done",""
    except model_permissions.InProgress:
        with business._transaction(db,True):
            db.execute("UPDATE extraction_jobs SET leaseUntil=? WHERE rowid=? AND token=?",
                       (time.time()+10,job["jobId"],token))
        return True
    except Exception as exc:
        status = getattr(exc,"status",500)
        reason, _ = space_sync._reason(exc)
        state = "cancelled" if status in (403,404,409) else "failed"
        error = str(exc) if state=="cancelled" and isinstance(exc,(ApiError,business.BusinessError)) else reason
        count = 0
    with business._transaction(db,True):
        db.execute("""UPDATE extraction_jobs SET state=?,error=?,count=?,token='',leaseUntil=0
                      WHERE rowid=? AND token=?""",(state,error,count,job["jobId"],token))
    return True


def start(database):
    # Keep slow document processing independent of session sync and cloud discovery.
    def work():
        while True:
            try:
                with closing(sqlite3.connect(database,timeout=20)) as db:
                    db.row_factory = sqlite3.Row
                    db.execute("PRAGMA foreign_keys=ON")
                    progressed = tick(db)
                if not progressed:
                    time.sleep(3)
            except Exception as exc:
                logging.warning("文件夹资料处理暂缓 (%s)",type(exc).__name__)
                time.sleep(5)
    threading.Thread(target=work,name="folder-extraction",daemon=True).start()
