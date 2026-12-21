"""Project ledger suggestions tied to a readable, current version of a space file."""
import hashlib
import json
import re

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
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            ("ai-"+digest,binding,project,file,etag,fields["type"],json.dumps(draft,ensure_ascii=False),now,reference))


def _source_allowed(db, actor, row):
    from space_sync import source_current
    from managed_space import can_reference
    return (can_reference(db, actor, row["project"], row["file"]) and
            source_current(db, row["binding"], row["file"], row["etag"]))


UNREADABLE = (403, 404, 409, 422)


def _read_etag(check, source):
    from server import ApiError
    try:
        return check(source)["etag"]
    except ApiError as error:
        if error.status not in UNREADABLE:
            raise
        return None


def readable(db, cloud, actor, row, cache):
    from server import ApiError, same_version
    from managed_workflow import project_cloud
    if not _source_allowed(db, actor, row):
        return False
    key = (row["project"], row["file"])
    if key not in cache:
        try:
            cache[key] = project_cloud(db, row["project"], cloud).check_read(row["file"])["etag"]
        except ApiError as error:
            if error.status not in UNREADABLE:
                raise
            cache[key] = None
    return same_version(cache[key], row["etag"])


def _readable_rows(db, cloud, actor, rows):
    from managed_space import ProjectSpace
    from managed_workflow import project_cloud
    from server import ApiError, same_version
    candidates = [row for row in rows if _source_allowed(db, actor, row)]
    by_project = {}
    for row in candidates:
        by_project.setdefault(row["project"], set()).add(row["file"])
    versions = {}
    for project, files in by_project.items():
        try:
            connector = project_cloud(db, project, cloud)
            if isinstance(connector, ProjectSpace):
                for meta in connector.find_files(files):
                    versions[project, meta["id"]] = _read_etag(connector.check_listed, meta)
            else:
                for file in files:
                    versions[project, file] = _read_etag(connector.check_read, file)
        except ApiError as error:
            if error.status not in UNREADABLE:
                raise
    return [row for row in candidates
            if same_version(versions.get((row["project"], row["file"])), row["etag"])]


def _bank_projection(db, row, cache):
    """Complete legacy drafts only from an independently parsed, exact source row."""
    if row["kind"] != "flow" or row["adopted"] or row["transferRef"]:
        return row
    from asset_discovery import FORMAT
    from ledger_extract import DEMO_ROW, UNCONFIRMED
    payload = json.loads(row["payload"])
    location, quote = payload.get("location", ""), payload.get("quote", "")
    source = payload["entry"].get("source", "")
    position = re.fullmatch(r"(.+) · 第 (\d+) 行", location)
    if not position or not source.lower().endswith(".xlsx · " + location.lower()) or DEMO_ROW.search(quote):
        return row
    key = (row["project"], row["file"], row["etag"], FORMAT)
    if key not in cache:
        if "available" not in cache:
            cache["available"] = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='discovery_versions'").fetchone())
        parsed = db.execute("""SELECT payload FROM discovery_versions WHERE project=? AND fileId=?
                            AND etag=? AND format=? AND state='ready'""", key).fetchone() if cache["available"] else None
        data = json.loads(parsed[0]) if parsed else {}
        rows = {}
        if data.get("table"):
            for fact in data.get("facts", []):
                address = re.fullmatch(r"(.+)![A-Z]+(\d+)", fact.get("location", ""))
                if address:
                    rows.setdefault(address.groups(), []).append(fact)
        cache[key] = rows
    matches = cache[key].get(position.groups(), [])
    if len(matches) != 1:
        return row
    fact = matches[0]
    kind = fact.get("kind")
    raw_ref = fact.get("reference", "")
    if kind not in ("income", "expense") or fact.get("currency") != "CNY" or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", raw_ref):
        return row
    ref = business.transfer_reference(raw_ref)
    cells = {v.strip() for v in quote.split("|")}
    evidence = [fact.get(k, "") for k in ("date","subject","target","reference","quote")]
    direction = "实收" if kind == "income" else "实付"
    if (not all(v and v in cells for v in evidence) or direction not in cells or
            not cells.intersection({"CNY", "人民币"}) or UNCONFIRMED.search(" ".join(cells - {fact.get("product","")}))):
        return row
    amount = fact.get("amount", "")
    if (not re.fullmatch(r"\d{1,14}\.\d{2}", amount) or business.Decimal(amount) <= 0 or
            not re.fullmatch(r"\d+(?:\.\d{1,2})?", fact["quote"]) or business.Decimal(fact["quote"]) != business.Decimal(amount)):
        return row
    fields = dict(date=fact["date"], fromParty=fact["subject"], toParty=fact["target"], amount=amount,
                  transferRef=ref, cashDirection=kind)
    if any(payload["entry"].get(k) not in (None, "", value) for k, value in fields.items()):
        return row
    payload["entry"].update(fields)
    for field in fields:
        payload.setdefault("fieldEvidence", {})[field] = dict(quote=quote, location=location)
    return dict(row, payload=json.dumps(payload, ensure_ascii=False), transferRef=ref)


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
    result["sourceRevision"] = hashlib.sha256(json.dumps(sorted((r["id"], r["etag"], r["payload"]) for r in rows), ensure_ascii=False).encode()).hexdigest()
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
        if entry.get("legalDetails",{}).get("opinionId") and not business.legal_register.sources_visible(db,actor,entry):
            continue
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
        return _visible_entries(db,actor,_scope_entries(db,entries))


