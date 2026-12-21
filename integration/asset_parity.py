"""Internal, version-bound case annotations. These do not post or re-count ledger entries."""
from decimal import Decimal
import json
import re
import unicodedata
from uuid import uuid4

import business as biz
import case_catalog
import case_nodes
import claim_progress
import claim_steps
import managed_space
from managed_workflow import project_cloud
from server import ApiError, same_version

TRANSFER_KINDS = ("subscription", "investment", "return", "other")
MATERIAL_KINDS = ("disclosure", "title", "plan", "auction", "deal", "receipt", "appraisal", "comparable")


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS case_asset_links(
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
        type TEXT NOT NULL CHECK(type IN ('transfer','material')),
        file TEXT NOT NULL, etag TEXT NOT NULL, payload TEXT NOT NULL,
        actor TEXT NOT NULL REFERENCES biz_users(id), created TEXT NOT NULL,
        revoked TEXT, revokedBy TEXT REFERENCES biz_users(id))""")
    db.execute("""CREATE INDEX IF NOT EXISTS case_asset_by_project
                  ON case_asset_links(project,revoked,created)""")


def _norm(value):
    return "".join(unicodedata.normalize("NFKC", value).split()).casefold()


def _access(db, user, data, write):
    actor = biz._active(biz.session(db, user))
    if data.get("expectedActorId") != actor["id"]:
        raise ApiError(409, "账号已变化，请刷新工作台")
    project = biz._project(db, actor, data.get("projectId"), write)
    pid = project["id"]
    if actor["role"] == "client" or not managed_space.managed_project(db, pid):
        raise ApiError(403, "资产核查记录仅对办理团队开放")
    if not case_catalog.enabled(db, pid):
        raise ApiError(404, "项目尚未启用案卷")
    return actor, project


def _index(db, user, actor, pid):
    catalog = case_catalog.dispatch(db, user, "GET", dict(projectId=pid, expectedActorId=actor["id"]))
    # The same authorised catalog covers imported material and subsequent uploads.
    # Do not re-add files rejected by its version or visibility checks.
    docs = {d["id"]: d for d in catalog["docs"]}
    receipts = {fid for fid, d in docs.items() if d["kind"] == "交易凭证"}
    for fid, etag in db.execute("""SELECT file,etag FROM file_archive
                WHERE project=? AND category IN ('0301','0302')""", (pid,)):
        if fid in docs and same_version(docs[fid]["etag"], etag):
            receipts.add(fid)
    products = {p["name"]:p for p in catalog["products"] if p.get("agentProductId")
                and not p.get("ambiguous") and p.get("status") not in ("rejected","recheck","deferred","conflict")
                and p.get("productSourceId") in docs and p["productSourceId"] in p["docs"]}
    claim = catalog["facts"].get("claim") or {}
    legacy = {i["name"].removeprefix("（受让）"):claim["doc"] for i in claim.get("items", [])}
    return docs, receipts, products, legacy


def _links(db, pid):
    return [dict(json.loads(r["payload"]), id=r["id"], type=r["type"], fileId=r["file"],
                 etag=r["etag"], created=r["created"], by=r["name"])
            for r in db.execute("""SELECT a.*,u.name FROM case_asset_links a JOIN biz_users u ON u.id=a.actor
                  WHERE a.project=? AND a.revoked IS NULL ORDER BY a.created,a.id""", (pid,))]


def _progress(db, pid):
    events = db.execute("""SELECT currentStage,currentPhase FROM active_claim_events
                      WHERE project=? AND (currentStage!='' OR currentPhase!='')
                      ORDER BY date DESC,changedAt DESC,id""", (pid,)).fetchall()
    stage = next((r["currentStage"] for r in events if r["currentStage"]), "")
    phase = next((r["currentPhase"] for r in events if r["currentPhase"]), "")
    meeting = db.execute("""SELECT a.id,a.title FROM claim_progress_tasks t
                     JOIN case_actions a ON a.id=t.task JOIN active_case_nodes n ON n.id=a.node
                     WHERE n.project=? AND t.stepId='meeting-check' AND a.state!='done'
                     ORDER BY a.dueDate,a.id LIMIT 1""", (pid,)).fetchone()
    return dict(stage=claim_progress.STAGES.get(stage, ""), phase=claim_steps.PHASES.get(phase, ""),
                meeting=meeting[0] if meeting and stage == "followup" else "",
                meetingTitle=meeting[1] if meeting and stage == "followup" else "")


def _live(db, pid, ids, verify):
    if not ids:
        return {}
    cloud = project_cloud(db, pid, None)
    if cloud is None:
        raise ApiError(503, "暂时无法核对云盘原件")
    current = {}
    for meta in case_catalog.find_current_files(db, pid, cloud, ids):
        if meta["id"] in verify:
            cloud.check_listed(meta)
        current[meta["id"]] = meta["etag"]
    return current


def _private_text(data,key,label,limit,required=False):
    from case_redact import mask_aliases
    return mask_aliases(biz._string(data.get(key,""),label,limit,required))


def _transfer(data, rows, statement, statement_version, product_id):
    kind = biz._choice(data.get("kind"), TRANSFER_KINDS, "划款性质")
    day = biz._date(biz._string(data.get("date"), "交易日期", 10, True))
    amount = biz._string(data.get("amount"), "人民币金额", 17, True)
    if not re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,2})?", amount) or Decimal(amount) <= 0:
        raise ApiError(400, "金额须为正数，最多保留两位小数")
    payer = _private_text(data, "payer", "付款户名", 100, True)
    payee = _private_text(data, "payee", "收款户名", 100, True)
    serial = _private_text(data, "serial", "银行流水号", 100)
    ref = _private_text(data, "ref", "凭证位置", 120, True)
    for row in rows:
        if row["type"] != "transfer":
            continue
        repeated_ref = row["fileId"] == data["fileId"] and _norm(row["ref"]) == _norm(ref)
        repeated_serial = (serial and _norm(row["serial"]) == _norm(serial)
                           and _norm(row["payer"]) == _norm(payer) and row["date"] == day)
        if repeated_ref or repeated_serial:
            raise ApiError(409, "这笔流水或凭证位置已经登记，请核对已有记录")
    return dict(kind=kind, date=day, payer=payer, payee=payee, amount=format(Decimal(amount), ".2f"),
                serial=serial, ref=ref, product=data["product"], productId=product_id, statement=statement,
                statementEtag=statement_version)


def _material(data, rows):
    kind = biz._choice(data.get("kind"), MATERIAL_KINDS, "材料用途")
    asset = biz._string(data.get("asset", ""), "标的编号", 64)
    ref = _private_text(data, "ref", "原件中的位置", 160)
    materials = [row for row in rows if row["type"] == "material"]
    if asset:
        name = next((row["name"] for row in materials if row["asset"] == asset), None)
        if not name:
            raise ApiError(409, "标的已变化，请重新选择")
        if any(row["asset"] == asset and row["fileId"] == data["fileId"] and row["kind"] == kind
               and _norm(row["ref"]) == _norm(ref) for row in materials):
            raise ApiError(409, "此处原件已关联到该标的")
    else:
        name = _private_text(data, "name", "标的名称", 120, True)
        if any(_norm(row["name"]) == _norm(name) for row in materials):
            raise ApiError(409, "已有同名标的，请选择已有标的或补充权证编号")
        asset = str(uuid4())
    return dict(asset=asset, name=name, ref=ref, kind=kind)


def dispatch(db, user, method, data):
    if method not in ("GET", "POST"):
        raise ApiError(405, "不支持此操作")
    write = method == "POST"
    base = {"projectId", "expectedActorId"}
    action = ""
    verify = set()
    if write:
        action = biz._choice(data.get("action"), ("transfer", "material", "revoke"), "核查操作")
        fields = {"transfer": {"date", "payer", "payee", "amount", "kind", "ref", "serial", "product", "productId", "statement", "statementEtag"},
                  "material": {"asset", "name", "kind", "ref"}, "revoke": {"id"}}
        biz._check_keys(data, base | {"action", "fileId", "etag"} | fields[action])
        fid = biz._string(data.get("fileId"), "原件编号", 512, True)
        if fid != data["fileId"]:
            raise ApiError(400, "原件编号无效")
        etag = biz._string(data.get("etag"), "原件版本", 512, True)
        verify.add(fid)
        if action == "transfer":
            verify.add(biz._string(data.get("statement"), "产品出处", 512, True))
    else:
        biz._check_keys(data, base)
    # Resolve only IDs present in this project's evidence index, outside the SQLite write lock.
    with biz._transaction(db):
        actor, project = _access(db, user, data, write)
        pid = project["id"]
        ids = {r[0] for r in db.execute("SELECT DISTINCT file FROM case_asset_links WHERE project=? AND revoked IS NULL", (pid,))}
        ids.update(r[0] for r in db.execute("""SELECT DISTINCT json_extract(payload,'$.statement')
                       FROM case_asset_links WHERE project=? AND type='transfer' AND revoked IS NULL""", (pid,)))
        scope = case_catalog.scope_files(db, pid)
        if not verify <= scope:
            raise ApiError(403, "原件不在当前案卷中")
        ids = {f for f in (ids | verify) & scope if managed_space.can_reference(db, actor, pid, f)}
        if not verify <= ids:
            raise ApiError(403, "无权引用所选原件")
        revision = db.execute("SELECT MAX(rowid) FROM case_asset_links WHERE project=?", (pid,)).fetchone()[0]
    live = _live(db, pid, ids, verify)
    with biz._transaction(db, write):
        actor, project = _access(db, user, data, write)
        if write and revision != db.execute("SELECT MAX(rowid) FROM case_asset_links WHERE project=?", (pid,)).fetchone()[0]:
            raise ApiError(409, "核查记录已更新，请刷新后重试")
        docs, receipts, products, legacy = _index(db, user, actor, pid)

        def current(key, version):
            return key in docs and same_version(docs[key]["etag"], version) and same_version(live.get(key), version)

        def product_for(record):
            # A transfer requires the specific product and its own current source.
            # Old records without a product identity were declaration-only.
            name = record.get("product")
            product = products.get(name) if isinstance(name, str) else None
            if not product:
                return None
            source = product["productSourceId"]
            if record.get("statement") != source or not current(source, record.get("statementEtag")):
                return None
            if "productId" in record:
                return product if record["productId"] == product["agentProductId"] else None
            return product if legacy.get(name) == source else None

        rows = [r for r in _links(db, pid) if current(r["fileId"], r["etag"]) and
                (r["type"] != "transfer" or (r["fileId"] in receipts and product_for(r)))]
        if not write:
            files = [dict(id=f, etag=d["etag"], filename=d["filename"], sourcePath=d["sourcePath"],
                          receipt=f in receipts) for f, d in docs.items()]
            return dict(actorId=actor["id"], project=pid, canEdit=case_nodes._manage(project),
                        files=files, links=rows, progress=_progress(db, pid))
        if not current(fid, etag):
            raise ApiError(409, "原件版本已变化，请重新核对")
        if action == "revoke":
            key = biz._string(data.get("id"), "关联编号", 64, True)
            if not any(r["id"] == key and r["fileId"] == fid for r in rows):
                raise ApiError(409, "关联已撤销或不可用")
            db.execute("""UPDATE case_asset_links SET revoked=?,revokedBy=?
                          WHERE project=? AND id=? AND revoked IS NULL""", (biz._now(), actor["id"], pid, key))
            payload = {}
        else:
            if action == "transfer":
                if fid not in receipts:
                    raise ApiError(400, "请先将所选原件归档为流水或交易凭证")
                product = product_for(data)
                if not product:
                    raise ApiError(409, "产品、期次或产品依据已变化，请重新核对")
                statement = product["productSourceId"]
                payload = _transfer(data, rows, statement, docs[statement]["etag"], product["agentProductId"])
            else:
                payload = _material(data, rows)
            key = str(uuid4())
            db.execute("""INSERT INTO case_asset_links(id,project,type,file,etag,payload,actor,created)
                VALUES(?,?,?,?,?,?,?,?)""", (key, pid, action, fid, docs[fid]["etag"],
                                             json.dumps(payload, ensure_ascii=False), actor["id"], biz._now()))
        biz.append_audit(db, actor, "case.asset." + action, pid, key, "依据版本 " + docs[fid]["etag"])
        return dict(actorId=actor["id"], project=pid, id=key, asset=payload.get("asset"))
