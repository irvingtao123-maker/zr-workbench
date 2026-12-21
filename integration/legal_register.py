"""Structured fields for the five legal registers and their review decisions."""
import json
from decimal import Decimal

import business

FIELDS = {
    "claim": {"interest", "confirmedAmount", "receipt", "dispute"},
    "event": {"impact", "nextAction", "taskId"},
    "action": {"nextAction", "receipt", "taskId"},
    "opinion": {"subject", "support", "counter", "openQuestions", "assessment", "caseDoc", "caseEtag", "caseLine", "caseEvent", "caseEvidence", "sharedOpinion"},
    "review": {"submitter", "submittedVersion", "submittedText", "differences", "decision", "opinionId", "reviewerId", "reviewNote"},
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


def _case_binding(db, pid, fields, old):
    """Resolve the reference in this project, including the exact statement revision."""
    keys = ("caseDoc", "caseEtag", "caseLine", "caseEvent")
    if any(old.get(k) for k in keys) and any(old.get(k) != fields.get(k) for k in keys):
        raise business.BusinessError(409, "已登记意见的关联事项不可更换")
    doc, etag, line, event = (fields.get(k) for k in keys)
    if not any((doc, etag, line, event)):
        return
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='case_catalog_packs'").fetchone():
        raise business.BusinessError(400, "须选择本项目中的案卷依据")
    if event:
        if doc or etag or line or not db.execute("""SELECT 1 FROM active_claim_events e
            JOIN case_catalog_packs p ON p.project=e.project WHERE e.id=? AND e.project=?""", (event,pid)).fetchone():
            raise business.BusinessError(409, "办理事项不可用，请回到项目进展核对")
        return
    if not (doc and etag and line):
        raise business.BusinessError(400, "请选择说明书原件、版本和笔次")
    row = db.execute("""SELECT p.facts FROM case_catalog_packs p
        JOIN case_catalog_members m ON m.project=p.project
        JOIN case_catalog_files f ON f.project=m.project AND f.sourceKey=m.sourceKey
        JOIN project_files b ON b.project=f.project AND b.file=f.file
        WHERE p.project=? AND f.file=? AND f.etag=? AND b.bound_etag=f.etag""", (pid,doc,etag)).fetchone()
    claim = (json.loads(row[0]).get("claim") or {}) if row else {}
    if claim.get("doc")!=doc or sum(str(r.get("sequence"))==line for r in claim.get("items",[]))!=1:
        raise business.BusinessError(409, "原件版本或笔次已变化，请重新核对")


def _opinion_evidence(db,pid,fields):
    if not fields.get("assessment"):
        raise business.BusinessError(400,"请写明本次法律意见")
    try:
        files=json.loads(fields.get("caseEvidence","[]"))
        if not isinstance(files,list) or not 1<=len(files)<=15:
            raise ValueError()
        seen=set()
        for ref in files:
            if not isinstance(ref,dict) or set(ref)!={"id","etag"} or not all(isinstance(x,str) and x for x in ref.values()):
                raise ValueError()
            if ref["id"] in seen:
                raise ValueError()
            seen.add(ref["id"])
            found=db.execute("""SELECT 1 FROM case_catalog_files f
                JOIN case_catalog_members m ON m.sourceKey=f.sourceKey AND m.project=f.project
                JOIN project_files b ON b.file=f.file AND b.project=f.project AND b.bound_etag=f.etag
                WHERE f.project=? AND f.file=? AND f.etag=?""",(pid,ref["id"],ref["etag"])).fetchone()
            if not found:
                raise business.BusinessError(409,"引用原件或版本已变化，请核对后再保存")
    except (ValueError,TypeError):
        raise business.BusinessError(400,"请引用本次判断所依据的原件，最多 15 份") from None


def guard_pending(db,pid,entry,actor):
    details=entry.get("legalDetails",{})
    if entry["type"]=="review" and details.get("reviewerId") and actor["role"]!="admin" and actor["id"]!=details["reviewerId"]:
        raise business.BusinessError(403,"请由指定复核人办理")
    if entry["type"]=="opinion" and (details.get("caseDoc") or details.get("caseEvent")) and db.execute(
            """SELECT 1 FROM biz_entries WHERE projectId=? AND type='review' AND deleted=0
               AND json_extract(legalDetails,'$.opinionId')=? AND status='待审查'""",
               (pid,entry["id"])).fetchone():
        raise business.BusinessError(409, "该事项正在复核，复核完成后再修订")


def _reviewer(db, pid, actor, fields, old, previous, values):
    member = fields.get("reviewerId")
    if previous and member != old.get("reviewerId"):
        raise business.BusinessError(409, "不能改写原送审人选")
    if not member:
        return
    if not fields.get("opinionId"):
        raise business.BusinessError(400, "请先选择送审意见")
    import case_nodes
    person = case_nodes._members(db,pid,actor).get(member)
    if not previous and (not person or person["role"] not in ("lawyer","admin") or not person["canReview"]):
        raise business.BusinessError(400, "复核人须为本项目可办理复核的成员")
    if previous and values.get("assignee") != previous["assignee"] or not previous and values.get("assignee")!=person["name"]:
        raise business.BusinessError(400,"复核人和经办人不一致")
    if previous and actor["id"]!=member and actor["role"]!="admin":
        raise business.BusinessError(403, "请由指定复核人登记复核结果")
    if previous and old.get("reviewNote") != fields.get("reviewNote"):
        raise business.BusinessError(409, "原送审要求不可改写")
    if not previous and values["status"] != "待审查":
        raise business.BusinessError(400, "送审时不能代填复核结论")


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
            value = business._string(value, "专业字段", 24000 if key in ("submittedText","caseEvidence") else 3200)
        if value:
            clean_fields[key] = value
    if kind == "opinion":
        _case_binding(db, pid, clean_fields, old)
        if previous:
            guard_pending(db,pid,previous,actor)
        if clean_fields.get("caseDoc") or clean_fields.get("caseEvent"):
            from case_redact import mask_aliases
            for key in ("subject","support","counter","openQuestions","assessment","sharedOpinion"):
                if key in clean_fields:
                    clean_fields[key] = mask_aliases(clean_fields[key])
            _opinion_evidence(db,pid,clean_fields)
        elif clean_fields.get("sharedOpinion") or clean_fields.get("caseEvidence"):
            raise business.BusinessError(400,"请先选择原表笔次或办理事项")
    if kind == "review":
        if clean_fields.get("reviewerId"):
            from case_redact import mask_aliases
            for key in ("reviewNote","differences","decision"):
                if key in clean_fields:
                    clean_fields[key] = mask_aliases(clean_fields[key])
        _reviewer(db,pid,actor,clean_fields,old,previous,values)
    task = clean_fields.get("taskId")
    if task and task != old.get("taskId"):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='case_actions'").fetchone() or not db.execute(
                """SELECT 1 FROM case_actions t JOIN active_case_nodes n ON n.id=t.node WHERE n.project=? AND t.id=?""",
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
            source_fields = original.get("legalDetails", {})
            _case_binding(db,pid,source_fields,source_fields)
            if source_fields.get("caseDoc") or source_fields.get("caseEvent"):
                _opinion_evidence(db,pid,source_fields)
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
            if original_details.get("caseEvidence"):
                parts.append(("原件版本",original_details["caseEvidence"]))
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