def _scope_entries(db,entries,historical=False):
    import case_catalog
    scopes={}
    for e in entries:
        p=e["projectId"]
        if p not in scopes:
            files=case_catalog.scope_files(db,p)
            scopes[p]=None if files is None else case_catalog.scope_entries(db,p,files)
        current=scopes[p] is None or e["id"] in scopes[p]
        if current!=historical:
            yield e


def with_evidence(db, cloud, user, query, entries,historical=False):
    import case_catalog
    actor = business.session(db,user)
    if actor["status"] != "active":
        return []
    if historical:
        if actor["role"]!="admin" or not query.get("projectId"):
            raise business.BusinessError(403,"仅项目管理员可查看历史登记")
        return _visible_entries(db,actor,_scope_entries(db,entries,historical=True))
    if actor["role"] == "client":
        return _client_entries(db,user,query)
    projects = {p["id"] for p in business.visible_projects(db,user)}
    if "projectId" in query:
        projects.intersection_update({query["projectId"]})
    if not projects:
        return []
    marks = ",".join("?" for _ in projects)
    rows = db.execute(f"SELECT * FROM ai_drafts WHERE project IN ({marks}) ORDER BY created DESC,id", tuple(projects))
    scopes={p:case_catalog.scope_files(db,p) for p in projects}
    eligible = (row for row in rows.fetchall() if row["kind"] in business.READ_TYPES[actor["role"]]
                and (scopes[row["project"]] is None or row["file"] in scopes[row["project"]])
                and row["kind"] == query.get("type", row["kind"]))
    bank_cache = {}
    visible = [_bank_projection(db, row, bank_cache) for row in _readable_rows(db, cloud, actor, eligible)]

    actor = business.session(db,user)
    if actor["status"] != "active":
        return []
    if actor["role"] == "client":
        return _client_entries(db,user,query)
    allowed = business.READ_TYPES[actor["role"]]
    projects = {p["id"] for p in business.visible_projects(db,user)}
    groups = {}
    for row in visible:
        if (row["project"] in projects and row["kind"] in allowed
                and _source_allowed(db,actor,row)):
            groups.setdefault((row["project"],row["transferRef"] or row["id"],bool(row["transferRef"])), []).append(row)
    result = _visible_entries(db,actor,_scope_entries(db,(entry for entry in entries if entry["projectId"] in projects and entry["type"] in allowed)))
    official = {entry["id"]:entry for entry in result}
    current_marks = ",".join("?" for _ in projects)
    reviewed = {r[0] for r in db.execute(f"""SELECT DISTINCT entityId FROM biz_audit
                 WHERE projectId IN ({current_marks}) AND action IN ('cash.confirm','cash.link')""", tuple(projects))} if projects else set()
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
                    # A reviewer can fill missing extraction fields from this exact version.
                    # Any later, unlinked source still requires the usual conflict check.
                    if linked in reviewed and all(r["adopted"] == linked for r in rows) and not item["cashConflict"]:
                        reason = ""
                    entry["cashReviewReason"] = entry.get("cashReviewReason") or reason
            continue
        if not term or any(term in str(item.get(k,"")).casefold() for k in business.FIELDS | {"sources","location","quote"}):
            result.append(item)
    return result


