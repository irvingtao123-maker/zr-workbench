"""Structured fields for the five legal registers and their review decisions."""
import json
from decimal import Decimal

import business

FIELDS = {
    "claim": {"interest", "confirmedAmount", "receipt", "dispute"},
    "event": {"impact", "nextAction", "taskId"},
    "action": {"nextAction", "receipt", "taskId"},
    "opinion": {"subject", "support", "counter", "openQuestions", "assessment"},
    "review": {"submitter", "submittedVersion", "submittedText", "differences", "decision", "opinionId"},
}


def decode(row, client=False):
    result = dict(row)
    result.pop("deleted", None)
    result["clientVisible"] = bool(result["clientVisible"])
    details = json.loads(result.pop("legalDetails"))
    history = json.loads(result.pop("legalHistory"))
    if client:
        details.pop("taskId", None)
    if details:
        result["legalDetails"] = details
    if history and not client:
        result["legalHistory"] = history
    return result


def sources_visible(db, actor, entry):
    """A legal review inherits access to the opinion's adopted file sources."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_drafts'").fetchone():
        return True
    from managed_space import can_reference
    origin = entry.get("legalDetails", {}).get("opinionId", "")
    rows = db.execute("SELECT project,file FROM ai_drafts WHERE adopted IN (?,?)",
                      (entry["id"], origin))
    return all(project == entry["projectId"] and can_reference(db, actor, project, file) for project, file in rows)


def clean(db, pid, actor, kind, values, previous):
    details = values.get("legalDetails", {})
    if not isinstance(details, dict) or details.keys() - FIELDS.get(kind, set()):
        raise business.BusinessError(400, "专业字段与记录类型不符")
    clean_fields = {}
    old = (previous or {}).get("legalDetails", {})
    for key, value in details.items():
        if old.get("opinionId") and key in ("submittedVersion", "submittedText", "submitter"):
            clean_fields[key] = old[key]
            continue
        if key in ("interest", "confirmedAmount"):
            value = business._amount(value)
            if value and Decimal(value) < 0:
                raise business.BusinessError(400, "利息与确认金额须为非负数")
        else:
            value = business._string(value, "专业字段", 24000 if key == "submittedText" else 3200)
        if value:
            clean_fields[key] = value
    task = clean_fields.get("taskId")
    if task and task != old.get("taskId"):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='case_actions'").fetchone() or not db.execute(
                """SELECT 1 FROM case_actions t JOIN case_nodes n ON n.id=t.node WHERE n.project=? AND t.id=?""",
                (pid, task)).fetchone():
            raise business.BusinessError(400, "请选择本项目的办理事项")
    opinion = clean_fields.get("opinionId")
    if opinion:
        if previous and old.get("opinionId") != opinion:
            raise business.BusinessError(400, "送审对象不能更换，请另行送审")
        if previous:
            # The submitted material remains readable if the working opinion changes or is deleted.
            for key in ("submittedVersion", "submittedText", "submitter"):
                clean_fields[key] = old[key]
        else:
            original = business._entry(db, pid, opinion)
            if original["type"] != "opinion":
                raise business.BusinessError(400, "请选择本项目的法律判断")
            if not sources_visible(db, actor, original):
                raise business.BusinessError(404, "送审原件不可访问")
            if clean_fields.get("submittedVersion") != str(original["version"]):
                raise business.BusinessError(409, "法律判断已更新，请重新打开再送审")
            has_drafts = db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_drafts'").fetchone()
            adopted = has_drafts and db.execute("SELECT 1 FROM ai_drafts WHERE adopted=? LIMIT 1", (opinion,)).fetchone()
            assessment = original.get("legalDetails", {}).get("assessment") or (original["notes"].strip() if not adopted else "")
            if not assessment:
                raise business.BusinessError(400, "请先填写律师意见，再提交此版本复核")
            active = db.execute("""SELECT 1 FROM biz_entries WHERE projectId=? AND type='review'
                AND deleted=0 AND json_extract(legalDetails,'$.opinionId')=?
                AND json_extract(legalDetails,'$.submittedVersion')=?""",
                (pid, opinion, str(original["version"]))).fetchone()
            if active:
                raise business.BusinessError(409, "该版法律判断已有送审记录")
            parts = [("争点", original["title"]), ("来源依据", original["source"]), ("律师意见", assessment)]
            original_details = original.get("legalDetails", {})
            for key, label in (("subject","关联债权或资产"), ("support","支持依据"), ("counter","相反依据"), ("openQuestions","待证事实")):
                parts.append((label, original_details.get(key, "")))
            clean_fields.update(submitter=actor["name"], submittedText="\n\n".join(
                f"{k}　{v}" for k, v in parts if v))
    elif old.get("opinionId"):
        raise business.BusinessError(400, "送审对象不能移除")
    history = list((previous or {}).get("legalHistory", []))
    status = values.get("status")
    if kind == "review" and status in {"需补充", "有异议", "已复核"}:
        decision_changed = (not previous or previous["status"] != status or old != clean_fields
                            or (previous["source"] != values.get("source") and bool(history)))
        if decision_changed:
            if not (clean_fields.get("submittedVersion") and clean_fields.get("decision") and
                    (clean_fields.get("submittedText") or values.get("source", "").strip())):
                raise business.BusinessError(400, "请填写送审版本、原文依据和本次复核意见")
            history.append({"at": business._now(), "actor": actor["name"], "actorId": actor["id"],
                            "status": status, "version": clean_fields["submittedVersion"],
                            "decision": clean_fields["decision"], "differences": clean_fields.get("differences", ""),
                            "source": values.get("source","")})
    return json.dumps(clean_fields, ensure_ascii=False, sort_keys=True), json.dumps(history, ensure_ascii=False)
