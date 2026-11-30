"""Connect selected space files to the project evidence library and draft ledgers."""
import json
import os
import sqlite3
from contextlib import closing

import ai_drafts
import business
import space_sync
from server import DATABASE, analyze, lookup, prepare_analysis, read_limited, record_for


def prepare(cloud, user, source):
    from office_ingest import size_limit
    with cloud.download(source["fileId"], source["etag"]) as response:
        body = read_limited(response, size_limit(source["name"]))
    if not source["useModel"]:
        return analyze(source["name"], body, False)
    from ledger_extract import extract_ledger_drafts
    if source.get("bindingId","").startswith("managed-"):
        from model_permissions import fence
        with connection() as db, fence(db,user,source["projectId"],source["fileId"],source["etag"],cloud) as revision:
            result = extract_ledger_drafts(source["name"], body, training=source.get("training",False),
                                           accounting_entity=source.get("accountingEntity",""))
            return dict(result, grantRevision=revision)
    return extract_ledger_drafts(source["name"], body, training=source.get("training",False),
                                 accounting_entity=source.get("accountingEntity",""))


def commit(db, user, source, result):
    key = source["projectId"], source["fileId"]
    etag = source["etag"]
    if source["useModel"] and source["bindingId"].startswith("managed-"):
        from model_permissions import require
        if require(db,user,*key,etag) != result.get("grantRevision"):
            from server import ApiError
            raise ApiError(409, "授权已变化，请重新处理")
    row = lookup(db, key)
    previous = record_for(row, {"etag": etag}) if row else {}
    payload = prepare_analysis(result, {})
    completed = {(t["text"],t["quote"],t["location"]) for t in previous.get("tasks",[]) if t.get("done")}
    for task in payload["tasks"]:
        task["done"] = (task["text"],task["quote"],task["location"]) in completed
    db.execute("""INSERT INTO project_files(project,file,bound_etag,analyzed_etag,analysis,requested_model)
                  VALUES (?,?,?,?,?,?) ON CONFLICT(project,file) DO UPDATE SET bound_etag=excluded.bound_etag,
                  analyzed_etag=excluded.analyzed_etag,analysis=excluded.analysis,requested_model=excluded.requested_model""",
               (*key,etag,etag,json.dumps(payload,ensure_ascii=False),int(source["useModel"])))
    db.execute("INSERT OR IGNORE INTO auto_sources VALUES (?,?,?)", (*key, source["bindingId"]))
    ai_drafts.store(db, source, result)
    business.append_audit(db, user, "space.analyze", key[0], key[1], payload["method"])


def discover(db,cloud,user):
    """Match project spaces only; never infer a target from a personal drive or a fuzzy name."""
    if os.environ.get("WORKBENCH_AUTO_DISCOVER_PROJECTS", "1") != "1":
        return
    actor = business.session(db,user)
    if actor["status"] != "active" or actor["role"] not in {"admin","manager"}:
        return
    drives = [d for d in space_sync.options(cloud) if d["type"] == "project"]
    import managed_space
    for d in drives:
        if space_sync.reserved_space(db, d["id"]):
            continue
        with business._transaction(db, True):
            if db.execute("SELECT 1 FROM sync_bindings WHERE spaceId=?", (d["id"],)).fetchone():
                continue
            # Duplicate names require an explicit choice; never merge projects or spaces on a fuzzy match.
            if sum(x["name"] == d["name"] for x in drives) != 1:
                continue
            matches = db.execute("SELECT id FROM biz_projects WHERE name=?", (d["name"],)).fetchall()
            if len(matches)>1:
                continue
            if matches:
                pid = matches[0]["id"]
                if pid == managed_space.configured_project():
                    continue
                try:
                    project = business.require_project(db,user,pid,write=True)
                except business.BusinessError:
                    continue
                if project["access"] != "manager" or db.execute("SELECT 1 FROM sync_bindings WHERE projectId=?", (pid,)).fetchone():
                    continue
            else:
                if len(d["name"])>240:
                    continue
                pid = business.dispatch(db,user,"projects","POST",{"name":d["name"]})["project"]["id"]
            space_sync.dispatch(db,cloud,user,"space-bindings","POST",{"projectId":pid,"spaceId":d["id"],"useModel":False})


def connection():
    db = sqlite3.connect(DATABASE, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return closing(db)
