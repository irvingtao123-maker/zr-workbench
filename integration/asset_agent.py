"""Product investigations across the workbench's bound file space and approved public sources."""
from contextlib import closing
from collections import defaultdict
from decimal import Decimal
from datetime import date, timedelta
from hashlib import sha256
import json
import logging
import re
import sqlite3
import threading
import time
from uuid import uuid4

import asset_discovery
import asset_public_research as public
import business
import case_nodes
import managed_folders
import managed_space
from managed_workflow import project_cloud
from server import ApiError, same_version


LOCAL_INTERVAL = 60
PUBLIC_INTERVAL = 86400
_events = {name: threading.Event() for name in ("local", "public", "model")}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS asset_public_jobs(
        project TEXT NOT NULL REFERENCES biz_projects(id), product TEXT NOT NULL,
        query TEXT NOT NULL, terms TEXT NOT NULL, fileId TEXT NOT NULL, etag TEXT NOT NULL,
        owner TEXT NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL,
        state TEXT NOT NULL, nextAt REAL NOT NULL DEFAULT 0, lease TEXT NOT NULL DEFAULT '',
        attempts INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL DEFAULT '{}', detail TEXT NOT NULL DEFAULT '',
        checkedAt TEXT NOT NULL DEFAULT '', inputKey TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(project,product))""")
    db.execute("""CREATE TABLE IF NOT EXISTS asset_gap_tasks(
        project TEXT NOT NULL REFERENCES biz_projects(id), fact TEXT NOT NULL, task TEXT NOT NULL REFERENCES case_actions(id),
        PRIMARY KEY(project,fact))""")
    asset_discovery.init(db)
    import asset_model
    asset_model.init(db)
    asset_model.install_grant_guards(db,"public")


def wake():
    for event in _events.values():
        event.set()


def _access(db,user,p,write=False):
    scope=business.require_project(db,user,p,write)
    actor=business.session(db,user)
    if actor["role"]=="client" or not managed_space.managed_project(db,p):
        raise ApiError(403,"调查记录仅对获准的项目组成员开放")
    return scope,actor


def catalog(db,p,cloud,actor=None):
    files={}
    directories=None
    for item in cloud.list_files():
        fid=item["id"]
        if actor is not None:
            if not managed_space.can_reference(db,actor,p,fid):
                continue
            try:
                meta=cloud.check_listed(item)
            except (ApiError,business.BusinessError) as exc:
                if exc.status in (403,404,409):
                    continue
                raise
        else:
            meta=item
        displayed=managed_space.display_metadata(db,p,fid,meta)
        if actor is not None and meta.get("parentId"):
            if directories is None:
                directories=managed_folders.policies(db,p)
            location=managed_folders.file_location(meta,actor,directories,displayed["name"])
            if "path" in location:
                displayed=dict(displayed,displayPath=location["path"])
        files[fid]=displayed
    return files


def _ledger_confirmation(db,p,files,snap):
    """Reuse an audited transaction only when its identity and every extracted source agree."""
    import reconciliation
    products={v["id"]:v for v in snap["products"]}
    def anchor(src):
        loc=src["location"]
        match=re.fullmatch(r"(.+)![A-Z]+([1-9][0-9]*)",loc)
        return src["fileId"],src["etag"].strip('"'),(match.groups() if match else loc)
    _,verified,_=reconciliation._book(db,p,files)
    by_identity=defaultdict(list)
    for tx in verified.values():
        if tx["reference"]:
            by_identity[(tx["observer"],tx["reference"],tx["payer"],tx["payee"],tx["currency"],
                         tx["date"],Decimal(tx["amount"]),tx["direction"])].append(tx)
    for fact in snap["facts"]:
        if fact["kind"] not in asset_discovery.CASH or fact["status"]!="candidate" or fact["reviewedBy"] or not fact["reference"]:
            continue
        product=products.get(fact["productId"])
        if not product or product["ambiguous"] or not fact["amount"]:
            continue
        matches=by_identity.get((product["name"],fact["reference"],fact["subject"],fact["target"],
                                fact["currency"],fact["date"],Decimal(fact["amount"]),fact["kind"]),[])
        if len(matches)==1:
            tx=matches[0]
            if {anchor(s) for s in fact["sources"]} <= {anchor(s) for s in tx["evidence"]}:
                fact.update(status="confirmed",reviewedBy="资金核对台账",ledgerTransactionId=tx["id"])


def _approved_source(product,job):
    return product and not product["ambiguous"] and any(
        s["fileId"]==job["fileId"] and same_version(s["etag"],job["etag"]) for s in product["sources"])


def _manager_active(db,p,uid,file_id):
    import asset_model
    return asset_model._owner_allowed(db,p,file_id,uid)


def _public_view(db,p,products,files):
    visible={}
    for row in db.execute("SELECT * FROM asset_public_jobs WHERE project=?",(p,)):
        product=products.get(row["product"])
        if not product:
            continue
        enabled=bool(row["enabled"])
        current=(bool(_approved_source(product,row)) and row["fileId"] in files and
                 _manager_active(db,p,row["owner"],row["fileId"]))
        state=row["state"] if current or not enabled else "stale"
        visible[row["product"]]=dict(enabled=enabled and current,revision=row["revision"],
            state=state,query=row["query"] if current else product["name"],terms=json.loads(row["terms"]) if current else [],
            detail=row["detail"] if current else "授权人或产品依据已变化，请由项目负责人重新确认。",
            checkedAt=row["checkedAt"] if current else "",results=json.loads(row["result"]) if enabled and current else {})
    return visible


def _configure_public(db,actor,p,product,data,action):
    pid=product["id"]
    row=db.execute("SELECT * FROM asset_public_jobs WHERE project=? AND product=?",(p,pid)).fetchone()
    rev=row["revision"] if row else 0
    if data.get("revision",0)!=rev:
        raise ApiError(409,"外查授权已变化，请刷新后再操作")
    if action=="revoke-public":
        if row:
            db.execute("""UPDATE asset_public_jobs SET enabled=0,revision=revision+1,state='off',
                terms='[]',result='{}',checkedAt='',detail='',lease='' WHERE project=? AND product=?""",(p,pid))
    elif action=="refresh-public":
        if not row or not row["enabled"] or not _approved_source(product,row):
            raise ApiError(409,"请先确认本版本的外查授权")
        if row["state"]!="running":
            db.execute("UPDATE asset_public_jobs SET nextAt=0,state='queued' WHERE project=? AND product=?",(p,pid))
    else:
        name=business._string(data.get("query"),"产品检索词",100,True)
        if product["ambiguous"] or name!=product["name"] or not product["sources"]:
            raise ApiError(400,"请使用当前原件能够识别的完整产品名，先核对同名或期次疑义")
        terms=data.get("terms",[])
        if not isinstance(terms,list) or len(terms)>12 or not all(isinstance(t,str) for t in terms):
            raise ApiError(400,"关联机构检索词格式无效")
        previous=json.loads(row["result"]) if row and row["enabled"] and _approved_source(product,row) else {}
        evidenced={v["name"] for v in previous.get("nextTerms",[])}
        if not set(terms).issubset(evidenced|{name}):
            raise ApiError(400,"关联机构需有当前公告原文依据")
        try:
            approved=sorted({public._name(t) for t in [name,*terms]})
        except ValueError as exc:
            raise ApiError(400,str(exc)) from None
        source=product["sources"][0]
        db.execute("""INSERT INTO asset_public_jobs(project,product,query,terms,fileId,etag,owner,enabled,revision,state)
            VALUES(?,?,?,?,?,?,?,1,?,'queued') ON CONFLICT(project,product) DO UPDATE SET
            query=excluded.query,terms=excluded.terms,fileId=excluded.fileId,etag=excluded.etag,owner=excluded.owner,
            enabled=1,revision=excluded.revision,state='queued',nextAt=0,lease='',attempts=0,
            result='{}',detail='',checkedAt='',inputKey=''""",
            (p,pid,name,json.dumps(approved,ensure_ascii=False),source["fileId"],source["etag"],actor["id"],rev+1))
    business.append_audit(db,actor,"asset."+action,p,pid,product["name"])


def _gap_key(fact):
    src=fact["sources"][0]
    values=[fact["productId"],fact["label"],src["fileId"],src["etag"],src["location"],src["quote"]]
    return sha256(json.dumps(values,ensure_ascii=False).encode()).hexdigest()


def _assign(db,user,actor,p,data,fact):
    if fact["kind"]!="gap" or not fact["sources"] or fact["status"]=="rejected":
        raise ApiError(400,"请从待补证事项建立跟进")
    assignee=business._string(data.get("assigneeId"),"经办人",200,True)
    due=case_nodes._date(data)
    key=_gap_key(fact)
    existing=db.execute("""SELECT t.task,a.assigneeId,a.dueDate FROM asset_gap_tasks t
        JOIN case_actions a ON t.task=a.id WHERE t.project=? AND t.fact=?""",(p,key)).fetchone()
    if existing:
        if (existing["assigneeId"],existing["dueDate"])!=(assignee,due):
            raise ApiError(409,"此项已派工，请到项目跟进办理移交或改期")
        return {"ok":True,"taskId":existing["task"]}
    src=fact["sources"][0]
    base=dict(projectId=p,expectedActorId=actor["id"],requestId="asset-"+key)
    note=case_nodes.dispatch(db,user,"POST",dict(base,action="add-note",fileId=src["fileId"],etag=src["etag"],
        location=src["location"][:200],note=(fact["label"]+"\n"+src["quote"])[:3900]))
    result=case_nodes.dispatch(db,user,"POST",dict(base,action="note-task",noteId=note["noteId"],
        nodeTitle="资产调查补证",title=fact["label"][:200],assigneeId=assignee,dueDate=due))
    db.execute("INSERT INTO asset_gap_tasks VALUES(?,?,?)",(p,key,result["taskId"]))
    return result


def dispatch(db,user,method,data):
    import asset_model
    p=business._string(data.get("projectId"),"项目编号",128,True)
    if data.get("expectedActorId")!=user["id"]:
        raise ApiError(409,"当前身份已变化，请刷新")
    write=method=="POST"
    _,actor=_access(db,user,p,write)
    if write and data.get("action") in ("revoke-public","revoke-model"):
        # Stopping external access must also work while the original or the cloud is offline.
        with business._transaction(db,True):
            scope,actor=_access(db,user,p,True)
            business._project_manager(scope)
            if data["action"]=="revoke-public":
                pid=business._string(data.get("productId"),"产品编号",180,True)
                _configure_public(db,actor,p,{"id":pid,"name":"取消公开检索"},data,data["action"])
                result={"ok":True}
            else:
                fid=business._string(data.get("fileId"),"文件编号",512,True)
                etag=business._string(data.get("etag"),"文件版本",512,True)
                meta={"id":fid,"etag":etag}
                if data.get("model")!=asset_model.status(db,p,meta)["model"]:
                    raise ApiError(409,"模型配置已变化，请刷新授权信息")
                result=asset_model.set_grant(db,user,p,meta,False,data.get("revision",0))
        wake()
        return result
    cloud=project_cloud(db,p,None)
    files=catalog(db,p,cloud,actor)
    with business._transaction(db,write):
        scope,actor=_access(db,user,p,write)
        files={fid:f for fid,f in files.items() if managed_space.can_reference(db,actor,p,fid)}
        allowed=asset_model.allowed_models(db,p)
        snap=asset_discovery.snapshot(db,p,files,allowed_models=allowed)
        _ledger_confirmation(db,p,files,snap)
        products={v["id"]:v for v in snap["products"]}
        facts={v["id"]:v for v in snap["facts"]}
        if not write:
            tasks=dict(db.execute("SELECT fact,task FROM asset_gap_tasks WHERE project=?",(p,)))
            return dict(snap,actorId=actor["id"],canEdit=case_nodes._manage(scope),
                canManageResearch=scope["access"]=="manager" and not scope["archived"],
                assignees=[m for m in case_nodes._members(db,p,actor).values() if m["role"]!="client"],
                publicResearch=_public_view(db,p,products,files),
                modelFiles={fid:asset_model.status(db,p,meta) for fid,meta in files.items()},
                gapTasks={f["id"]:tasks[k] for f in facts.values() if f["kind"]=="gap" and f["sources"]
                          and (k:=_gap_key(f)) in tasks})
        action=data.get("action")
        if action=="authorize-model":
            meta=files.get(business._string(data.get("fileId"),"文件编号",512,True))
            if not meta or not same_version(meta["etag"],business._string(data.get("etag"),"文件版本",512,True)):
                raise ApiError(409,"原件已变化，请重新选择")
            if data.get("model")!=asset_model.status(db,p,meta)["model"]:
                raise ApiError(409,"模型配置已变化，请刷新授权信息")
            result=asset_model.set_grant(db,user,p,meta,True,data.get("revision",0))
        else:
            pid=business._string(data.get("productId",""),"产品编号",180)
            if action in ("authorize-public","refresh-public"):
                business._project_manager(scope)
                if pid not in products:
                    raise ApiError(409,"产品识别依据已变化，请刷新")
                _configure_public(db,actor,p,products[pid],data,action)
                result={"ok":True}
            elif action=="assign-product":
                fid=business._string(data.get("factId"),"调查记录",180,True)
                reason=business._string(data.get("reason"),"归属依据",600,True)
                result={"productId":asset_discovery.assign_product(db,p,files,fid,pid,reason,actor["id"],allowed_models=allowed)}
                business.append_audit(db,actor,"asset.assign-product",p,fid,reason)
            elif action in ("review","task"):
                fact=facts.get(business._string(data.get("factId"),"调查记录",180,True))
                if not fact or (fact["productId"] or "")!=pid:
                    raise ApiError(409,"调查记录或版本已变化，请重新查看")
                if action=="task":
                    return _assign(db,user,actor,p,data,fact)
                decision=data.get("decision")
                if data.get("expectedStatus")!=fact["status"]:
                    raise ApiError(409,"其他经办人已更新这条记录，请刷新后核对")
                if fact.get("ledgerTransactionId"):
                    raise ApiError(409,"这笔收付已在资金核对台账确认，请在原台账中复核")
                result={"status":asset_discovery.review(db,p,files,fact["id"],
                    "reset" if decision=="pending" else decision,actor["id"],allowed_models=allowed)}
                business.append_audit(db,actor,"asset.review",p,fact["id"],result["status"])
            else:
                raise ApiError(400,"调查操作无效")
    wake()
    return result


def _job_source(db,p,cloud,row):
    owner=business._user(db,row["owner"])
    if not owner or owner["status"]!="active":
        return False
    try:
        scope,_=_access(db,owner,p,True)
        if scope["access"]!="manager" or not managed_space.can_reference(db,owner,p,row["fileId"]):
            return False
        meta=cloud.check_read(row["fileId"])
        return same_version(meta["etag"],row["etag"])
    except (business.BusinessError,ApiError) as exc:
        if exc.status in (401,403,404,409):
            return False
        raise


def public_tick(db,p,cloud,files):
    import asset_model
    now=time.time()
    rows=db.execute("SELECT * FROM asset_public_jobs WHERE project=? AND enabled=1 ORDER BY nextAt",(p,)).fetchall()
    if not rows:
        return
    snap=asset_discovery.snapshot(db,p,files,allowed_models=asset_model.allowed_models(db,p))
    products={v["id"]:v for v in snap["products"]}
    for row in rows:
        pid=row["product"]
        if not _approved_source(products.get(pid),row) or not _job_source(db,p,cloud,row):
            with db:
                db.execute("""UPDATE asset_public_jobs SET enabled=0,revision=revision+1,state='stale',
                    detail='授权人或原件已变化，请重新授权。',result='{}',lease=''
                    WHERE project=? AND product=? AND revision=?""",(p,pid,row["revision"]))
            continue
        fact_ids=sorted(f["id"] for f in snap["facts"] if f["productId"]==pid)
        inputs=sha256(json.dumps(fact_ids).encode()).hexdigest()
        if row["nextAt"]>now and not (row["state"] in ("complete","partial","empty") and row["inputKey"]!=inputs):
            continue
        token=uuid4().hex
        with db:
            claimed=db.execute("""UPDATE asset_public_jobs SET state='running',lease=?,nextAt=?
                WHERE project=? AND product=? AND revision=? AND enabled=1 AND lease=? AND nextAt=?""",
                (token,now+600,p,pid,row["revision"],row["lease"],row["nextAt"])).rowcount
        if not claimed:
            continue
        def authorized(term):
            latest=db.execute("""SELECT * FROM asset_public_jobs WHERE project=? AND product=? AND
                enabled=1 AND revision=? AND lease=?""",(p,pid,row["revision"],token)).fetchone()
            if not latest or term not in json.loads(latest["terms"]) or not _job_source(db,p,cloud,latest):
                return False
            # A model-only product indication may itself have been withdrawn since this job began.
            current=asset_discovery.snapshot(db,p,files,allowed_models=asset_model.allowed_models(db,p))
            return any(v["id"]==pid and _approved_source(v,latest) for v in current["products"])
        try:
            since=None
            if row["checkedAt"] and row["state"] not in ("queued","retry","running"):
                since=(date.fromisoformat(row["checkedAt"][:10])-timedelta(days=1)).isoformat()
            result=public.research(row["query"],allowed_terms=json.loads(row["terms"]),since=since,authorize=authorized)
            if not authorized(row["query"]):
                raise PermissionError()
            retry=result.get("retryable",False)
            state=("partial" if not result["complete"] else "complete") if result["sources"] else ("partial" if not result["complete"] else "empty")
            detail="；".join(result.get("notices",[]))
            checked=business._now()
            old=json.loads(row["result"])
            sources={s["id"]:{**s,"change":"previous"} for s in old.get("sources",[])}
            for src in result["sources"]:
                prev=sources.get(src["id"])
                src["change"]="new" if not prev else ("updated" if src["sha256"]!=prev["sha256"] else "current")
                src["firstSeenAt"]=prev.get("firstSeenAt",prev["retrievedAt"]) if prev else checked
                sources[src["id"]]=src
            result["sources"]=sorted(sources.values(),key=lambda s:(s["publishedAt"],s["id"]),reverse=True)
            result["since"]=since
            if sources and state=="empty":
                state="complete"
            payload=json.dumps(result,ensure_ascii=False)
        except PermissionError:
            # A changed grant cannot publish or reopen a revoked result.
            with db:
                db.execute("""UPDATE asset_public_jobs SET enabled=0,revision=revision+1,state='stale',result='{}',
                    lease='',detail='外查授权已变化。' WHERE project=? AND product=? AND lease=?""",(p,pid,token))
            return
        except (public.ResearchUnavailable,ValueError,OSError,ApiError,business.BusinessError):
            retry=True
            state,detail,payload,checked="retry","公开来源暂未完成查询，将自动重试。",row["result"],row["checkedAt"]
        attempts=row["attempts"]+1 if retry else 0
        after=min(21600,60*2**min(attempts,8)) if retry else PUBLIC_INTERVAL
        with db:
            db.execute("""UPDATE asset_public_jobs SET state=?,result=?,detail=?,checkedAt=?,nextAt=?,attempts=?,
                lease='',inputKey=? WHERE project=? AND product=? AND enabled=1 AND revision=? AND lease=?""",
                (state,payload,detail,checked,time.time()+after,attempts,inputs,p,pid,row["revision"],token))
        return


def start(database):
    import asset_model
    def run(kind):
        event=_events[kind]
        while True:
            event.clear()
            delay=LOCAL_INTERVAL
            try:
                p=managed_space.configured_project()
                if p:
                    with closing(sqlite3.connect(database,timeout=20)) as db:
                        db.row_factory=sqlite3.Row
                        db.execute("PRAGMA foreign_keys=ON")
                        project=db.execute("SELECT archived FROM biz_projects WHERE id=?",(p,)).fetchone()
                        if project and not project["archived"]:
                            enabled=(kind=="local" or (kind=="public" and db.execute(
                                "SELECT 1 FROM asset_public_jobs WHERE project=? AND enabled=1 LIMIT 1",(p,)).fetchone())
                                or (kind=="model" and asset_model.pending(db,p)))
                            if enabled:
                                cloud=project_cloud(db,p,None)
                                files=catalog(db,p,cloud)
                                if kind=="local":
                                    if asset_discovery.sync(db,p,cloud,files)>=8:
                                        delay=1
                                elif kind=="public":
                                    public_tick(db,p,cloud,files)
                                else:
                                    asset_model.tick(db,p,cloud,files)
            except Exception as exc:
                logging.warning("调查后台任务 %s 暂未完成 (%s)",kind,type(exc).__name__)
            event.wait(delay)
    for kind in _events:
        threading.Thread(target=run,args=(kind,),name="asset-"+kind,daemon=True).start()
