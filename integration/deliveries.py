"""Versioned internal work papers and separately approved, recipient-specific releases."""
import hashlib
import json
from uuid import uuid4

import asset_alerts
import business
import managed_space
from managed_workflow import project_cloud
from server import ApiError, same_version

KINDS = {"线索清单", "调查报告", "调查令申请稿"}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS desk_reports (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), family TEXT NOT NULL,
        edition INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'draft', version INTEGER NOT NULL DEFAULT 1,
        title TEXT NOT NULL, kind TEXT NOT NULL, cutoff TEXT NOT NULL, content TEXT NOT NULL,
        author TEXT NOT NULL, at TEXT NOT NULL, approvedBy TEXT, publishedAt TEXT,
        UNIQUE(project, family, edition))""")
    db.execute("CREATE INDEX IF NOT EXISTS desk_reports_project ON desk_reports(project,family,edition)")
    db.execute("""CREATE TABLE IF NOT EXISTS desk_report_commands (
        project TEXT NOT NULL, actor TEXT NOT NULL, requestId TEXT NOT NULL, digest TEXT NOT NULL,
        report TEXT NOT NULL REFERENCES desk_reports(id), PRIMARY KEY(project,actor,requestId))""")


def _people(db, project):
    return [dict(row) for row in db.execute("""SELECT u.id,u.name FROM biz_users u JOIN biz_members m
        ON m.userId=u.id WHERE m.projectId=? AND m.access IN ('viewer','submitter','editor','manager')
        AND u.role='client' AND u.status='active' ORDER BY u.name,u.id""", (project,))]


def _get(db, project, rid):
    row = db.execute("SELECT * FROM desk_reports WHERE project=? AND id=?", (project, rid)).fetchone()
    if not row:
        raise ApiError(404, "未找到可访问的底稿")
    return row


def _ids(value, label, limit=50):
    if not isinstance(value, list) or len(value) > limit:
        raise ApiError(400, label + "格式或数量不正确")
    return list(dict.fromkeys(business._string(i, label, 300, True) for i in value))


def _scope(db, user, data, write=False, manager=False):
    project = business.require_project(db, user, data.get("projectId"), write)
    actor = business.session(db, user)
    if (write or "expectedActorId" in data) and data.get("expectedActorId") != actor["id"]:
        raise ApiError(409, "登录账号已变化，请重新打开")
    if not managed_space.managed_project(db, project["id"]):
        raise ApiError(404, "当前项目未启用调查交付")
    if manager and project["access"] != "manager":
        raise ApiError(403, "需要项目负责人审定披露范围")
    return project, actor


def _sources(db, actor, project, origin, source):
    if origin == "note":
        n = db.execute("SELECT * FROM case_file_notes WHERE project=? AND id=?", (project, source)).fetchone()
        if not n or source in asset_alerts.hidden_notes(db,project) or not managed_space.can_reference(db,actor,project,n["file"]):
            raise ApiError(404, "阅卷依据不可用")
        anchor = json.loads(n["anchor"] or "{}")
        ref = {"fileId":n["file"],"etag":n["etag"],"location":n["location"],
               "quote":anchor.get("quote", ""), "noteId":n["id"]}
        return {"title":"阅卷意见","findings":[{"text":n["note"],"status":"阅卷意见","refs":[ref]}],
                "gaps":[],"revision":n["id"]}
    if origin == "investigation":
        from investigation import report_sources
    elif origin == "reconciliation":
        from reconciliation import report_sources
    elif origin == "fund-flow":
        from fund_flows import report_sources
    else:
        raise ApiError(400, "请选择调查视角、交易专题或阅卷意见")
    return report_sources(db, actor, project, source)


def _refs(snapshot):
    return [r for item in snapshot["findings"] for r in item.get("refs", [])]


def _snapshot(db, actor, project, origin, source, topic):
    result = _sources(db, actor, project, origin, source)
    if not topic:
        return result
    if origin != "investigation":
        raise ApiError(400, "只有调查视角可以附加交易专题")
    cash = _sources(db, actor, project, "reconciliation", topic)
    return {**result, "findings": result["findings"] + cash["findings"],
            "gaps": result["gaps"] + cash["gaps"], "totals": cash.get("totals", []),
            "topicTitle": cash["title"], "cashRevision": cash["revision"]}


def _validate_files(db, actor, project, refs, selected):
    expected = {}
    for ref in refs:
        file, etag = ref.get("fileId"), ref.get("etag")
        if not file or not etag or not managed_space.can_reference(db, actor, project, file):
            raise ApiError(409,"依据已失效或不可访问，请重新复核")
        if file in expected and not same_version(expected[file], etag):
            raise ApiError(409, "同一文件引用了不同版本，请先核对")
        expected[file] = etag
    if set(selected) - expected.keys():
        raise ApiError(400, "附件须来自本稿的证据清单")
    reader = project_cloud(db, project, None) if expected else None
    attachments = []
    for file, etag in expected.items():
        meta = reader.check_read(file)
        if not same_version(meta["etag"], etag):
            raise ApiError(409, "引文版本已变化，请重新核对后生成新版")
        if file in selected:
            meta = managed_space.display_metadata(db, project, file, meta)
            attachments.append({"fileId":file,"etag":etag,"name":meta["name"]})
    return attachments


def _recipient(db, project, content):
    uid = content["recipient"]
    if not uid or not any(p["id"] == uid for p in _people(db,project)):
        raise ApiError(409,"接收人已失去权限，请修订接收范围")
    return business._user(db, uid)


def _permitted_attachments(db, person, project, rows):
    if any(not managed_space.can_reference(db,person,project,r["fileId"]) for r in rows):
        raise ApiError(409, "所选附件对接收人不可见，请调整附件或修订稿件")


def _flow_readable(db,person,project,content):
    # A publication keeps its figures at the approved version. Sharing still requires
    # access to every contributing source, including files that were not sent as attachments.
    ids={r["fileId"] for r in _refs(content["snapshot"])}
    if not ids or not all(managed_space.can_reference(db,person,project,i) for i in ids):
        return False
    cloud=project_cloud(db,project,None)
    try:
        if hasattr(cloud,"find_files"):
            current={f["id"]:f for f in cloud.find_files(ids)}
            if current.keys()!=ids:
                return False
            for fid in ids:
                cloud.check_listed(current[fid])
        else:
            for fid in ids:
                cloud.check_read(fid)
    except (ApiError,business.BusinessError) as exc:
        if exc.status in (403,404,409):
            return False
        raise
    return all(managed_space.can_reference(db,person,project,i) for i in ids)


def _public(db, row, actor, preview=False):
    c = json.loads(row["content"])
    if c.get("origin")=="note" and c["sourceId"] in asset_alerts.hidden_notes(db,row["project"]):
        raise ApiError(404,"通报依据不可访问")
    if not preview and (row["state"] != "published" or c["recipient"] != actor["id"]):
        raise ApiError(404,"未找到可访问的通报")
    recipient = _recipient(db, row["project"], c)
    files = c["attachments"]
    _permitted_attachments(db,recipient,row["project"],files)
    _validate_files(db,recipient,row["project"],files,[f["fileId"] for f in files])
    show_flow=c.get("shareFlow") and _flow_readable(db,recipient,row["project"],c)
    if _get(db,row["project"],row["id"])["version"] != row["version"]:
        raise ApiError(409,"发布状态已变化，请刷新")
    _permitted_attachments(db,_recipient(db,row["project"],c),row["project"],files)
    result={"id":row["id"],"title":c["publicTitle"],"text":c["summary"],"edition":row["edition"],
            "cutoff":row["cutoff"],"publishedAt":row["publishedAt"],"attachments":files}
    if show_flow and all(managed_space.can_reference(db,recipient,row["project"],ref["fileId"])
                         for ref in _refs(c["snapshot"])):
        result["flow"]=c["snapshot"]["flow"]
    return result


def _body(db, project, actor, data):
    text = lambda key,n,required=False: business._string(data.get(key,""),key,n,required)
    origin = text("origin",32,True)
    source = text("sourceId",2000 if origin=="fund-flow" else 300,True)
    topic = text("topicId", 300)
    snapshot = _snapshot(db, actor, project, origin, source, topic)
    refs = _refs(snapshot)
    chosen = _ids(data.get("attachments",[]),"附件")
    content = {"origin":origin,"sourceId":source,"topicId":topic,"snapshot":snapshot,"discussion":text("discussion",10000),
               "gap":text("gap",5000),"unit":text("unit",300),"period":text("period",300),
               "materials":text("materials",3000),"reason":text("reason",3000),"recipient":text("recipient",200),
               "publicTitle":text("publicTitle",300),"summary":text("summary",10000),
               "attachments":_validate_files(db,actor,project,refs,chosen)}
    if content["recipient"]:
        _permitted_attachments(db, _recipient(db,project,content),project,content["attachments"])
    if data.get("shareFlow") is True:
        if origin!="fund-flow" or not content["recipient"]:
            raise ApiError(400,"请先选择资金路径及其接收人")
        if any(not row.get("refs") for row in snapshot["findings"]):
            raise ApiError(409,"当前路径存在没有原件依据的登记，请先补全凭证")
        _permitted_attachments(db,_recipient(db,project,content),project,refs)
        content["shareFlow"]=True
    return content


def _current(db, actor, row, content, publishing):
    snapshot = _snapshot(db,actor,row["project"],content["origin"],content["sourceId"],content.get("topicId", ""))
    if snapshot != content["snapshot"]:
        raise ApiError(409, "调查或交易已有变更，请生成修订版后重新审定")
    refs = _refs(snapshot)
    _validate_files(db,actor,row["project"],refs,[f["fileId"] for f in content["attachments"]])
    if row["kind"] == "调查令申请稿" and not all(content[k] for k in ("unit","period","materials","reason")):
        raise ApiError(400, "请补齐拟调取单位、期间、材料和理由")
    if any(not f.get("refs") for f in snapshot["findings"] if f.get("status") in ("已核","已核实","confirmed","verified")):
        raise ApiError(409, "已核结论缺少依据")
    if publishing or content["recipient"]:
        if not content["publicTitle"] or not content["summary"]:
            raise ApiError(400, "请填写对外标题与获准披露的摘要")
        _permitted_attachments(db, _recipient(db,row["project"],content),row["project"],content["attachments"])
        if content.get("shareFlow"):
            _permitted_attachments(db,_recipient(db,row["project"],content),row["project"],refs)


def _internal(db, actor, row):
    c = json.loads(row["content"])
    if c.get("origin")=="note" and c["sourceId"] in asset_alerts.hidden_notes(db,row["project"]):
        raise ApiError(404,"底稿依据不可访问")
    if not all(managed_space.can_reference(db,actor,row["project"],r.get("fileId")) for r in _refs(c["snapshot"])):
        raise ApiError(404,"底稿依据不可访问")
    return {k:row[k] for k in ("id","family","edition","state","version","title","kind","cutoff","at","approvedBy","publishedAt")} | c


def _detailed(db, user, row, data):
    project, actor = _scope(db,user,data)
    if actor["role"] == "client":
        raise ApiError(403,"仅办理团队可阅卷")
    item = _internal(db,actor,row)
    try:
        snapshot = _snapshot(db,actor,project["id"],item["origin"],item["sourceId"],item.get("topicId",""))
        _validate_files(db,actor,project["id"],_refs(snapshot),[])
        item["basisStatus"] = "已核对当前来源" if snapshot == item["snapshot"] else "来源已修订，请重新复核"
    except (ApiError, business.BusinessError):
        item["basisStatus"] = "当前无法核对全部来源，请重新复核"
    live_actor = _scope(db,user,data)[1]
    if live_actor["role"] == "client":
        raise ApiError(403,"账号角色已变化，请重新打开")
    _internal(db,live_actor,row)
    return item


def _compatible(db, project, actor, key, signature):
    row = db.execute("SELECT * FROM desk_report_commands WHERE project=? AND actor=? AND requestId=?",
                     (project,actor["id"],key)).fetchone()
    if row and row["digest"] != signature:
        raise ApiError(409,"同一次请求的内容已变化")
    return {"id":row["report"]} if row else None


def dispatch(db, user, method, data):
    op = data.get("action","")
    project,actor = _scope(db,user,data)
    pid = project["id"]
    client = actor["role"] == "client"
    if method == "GET":
        if data.get("sources") == "1":
            if client:
                raise ApiError(403,"仅办理团队可阅卷")
            snapshot = _snapshot(db,actor,pid,data.get("origin"),data.get("sourceId"),data.get("topicId", ""))
            if _scope(db,user,data)[1]["role"] == "client":
                raise ApiError(403, "仅办理团队可阅卷")
            return {"refs":_refs(snapshot)}
        if data.get("id"):
            row = _get(db,pid,data["id"])
            if client or data.get("preview") == "1":
                if not client:
                    _internal(db,actor,row)
                result = _public(db,row,actor,not client)
                live_actor = _scope(db,user,data)[1]
                if not client and live_actor["role"] == "client":
                    raise ApiError(403, "账号角色已变化，请重新打开")
                return {"item":result}
            return {"item":_detailed(db,user,row,data)}
        rows = db.execute("SELECT * FROM desk_reports WHERE project=? ORDER BY at DESC,rowid DESC",(pid,))
        items = []
        for row in rows:
            if client:
                c=json.loads(row["content"])
                if c["recipient"] != actor["id"] or row["state"] != "published":
                    continue
                try:
                    _public(db,row,actor)
                except (ApiError,business.BusinessError):
                    continue
                items.append({"id":row["id"],"title":c["publicTitle"],"cutoff":row["cutoff"],"edition":row["edition"]})
            else:
                try:
                    item = _internal(db,actor,row)
                except ApiError:
                    continue
                items.append({k:item[k] for k in ("id","edition","title","state","kind","cutoff")})
        hidden = set() if client else asset_alerts.hidden_notes(db,pid)
        notes = [] if client else [dict(r) for r in db.execute(
            "SELECT id,file,location,note FROM case_file_notes WHERE project=? ORDER BY at DESC LIMIT 150",(pid,))
            if r["id"] not in hidden and managed_space.can_reference(db,actor,pid,r["file"])]
        return {"items":items,"notes":notes,"recipients":[] if client else _people(db,pid)}
    if op == "export":
        row = _get(db,pid,data.get("id"))
        if data.get("expectedActorId") != actor["id"]:
            raise ApiError(409,"账号已切换")
        if client or data.get("preview") is True:
            if row["state"] != "published":
                raise ApiError(409,"只能导出已发布的客户稿")
            item = _public(db,row,actor,not client)
        else:
            item = _detailed(db,user,row,data)
        with business._transaction(db,True):
            live_actor = _scope(db,user,data)[1]
            if not client and live_actor["role"] == "client":
                raise ApiError(403, "账号角色已变化，请重新打开")
            live = _get(db,pid,row["id"])
            if live["version"] != row["version"]:
                raise ApiError(409,"底稿状态已变化")
            content = json.loads(row["content"])
            if "snapshot" not in item:
                _permitted_attachments(db,_recipient(db,pid,content),pid,content["attachments"])
                if item.get("flow"):
                    _permitted_attachments(db,_recipient(db,pid,content),pid,_refs(content["snapshot"]))
            target = ("客户通报 · 接收人 " + content["recipient"]) if "snapshot" not in item else "内部底稿"
            business.append_audit(db,actor,"report.export",pid,row["id"],f"{target} · 第 {row['edition']} 版")
        return {"item":item}
    if client:
        raise ApiError(403,"当前账号只能阅读已发布的通报")
    manager = op in ("approve","publish","withdraw")
    _scope(db,user,data,True,manager)
    key = business._string(data.get("requestId"),"请求编号",100,True)
    signature = hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    prior = _compatible(db,pid,actor,key,signature)
    if prior:
        return prior
    observed_db = db.execute("PRAGMA data_version").fetchone()[0]
    row = _get(db,pid,data.get("id")) if op != "create" else None
    if row:
        _internal(db,actor,row)
        business._check_version(data,row["version"])
    if op in ("create","revise"):
        kind = business._choice(data.get("kind"),KINDS,"文书类型")
        title = business._string(data.get("title"),"底稿标题",300,True)
        cutoff = business._date(data.get("cutoff"))
        if not cutoff:
            raise ApiError(400,"请填写截至日期")
        content = _body(db,pid,actor,data)
    elif op in ("approve","publish"):
        if row["state"] != ("draft" if op=="approve" else "approved"):
            raise ApiError(409,"当前版本不能执行此操作")
        _current(db,actor,row,json.loads(row["content"]),op == "publish")
    elif op != "withdraw" or row["state"] != "published":
        raise ApiError(409,"操作或底稿状态无效")
    with business._transaction(db,True):
        _scope(db,user,data,True,manager)
        prior = _compatible(db,pid,actor,key,signature)
        if prior:
            return prior
        if db.execute("PRAGMA data_version").fetchone()[0] != observed_db:
            raise ApiError(409,"核验期间资料已有更新，请重试")
        if row:
            business._check_version(data,_get(db,pid,row["id"])["version"])
        if op in ("create","revise"):
            rid=str(uuid4())
            family=row["family"] if row else rid
            edition=row["edition"]+1 if row else 1
            if row and db.execute("SELECT max(edition) FROM desk_reports WHERE project=? AND family=?",(pid,family)).fetchone()[0]!=row["edition"]:
                raise ApiError(409,"请从最新版本修订")
            db.execute("""INSERT INTO desk_reports(id,project,family,edition,title,kind,cutoff,content,author,at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(rid,pid,family,edition,title,kind,cutoff,
                json.dumps(content,ensure_ascii=False),actor["id"],business._now()))
        else:
            rid=row["id"]
            if op in ("approve","publish"):
                if db.execute("SELECT max(edition) FROM desk_reports WHERE project=? AND family=?",(pid,row["family"])).fetchone()[0]!=row["edition"]:
                    raise ApiError(409,"已有修订稿，请复核最新版本")
                c=json.loads(row["content"])
                if op == "publish" or c["recipient"]:
                    _permitted_attachments(db,_recipient(db,pid,c),pid,c["attachments"])
            if op=="publish":
                db.execute("UPDATE desk_reports SET state='superseded',version=version+1 WHERE project=? AND family=? AND state='published'",(pid,row["family"]))
            db.execute("""UPDATE desk_reports SET state=?,version=version+1,
                approvedBy=CASE WHEN ?='approve' THEN ? ELSE approvedBy END,
                publishedAt=CASE WHEN ?='publish' THEN ? ELSE publishedAt END WHERE id=?""",
                ({"approve":"approved","publish":"published","withdraw":"withdrawn"}[op],op,actor["id"],op,business._now(),rid))
        db.execute("INSERT INTO desk_report_commands VALUES(?,?,?,?,?)",(pid,actor["id"],key,signature,rid))
        business.append_audit(db,actor,"report."+op,pid,rid,"底稿版本操作")
        return {"id":rid}
