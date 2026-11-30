"""Project ledger suggestions tied to a readable, current version of a space file."""
import hashlib
import json

import business


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_drafts (
        id TEXT PRIMARY KEY, binding TEXT NOT NULL, project TEXT NOT NULL REFERENCES biz_projects(id),
        file TEXT NOT NULL, etag TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
        created TEXT NOT NULL, adopted TEXT REFERENCES biz_entries(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS ai_source ON ai_drafts(project,binding,file)")
    db.execute("CREATE INDEX IF NOT EXISTS ai_adopted ON ai_drafts(adopted) WHERE adopted IS NOT NULL")

    if "transferRef" not in {r[1] for r in db.execute("PRAGMA table_info(ai_drafts)")}:
        db.execute("ALTER TABLE ai_drafts ADD COLUMN transferRef TEXT NOT NULL DEFAULT ''")
    db.execute("""CREATE INDEX IF NOT EXISTS ai_transfer_reference ON ai_drafts(project,transferRef)
               WHERE transferRef<>''""")

    if db.execute("SELECT 1 FROM biz_meta WHERE key='ai-periodic-payment-v1'").fetchone():
        return
    from ledger_extract import periodic_payment_obligation
    for row in db.execute("SELECT * FROM ai_drafts WHERE kind='flow' AND adopted IS NULL").fetchall():
        payload = json.loads(row["payload"])
        if not periodic_payment_obligation("flow", payload["quote"]):
            continue
        payload["entry"]["type"] = "followup"
        for field in ("amount","auctionAmount","fromParty","toParty"):
            payload["entry"][field] = ""
            payload.get("fieldEvidence",{}).pop(field,None)
        db.execute("UPDATE ai_drafts SET kind='followup',payload=? WHERE id=?", (json.dumps(payload),row["id"]))
        ref = (row["project"],row["file"],row["etag"])
        record = db.execute("SELECT analysis FROM project_files WHERE project=? AND file=? AND analyzed_etag=?",ref).fetchone()
        if record and record[0]:
            result = json.loads(record[0])
            matching = [f for f in result["findings"] if (f["quote"],f["location"]) == (payload["quote"],payload["location"])]
            if matching:
                result["findings"] = [f for f in result["findings"] if f not in matching]
                for finding in matching:
                    if not any((t["quote"],t["location"]) == (finding["quote"],finding["location"]) for t in result["tasks"]):
                        result["tasks"].append(dict(finding,done=False))
                db.execute("UPDATE project_files SET analysis=? WHERE project=? AND file=? AND analyzed_etag=?",
                           (json.dumps(result),*ref))
    db.execute("INSERT INTO biz_meta(key,value) VALUES ('ai-periodic-payment-v1','1')")


def store(db, source, result):
    binding, project, file, etag = (source[k] for k in ("bindingId", "projectId", "fileId", "etag"))
    now = business._now()
    db.execute("DELETE FROM ai_drafts WHERE binding=? AND file=? AND adopted IS NULL", (binding, file))
    for draft in result.get("drafts", []):
        fields = draft["entry"]
        key = [binding, file, etag.strip('"'), fields["type"], draft["location"], draft["quote"], fields["title"]]
        digest = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()
        reference = business.transfer_reference(fields.get("transferRef", "")) if fields["type"] == "flow" else ""
        if reference:
            quote = draft.get("fieldEvidence",{}).get("transferRef",{}).get("quote") or draft["quote"]
            if reference not in business.unicodedata.normalize("NFKC", quote).upper():
                reference = ""
        db.execute("""INSERT INTO ai_drafts(id,binding,project,file,etag,kind,payload,created,transferRef)
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET transferRef=excluded.transferRef""",
            ("ai-"+digest,binding,project,file,etag,fields["type"],json.dumps(draft,ensure_ascii=False),now,reference))


def readable(db, cloud, actor, row, cache):
    from server import ApiError, same_version
    from space_sync import source_current
    from managed_workflow import project_cloud
    from managed_space import can_reference
    if (not can_reference(db,actor,row["project"],row["file"]) or
            not source_current(db, row["binding"], row["file"], row["etag"])):
        return False
    key = (row["project"], row["file"])
    if key not in cache:
        try:
            cache[key] = project_cloud(db, row["project"], cloud).check_read(row["file"])["etag"]
        except ApiError as error:
            if error.status not in (403,404,409,422):
                raise
            cache[key] = None
    return same_version(cache[key], row["etag"])


def display(row):
    payload = json.loads(row["payload"])
    fields = dict.fromkeys(business.FIELDS, "")
    fields.update(payload["entry"])
    fields.update(id=row["id"], type=row["kind"], projectId=row["project"], aiDraft=True,
                  status="AI待核", clientVisible=False, transferRef=row["transferRef"], sourceFileId=row["file"], sourceEtag=row["etag"],
                  quote=payload["quote"], location=payload["location"], fieldEvidence=payload.get("fieldEvidence", {}),
                  version=1, createdAt=row["created"], updatedAt=row["created"])
    return fields


CASH_FIELDS = ("amount", "cashDirection", "date", "fromParty", "toParty")


def _source(item):
    return {key:item[key] for key in ("source","sourceFileId","sourceEtag","quote","location")}


def _group(rows):
    items = [display(row) for row in rows]
    # Use the best-supported primary source and fill gaps only from readable, agreeing citations.
    items.sort(key=lambda d: (-sum(bool(d.get(k)) for k in CASH_FIELDS),d["id"]))
    result = dict(items[0])
    sources = []
    for item in items:
        source = _source(item)
        if source not in sources:
            sources.append(source)
    result["sources"] = sources
    if result["type"] != "flow":
        return result
    conflicts = []
    for field in CASH_FIELDS:
        supported = {item[field] for item in items if item[field] != ""}
        if len(supported) > 1:
            conflicts.append(business.FIELD_NAMES[field])
            result[field] = ""
            result["fieldEvidence"].pop(field,None)
        elif supported:
            cite = next(item for item in items if item[field] != "")
            result[field] = cite[field]
            evidence = cite.get("fieldEvidence",{}).get(field) or {}
            result["fieldEvidence"][field] = {**_source(cite),**evidence}
    if conflicts:
        reason = "同一凭证的来源记载不一致：" + "、".join(conflicts)
    elif not result["cashDirection"] and any(("尚未批准" in i["quote"] or "未支付" in i["quote"]) for i in items):
        reason = "资料记载为尚未支付的款项，未计入收付金额"
    elif not result["transferRef"]:
        reason = "缺少唯一的单笔资金凭证编号"
    elif not result["amount"] or not result["cashDirection"]:
        reason = "未核实金额或项目收付方向"
    else:
        reason = ""
    result["cashReviewReason"] = reason
    result["cashConflict"] = bool(conflicts)
    return result


def _matched_entry(db, row):
    if row["adopted"]:
        return row["adopted"]
    if row["transferRef"]:
        official = db.execute("""SELECT id FROM biz_entries WHERE projectId=? AND type='flow'
            AND deleted=0 AND transferRef=?""",(row["project"],row["transferRef"])).fetchone()
        if official:
            return official[0]
        # An adopted source can be archived, superseded, or inaccessible to this reader.
        # Its accounting event must still be idempotent; none of its contents are disclosed.
        adopted = db.execute("""SELECT adopted FROM ai_drafts WHERE project=? AND transferRef=?
                               AND adopted IS NOT NULL LIMIT 1""",(row["project"],row["transferRef"])).fetchone()
        if adopted:
            return adopted[0]
    return None


def _visible_entries(db, actor, entries):
    # Adoption copies quotations into the ledger itself. A later publication of that
    # ledger row must still respect every source used to produce the adopted record.
    from managed_space import can_reference
    result = []
    for entry in entries:
        sources = db.execute("SELECT project,file FROM ai_drafts WHERE adopted=?", (entry["id"],))
        if all(project == entry["projectId"] and can_reference(db,actor,project,file) for project,file in sources):
            result.append(entry)
    return result


def _client_entries(db, user, query):
    with business._transaction(db):
        actor = business.session(db,user)
        if actor["status"] != "active" or actor["role"] != "client":
            return []
        entries = business.dispatch(db,user,"entries","GET",query)["entries"]
        return _visible_entries(db,actor,entries)


def with_evidence(db, cloud, user, query, entries):
    actor = business.session(db,user)
    if actor["status"] != "active":
        return []
    if actor["role"] == "client":
        return _client_entries(db,user,query)
    projects = {p["id"] for p in business.visible_projects(db,user)}
    if "projectId" in query:
        projects.intersection_update({query["projectId"]})
    if not projects:
        return []
    marks = ",".join("?" for _ in projects)
    rows = db.execute(f"SELECT * FROM ai_drafts WHERE project IN ({marks}) ORDER BY created DESC,id", tuple(projects))
    cache, visible = {}, []
    for row in rows.fetchall():
        if row["kind"] not in business.READ_TYPES[actor["role"]] or row["kind"] != query.get("type",row["kind"]):
            continue
        if readable(db,cloud,actor,row,cache):
            visible.append(row)

    actor = business.session(db,user)
    if actor["status"] != "active":
        return []
    if actor["role"] == "client":
        return _client_entries(db,user,query)
    allowed = business.READ_TYPES[actor["role"]]
    projects = {p["id"] for p in business.visible_projects(db,user)}
    from space_sync import source_current
    from managed_space import can_reference
    groups = {}
    for row in visible:
        if (row["project"] in projects and row["kind"] in allowed
                and can_reference(db,actor,row["project"],row["file"])
                and source_current(db,row["binding"],row["file"],row["etag"])):
            groups.setdefault((row["project"],row["transferRef"] or row["id"],bool(row["transferRef"])), []).append(row)
    result = _visible_entries(db,actor,(entry for entry in entries if entry["projectId"] in projects and entry["type"] in allowed))
    official = {entry["id"]:entry for entry in result}
    term = query.get("q","").strip().casefold()
    for rows in groups.values():
        item = _group(rows)
        linked = _matched_entry(db,rows[0])
        if linked:
            entry = official.get(linked)
            if entry:
                entry.setdefault("sources",[]).extend(item["sources"])
                for field, citation in item.get("fieldEvidence", {}).items():
                    if field in business.FIELDS and item.get(field) and item[field] == entry.get(field):
                        entry.setdefault("fieldEvidence", {})[field] = {**_source(item), **citation}
                if item["type"] == "flow":
                    reason = item["cashReviewReason"]
                    if any(entry[k] and item[k] and entry[k] != item[k] for k in CASH_FIELDS):
                        reason = "正式记录与原文记载不一致，请核对"
                    entry["cashReviewReason"] = reason
            continue
        if not term or any(term in str(item.get(k,"")).casefold() for k in business.FIELDS | {"sources","location","quote"}):
            result.append(item)
    return result


def list_visible(db, cloud, user, query):
    return [item for item in with_evidence(db,cloud,user,query,[]) if item.get("aiDraft")]


def adopt(db, cloud, user, data):
    if set(data) != {"id","projectId"} or not isinstance(data["id"],str):
        raise business.BusinessError(400, "请指定要采纳的草稿和项目")
    pid = business.require_project(db,user,data["projectId"],write=True)["id"]
    def get():
        row = db.execute("SELECT * FROM ai_drafts WHERE id=? AND project=?", (data["id"],pid)).fetchone()
        if not row:
            raise business.BusinessError(404,"草稿已更新或不存在")
        return row
    requested = get()
    reference = requested["transferRef"]
    rows = db.execute("SELECT * FROM ai_drafts WHERE project=? AND transferRef=?", (pid,reference)).fetchall() if reference else [requested]
    cache = {}
    actor = business.session(db,user)
    visible = [r for r in rows if readable(db,cloud,actor,r,cache)]
    if not any(r["id"] == requested["id"] for r in visible):
        raise business.BusinessError(409,"原文已变化或无权读取，请刷新")
    with business._transaction(db,True):
        business.require_project(db,user,pid,write=True)
        actor = business.session(db,user)
        row = get()
        if row["kind"] not in business.WRITE_TYPES[actor["role"]]:
            raise business.BusinessError(403,"当前角色无权采纳这类记录")
        from space_sync import source_current
        from managed_space import can_reference
        current = []
        for original in visible:
            fresh = db.execute("SELECT * FROM ai_drafts WHERE id=?", (original["id"],)).fetchone()
            if (fresh and fresh["payload"] == original["payload"] and fresh["transferRef"] == reference
                    and can_reference(db,actor,pid,fresh["file"])
                    and source_current(db,fresh["binding"],fresh["file"],fresh["etag"])):
                current.append(fresh)
        if not any(r["id"] == row["id"] for r in current):
            raise business.BusinessError(409,"原文已更新，请刷新")
        linked = _matched_entry(db,row)
        if linked:
            return {"entry":business._entry(db,pid,linked)}
        draft = _group(current)
        if draft.get("cashConflict"):
            raise business.BusinessError(409,draft["cashReviewReason"])
        fields = {k:draft[k] for k in business.FIELDS}
        fields.update(projectId=pid,status="待核实",clientVisible=False)
        fields["notes"] = (fields["notes"] + "\n原文位置：" + draft["location"] + "\n原文摘录：" + draft["quote"]).strip()[:24000]
        result = business.dispatch(db,user,"entries","POST",fields)
        eid = result["entry"]["id"]
        db.executemany("UPDATE ai_drafts SET adopted=? WHERE id=?",[(eid,r["id"]) for r in current])
        business.append_audit(db,user,"ai.adopt",pid,eid,row["file"])
        return result
