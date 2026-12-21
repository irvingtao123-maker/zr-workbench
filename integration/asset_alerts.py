"""公开线索归并和团队提醒。随原授权结果保存，不另建一份外查结果库。"""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
import re
import time
import unicodedata
from zoneinfo import ZoneInfo


def _clean(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or "")))


def _identity(hit):
    # 优先使用发布方提供的事件编号。仅凭共同的主体、地点或同额不能合并。
    for field in ("eventId", "auctionId", "caseEventId"):
        if hit.get(field):
            return field, _clean(hit[field])
    title = _clean(hit.get("title"))
    auction = re.search(r"(?:拍卖(?:标的)?编号|项目编号)[：:]?([a-zA-Z0-9_-]{4,})", title+_clean(hit.get("quote")))
    if auction:
        return "auction", auction[1]
    return None


def _equivalent(left, right):
    if _expired(left) != _expired(right):
        return False
    if left.get("sha256") and left["sha256"] == right.get("sha256"):
        return True
    # 仅凭公告标题或一小段相同摘录不能认作同一项。
    if not (_identity(left) and _identity(left) == _identity(right)):
        return False
    return all(_clean(left.get(k)) == _clean(right.get(k)) for k in
               ("title", "publishedAt", "quote", "findings", "status"))


def _expired(hit):
    return (hit.get("status") in ("expired", "withdrawn", "失效", "撤销", "已撤回", "已废止")
            or bool(re.search(r"撤回公告|公告作废|公告失效|公告已废止", _clean(hit.get("title")))))


def merge(previous, current, checked, scope):
    # 留存历次版本。原 URL 换版后不让新公告继承旧任务的核查结果。
    known = {(s["id"],s.get("sha256")):dict(s,change="previous") for s in previous}
    for key, hit in known.items():
        if not hit.get("alertId"):
            hit.update(alertId=sha256(json.dumps([*scope,*key]).encode()).hexdigest(),
                       alertAt=hit.get("firstSeenAt") or hit.get("retrievedAt") or "", alertKind="new")
    added = 0
    for source in sorted(current, key=lambda v:(v.get("publishedAt") or "", v["id"])):
        hit = dict(source)
        key = (hit["id"],hit.get("sha256"))
        prior = known.get(key)
        same = prior or next((s for s in known.values() if _equivalent(hit, s)), None)
        for k, other in known.items():
            if k[0]==hit["id"] and k!=key:
                other["superseded"] = True
        related = _identity(hit)
        changed = any(s["id"]==hit["id"] or (related and related == _identity(s)) for s in known.values())
        if same:
            for k in ("alertAt", "alertId", "alertKind"):
                if k in same:
                    hit[k] = same[k]
            if same["id"] != hit["id"]:
                hit["alertKind"] = "duplicate"
            hit["change"] = "current"
        else:
            hit["alertId"] = sha256(json.dumps([*scope,*key]).encode()).hexdigest()
            hit["alertKind"] = "expired" if _expired(hit) else "updated" if changed else "new"
            hit["change"] = "updated" if changed else "new"
            hit["alertAt"] = checked
            added += int(hit["alertKind"] == "new")
        hit["firstSeenAt"] = ((prior.get("firstSeenAt") or prior.get("retrievedAt")) if prior else None) or checked
        known[key] = hit
    sources = sorted(known.values(), key=lambda s:(s.get("publishedAt") or "", s["id"]), reverse=True)
    return sources, added


def task(db, pid, tid, files):
    from server import same_version
    result = db.execute("""SELECT a.id,a.title,a.state,a.assigneeId,u.name AS assigneeName,a.dueDate,
                    h.actorName AS reviewerName,h.at AS reviewedAt,h.note AS conclusion,a.file,a.etag
              FROM case_actions a JOIN active_case_nodes n ON n.id=a.node JOIN biz_users u ON u.id=a.assigneeId
              LEFT JOIN case_history h ON h.task=a.id AND h.generation=a.generation
                AND h.action='confirm' AND a.state='done'
              WHERE n.project=? AND a.id=? ORDER BY h.id DESC LIMIT 1""", (pid, tid)).fetchone()
    if result is None:
        return None
    task = {k:result[k] or "" for k in result.keys() if k not in ("file","etag")}
    if result["file"]:
        f = files.get(result["file"])
        if not f or not same_version(f["etag"],result["etag"]):
            task.update(evidenceUnavailable=True,conclusion="")
            return task
        task["evidence"] = dict(fileId=result["file"],etag=result["etag"],name=f["name"],location="")
    if task["state"] == "done" and not task["conclusion"]:
        previous = db.execute("""SELECT note FROM case_history WHERE task=? AND action='submit'
                             ORDER BY id DESC LIMIT 1""", (tid,)).fetchone()
        task["conclusion"] = previous[0] if previous else ""
    return task


