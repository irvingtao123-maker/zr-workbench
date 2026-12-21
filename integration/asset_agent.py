"""Product investigations across the workbench's bound file space and approved public sources."""
from contextlib import closing
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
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

import asset_alerts
import asset_discovery
import project_facts
import asset_public_research as public
import business
import case_catalog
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
    columns={r[1] for r in db.execute("PRAGMA table_info(asset_public_jobs)")}
    for name,declaration in (("expires","REAL NOT NULL DEFAULT 0"),("approvalKey","TEXT NOT NULL DEFAULT ''"),
                             ("oneShot","INTEGER NOT NULL DEFAULT 0")):
        if name not in columns:
            db.execute(f"ALTER TABLE asset_public_jobs ADD COLUMN {name} {declaration}")
    db.execute("""CREATE TABLE IF NOT EXISTS asset_gap_tasks(
        project TEXT NOT NULL REFERENCES biz_projects(id), fact TEXT NOT NULL, task TEXT NOT NULL REFERENCES case_actions(id),
        PRIMARY KEY(project,fact))""")
    db.execute("""CREATE TABLE IF NOT EXISTS asset_public_decisions(
        project TEXT NOT NULL,product TEXT NOT NULL,fileId TEXT NOT NULL,etag TEXT NOT NULL,
        source TEXT NOT NULL,digest TEXT NOT NULL,decision TEXT NOT NULL,task TEXT REFERENCES case_actions(id),
        actor TEXT NOT NULL,at TEXT NOT NULL,PRIMARY KEY(project,product,fileId,etag,source,digest))""")
    db.execute("""CREATE TABLE IF NOT EXISTS asset_public_runs(
        project TEXT NOT NULL,product TEXT NOT NULL,fileId TEXT NOT NULL,etag TEXT NOT NULL,
        at TEXT NOT NULL,state TEXT NOT NULL,added INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS asset_runs_product ON asset_public_runs(project,product,fileId,etag,at DESC)")
    db.execute("""CREATE TABLE IF NOT EXISTS asset_posted_cash(
        project TEXT NOT NULL, fact TEXT NOT NULL, entry TEXT NOT NULL REFERENCES biz_entries(id), PRIMARY KEY(project,fact))""")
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


def catalog(db,p,cloud,actor=None,desk=False,extra_file=None):
    files={}
    directories=None
    allowed=case_catalog.scope_files(db,p)
    if allowed is not None and desk:
        # The desk projects structured records, not the entire file queue. Verify the originals
        # used by this projection, including the declaration that introduces the case products.
        refs={row[0] for row in db.execute("""SELECT fileId FROM discovery_versions WHERE project=:p
            AND format=:f AND state='ready' AND
            (json_array_length(payload,'$.products')>0 OR json_array_length(payload,'$.facts')>0
             OR json_array_length(payload,'$.supplements')>0 OR json_array_length(payload,'$.fields')>0)
            UNION SELECT fileId FROM discovery_enrichment WHERE project=:p
            UNION SELECT a.file FROM case_actions a JOIN asset_gap_tasks t ON a.id=t.task
              WHERE t.project=:p AND a.file IS NOT NULL
            UNION SELECT a.file FROM case_actions a JOIN asset_public_decisions d ON a.id=d.task
              JOIN asset_public_jobs j ON j.project=d.project AND j.product=d.product AND j.fileId=d.fileId AND j.etag=d.etag
              WHERE d.project=:p AND a.file IS NOT NULL AND j.enabled=1
            UNION SELECT fileId FROM recon_rows WHERE project=:p""",{"p":p,"f":asset_discovery.FORMAT})}
        refs.update((case_catalog.statement_id(db,p),extra_file))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_asset_links'").fetchone():
            # 手工关联的标的证据也可能是无法抽取结构化字段的扫描件。
            refs.update(row[0] for row in db.execute("""SELECT file FROM case_asset_links
                WHERE project=? AND type='material' AND revoked IS NULL""",(p,)))
        allowed.intersection_update(refs)
    if allowed is not None and not allowed:
        return files
    if allowed is not None and isinstance(cloud,managed_space.ProjectSpace):
        items=case_catalog.find_current_files(db,p,cloud,allowed) if desk else cloud.find_files(allowed)
    else:
        items=cloud.list_files()
    items=[item for item in items if (allowed is None or item["id"] in allowed)
           and (actor is None or managed_space.can_reference(db,actor,p,item["id"]))]
    def checked(item):
        try:
            return cloud.check_listed(item)
        except (ApiError,business.BusinessError) as exc:
            if exc.status in (403,404,409):
                return None
            raise
    if actor is not None:
        if desk and allowed is not None and isinstance(cloud,managed_space.ProjectSpace) and len(items)>1:
            with ThreadPoolExecutor(max_workers=min(4,len(items))) as pool:
                items=list(pool.map(checked,items))
        else:
            items=map(checked,items)
    for meta in items:
        if meta is None:
            continue
        fid=meta["id"]
        displayed=managed_space.display_metadata(db,p,fid,meta)
        if actor is not None and meta.get("parentId"):
            if directories is None:
                directories=managed_folders.policies(db,p)
            location=managed_folders.file_location(meta,actor,directories,displayed["name"])
            if "path" in location:
                displayed=dict(displayed,displayPath=location["path"])
        files[fid]=displayed
    return files


def _ledger_confirmation(db,p,files,snap,verified=None):
    """Reuse an audited transaction only when its identity and every extracted source agree."""
    import reconciliation
    products={v["id"]:v for v in snap["products"]}
    def anchor(src):
        loc=src["location"]
        match=re.fullmatch(r"(.+)![A-Z]+([1-9][0-9]*)",loc)
        return src["fileId"],src["etag"].strip('"'),(match.groups() if match else loc)
    if verified is None:
        _,verified,_=reconciliation._book(db,p,files)
    by_identity=defaultdict(list)
    for tx in verified.values():
        if tx["reference"]:
            cash_direction={"refund-in":"income","refund-out":"expense"}.get(tx["direction"],tx["direction"])
            by_identity[(tx["observer"],tx["reference"],tx["payer"],tx["payee"],tx["currency"],
                         tx["date"],Decimal(tx["amount"]),cash_direction)].append(tx)
    for fact in snap["facts"]:
        if fact["kind"] not in asset_discovery.CASH or fact["status"] not in ("confirmed","candidate") or not fact["reference"]:
            continue
        product=products.get(fact["productId"])
        if not product or product["ambiguous"] or not fact["amount"]:
            continue
        matches=by_identity.get((product["name"],fact["reference"],fact["subject"],fact["target"],
                                fact["currency"],fact["date"],Decimal(fact["amount"]),fact["kind"]),[])
        if len(matches)==1:
            tx=matches[0]
            if {anchor(s) for s in fact["sources"]} <= {anchor(s) for s in tx["evidence"]}:
                fact.update(status="confirmed",reviewedBy=fact["reviewedBy"] or "资金核对台账",ledgerTransactionId=tx["id"])


def _post_cash(db,user,actor,project,product,fact,files):
    import ai_drafts
    if "flow" not in business.WRITE_TYPES[actor["role"]]:
        raise ApiError(403,"当前角色无权登记项目收付")
    if (not product or product["ambiguous"] or fact["status"] not in ("candidate","confirmed")
        or fact["kind"] not in ("income","expense") or fact["currency"]!="CNY"
        or not all(fact[k] for k in ("reference","date","subject","target","amount","sources"))):
        raise ApiError(409,"请先核清产品、流水号、收付账户、日期及人民币金额")
    ref=business.transfer_reference(fact["reference"])
    fields=dict(type="flow",cashDirection=fact["kind"],status=asset_discovery.CASH[fact["kind"]],
                amount=fact["amount"],date=fact["date"],fromParty=fact["subject"],toParty=fact["target"],
                transferRef=ref,clientVisible=False,title=product["name"]+" · "+fact["label"]+" · "+ref)
    rows=db.execute("""SELECT * FROM ai_drafts WHERE project=? AND kind='flow' AND
                       (transferRef=? OR (transferRef='' AND adopted IS NULL AND payload LIKE '%.xlsx%'))""",(project,ref))
    bank_cache={}
    others=[]
    for source_row in rows:
        if (source_row["file"] in files and same_version(source_row["etag"],files[source_row["file"]]["etag"])
                and ai_drafts._source_allowed(db,actor,source_row)):
            row=ai_drafts._bank_projection(db,source_row,bank_cache)
            if row["transferRef"]==ref:
                others.append(row)
    if others:
        related=ai_drafts._group(others)
        if related["cashConflict"] or any(related[k] and related[k]!=fields[k] for k in ai_drafts.CASH_FIELDS):
            raise ApiError(409,"同一流水号的资料记载不一致，请先在项目台账中核对")
    existing=db.execute("SELECT id FROM biz_entries WHERE projectId=? AND type='flow' AND deleted=0 AND transferRef=?",(project,ref)).fetchone()
    if existing:
        entry=business._entry(db,project,existing[0])
        if (not ai_drafts._visible_entries(db,actor,[entry]) or entry["clientVisible"] or not entry["amount"]
            or Decimal(entry["amount"])!=Decimal(fields["amount"])
            or any(entry[k]!=fields[k] for k in ("cashDirection","status","date","fromParty","toParty"))):
            raise ApiError(409,"该流水号已有登记，请由有权限的经办人核对原记录")
    else:
        entry=business.dispatch(db,user,"entries","POST",dict(fields,projectId=project,source=fact["sources"][0]["name"]))["entry"]
    if fact.get("officialEntryId")==entry["id"]:
        return {"entryId":entry["id"]}
    all_sources=asset_discovery._unique(fact["sources"]+fact.get("attributionSources",[]))
    for src in all_sources:
        # Every source that determined the amount or its ownership protects the resulting official entry.
        key=sha256(json.dumps([entry["id"],src],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        cited_fields=fields if src in fact["sources"] else dict(type="flow",title="产品归属依据")
        payload=dict(entry=dict(cited_fields,source=src["name"]),location=src["location"],quote=src["quote"])
        db.execute("""INSERT OR IGNORE INTO ai_drafts(id,binding,project,file,etag,kind,payload,created,adopted,transferRef)
            VALUES(?,?,?,?,?,'flow',?,?,?,?)""",("asset-post-"+key,"asset-posted:"+project,project,src["fileId"],src["etag"],
            json.dumps(payload,ensure_ascii=False),business._now(),entry["id"],ref))
    db.execute("INSERT OR REPLACE INTO asset_posted_cash VALUES(?,?,?)",(project,fact["id"],entry["id"]))
    business.append_audit(db,actor,"asset.post-cash",project,entry["id"],ref)
    return {"entryId":entry["id"]}


def _approval_key(product):
    return asset_discovery._id(*(product.get(k,"") for k in ("id","name","issuer","code","term")))


def _approved_source(product,job):
    return product and not product["ambiguous"] and (not job["expires"] or job["expires"]>time.time()) and (
        not job["approvalKey"] or job["approvalKey"]==_approval_key(product)) and any(
        s["fileId"]==job["fileId"] and same_version(s["etag"],job["etag"]) for s in product["sources"])


def _manager_active(db,p,uid,file_id):
    import asset_model
    return asset_model._owner_allowed(db,p,file_id,uid)


def _saved_public_result(payload):
    result=json.loads(payload)
    if not isinstance(result,dict):
        return {}
    if "sources" in result:
        # Older jobs may contain source identifiers without a saved disclosure record.
        sources=result["sources"]
        result["sources"]=[s for s in sources if isinstance(s,dict) and isinstance(s.get("id"),str) and s["id"]] if isinstance(sources,list) else []
    return result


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
            expires=row["expires"],oneShot=bool(row["oneShot"]),nextAt=row["nextAt"] if enabled and current and state not in ("paused","finished") else None,
            state=state,query=row["query"] if current else product["name"],terms=json.loads(row["terms"]) if current else [],
            detail=row["detail"] if current else "授权人或产品依据已变化，请由项目负责人重新确认。",
            checkedAt=row["checkedAt"] if current else "",results=_saved_public_result(row["result"]) if enabled and current else {})
        if current and enabled:
            source_key=(p,row["product"],row["fileId"],row["etag"])
            visible[row["product"]]["runs"]=[dict(r) for r in db.execute(
                "SELECT at,state,added FROM asset_public_runs WHERE project=? AND product=? AND fileId=? AND etag=? ORDER BY at DESC,rowid DESC LIMIT 12",source_key)]
            result=visible[row["product"]]["results"]
            if "sources" in result:
                asset_alerts.annotate(db,row,result["sources"],files)
                result["sources"]=[s for s in result["sources"] if not s.get("superseded")]
    return visible


def _decide_public(db,user,actor,p,product,data,files):
    """Only act on a current result of an active grant; preserve the cited version for handover."""
    if not product:
        raise ApiError(409,"产品依据已变化，请刷新")
    pid=product["id"]
    row=db.execute("SELECT * FROM asset_public_jobs WHERE project=? AND product=?",(p,pid)).fetchone()
    if (not row or not row["enabled"] or row["revision"]!=data.get("revision")
            or row["fileId"] not in files or not _approved_source(product,row)
            or not _manager_active(db,p,row["owner"],row["fileId"])):
        raise ApiError(409,"授权或产品依据已变化，请刷新")
    decision=business._choice(data.get("decision"),{"accept","dismiss"},"线索处理")
    sid=business._string(data.get("sourceId"),"公告编号",240,True)
    digest=business._string(data.get("digest"),"公告版本",80,True)
    sources=_saved_public_result(row["result"]).get("sources",[])
    asset_alerts.annotate(db,row,sources)
    hit=next((s for s in sources if not s.get("superseded") and s["id"]==sid and s.get("sha256")==digest),None)
    if not hit:
        raise ApiError(409,"公告已换版，请核对最新原文")
    key=(p,pid,row["fileId"],row["etag"],sid,digest)
    if hit.get("decision"):
        if hit["decision"]!=decision:
            raise ApiError(409,"此版本已处理，请刷新")
        return {"ok":True,"taskId":hit.get("taskId")}
    task=None
    if decision=="accept":
        from case_redact import mask_aliases
        assignee=business._string(data.get("assigneeId",actor["id"]),"经办人",200,True)
        if not case_nodes._members(db,p,actor).get(assignee,{}).get("canReview"):
            raise ApiError(400,"请选择有办理权限的项目团队成员")
        due=business._date(data.get("dueDate",""))
        requirement=mask_aliases(business._string(data.get("requirement",""),"核查要求",600)) or "核验公告原文及与本产品的关联，补充依据。"
        request="disclosure-"+sha256(json.dumps(key).encode()).hexdigest()
        base={"projectId":p,"expectedActorId":actor["id"],"requestId":request}
        title=str(hit.get("title") or "公开披露")
        ref=next(s for s in product["sources"] if s["fileId"]==row["fileId"] and same_version(s["etag"],row["etag"]))
        note=("产品："+product["name"]+"\n核查要求："+requirement+"\n公告："+title+
              "\n原文："+str(hit.get("url",""))+"\n第 "+str(hit.get("page") or 1)+" 页："+str(hit.get("quote","")))
        result=case_nodes.dispatch(db,user,"POST",dict(base,action="add-note",fileId=ref["fileId"],
            etag=ref["etag"],location=ref["location"][:200],note=note[:3800]))
        task=case_nodes.dispatch(db,user,"POST",dict(base,action="note-task",noteId=result["noteId"],
            nodeTitle="公开披露核查",title=("核查公告 · "+title)[:200],assigneeId=assignee,dueDate=due,
            dueBasis="项目核查安排" if due else ""))["taskId"]
    db.execute("INSERT INTO asset_public_decisions VALUES(?,?,?,?,?,?,?,?,?,?)",
               (*key,decision,task,actor["id"],business._now()))
    business.append_audit(db,actor,"asset.public-"+decision,p,pid,sid)
    return {"ok":True,"taskId":task}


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
    elif action=="pause-public":
        if not row or not row["enabled"] or row["state"] in ("paused","finished"):
            raise ApiError(409,"请刷新后检查跟踪状态")
        # A pause cancels the worker lease, but keeps evidence and the original authorization.
        db.execute("""UPDATE asset_public_jobs SET revision=revision+1,state='paused',lease=''
                      WHERE project=? AND product=?""",(p,pid))
    elif action=="resume-public":
        if (not row or not row["enabled"] or row["state"]!="paused" or not _approved_source(product,row)
                or not _manager_active(db,p,row["owner"],row["fileId"])):
            raise ApiError(409,"产品依据或授权已变更，请重新授权")
        db.execute("""UPDATE asset_public_jobs SET revision=revision+1,state='queued',nextAt=0,lease=''
                      WHERE project=? AND product=?""",(p,pid))
    elif action=="refresh-public":
        if row and row["oneShot"] and row["state"] in ("paused","finished"):
            raise ApiError(409,"单次检索已经结束，请重新授权")
        if row and row["state"]=="paused":
            raise ApiError(409,"请先恢复跟踪")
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
        days=data.get("days",30)
        if type(days) is not int or not 1<=days<=365 or data.get("mode","continuous") not in ("once","continuous"):
            raise ApiError(400,"请核对外查有效期和用途")
        db.execute("""INSERT INTO asset_public_jobs(project,product,query,terms,fileId,etag,owner,enabled,revision,state)
            VALUES(?,?,?,?,?,?,?,1,?,'queued') ON CONFLICT(project,product) DO UPDATE SET
            query=excluded.query,terms=excluded.terms,fileId=excluded.fileId,etag=excluded.etag,owner=excluded.owner,
            enabled=1,revision=excluded.revision,state='queued',nextAt=0,lease='',attempts=0,
            result='{}',detail='',checkedAt='',inputKey=''""",
            (p,pid,name,json.dumps(approved,ensure_ascii=False),source["fileId"],source["etag"],actor["id"],rev+1))
        db.execute("UPDATE asset_public_jobs SET expires=?,approvalKey=?,oneShot=? WHERE project=? AND product=?",
                   (time.time()+days*86400,_approval_key(product),int(data.get("mode")=="once"),p,pid))
    business.append_audit(db,actor,"asset."+action,p,pid,product["name"])


def _gap_key(fact):
    src=fact["sources"][0]
    values=[fact["productId"],fact["label"],src["fileId"],src["etag"],src["location"],src["quote"]]
    return sha256(json.dumps(values,ensure_ascii=False).encode()).hexdigest()


def _assign(db,user,actor,p,data,fact):
    if fact["kind"] not in ("gap","disposal","valuation") or not fact["sources"] or fact["status"]=="rejected":
        raise ApiError(400,"当前资料记录不能建立跟进")
    title=business._string(data.get("title",fact["label"]),"待办名称",200,True)
    assignee=business._string(data.get("assigneeId"),"经办人",200,True)
    due=case_nodes._date(data)
    key=_gap_key(fact)
    existing=db.execute("""SELECT t.task,a.title,a.assigneeId,a.dueDate FROM asset_gap_tasks t
        JOIN case_actions a ON t.task=a.id WHERE t.project=? AND t.fact=?""",(p,key)).fetchone()
    if existing:
        if (existing["title"],existing["assigneeId"],existing["dueDate"])!=(title,assignee,due):
            raise ApiError(409,"此项已派工，请到项目跟进办理移交或改期")
        return {"ok":True,"taskId":existing["task"]}
    src=fact["sources"][0]
    base=dict(projectId=p,expectedActorId=actor["id"],requestId="asset-"+key)
    note=case_nodes.dispatch(db,user,"POST",dict(base,action="add-note",fileId=src["fileId"],etag=src["etag"],
        location=src["location"][:200],note=(fact["label"]+"\n"+src["quote"])[:3900]))
    result=case_nodes.dispatch(db,user,"POST",dict(base,action="note-task",noteId=note["noteId"],
        nodeTitle={"gap":"资产调查补证","disposal":"资产处置","valuation":"资产估值"}[fact["kind"]],title=title,assigneeId=assignee,dueDate=due))
    db.execute("INSERT INTO asset_gap_tasks VALUES(?,?,?)",(p,key,result["taskId"]))
    return result


def dispatch(db,user,method,data):
    import asset_model
    p=business._string(data.get("projectId"),"项目编号",128,True)
    if data.get("expectedActorId")!=user["id"]:
        raise ApiError(409,"当前身份已变化，请刷新")
    write=method=="POST"
    _,actor=_access(db,user,p,write)
    if write and data.get("action") in ("pause-public","revoke-public","revoke-model"):
        # Stopping external access must also work while the original or the cloud is offline.
        with business._transaction(db,True):
            scope,actor=_access(db,user,p,True)
            business._project_manager(scope)
            if data["action"] in ("pause-public","revoke-public"):
                pid=business._string(data.get("productId"),"产品编号",180,True)
                label="暂停跟踪" if data["action"]=="pause-public" else "取消公开检索"
                _configure_public(db,actor,p,{"id":pid,"name":label},data,data["action"])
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
    files=catalog(db,p,cloud,actor,desk=data.get("view")=="desk" or write,extra_file=data.get("fileId"))
    with business._transaction(db,write):
        scope,actor=_access(db,user,p,write)
        files={fid:f for fid,f in files.items() if managed_space.can_reference(db,actor,p,fid)}
        view=data.get("view","") if not write else ""
        if view not in ("","files","desk","attribution"):
            raise ApiError(400,"资料视图无效")
        can_manage=scope["access"]=="manager" and not scope["archived"]
        if view=="files":
            _,listing=asset_discovery._docs(db,p,files,{})
            return dict(actorId=actor["id"],files=listing,canManageResearch=can_manage,
                        modelFiles={fid:asset_model.status(db,p,meta) for fid,meta in files.items()})
        allowed=asset_model.allowed_models(db,p)
        snap=asset_discovery.snapshot(db,p,files,allowed_models=allowed,
                                      include_fields=view=="desk" or data.get("action")=="review-field")
        if "opinion" not in business.READ_TYPES[actor["role"]]:
            snap["fields"]=[item for item in snap["fields"] if item["category"]!="意见争点"]
        if view=="desk":
            import case_sources
            case_sources.label_products(snap)
        if write and data.get("action")=="review-field":
            if not case_nodes._manage(scope):
                raise ApiError(403,"无资料复核权限")
            return project_facts.review(db,p,actor,snap["fields"],data)
        for field in snap["fields"]:
            field.pop("_key",None)
            field.pop("_basis",None)
        if view=="attribution":
            return dict(actorId=actor["id"],canEdit=case_nodes._manage(scope),
                        products=[{k:prod[k] for k in ("id","name","issuer","term","code")} for prod in snap["products"]
                                  if not prod["ambiguous"]],
                        facts=[fact for fact in snap["facts"] if not fact["productId"] and fact["ownership"]!="公司固有"])
        _ledger_confirmation(db,p,files,snap)
        products={v["id"]:v for v in snap["products"]}
        if write and data.get("action") in ("merge-alias","split-alias"):
            return asset_discovery.revise_alias(db,p,products,actor["id"],data)
        if write and data.get("action")=="batch-public":
            business._project_manager(scope)
            picks=data.get("items")
            if (data.get("provider")!="cninfo" or not isinstance(picks,list) or not 1<=len(picks)<=200
                    or not all(isinstance(i,dict) and isinstance(i.get("productId"),str) for i in picks)
                    or len({i["productId"] for i in picks})!=len(picks)):
                raise ApiError(400,"请逐项选择公告来源和产品")
            for item in picks:
                product=products.get(item["productId"])
                if (not product or not product["sources"] or item.get("basis")!=_approval_key(product)
                        or item.get("file")!=product["sources"][0]["fileId"]
                        or item.get("etag")!=product["sources"][0]["etag"]):
                    raise ApiError(409,"产品或依据已变化，请重新核对授权")
                _configure_public(db,actor,p,product,dict(query=item.get("query"),revision=item.get("revision"),
                                  days=data.get("days"),mode=data.get("mode")),"authorize-public")
            wake()
            return dict(authorized=len(picks))
        if not write and can_manage:
            for product in products.values():
                product["basis"]=_approval_key(product)
        import ai_drafts
        posted_rows=db.execute("""SELECT a.fact,e.* FROM asset_posted_cash a
            JOIN biz_entries e ON e.id=a.entry WHERE a.project=? AND e.deleted=0""",(p,))
        posted={row["fact"]:row for row in ai_drafts._visible_entries(db,actor,(business.legal_register.decode(r) for r in posted_rows))}
        for fact in snap["facts"]:
            row=posted.get(fact["id"])
            if (row and row["status"]==asset_discovery.CASH.get(fact["kind"]) and row["amount"]
                    and Decimal(row["amount"])==Decimal(fact["amount"])
                    and all(row[key]==fact[field] for key,field in (("fromParty","subject"),("toParty","target"),
                            ("date","date"),("cashDirection","kind"),("transferRef","reference")))):
                fact.update(officialEntryId=row["id"])
                if fact["status"] in ("candidate","confirmed"):
                    fact.update(status="confirmed",reviewedBy="项目台账")
        facts={v["id"]:v for v in snap["facts"]}
        if not write:
            tasks={t["fact"]:t for t in db.execute("""SELECT t.fact,t.task,a.title,a.assigneeId,a.dueDate,a.state
                FROM asset_gap_tasks t JOIN case_actions a ON t.task=a.id WHERE t.project=?""",(p,))}
            linked={f["id"]:tasks[k] for f in facts.values() if f["kind"] in ("gap","disposal","valuation")
                    and f["sources"] and (k:=_gap_key(f)) in tasks}
            if view=="desk":
                import asset_property
                snap["properties"]=asset_property.snapshot(db,p,snap,files)
                del snap["files"]
            else:
                snap["modelFiles"]={fid:asset_model.status(db,p,meta) for fid,meta in files.items()}
            return dict(snap,actorId=actor["id"],canPostCash="flow" in business.WRITE_TYPES[actor["role"]] and case_nodes._manage(scope),canEdit=case_nodes._manage(scope),
                canManageResearch=can_manage,
                assignees=[m for m in case_nodes._members(db,p,actor).values() if m["role"]!="client"],
                publicResearch=_public_view(db,p,products,files),
                gapTasks={fid:t["task"] for fid,t in linked.items()},
                linkedTasks={fid:dict(asset_alerts.task(db,p,t["task"],files),task=t["task"]) for fid,t in linked.items()})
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
            if action in ("authorize-public","refresh-public","resume-public"):
                business._project_manager(scope)
                if pid not in products:
                    raise ApiError(409,"产品识别依据已变化，请刷新")
                _configure_public(db,actor,p,products[pid],data,action)
                result={"ok":True}
            elif action=="decide-public":
                return _decide_public(db,user,actor,p,products.get(pid),data,files)
            elif action=="assign-product":
                fid=business._string(data.get("factId"),"调查记录",180,True)
                reason=business._string(data.get("reason"),"归属依据",600,True)
                result={"productId":asset_discovery.assign_product(db,p,files,fid,pid,reason,actor["id"],allowed_models=allowed)}
                business.append_audit(db,actor,"asset.assign-product",p,fid,reason)
            elif action in ("review","task","post-cash"):
                fact=facts.get(business._string(data.get("factId"),"调查记录",180,True))
                if not fact or (fact["productId"] or "")!=pid:
                    raise ApiError(409,"调查记录或版本已变化，请重新查看")
                if action=="post-cash":
                    if data.get("expectedStatus")!=fact["status"] and not fact.get("officialEntryId"):
                        raise ApiError(409,"核验状态已变化，请刷新")
                    return _post_cash(db,user,actor,p,products.get(pid),fact,files)
                if action=="task":
                    return _assign(db,user,actor,p,data,fact)
                decision=data.get("decision")
                if data.get("expectedStatus")!=fact["status"]:
                    raise ApiError(409,"其他经办人已更新这条记录，请刷新后核对")
                if fact.get("ledgerTransactionId") or fact.get("officialEntryId"):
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
    rows=db.execute("SELECT * FROM asset_public_jobs WHERE project=? AND enabled=1 AND state NOT IN ('paused','finished') ORDER BY nextAt",(p,)).fetchall()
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
                WHERE project=? AND product=? AND revision=? AND enabled=1 AND state!='paused' AND lease=? AND nextAt=?""",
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
            old=_saved_public_result(row["result"])
            sources,added=asset_alerts.merge(old.get("sources",[]),result["sources"],checked,
                                             (p,pid,row["fileId"],row["etag"]))
            result=dict(result,sources=sources,since=since)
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
            updated=db.execute("""UPDATE asset_public_jobs SET state=?,result=?,detail=?,checkedAt=?,nextAt=?,attempts=?,
                lease='',inputKey=? WHERE project=? AND product=? AND enabled=1 AND revision=? AND lease=?""",
                ("finished" if row["oneShot"] else state,payload,
                 "单次检索未完成，请重新授权" if row["oneShot"] and retry else detail,checked,time.time()+after,attempts,inputs,p,pid,row["revision"],token))
            if updated.rowcount:
                if state=="retry":
                    added=0
                db.execute("INSERT INTO asset_public_runs VALUES(?,?,?,?,?,?,?)",
                           (p,pid,row["fileId"],row["etag"],business._now(),state,added))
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
                                "SELECT 1 FROM asset_public_jobs WHERE project=? AND enabled=1 AND state!='paused' LIMIT 1",(p,)).fetchone())
                                or (kind=="model" and asset_model.pending(db,p)))
                            if enabled:
                                cloud=project_cloud(db,p,None)
                                files=catalog(db,p,cloud)
                                if kind=="local":
                                    batch=24
                                    if asset_discovery.sync(db,p,cloud,files,limit=batch)>=batch:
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
