"""Business objects within a project milestone and recipient-specific disclosures."""
import json
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo

import business as biz
import managed_space
from server import same_version


BASE = {"projectId", "expectedActorId", "action", "requestId", "id", "version"}
FIELDS = {
    "case-save": {"stage","title","status","day","note","waitingFor","nextAction","dueDate",
                  "dueBasis","completionRule","taskIds","evidence","amounts"},
    "case-event": {"kind","day","note","evidence"},
    "case-focus": set(),
    "case-publish": {"recipientIds","summary","nextAction","day","evidence"},
    "case-revoke": {"recipientIds"},
}
STAGES = ("签约","付款","债权申报","合同交付")
STATES = ("未开始","办理中","待确认","已完成")
EVENTS = ("送交","回执","审核反馈","签署","归档","到账","签收","验收","确认","重开")
CAPTIONS = {"case-save":"登记","case-publish":"发布","case-revoke":"撤回","case-focus":"重点"}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS milestone_objects(
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
        stage TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS milestone_objects_project ON milestone_objects(project)")
    db.execute("""CREATE TABLE IF NOT EXISTS milestone_log(
        seq INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), objectId TEXT,
        actor TEXT NOT NULL, actorName TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL,
        day TEXT NOT NULL,note TEXT NOT NULL,evidence TEXT NOT NULL,revision TEXT NOT NULL,
        requestId TEXT NOT NULL,fingerprint TEXT NOT NULL,response TEXT NOT NULL,
        UNIQUE(project,actor,requestId))""")
    db.execute("CREATE INDEX IF NOT EXISTS milestone_log_object ON milestone_log(project,objectId,seq)")
    db.execute("""CREATE TABLE IF NOT EXISTS milestone_focus(
        project TEXT PRIMARY KEY REFERENCES biz_projects(id), objectId TEXT, version INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS milestone_publications(
        objectId TEXT NOT NULL REFERENCES milestone_objects(id), recipientId TEXT NOT NULL REFERENCES biz_users(id),
        snapshot TEXT NOT NULL,PRIMARY KEY(objectId,recipientId))""")


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",",":"))


def _text(data, key, label, limit=600, required=False):
    return biz._string(data.get(key,""),label,limit,required)


def _ids(values, label):
    if not isinstance(values,list) or len(values)>100:
        raise biz.BusinessError(400, label+"格式无效")
    return list(dict.fromkeys(biz._string(v,label,200,True) for v in values))


def recipients(db,pid):
    return [dict(row) for row in db.execute("""SELECT u.id,u.name FROM biz_members m JOIN biz_users u ON u.id=m.userId
        WHERE m.projectId=? AND m.access IN ('viewer','submitter','editor','manager') AND u.role='client'
        AND u.status='active' ORDER BY u.name,u.id""",(pid,))]


def _refs(db,pid,actor,refs,files,writing=False,historical=False):
    if not isinstance(refs,list) or len(refs)>50:
        raise biz.BusinessError(400,"凭据清单格式无效")
    checked=[]
    for raw in refs:
        if not isinstance(raw,dict):
            raise biz.BusinessError(400,"原件引用格式无效")
        file=_text(raw,"fileId","文件编号",500,True)
        tag=_text(raw,"etag","原件版本",512,True)
        location=_text(raw,"location","原件位置",500)
        meta=files.get(file)
        accessible=meta and meta.get("etag") and managed_space.can_reference(db,actor,pid,file)
        current=bool(accessible and same_version(tag,meta["etag"]))
        if not accessible or (not historical and not current):
            if writing:
                raise biz.BusinessError(409,"原件不可访问或版本已变化，请重新选择")
            continue
        ref={"fileId":file,"etag":tag,"location":location}
        if not writing:
            ref["name"]=managed_space.display_metadata(db,pid,file,meta).get("name","")
            if historical and not current:
                ref["stale"]=True
        if ref not in checked:
            checked.append(ref)
    return checked


def _amounts(data,stage):
    value=data.get("amounts",{})
    if not isinstance(value,dict):
        raise biz.BusinessError(400,"分期金额格式无效")
    biz._check_keys(value,{"expected","received"})
    result={key:biz._amount(value.get(key,"")) for key in ("expected","received")}
    for amount in result.values():
        if amount and (stage!="付款" or Decimal(amount)<0):
            raise biz.BusinessError(400,"付款期次才能填写非负合同金额")
    return result