def annotate(db, row, sources, files=None):
    """同一事件版本的多个原始出处共用人工决定和待办。"""
    key = tuple(row[k] for k in ("project", "product", "fileId", "etag"))
    decisions = {(r["source"],r["digest"]):r for r in db.execute("""SELECT * FROM asset_public_decisions
         WHERE project=? AND product=? AND fileId=? AND etag=?""", key)}
    groups = defaultdict(list)
    for s in sources:
        groups[s.get("alertId") or (s["id"],s.get("sha256"))].append(s)
    for group in groups.values():
        prior = next((decisions[(s["id"],s.get("sha256"))] for s in group
                      if (s["id"],s.get("sha256")) in decisions), None)
        linked = task(db, row["project"], prior["task"], files) if files is not None and prior and prior["task"] else None
        for hit in group:
            hit["sourceCount"] = len(group)
            if prior:
                hit.update(decision=prior["decision"], taskId=prior["task"])
                if linked:
                    hit["task"] = linked


def _installed(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def research_tasks(db, pid):
    return {r[0] for table in ("asset_public_decisions", "asset_gap_tasks", "recon_gap_tasks")
            if _installed(db, table)
            for r in db.execute(f"SELECT task FROM {table} WHERE project=? AND task IS NOT NULL", (pid,))}


def jobs(db, pid):
    if _installed(db, "asset_public_jobs"):
        yield from db.execute("""SELECT * FROM asset_public_jobs WHERE project=? AND enabled=1
            AND (expires=0 OR expires>?) AND json_array_length(result,'$.sources')>0""", (pid, time.time()))


def hidden_tasks(db, pid):
    if not _installed(db, "asset_public_decisions"):
        return set()
    decisions = db.execute("""SELECT task,product,fileId,etag,source,digest FROM asset_public_decisions
                            WHERE project=? AND task IS NOT NULL""", (pid,)).fetchall()
    if not decisions:
        return set()
    # 取消后用同一资料再次授权，只有授权结果中实际重新出现的版本可重新引用。
    import asset_agent
    current = {(j["product"],j["fileId"],j["etag"],s["id"],s.get("sha256")) for j in jobs(db,pid)
               if asset_agent._manager_active(db,pid,j["owner"],j["fileId"])
               for s in asset_agent._saved_public_result(j["result"]).get("sources",[])}
    return {d["task"] for d in decisions if d[1:] not in current}


def hidden_notes(db, pid):
    blocked = hidden_tasks(db, pid)
    if not blocked:
        return set()
    return {r["note"] for r in db.execute("SELECT task,note FROM case_note_tasks WHERE project=?", (pid,))
            if r["task"] in blocked}


def events(db, pid, files, tasks):
    """同一公告版本无论有多少转载或办理动作，均只生成一条团队动态。"""
    rows = [r for r in jobs(db,pid) if r["fileId"] in files]
    if not rows:
        return []
    import asset_agent
    import asset_discovery
    import asset_model
    snapshot = asset_discovery.snapshot(db,pid,files,allowed_models=asset_model.allowed_models(db,pid))
    products = {p["id"]: p for p in snapshot["products"]}
    result = []
    for row in rows:
        product = products.get(row["product"])
        if not (asset_agent._approved_source(product,row) and
                asset_agent._manager_active(db,pid,row["owner"],row["fileId"])):
            continue
        sources = asset_agent._saved_public_result(row["result"]).get("sources",[])
        annotate(db,row,sources)
        ref = next(src for src in product["sources"] if src["fileId"]==row["fileId"])
        evidence = [dict(fileId=row["fileId"],etag=row["etag"],name=files[row["fileId"]]["name"],
                         location=ref.get("location",""))]
        for s in sources:
            tid = s.get("taskId") or ""
            if (not s.get("alertAt") or s.get("alertKind")=="duplicate" or s.get("decision")=="dismiss"
                    or (tid and tid not in tasks)):
                continue
            try:
                day = datetime.fromisoformat(str(s["alertAt"]).replace("Z","+00:00")).astimezone(ZoneInfo("Asia/Shanghai"))
            except ValueError:
                continue
            result.append(dict(id=s["alertId"],kind=s["alertKind"],at=s["alertAt"],day=day.date().isoformat(),
                               title=s.get("title") or "公开披露",product=product["name"],productId=product["id"],
                               sourceCount=s["sourceCount"],taskId=tid,evidence=evidence,
                               superseded=bool(s.get("superseded"))))
    return sorted(result,key=lambda a:(a["at"],a["id"]),reverse=True)