def list_visible(db, cloud, user, query):
    return [item for item in with_evidence(db,cloud,user,query,[]) if item.get("aiDraft")]


def _reviewed_payment(draft, confirmation):
    if draft["type"] != "flow" or not isinstance(confirmation, dict):
        raise business.BusinessError(400, "请选择一条资金线索核对")
    business._check_keys(confirmation, {"sourceRevision","amount","transferRef","cashDirection","note","date","fromParty","toParty"})
    if not confirmation.get("sourceRevision") or confirmation["sourceRevision"] != draft["sourceRevision"]:
        raise business.BusinessError(409, "原件依据已变化，请刷新后重新核对")
    amount = business._amount(confirmation.get("amount"))
    reference = business.transfer_reference(confirmation.get("transferRef",""))
    direction = business._choice(confirmation.get("cashDirection"), {"income","expense"}, "收付方向")
    note = business._string(confirmation.get("note"), "核对依据", 1200, True)
    if not amount or business.Decimal(amount) <= 0 or not reference:
        raise business.BusinessError(400, "实收实付须填写正数金额和单笔交易流水号")
    if draft["transferRef"] and reference != draft["transferRef"]:
        raise business.BusinessError(409, "流水号与原件已识别的单笔编号不符")
    payment = dict(amount=amount,transferRef=reference,cashDirection=direction,status="实收" if direction=="income" else "实付")
    if "date" in confirmation:
        payment["date"] = business._date(confirmation["date"])
    for key in ("fromParty","toParty"):
        if key in confirmation:
            payment[key] = business._string(confirmation[key],business.FIELD_NAMES[key],300)
    return payment,note


