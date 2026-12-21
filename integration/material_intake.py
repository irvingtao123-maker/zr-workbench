"""按项目、文件和版本核对处理结果。绝不从归档或预览成功推断全文已读。"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import time

import business
from server import ApiError, same_version


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS intake_approved(
        project TEXT NOT NULL, file TEXT NOT NULL, etag TEXT NOT NULL, storedName TEXT NOT NULL,
        digest TEXT NOT NULL, review TEXT NOT NULL, map TEXT NOT NULL,
        PRIMARY KEY(project,file,etag))""")
    for project in configured_projects():
        db.execute("INSERT OR IGNORE INTO biz_meta VALUES(?, '1')",("protected-project:"+project,))
    db.execute("""CREATE TABLE IF NOT EXISTS intake_steps(
        project TEXT NOT NULL, file TEXT NOT NULL, etag TEXT NOT NULL, step TEXT NOT NULL,
        state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        token TEXT NOT NULL DEFAULT '', retryAt REAL NOT NULL DEFAULT 0,
        PRIMARY KEY(project,file,etag,step))""")


def lease(db, key, step):
    """工作线程中止后允许重领，旧线程不能再更新状态。调用方持有写事务。"""
    token = secrets.token_hex(16)
    now = time.time()
    ok = db.execute("""INSERT INTO intake_steps VALUES(?,?,?,?,'processing',1,?,?)
        ON CONFLICT(project,file,etag,step) DO UPDATE SET
        state='processing',attempts=attempts+1,token=excluded.token,retryAt=excluded.retryAt
        WHERE intake_steps.retryAt<=?""", (*key,step,token,now+900,now)).rowcount
    return token if ok else None


def finish(db, key, step, token, state):
    if not token:
        return False
    retry_at = time.time()+60 if step == "archive" and state == "failed" else 0
    return db.execute("""UPDATE intake_steps SET state=?,token='',retryAt=?
                       WHERE project=? AND file=? AND etag=? AND step=? AND token=?""",
                      (state,retry_at,*key,step,token)).rowcount == 1


def processing(db, project):
    """只读取本项目的状态。调用方仍须逐个文件过滤可见性。"""
    import asset_discovery
    versions = dict(db.execute("SELECT file,bound_etag FROM project_files WHERE project=?", (project,)))
    masked = {tuple(row) for row in db.execute(
        "SELECT file,etag FROM intake_approved WHERE project=? AND review='masked'",(project,))}
    steps = {(fid,etag,step): (state if state!="processing" or until>time.time() else "failed")
             for fid,etag,step,state,until in db.execute(
                 "SELECT file,etag,step,state,retryAt FROM intake_steps WHERE project=?", (project,))}
    discovered = {(fid,etag): (state,json.loads(coverage or "{}"),warnings,until)
                  for fid,etag,state,coverage,warnings,until in db.execute("""
        SELECT fileId,etag,state,json_extract(payload,'$.coverage'),json_array_length(payload,'$.warnings'),retryAt
        FROM discovery_versions WHERE project=? AND format=?""", (project,asset_discovery.FORMAT))}

    def describe(file, archive):
        fid, etag = file["id"], file["etag"]
        if not same_version(versions.get(fid),etag):
            return dict(receipt="stale",archive="restricted",preview="restricted",
                        extraction="restricted",investigation="restricted")
        preview = steps.get((fid,etag,"preview"), "onDemand")
        if preview=="onDemand" and Path(file["name"]).suffix.lower() not in {
                ".pdf",".txt",".csv",".md",".docx",".xlsx",".pptx",".doc",".xls",".zip",
                ".tif",".tiff",".jpg",".jpeg",".png"}:
            preview = "unsupported"
        status = archive.get("status") if archive else "pending"
        filing = ("ready" if status=="classified" else "review" if status!="pending"
                  else steps.get((fid,etag,"archive"),"queued"))
        state, span, warnings, until = discovered.get((fid,etag),("queued",{},0,0))
        if state=="processing" and until<=time.time():
            state="failed"
        if state=="retry":
            state="queued" if not until or span.get("pending") else "retry"
        if (fid,etag) in masked:
            state="restricted"
        if state=="ready":
            if span.get("restricted"):
                state="restricted"
            elif span.get("failed") or span.get("blank"):
                state="partial" if span.get("read") else "failed"
            elif warnings:
                state="review"
        indexing = state
        if state=="failed":
            indexing="blocked"
        result = dict(receipt="ready",archive=filing,preview=preview,extraction=state,investigation=indexing)
        if span and not span.get("restricted"):
            result.update(read=span.get("read",0),total=span.get("total",0),
                          missing=len(span.get("failed",[])))
            if span.get("unit")=="row":
                result["unit"]="row"
            # 仅回传位置编号，避免把原件或解析异常文本带到委托人视图。
            for key in ("failed","blank","pending"):
                if span.get(key):
                    result[key+"Positions"]=[v for v in span[key] if type(v) is int and v>0]
        return result
    return describe


