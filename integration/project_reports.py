"""内部汇报保留每版审定依据，重新读取、导出时逐条复核可见范围。"""
import calendar
from datetime import date, datetime, timedelta
from functools import lru_cache
from hashlib import sha256
import json
from uuid import uuid4

import business as biz
import claim_progress
import project_work as work


def fund_catalog(db,pid,actor):
    """与资金图共用原件核验，网络读取在汇报事务外完成。"""
    import fund_flows
    import managed_space
    import reconciliation as rec
    from server import ApiError
    if not managed_space.managed_project(db,pid) or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_drafts'").fetchone():
        return None, False
    if not db.execute("""SELECT 1 FROM recon_rows WHERE project=:pid
        UNION ALL SELECT 1 FROM discovery_versions d,json_each(d.payload,'$.facts') f
            WHERE d.project=:pid AND d.state='ready'
            AND json_extract(f.value,'$.kind') IN ('income','expense','internal','refund-in','refund-out')
        UNION ALL SELECT 1 FROM discovery_enrichment WHERE project=:pid LIMIT 1""", {"pid":pid}).fetchone():
        return {}, False
    try:
        rec._scope(db,actor["id"],pid)
        cloud,catalog = rec._catalog(db,pid,dict(book="project"))
        return fund_flows.readable_catalog(db,pid,actor,cloud,catalog), False
    except (ApiError,biz.BusinessError,OSError):
        return None, True


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS project_work_reports(
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
        period TEXT NOT NULL, startDay TEXT NOT NULL, endDay TEXT NOT NULL, version INTEGER NOT NULL,
        reviewer TEXT NOT NULL REFERENCES biz_users(id), reviewerName TEXT NOT NULL, reviewedAt TEXT NOT NULL,
        fingerprint TEXT NOT NULL, snapshot TEXT NOT NULL, refs TEXT NOT NULL,
        UNIQUE(project,period,startDay,endDay,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS project_task_history(
        history INTEGER PRIMARY KEY REFERENCES case_history(id) ON DELETE CASCADE,
        title TEXT NOT NULL, assigneeId TEXT NOT NULL, assigneeName TEXT NOT NULL,
        dueDate TEXT NOT NULL, dueBasis TEXT NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS project_task_snapshot AFTER INSERT ON case_history BEGIN
        INSERT INTO project_task_history
        SELECT NEW.id,a.title,a.assigneeId,u.name,a.dueDate,a.dueBasis,a.state,a.version
        FROM case_actions a JOIN biz_users u ON u.id=a.assigneeId WHERE a.id=NEW.task;
    END""")


def _period(data, today):
    period = biz._choice(data.get("period"), {"week", "month", "range"}, "汇报范围")
    if period == "range":
        start = biz._date(data.get("from", ""))
        end = biz._date(data.get("to", ""))
        if not start or not end or start > end or end > today:
            raise biz.BusinessError(400, "请核对汇报起止日期")
        return period, start, end
    value = biz._date(data.get("day", today))
    if not value or value > today:
        raise biz.BusinessError(400, "请选择今天或过去的业务日期")
    day = date.fromisoformat(value)
    if period == "week":
        monday = day - timedelta(days=day.weekday())
        sunday = monday + timedelta(days=6)
        return period, monday.isoformat(), sunday.isoformat()
    last = calendar.monthrange(day.year, day.month)[1]
    return period, day.replace(day=1).isoformat(), day.replace(day=last).isoformat()


def _task_as_of(db, task, end):
    events = [e for e in task["events"] if e["day"] <= end]
    if not events:
        return None
    current = dict(task, events=events)
    if len(events) < len(task["events"]):
        # 只还原当时的节点，防止后补的期限、交件和改派进入旧报告。
        last = events[-1]
        old = db.execute("SELECT * FROM project_task_history WHERE history=?",
                         (int(last["id"].removeprefix("task-log-")),)).fetchone()
        if old:
            current.update({k: old[k] for k in old.keys() if k != "history"})
        else:
            # 迁移前未留底的旧交接不能推算当时的经办人及截止日。
            state = next((e["action"] for e in reversed(events) if e["action"] != "edit"), "")
            current.update(assigneeId="", assigneeName="历史经办人待核", dueDate="", dueBasis="",
                           state={"confirm":"done", "submit":"submitted", "return":"returned"}.get(state, "pending"))
        current.update(note="", reviewerName="", reviewerId=None, evidence=[])
        for event in events:
            event["title"] = current["title"]
            if event["action"] != "submit":
                event["evidence"] = []
    current["gaps"] = claim_progress.task_gaps(current)
    current["overdue"] = bool(current["state"] != "done" and current["dueDate"] and current["dueDate"] < end)
    return current


def _draft(db, pid, files, tasks, period, start, end, now, alerts, funds, updates):
    cutoff = min(end, now.date().isoformat())
    items = list(work.records(db, pid, files, tasks, start, cutoff))
    selected, changes = [], []
    completed = active = overdue = 0
    linked = {a["taskId"] for a in alerts if a["taskId"]}
    notices = [dict(a) for a in alerts if start <= a["day"] <= cutoff]
    leads = len(notices)
    links = {r["task"] for r in items if r["task"]}
    for task in tasks.values():
        item = _task_as_of(db, task, cutoff)
        if not item:
            continue
        events = [e for e in item["events"] if e["day"] >= start]
        if item["state"] == "done":
            if any(e["action"] == "confirm" for e in events):
                completed += 1
            elif not events and task["id"] not in links:
                continue
        else:
            active += 1
            overdue += int(item["overdue"])
        if item["lead"] and item["id"] not in linked and any(e["action"] == "create" for e in events):
            leads += 1
        # 每个历史事件只有一个稳定编号，申报进展的 task-log 投影不再重复加入。
        changes.extend(events)
        selected.append(dict(item, events=events))
    visible = {t["id"] for t in selected}
    progress = [dict(e, taskIds=[i for i in e["taskIds"] if i in visible])
                for e in updates if start <= e["day"] <= cutoff]
    for notice in notices:
        if notice["taskId"] not in visible:
            notice["taskId"] = ""
    changes.sort(key=lambda e: (e["at"], int(e["id"].removeprefix("task-log-"))), reverse=True)
    summary = dict(records=len(items), completed=completed, active=active, overdue=overdue, leads=leads,
                   outcomes=sum(bool(i["outcome"]) for i in items), blockers=sum(bool(i["blocker"]) for i in items),
                   nextSteps=sum(bool(i["nextStep"]) for i in items))
    content = {"period": period, "from": start, "to": end, "summary": summary,
               "items": items, "tasks": selected, "events": changes, "progress": progress, "alerts": notices,
               "funds": funds(start,cutoff)}
    digest = sha256(json.dumps([pid, cutoff, content], sort_keys=True).encode()).hexdigest()
    instant = now.isoformat(timespec="seconds") if end >= now.date().isoformat() else end+"T23:59:59+08:00"
    return dict(content, cutoff=instant, fingerprint=digest)


def _allowed(row, files, tasks, alerts, funds, updates):
    if work._evidence(json.loads(row["refs"]), files) is None:
        return False
    snap = json.loads(row["snapshot"])
    previous = snap.get("funds")
    if previous and previous["currencies"] and previous != funds(previous["start"],previous["end"]):
        return False
    return (all(a["id"] in alerts for a in snap.get("alerts",[]))
            and all(e["id"] in updates for e in snap.get("progress", []))
            and all(task["id"] in tasks for task in snap["tasks"])
            and all(not item["task"] or item["task"] in tasks for item in snap["items"]))


def _save(db, pid, actor, value, draft, rows):
    if value != draft["fingerprint"]:
        raise biz.BusinessError(409, "汇报内容已变化，请刷新后重新核对")
    if rows and rows[0]["fingerprint"] == value:
        return dict(id=rows[0]["id"], version=rows[0]["version"])
    refs = {(e["fileId"], e["etag"]) for group in ("items", "tasks", "events", "progress", "alerts")
            for r in draft[group] for e in r["evidence"]}
    refs = [dict(fileId=fid, etag=tag) for fid, tag in sorted(refs)]
    rid = str(uuid4())
    version = rows[0]["version"]+1 if rows else 1
    db.execute("""INSERT INTO project_work_reports
        (id,project,period,startDay,endDay,version,reviewer,reviewerName,reviewedAt,fingerprint,snapshot,refs)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rid, pid, draft["period"], draft["from"], draft["to"], version, actor["id"], actor["name"],
         biz._now(), value, json.dumps(draft, ensure_ascii=False), json.dumps(refs)))
    biz._audit(db, actor, "work.report.approve", pid, rid, f"团队内部汇报 · 第 {version} 版")
    return dict(id=rid, version=version)


def dispatch(db, project, actor, mode, data, files, tasks, unavailable, alerts, catalog, updates):
    pid = project["id"]
    active_alerts = {a["id"] for a in alerts}
    active_updates = {e["id"] for e in updates}
    @lru_cache(maxsize=32)
    def funds(start,end):
        if catalog is None:
            return None
        if not catalog:
            return dict(start=start,end=end,currencies=[])
        import case_catalog
        import fund_flows
        import reconciliation as rec
        rec._scope(db,actor["id"],pid)
        scope = case_catalog.scope_files(db,pid)
        selected = {k:v for k,v in catalog.items() if scope is None or k in scope}
        visible = rec._permitted_files(db,pid,actor,selected)
        return fund_flows.project_summary(db,actor,pid,visible,start,end)
    period_fields = {"period", "day", "from", "to"}
    allowed = {"report": period_fields | {"view", "reportId", "offset", "limit"},
               "approve-report": period_fields | {"action", "fingerprint"},
               "export-report": {"action", "reportId"}}
    biz._check_keys(data, work.BASE | allowed[mode])
    if mode != "report" and unavailable:
        raise biz.BusinessError(503, "无法核实全部汇报依据，请稍后重试")
    can_review = project["access"] == "manager" and not project["archived"]
    rid = biz._string(data.get("reportId", ""), "审定版本", 80, mode == "export-report")
    versions = []
    if rid:
        row = db.execute("SELECT * FROM project_work_reports WHERE project=? AND id=?", (pid, rid)).fetchone()
        if not row or not _allowed(row, files, tasks, active_alerts, funds, active_updates):
            raise biz.BusinessError(404, "该版汇报或其依据不可访问")
        result = json.loads(row["snapshot"])
        if mode == "export-report":
            biz._audit(db, actor, "work.report.export", pid, rid, f"团队内部汇报 · 第 {row['version']} 版")
            return dict(result, total=len(result["items"]), nextOffset=None, canReview=can_review, versions=[])
    else:
        now = datetime.now(work.ZONE)
        period = _period(data, now.date().isoformat())
        result = _draft(db, pid, files, tasks, *period, now, alerts, funds, updates)
        rows = db.execute("""SELECT * FROM project_work_reports
                 WHERE project=? AND period=? AND startDay=? AND endDay=? ORDER BY version DESC""",
                 (pid, *period)).fetchall()
        if mode == "approve-report":
            return _save(db, pid, actor, data.get("fingerprint"), result, rows)
        versions = [{k: row[k] for k in ("id", "version", "reviewerName", "reviewedAt")}
                    for row in rows if _allowed(row, files, tasks, active_alerts, funds, active_updates)]
    result.update(work.page(result["items"], data))
    return dict(result, canReview=can_review, versions=versions)
