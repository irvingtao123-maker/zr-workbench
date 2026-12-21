"""按原件用途判定中融案卷二级目录。函数只读取提交的字节。"""
import json
from pathlib import Path
import re
import unicodedata

from analysis import _segments
from office_ingest import size_limit


TAXONOMY = json.loads(Path(__file__).with_name("archive-taxonomy.json").read_text("utf-8"))
RULES = [child for group in TAXONOMY["groups"] for child in group["children"]]
NAMES = {item["code"]: item["name"] for item in RULES}
RULE_BY_TERM = {}
for rule in RULES:
    for word in rule["titles"] + rule["terms"]:
        RULE_BY_TERM.setdefault(word, []).append(rule["code"])
MATCH = re.compile("|".join(sorted(map(re.escape, RULE_BY_TERM), key=len, reverse=True)))
TITLES = {rule["code"]: set(rule["titles"]) for rule in RULES}
TITLE_EXCLUSION = re.compile(
    r"[。；;，,：:！？!?]|见附件|参见|提供|提交|核对原件|请核|附上|补交|尚缺|待补|需补|另附|根据|依据|详见|尚无|缺少|"
    r"仅供|列示|应当|用于|载明|收到|尚未|尚需|需要|复印件见"
)
TITLE_END = re.compile(r"(?:合同|协议|权证书?|证明|通知书?|清单|核对表|报告|摘[录要]|"
                       r"方案|汇总表|登记表|明细表?|裁定书?|确认记录|记录|回单|回执|核对单|意见书?|"
                       r"备忘录|工作底稿|台账|专用章|文书|认定书|申请书|"
                       r"[（(](?:草案|初稿|定稿|正本|副本|修订版|签字版|盖章版)[)）])+$")