def retry(db, user, project, meta, step):
    import asset_discovery
    import case_catalog
    import managed_space
    from asset_agent import wake
    fid, etag = meta["id"], meta["etag"]
    key = project,fid,etag
    with business._transaction(db,True):
        membership = business.require_project(db,user,project,write=True)
        if (membership["access"] not in ("editor","manager") or
                business.session(db,user)["role"]=="client" or membership["archived"]):
            raise ApiError(403,"需由办理团队编辑成员重试")
        managed_space.require_reference(db,user,project,fid)
        if fid not in (case_catalog.scope_files(db,project) or ()):
            raise ApiError(404,"项目中没有此资料")
        bound = db.execute("SELECT bound_etag FROM project_files WHERE project=? AND file=?",
                           (project,fid)).fetchone()
        if not bound or not same_version(bound[0],etag):
            raise ApiError(409,"材料版本已变化，请刷新后重试")
        if step=="archive":
            ok = db.execute("""UPDATE intake_steps SET state='queued',retryAt=0,token=''
                   WHERE project=? AND file=? AND etag=? AND step='archive' AND
                   (state='failed' OR (state='processing' AND retryAt<=?))
                   AND NOT EXISTS(SELECT 1 FROM file_archive WHERE project=? AND file=? AND etag=?
                                  AND (manual=1 OR category!=''))""", (*key,time.time(),*key)).rowcount
        elif step=="extraction":
            ok = db.execute("""UPDATE discovery_versions SET state='retry',token='',retryAt=0
                 WHERE project=? AND fileId=? AND etag=? AND format=? AND
                 (state='failed' OR (state='retry' AND retryAt>0) OR (state='processing' AND retryAt<=?)
                  OR (state='ready' AND json_array_length(payload,'$.coverage.failed')>0
                      AND coalesce(json_extract(payload,'$.coverage.restricted'),0)=0))""",
                            (*key,asset_discovery.FORMAT,time.time())).rowcount
        else:
            raise ApiError(400,"不支持的重试步骤")
        if not ok:
            raise ApiError(409,"该版本已排队或无需重试，请刷新资料")
        business.append_audit(db,user,"intake.retry",project,fid,step)
    wake()


def configured_projects():
    return {p.strip() for p in os.environ.get("WORKBENCH_PROTECTED_PROJECTS","").split(",") if p.strip()}


def protected(db, project):
    # 首次启用后，即使配置丢失，旧版本也不能切回直接接收原件。
    return project in configured_projects() or bool(db.execute(
        "SELECT 1 FROM biz_meta WHERE key=?",("protected-project:"+project,)).fetchone())


def approved(db,project):
    return {(fid,etag,name) for fid,etag,name in db.execute(
        "SELECT file,etag,storedName FROM intake_approved WHERE project=?",(project,))}


def seal(encoded):
    path=os.getenv("WORKBENCH_INTAKE_KEY_FILE")
    try:
        if not path or not Path(path).is_file() or Path(path).stat().st_mode & 0o077:
            raise ValueError
        key=bytes.fromhex(Path(path).read_text(encoding="ascii").strip())
        if len(key)!=32:
            raise ValueError
    except (OSError,ValueError):
        raise ApiError(503,"脱敏复审凭据未配置或不可用，请联系管理员。") from None
    return hmac.digest(key,b"zrc1."+encoded.encode("ascii"),"sha256").hex()


def verify(proof, project, actor, scope):
    """只验证小型凭据。签名绑定受众、接收人、一次请求号、文件版本和安全定位表。"""
    invalid=ApiError(403,"请先在获准的本机环境完成脱敏和复审，再提交本人当前项目的有效副本包。")
    if not isinstance(proof,str) or not re.fullmatch(r"zrc1\.[A-Za-z0-9_-]{1,2000}={0,2}\.[0-9a-f]{64}",proof):
        raise invalid
    _,encoded,sig=proof.split(".")
    if not hmac.compare_digest(seal(encoded),sig):
        raise invalid
    try:
        fields=json.loads(base64.urlsafe_b64decode(encoded))
        now=int(time.time())
        if (not isinstance(fields,dict) or fields.get("policy")!="reading-v1" or fields["project"]!=project
                or fields["actor"]!=actor or scope not in ("internal","submission") or fields["scope"]!=scope
                or fields["review"] not in ("approved","masked") or not now<fields["expires"]<=now+3600
                or not re.fullmatch("[0-9a-f]{32}",fields["request"])
                or not re.fullmatch("[0-9a-f]{64}",fields["sha256"])
                or not re.fullmatch("[0-9a-f]{64}",fields["version"])
                or type(fields["size"]) is not int or not 0<fields["size"]<100*1024*1024):
            raise invalid
    except (TypeError,KeyError,ValueError,RecursionError):
        raise invalid from None
    return fields


LOCATION=re.compile(r"(?:第 [0-9]{1,6} (?:行|段|页(?: · 第 [0-9]{1,6} 行)?)|表 [12] 序号 [0-9]{1,7}|工作表记录 [0-9]{1,6}|记录 [0-9]{1,6}|证件材料|证件或签字页)")


def unpack(body,fields):
    """在任何解析、归档及外部写入之前核对整个副本和页码表，只向项目云盘写 PDF。"""
    invalid=ApiError(400,"脱敏副本或定位表已更改，请重新复审。")
    digest=hashlib.sha256()
    while block:=body.read(1024*1024):
        digest.update(block)
    if not hmac.compare_digest(digest.hexdigest(),fields["sha256"]):
        raise invalid
    body.seek(0)
    size=fields["size"]
    if body.read(5)!=b"%PDF-":
        raise invalid
    body.seek(0)
    version=hashlib.sha256()
    remaining=size
    while remaining:
        block=body.read(min(remaining,1024*1024))
        if not block:
            raise invalid
        version.update(block)
        remaining-=len(block)
    if not hmac.compare_digest(version.hexdigest(),fields["version"]):
        raise invalid
    try:
        routes=json.loads(body.read(512001))
        if (body.read(1) or not isinstance(routes,list) or not 0<len(routes)<=3000 or
                any(not isinstance(r,list) or len(r)!=2 or not LOCATION.fullmatch(r[0])
                    or type(r[1]) is not int or not 0<r[1]<=10000 for r in routes)):
            raise invalid
    except (ValueError,TypeError,RecursionError):
        raise invalid from None
    body.truncate(size)
    body.seek(0)
    return json.dumps(routes,ensure_ascii=False)