def _object_body(db,pid,actor,data,files,visible_tasks):
    stage=biz._choice(data.get("stage"),STAGES,"里程碑")
    status=biz._choice(data.get("status","办理中"),STATES,"状态")
    body={"title":_text(data,"title","办理对象",200,True), "status":status,
          "day":biz._date(data.get("day","")), "dueDate":biz._date(data.get("dueDate","")),
          "note":_text(data,"note","最近进展",1200),"waitingFor":_text(data,"waitingFor","当前等待对象",200),
          "nextAction":_text(data,"nextAction","下一步",600),"dueBasis":_text(data,"dueBasis","期限出处"),
          "completionRule":_text(data,"completionRule","完成条件"),
          "evidence":_refs(db,pid,actor,data.get("evidence",[]),files,True),
          "amounts":_amounts(data,stage),"taskIds":_ids(data.get("taskIds",[]),"待办编号")}
    if set(body["taskIds"])-visible_tasks:
        raise biz.BusinessError(404,"关联待办不存在或已不可访问")
    received=body["amounts"]["received"]
    if received and Decimal(received)>0 and not body["evidence"]:
        raise biz.BusinessError(400,"登记实际到账金额须关联到账凭据")
    if body["dueDate"] and not body["dueBasis"]:
        raise biz.BusinessError(400,"请填写期限出处，内部约期可直接注明")
    if status=="已完成" and not (body["evidence"] and body["day"] and body["completionRule"]):
        raise biz.BusinessError(400,"确认达成需要实际日期、完成条件和原件凭据")
    if body["day"] and body["day"]>datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat():
        raise biz.BusinessError(400,"实际发生日期不能晚于今天")
    return stage,body


def _event(db,pid,actor,data,files,body):
    kind=biz._choice(data.get("kind"),EVENTS,"办理事件")
    day=biz._date(data.get("day",""))
    note=_text(data,"note","办理说明",1200,True)
    if not day or day>datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat():
        raise biz.BusinessError(400,"请填写实际发生日期")
    evidence=_refs(db,pid,actor,data.get("evidence",[]),files,True)
    if kind!="重开" and not evidence:
        raise biz.BusinessError(400,"此项办理需要对应版本的原件")
    if kind=="确认" and not body["completionRule"]:
        raise biz.BusinessError(400,"请先登记此项履约的完成条件")
    if body["status"]=="已完成" and kind!="重开":
        raise biz.BusinessError(409,"事项已完成，更正请先记录重开原因")
    body.update(day=day,note=note)
    if kind=="重开":
        body["status"]="办理中"
    else:
        body["evidence"]=evidence
        body["status"]="已完成" if kind=="确认" else "办理中"
    return kind,day,note,evidence


def _published(db,pid,actor,row,data,files,op):
    ids=_ids(data.get("recipientIds",[]),"接收人")
    if not ids:
        raise biz.BusinessError(400,"请指定接收人")
    if op=="case-revoke":
        for uid in ids:
            db.execute("DELETE FROM milestone_publications WHERE objectId=? AND recipientId=?",(row["id"],uid))
        return {"recipientIds":ids}
    allowed={p["id"] for p in recipients(db,pid)}
    if set(ids)-allowed:
        raise biz.BusinessError(400,"接收人须是本项目已生效的委托人成员")
    snapshot={"summary":_text(data,"summary","对外摘要",1200,True),
              "nextAction":_text(data,"nextAction","对外下一步"),
              "day":biz._date(data.get("day","")), "status":json.loads(row["body"])["status"],
              "evidence":_refs(db,pid,actor,data.get("evidence",[]),files,True),"version":row["version"]+1}
    for uid in ids:
        client={"id":uid,"role":"client"}
        if len(_refs(db,pid,client,snapshot["evidence"],files))!=len(snapshot["evidence"]):
            raise biz.BusinessError(403,"所选接收人无权读取选定的附件")
        db.execute("""INSERT INTO milestone_publications VALUES(?,?,?) ON CONFLICT(objectId,recipientId)
           DO UPDATE SET snapshot=excluded.snapshot""",(row["id"],uid,_json(snapshot)))
    return dict(snapshot,recipientIds=ids)


def needs_files(db,pid,actor):
    if actor["role"]=="client":
        query="""SELECT p.snapshot FROM milestone_publications p JOIN milestone_objects o ON o.id=p.objectId
                 WHERE o.project=? AND p.recipientId=?"""
        return any(managed_space.can_reference(db,actor,pid,ref["fileId"])
                   for row in db.execute(query,(pid,actor["id"])) for ref in json.loads(row[0])["evidence"])
    return db.execute("SELECT 1 FROM milestone_log WHERE project=? AND evidence!='[]' LIMIT 1",(pid,)).fetchone() is not None


