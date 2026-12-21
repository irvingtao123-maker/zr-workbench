"""同一授权、资料版本和业务日期下的项目待办、工作记录与办理进展。"""

import asset_alerts
import case_catalog
import project_work


def _has_journal(db):
    # Older import tooling initialises the claims schema before the journal.
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_work_versions'").fetchone()


def sources(db, pid, scope_ids):
    ids = set(scope_ids)
    if _has_journal(db):
        ids.update(project_work._file_ids(db, pid, {"view": "work"}))
    return project_work._check_files(db, pid, {}, ids=ids)


def _latest(task, records, updates):
    """Work is dated by the actor; transaction time only breaks same-day ties."""
    history = task["events"]
    done = ""
    if task["state"] == "done":
        done = next((e["day"] for e in reversed(history) if e["action"] == "confirm"), "")
    # A note on a work record is not approval. Reopen, reassignment or review
    # supersedes the old action plan even if the same task identifier is retained.
    actions = [e for e in history if e["action"] != "create"]
    candidates = [(e["day"], e["at"], e["note"] or e["title"]) for e in updates]
    candidates.extend((r["day"], r["changedAt"], r["description"]) for r in records)
    candidates.extend((e["day"], e["at"], e["note"] or e["label"]) for e in actions)
    day, _, note = max(reversed(candidates), key=lambda c: c[:2], default=("", "", ""))
    next_step = ""
    if records and task["state"] in ("pending", "returned"):
        current = records[0]
        prior = next((e for e in reversed(actions) if e["action"] in
                      ("confirm", "reopen", "return", "reassign", "submit")), None)
        if not prior or (current["day"], current["changedAt"]) > (prior["day"], prior["at"]):
            next_step = current["nextStep"]
    return dict(doneDate=done, lastDate=day, lastUpdate=note, nextStep=next_step)


def _research_products(db, pid, files, tasks):
    """Resolve a linked research object, never all products mentioned in its file."""
    if not any(t["lead"] for t in tasks.values()):
        return {}
    import asset_agent
    import asset_discovery
    import asset_model
    import case_sources

    by_task = {a["taskId"]: a["productId"] for a in asset_alerts.events(db, pid, files, tasks)
               if a["taskId"] and not a["superseded"]}
    if asset_alerts._installed(db, "recon_gap_tasks"):
        by_task.update(db.execute("SELECT task,productId FROM recon_gap_tasks WHERE project=?", (pid,)))
    snap = asset_discovery.snapshot(db, pid, files, allowed_models=asset_model.allowed_models(db, pid),
                                    include_fields=True)
    case_sources.label_products(snap)
    if asset_alerts._installed(db, "asset_gap_tasks"):
        assigned = dict(db.execute("SELECT fact,task FROM asset_gap_tasks WHERE project=?", (pid,)))
        for fact in snap["facts"]:
            if fact["kind"] not in ("gap", "disposal", "valuation") or not fact["sources"]:
                continue
            tid = assigned.get(asset_agent._gap_key(fact))
            if tid and fact["status"] != "rejected":
                by_task[tid] = fact["productId"]
    names = {p["id"]: p["displayName"] for p in snap["products"]
             if not p["ambiguous"] and p["reviewStatus"] not in ("rejected", "deferred", "recheck")}
    return {tid: names[key] for tid, key in by_task.items() if tid in tasks and key in names}


def enrich(db, actor, snapshot, current, unavailable):
    pid = snapshot["project"]
    scope = case_catalog.scope_files(db, pid)
    files = project_work.visible_files(db, pid, actor, current, scope)
    valid = project_work._tasks(db, pid, actor, files, scope)
    rows = list(project_work.records(db, pid, files, valid, "0001-01-01", "9999-12-31")) if _has_journal(db) else []
    snapshot.update(workRecords=rows, workUnavailable=unavailable)
    logs, updates, dates = {}, {}, {}
    for row in rows:
        if row["task"]:
            logs.setdefault(row["task"], []).append(row)
    for event in project_work.progress(db, pid, files, valid, scope):
        dates[event["id"]] = event["at"]
        for tid in event["taskIds"]:
            updates.setdefault(tid, []).append(event)

    research = _research_products(db, pid, files, valid) if snapshot["canManage"] else {}
    for row in snapshot["tasks"]:
        tid = row["id"]
        row.update(doneDate="", lastDate="", lastUpdate="", nextStep="", products=[], reviewerName="")
        if tid not in valid:
            continue
        task = valid[tid]
        records = logs.get(tid, [])
        names = [r["product"] for r in records if r["product"]]
        if tid in research:
            names.append(research[tid])
        row.update(_latest(task, records, updates.get(tid, [])),
                   products=list(dict.fromkeys(names)), reviewerName=task["reviewerName"])
        for event in task["events"]:
            dates[event["id"]] = event["at"]
    for event in snapshot["events"]:
        if event["id"] in dates:
            event["at"] = dates[event["id"]]