def adopt(db, cloud, user, data):
    if set(data) not in ({"id","projectId"},{"id","projectId","cashConfirmation","expectedActorId"}) or not isinstance(data.get("id"),str):
        raise business.BusinessError(400, "请指定要采纳的草稿和项目")
    pid = business.require_project(db,user,data["projectId"],write=True)["id"]
    def get():
        row = db.execute("SELECT * FROM ai_drafts WHERE id=? AND project=?", (data["id"],pid)).fetchone()
        if not row:
            raise business.BusinessError(404,"草稿已更新或不存在")
        return row
    requested = get()
    actor = business.session(db,user)
    if not readable(db,cloud,actor,requested,{}):
        raise business.BusinessError(409,"原文已变化或无权读取，请刷新")
    bank_cache = {}
    reference = _bank_projection(db, requested, bank_cache)["transferRef"]
    rows = [requested]
    if reference:
        rows = db.execute("""SELECT * FROM ai_drafts WHERE project=? AND kind='flow' AND
                            (transferRef=? OR (transferRef='' AND adopted IS NULL AND payload LIKE '%.xlsx%'))""",
                          (pid,reference)).fetchall()
    visible = {}
    for original in _readable_rows(db,cloud,actor,rows):
        if _bank_projection(db, original, bank_cache)["transferRef"] == reference:
            visible[original["id"]] = original
    with business._transaction(db,True):
        business.require_project(db,user,pid,write=True)
        actor = business.session(db,user)
        if "cashConfirmation" in data and actor["id"] != data["expectedActorId"]:
            raise business.BusinessError(409, "账号已变化，请刷新")
        row = get()
        if row["kind"] not in business.WRITE_TYPES[actor["role"]]:
            raise business.BusinessError(403,"当前角色无权采纳这类记录")
        from space_sync import source_current
        from managed_space import can_reference
        current = []
        current_cache = {}
        for original in visible.values():
            fresh = db.execute("SELECT * FROM ai_drafts WHERE id=?", (original["id"],)).fetchone()
            if (fresh and fresh["payload"] == original["payload"] and fresh["etag"] == original["etag"]
                    and can_reference(db,actor,pid,fresh["file"])
                    and source_current(db,fresh["binding"],fresh["file"],fresh["etag"])):
                enriched = _bank_projection(db, fresh, current_cache)
                if enriched["transferRef"] == reference:
                    current.append(enriched)
        requested = next((r for r in current if r["id"] == row["id"]), None)
        if not requested:
            raise business.BusinessError(409,"原文已更新，请刷新")
        linked = _matched_entry(db,requested)
        def link_sources(eid, sources):
            db.executemany("UPDATE ai_drafts SET adopted=?,payload=?,transferRef=? WHERE id=?",
                           [(eid,r["payload"],r["transferRef"],r["id"]) for r in sources])
        if linked and "cashConfirmation" not in data:
            entries = _visible_entries(db,actor,[business._entry(db,pid,linked)])
            if not entries:
                raise business.BusinessError(409,"这笔记录已登记，请刷新后查阅有权访问的资料")
            return {"entry":entries[0]}
        draft = _group(current)
        if draft.get("cashConflict"):
            raise business.BusinessError(409,draft["cashReviewReason"])
        fields = {k:draft[k] for k in business.FIELDS}
        fields.update(projectId=pid,status="待核实",clientVisible=False)
        fields["notes"] = (fields["notes"] + "\n原文位置：" + draft["location"] + "\n原文摘录：" + draft["quote"]).strip()[:24000]
        if "cashConfirmation" in data:
            payment,note = _reviewed_payment(draft,data["cashConfirmation"])
            fields.update(payment)
            fields["notes"] = ("收付核对依据："+note+"\n"+fields["notes"])[:24000]
            if not linked:
                prior=db.execute("""SELECT id FROM biz_entries WHERE projectId=? AND type='flow'
                                 AND deleted=0 AND transferRef=?""",(pid,payment["transferRef"])).fetchone()
                linked=prior[0] if prior else None
            if linked:
                existing=business._entry(db,pid,linked)
                if (not _visible_entries(db,actor,[existing]) or any(existing[k]!=v for k,v in payment.items() if k not in ("date","fromParty","toParty"))
                    or any(fields.get(k) and existing.get(k) and fields[k]!=existing[k] for k in ("date","fromParty","toParty"))):
                    raise business.BusinessError(409,"该流水已登记且记录内容不能直接匹配，请先核对已登记明细")
                new_sources=[r for r in current if not r["adopted"]]
                if new_sources:
                    if existing["clientVisible"]:
                        raise business.BusinessError(409,"该流水已经披露，请先审查新增凭证的披露范围")
                    link_sources(linked, new_sources)
                    business.append_audit(db,user,"cash.link",pid,linked,note)
                return {"entry":existing}
        result = business.dispatch(db,user,"entries","POST",fields)
        eid = result["entry"]["id"]
        link_sources(eid, current)
        business.append_audit(db,user,"ai.adopt",pid,eid,row["file"])
        if "cashConfirmation" in data:
            business.append_audit(db,user,"cash.confirm",pid,eid,note)
        return result