def write(db,project,actor,data,files,visible_tasks):
    op=biz._choice(data.get("action"),FIELDS,"履约操作")
    biz._check_keys(data,BASE|FIELDS[op])
    if op in {"case-focus","case-publish","case-revoke"}:
        biz._project_manager(project)
    pid=project["id"]
    key=_text(data,"requestId","操作编号",100,True)
    fingerprint=sha256(_json(data).encode()).hexdigest()
    previous=db.execute("SELECT fingerprint,response FROM milestone_log WHERE project=? AND actor=? AND requestId=?",
                        (pid,actor["id"],key)).fetchone()
    if previous:
        if previous["fingerprint"]!=fingerprint:
            raise biz.BusinessError(409,"操作编号已经用于其他变更")
        return json.loads(previous["response"])
    identity=_text(data,"id","办理对象",100)
    row=db.execute("SELECT * FROM milestone_objects WHERE project=? AND id=?",(pid,identity)).fetchone()
    if (identity and not row) or (not identity and op not in {"case-save","case-focus"}):
        raise biz.BusinessError(404,"没有找到此项目的办理对象")
    version=row["version"] if row else 0
    day,note,evidence,revision="","",[],{}
    kind=CAPTIONS.get(op)
    if op=="case-focus":
        focus=db.execute("SELECT version FROM milestone_focus WHERE project=?",(pid,)).fetchone()
        version=focus[0] if focus else 0
        biz._check_version(data,version)
        db.execute("""INSERT INTO milestone_focus VALUES(?,?,?) ON CONFLICT(project)
                      DO UPDATE SET objectId=excluded.objectId,version=excluded.version""",(pid,identity or None,version+1))
    else:
        biz._check_version(data,version)
        if op=="case-save":
            stage,body=_object_body(db,pid,actor,data,files,visible_tasks)
            if row and stage!=row["stage"]:
                raise biz.BusinessError(400,"已登记的事项不能更换履约栏目")
            if row and json.loads(row["body"])["status"]=="已完成":
                raise biz.BusinessError(409,"事项已完成，更正请先记录重开原因")
            identity=identity or str(uuid4())
            db.execute("""INSERT INTO milestone_objects VALUES(?,?,?,?,?) ON CONFLICT(id)
                        DO UPDATE SET version=excluded.version,body=excluded.body""",(identity,pid,stage,version+1,_json(body)))
            day,note,evidence,revision=body["day"],body["note"],body["evidence"],body
        elif op=="case-event":
            body=json.loads(row["body"])
            kind,day,note,evidence=_event(db,pid,actor,data,files,body)
            db.execute("UPDATE milestone_objects SET body=?,version=version+1 WHERE id=?",(_json(body),identity))
            revision=body
        else:
            revision=_published(db,pid,actor,row,data,files,op)
            db.execute("UPDATE milestone_objects SET version=version+1 WHERE id=?",(identity,))
            day,note,evidence=revision.get("day",""),revision.get("summary",""),revision.get("evidence",[])
    result={"ok":True,"id":identity,"version":version+1}
    db.execute("""INSERT INTO milestone_log(project,objectId,actor,actorName,at,kind,day,note,evidence,revision,requestId,fingerprint,response)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",(pid,identity or None,actor["id"],actor["name"],biz._now(),kind,
                 day,note,_json(evidence),_json(revision),key,fingerprint,_json(result)))
    biz._audit(db,actor,"milestone."+op[5:],pid,identity,kind)
    return result


def snapshot(db,pid,actor,files,task_ids):
    client=actor["role"]=="client"
    objects=[]
    for row in db.execute("SELECT * FROM milestone_objects WHERE project=? ORDER BY rowid",(pid,)):
        oid=row["id"]
        if client:
            pub=db.execute("SELECT snapshot FROM milestone_publications WHERE objectId=? AND recipientId=?",(oid,actor["id"])).fetchone()
            if not pub:
                continue
            public=json.loads(pub[0])
            body={"title":public["summary"],"note":public["summary"],"waitingFor":"","completionRule":"","dueBasis":"",
                  "dueDate":"","status":public["status"],"day":public["day"],"nextAction":public["nextAction"],
                  "evidence":public["evidence"],"taskIds":[],"history":[],"publications":[],
                  "amounts":{"expected":"","received":""}}
            version=public["version"]
        else:
            body=json.loads(row["body"])
            body["taskIds"]=[tid for tid in body["taskIds"] if tid in task_ids]
            history=[]
            for log in db.execute("""SELECT seq,kind,day,note,actorName,at,evidence,revision FROM milestone_log
                            WHERE project=? AND objectId=? ORDER BY seq DESC""",(pid,oid)):
                item=dict(log)
                raw_revision=json.loads(item.pop("revision"))
                if "title" in raw_revision:
                    item["record"]={k:v for k,v in raw_revision.items() if k not in {"taskIds","evidence"}}
                item["evidence"]=_refs(db,pid,actor,json.loads(item["evidence"]),files,historical=True)
                history.append(item)
            body["history"]=history
            body["publications"]=[]
            for pub in db.execute("SELECT recipientId,snapshot FROM milestone_publications WHERE objectId=?",(oid,)):
                disclosure=json.loads(pub["snapshot"])
                disclosure["evidence"]=_refs(db,pid,actor,disclosure["evidence"],files)
                body["publications"].append(dict(disclosure,recipientId=pub["recipientId"]))
            version=row["version"]
        body["evidence"]=_refs(db,pid,actor,body["evidence"],files)
        objects.append(dict(body,id=oid,stage=row["stage"],version=version))
    focus=db.execute("SELECT objectId,version FROM milestone_focus WHERE project=?",(pid,)).fetchone()
    allowed_ids={o["id"] for o in objects}
    return {"objects":objects,"focusId":focus["objectId"] if focus and focus["objectId"] in allowed_ids else "",
            "focusVersion":focus["version"] if focus and not client else 0}