def normalized(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def classify_document(filename, content):
    filename_hints = [rule["code"] for rule in RULES
                      if any(word in normalized(Path(filename).stem) for word in rule["titles"])]
    headings = {}
    body_terms = {}
    first_hit = {}
    warnings = []
    has_text = False

    def result(status, reason, codes=()):
        codes = list(dict.fromkeys(codes))
        top = codes[0] if codes else None
        location, quote = headings.get(top) or first_hit.get(top, ("", ""))
        return {"status": status, "code": top if status == "classified" else None,
                "candidates": codes[:3], "reason": reason, "excerpt": quote,
                "location": location}

    try:
        for location, line in _segments(filename, content, warnings, allow_ocr=False, cell_locations=True).items():
            compact = normalized(line)
            if not compact:
                continue
            has_text = True
            is_heading = len(compact) <= 60 and not TITLE_EXCLUSION.search(compact)
            for match in MATCH.finditer(compact):
                term = match.group()
                for code in RULE_BY_TERM[term]:
                    cited = first_hit.get(code)
                    if not cited or is_heading and code not in headings:
                        # Quote from the same fragment as the match, including late matches in long paragraphs.
                        offset = max(0, match.start() - 24)
                        excerpt = line.strip() if len(line.strip()) <= 160 else compact[offset:offset + 120]
                        cited = (location, excerpt)
                        first_hit.setdefault(code, cited)
                    body_terms.setdefault(code, set()).add(term)
                    if (is_heading and term in TITLES[code] and
                            (match.end() == len(compact) or TITLE_END.fullmatch(compact[match.end():]))):
                        headings.setdefault(code, cited)
    except (ValueError, OSError, NotImplementedError) as error:
        return result("unclassified", str(error), filename_hints)

    ranked = sorted(body_terms, key=lambda code: (code in headings, len(body_terms[code])), reverse=True)
    if not has_text:
        return result("unclassified", "未读到可核对的正文。", filename_hints)
    if warnings:
        return result("provisional" if ranked or filename_hints else "unclassified",
                      " ".join(dict.fromkeys(warnings)) + " 请核对完整原件。", ranked + filename_hints)
    if len(headings) > 1:
        return result("provisional", "正文出现多类文书标题，请确认这份原件的主要用途。", ranked)
    if not ranked:
        if filename_hints:
            return result("provisional", "文件名提示了用途，正文缺少相应依据。", filename_hints)
        return result("unclassified", "正文未找到可确定文书用途的标题或业务字段。")
    top = ranked[0]
    if filename_hints and top not in filename_hints:
        return result("provisional", "正文与文件名指向不同目录，请核对原件；正文候选排在首位。", ranked + filename_hints)
    if top in headings:
        return result("classified", "正文标题对应“" + NAMES[top] + "”。", [top])
    well_supported = [code for code in ranked if len(body_terms[code]) >= 3]
    if len(well_supported) == 1 and (len(ranked) == 1 or len(body_terms[ranked[1]]) <= 1):
        words = sorted(body_terms[top])[:4]
        return result("classified", "正文含有" + "、".join(words) + "。", [top])
    return result("provisional", "正文含相关业务用语，尚需确认文件的主要用途。", ranked)


OPTIONS = [{"code":c["code"],"name":g["name"]+" / "+c["name"]} for g in TAXONOMY["groups"] for c in g["children"]]
LABELS = {c["code"]:c["name"] for c in OPTIONS}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS file_archive(
        project TEXT NOT NULL REFERENCES biz_projects(id), file TEXT NOT NULL, etag TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]', reason TEXT NOT NULL DEFAULT '',
        manual INTEGER NOT NULL DEFAULT 0, rev INTEGER NOT NULL, PRIMARY KEY(project,file,etag))""")
    if not any(r[1] == "suggestion" for r in db.execute("PRAGMA table_info(file_archive)")):
        db.execute("ALTER TABLE file_archive ADD COLUMN suggestion TEXT NOT NULL DEFAULT '{}'")


def classify_stream(name, body, size):
    if size > size_limit(name):
        return {"code":"", "reason":"原件超过即时识别大小上限。"}
    if Path(name).suffix.lower() not in {".pdf",".txt",".csv",".md",".docx",".xlsx",".pptx"}:
        return {"code":"", "reason":"暂未取得可识别正文。"}
    result = classify_document(name, body.read(size + 1))
    conflict=result["status"]=="provisional" and result["reason"].startswith(("正文出现多类","正文与文件名"))
    return {"code":result["code"] or "", "reason":result["reason"],
            "suggestion":dict({key:result[key] for key in ("candidates","excerpt","location")},
                              method="document",conflict=conflict)}


def put_initial(db, project, file_id, etag, result, *, queue=False):
    suggestion=dict(result.get("suggestion",{}))
    if queue and not result["code"]:
        suggestion["pending"]=True
    db.execute("""INSERT OR IGNORE INTO file_archive(project,file,etag,category,reason,suggestion,rev)
                  VALUES(?,?,?,?,?,?,1)""",(project,file_id,etag,result["code"],result["reason"],json.dumps(suggestion,ensure_ascii=False)))


def state(row):
    if row is None:
        return {"code":"", "label":"", "tags":[], "revision":0, "reason":"", "manual":False,
                "candidates":[], "status":"pending", "method":"pending"}
    suggestion=json.loads(row["suggestion"])
    pending=not row["manual"] and not row["category"] and suggestion.get("pending")
    candidates=[c for c in suggestion.get("candidates",[]) if c in LABELS]
    status=("classified" if row["category"] else "pending" if pending else
            "provisional" if candidates else "unclassified")
    method="manual" if row["manual"] else "pending" if pending else suggestion.get("method","document")
    return {"code":row["category"],"label":LABELS.get(row["category"],""),
            "status":status,"method":method,"candidates":candidates,
            "tags":json.loads(row["tags"]),"revision":row["rev"],"reason":row["reason"],"manual":bool(row["manual"])}


def dispatch(db,user,method,data):
    import business
    import managed_space
    from managed_workflow import project_cloud
    from server import ApiError, key_values, same_version
    project, file_id = key_values({"projectId":data.get("projectId"),"fileId":data.get("fileId")})
    etag = business._string(data.get("etag"),"原件版本",300,True)

    def access():
        member = business.require_project(db,user,project,write=method=="POST")
        actor = business.session(db,user)
        if actor["role"]=="client" or not managed_space.managed_project(db,project):
            raise ApiError(403,"归档设置仅对办理团队开放")
        if data.get("expectedActorId")!=actor["id"]:
            raise ApiError(409,"登录身份已变化，请重新打开")
        managed_space.require_reference(db,user,project,file_id)
        if method=="POST" and member["access"] not in ("editor","manager"):
            raise ApiError(403,"当前账号没有归档编辑权限")
        return member, actor

    access()
    cloud=project_cloud(db,project,None)
    meta=cloud.metadata(file_id)
    if not same_version(meta["etag"],etag):
        raise ApiError(409,"原件版本已变化，请刷新")
    key=(project,file_id,meta["etag"])
    with business._transaction(db,method=="POST"):
        member, actor=access()
        row=db.execute("SELECT * FROM file_archive WHERE project=? AND file=? AND etag=?",key).fetchone()
        value=state(row)
        if method=="POST":
            if type(data.get("revision")) is not int or value["revision"]!=data["revision"]:
                raise ApiError(409,"归档信息已更新，请重新打开")
            category=data.get("code")
            tags=data.get("tags")
            if not isinstance(category,str) or (category and category not in LABELS):
                raise ApiError(400,"请选择有效的二级归档目录")
            if not isinstance(tags,list) or len(tags)>16 or any(not isinstance(s,str) or not s.strip() or len(s)>40 for s in tags):
                raise ApiError(400,"最多可填写 16 个标签，每个限 40 字")
            tags=list(dict.fromkeys(s.strip() for s in tags))
            encoded=json.dumps(tags,ensure_ascii=False)
            if category==value["code"] and row is not None:
                # Labelling a document is independent of correcting its archive directory.
                db.execute("UPDATE file_archive SET tags=?,rev=rev+1 WHERE project=? AND file=? AND etag=?",
                           (encoded,*key))
            elif not category and row is None:
                db.execute("""INSERT INTO file_archive(project,file,etag,category,tags,suggestion,manual,rev)
                              VALUES(?,?,?,?,?,?,0,1)""", (*key,"",encoded,json.dumps({"pending":True})))
            else:
                db.execute("""INSERT INTO file_archive(project,file,etag,category,tags,reason,manual,rev)
                              VALUES(?,?,?,?,?,'人工更正',1,1) ON CONFLICT(project,file,etag) DO UPDATE SET
                              category=excluded.category,tags=excluded.tags,reason=excluded.reason,
                              manual=1,rev=file_archive.rev+1""", (*key,category,encoded))
            business.append_audit(db,user,"archive.update",project,file_id,"更新二级归档及内部标签")
            value=state(db.execute("SELECT * FROM file_archive WHERE project=? AND file=? AND etag=?",key).fetchone())
        return {"actorId":actor["id"],"options":OPTIONS,"record":value,
                "suggestion":json.loads(row["suggestion"]) if row else {},
                "editable":member["access"] in ("manager","editor") and not member["archived"]}
