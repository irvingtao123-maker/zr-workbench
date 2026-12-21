"""Version-bound evidence index for an imported project case. No host paths are served."""
import json
import re
import unicodedata

import business
import managed_space
from server import ApiError, same_version


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS case_catalog_packs(
      project TEXT PRIMARY KEY REFERENCES biz_projects(id), facts TEXT NOT NULL, products TEXT NOT NULL,
      roots TEXT NOT NULL, publishedAt TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS case_catalog_files(
      project TEXT NOT NULL REFERENCES biz_projects(id), sourceKey TEXT NOT NULL, file TEXT NOT NULL,
      etag TEXT NOT NULL, parentId TEXT NOT NULL, sourcePath TEXT NOT NULL, name TEXT NOT NULL,
      kind TEXT NOT NULL, size INTEGER NOT NULL, digest TEXT NOT NULL,
      PRIMARY KEY(project, sourceKey), UNIQUE(project,file))""")
    db.execute("""CREATE TABLE IF NOT EXISTS case_catalog_members(
      project TEXT NOT NULL, sourceKey TEXT NOT NULL,
      PRIMARY KEY(project,sourceKey),
      FOREIGN KEY(project,sourceKey) REFERENCES case_catalog_files(project,sourceKey))""")


def finish_membership(db, project, source_keys):
    # Switch the visible snapshot atomically after every original has a verified cloud version.
    db.execute("DELETE FROM case_catalog_members WHERE project=?", (project,))
    db.executemany("INSERT INTO case_catalog_members VALUES(?,?)", ((project, key) for key in source_keys))


def enabled(db, project):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_catalog_packs'").fetchone()
                and db.execute("SELECT 1 FROM case_catalog_packs WHERE project=?", (project,)).fetchone())


def seed_progress(db):
    """Finish a just-published pack or a previous import interrupted before seeding."""
    import claim_progress
    claim_progress.init(db)
    for row in db.execute("""SELECT project FROM case_catalog_packs p WHERE NOT EXISTS
            (SELECT 1 FROM case_catalog_members m WHERE m.project=p.project)""").fetchall():
        keys = [r[0] for r in db.execute("SELECT sourceKey FROM case_catalog_files WHERE project=?", (row[0],))]
        finish_membership(db, row[0], keys)
    claim_progress.quarantine_import_templates(db)
    for project, in db.execute("SELECT project FROM case_catalog_packs"):
        claim_progress.enable(db, project)


def add_product_sources(db, project, files, docs):
    """Allow the existing investigation engine to use the actual amount-statement rows as discovery input."""
    if not enabled(db, project):
        return
    row = db.execute("SELECT facts FROM case_catalog_packs WHERE project=?", (project,)).fetchone()
    claim = json.loads(row["facts"]).get("claim")
    if not claim or claim["doc"] not in files:
        return
    fid = claim["doc"]
    stored = db.execute("SELECT etag FROM case_catalog_files WHERE project=? AND file=?", (project, fid)).fetchone()
    if not stored or not same_version(files[fid]["etag"], stored["etag"]):
        return
    target = docs.setdefault(fid, {}).setdefault("products", [])
    for item in claim.get("items", []):
        name = item["name"].removeprefix("（受让）")
        target.append(dict(name=name, location=f"申报金额说明书 · 表 1 序号 {item['sequence']}",
                           quote=item["name"]))


def _client_claim(claim, approved):
    """Expose only fields the client can read in the approved version. Keep source IDs private."""
    def normal(value):
        return re.sub(r"[\s,]", "", unicodedata.normalize("NFKC", str(value)))
    lines = [normal(line) for line in (approved or "").splitlines()]
    result = {"items":[]}
    if approved is None or any(re.search(r"(?:申报(?:债权)?金额|合计|总计|债权总额|总金额)(?:\(元\))?[:|为人民币共计]*"+re.escape(normal(claim.get("amount")))+r"(?![\d.])", t) for t in lines):
        result["amount"] = claim["amount"]
    for item in claim.get("items",[]):
        if not item.get("name") or not item.get("amount") or not item.get("sequence"):
            continue
        if approved is None or any(re.match(r"^"+re.escape(str(item["sequence"]))+r"[.、]?"+re.escape(normal(item["name"]))+r"\|", t)
                                   and t.count("|")==1 and t.split("|")[1].removesuffix("元")==normal(item["amount"]) for t in lines):
            result["items"].append({k:item[k] for k in ("sequence","name","amount")})
    return result


def dispatch(db, user, method, data):
    if method != "GET":
        raise ApiError(405, "请读取案卷目录")
    if set(data) != {"projectId", "expectedActorId"} or data["expectedActorId"] != user["id"]:
        raise ApiError(409, "请刷新后读取项目资料")
    with business._transaction(db):
        project = business.require_file_access(db, user, data["projectId"])["id"]
        actor = business.session(db, user)
        pack = db.execute("SELECT * FROM case_catalog_packs WHERE project=?", (project,)).fetchone()
        result = dict(enabled=bool(pack), actorId=actor["id"], roots=[], docs=[], facts={}, products=[])
        if not pack:
            return result
        client = actor["role"] == "client"
        rows = db.execute("""SELECT c.*, f.bound_etag, a.visibility, a.submitterId
                  FROM case_catalog_files c JOIN case_catalog_members m ON m.project=c.project AND m.sourceKey=c.sourceKey
                  JOIN project_files f ON f.project=c.project AND f.file=c.file
                  JOIN managed_file_access a ON a.project=c.project AND a.file=c.file
                  WHERE c.project=? ORDER BY c.sourcePath""", (project,))
        for r in rows:
            if not same_version(r["bound_etag"], r["etag"]) or not managed_space._visible(actor, r):
                continue
            name = r["name"]
            doc = dict(id=r["file"], fileId=r["file"], etag=r["etag"], filename=name, title=name.rsplit(".", 1)[0],
                       ext=name.rsplit(".", 1)[-1].upper() if "." in name else "", size=r["size"], kind=r["kind"],
                       sourcePath=name if client else r["sourcePath"])
            if not client:
                doc.update(parentId=r["parentId"], group=r["sourcePath"].split("/")[0])
            result["docs"].append(doc)
        if client:
            # Publish only the expressly approved text. Internal analysis, references
            # and reviewer history never travel through the client projection.
            import case_redact
            result["sharedOpinions"] = [{"text":case_redact.mask_aliases(r[0]),"date":r[1],"version":r[2]} for r in db.execute(
                """SELECT json_extract(legalDetails,'$.sharedOpinion'),date,version FROM biz_entries
                WHERE projectId=? AND type='opinion' AND deleted=0
                AND json_extract(legalDetails,'$.sharedOpinion') IS NOT NULL ORDER BY updatedAt DESC""",(project,))]
            from managed_workflow import project_cloud
            claim = json.loads(pack["facts"]).get("claim") or {}
            statement = claim.get("doc")
            row = db.execute("""SELECT f.etag FROM case_catalog_files f JOIN case_catalog_members m
                ON m.project=f.project AND m.sourceKey=f.sourceKey JOIN project_files b
                ON b.project=f.project AND b.file=f.file AND b.bound_etag=f.etag
                WHERE f.project=? AND f.file=?""", (project,statement)).fetchone()
            copy = row and case_redact.shared(db,project,statement,row[0])
            ids = {d["id"] for d in result["docs"]}
            if copy:
                ids.add(statement)
            if ids:
                cloud = project_cloud(db, project, None)
                if cloud is None:
                    raise ApiError(503, "暂时无法核对云盘文件范围")
                current = {f["id"]:f["etag"] for f in cloud.find_files(ids)}
                result["docs"] = [d for d in result["docs"] if d["id"] in current and same_version(current[d["id"]], d["etag"])]
                if row and statement in current and same_version(current[statement],row[0]) and claim.get("amount"):
                    original = any(d["id"]==statement for d in result["docs"])
                    if original or copy:
                        approved = None if original else case_redact.shared_text(db,project,statement,row[0])
                        result["sharedClaim"] = _client_claim(claim, approved)
                        result["sharedClaim"].update({"doc":statement} if original else {"readingCopy":copy})
            return result
        import case_sources
        case_sources.add_uploads(db, project, actor, result["docs"])
        visible = {d["id"] for d in result["docs"]}
        facts = json.loads(pack["facts"])
        facts.pop("briefing", None)
        claim = facts.get("claim")
        if claim and claim["doc"] not in visible:
            facts.pop("claim")
        for key in ("pleadingDocs", "engagementDocs"):
            facts[key] = [fid for fid in facts.get(key, []) if fid in visible]
        products, result["processing"] = case_sources.project_sources(
            db, project, actor, result["docs"], facts, json.loads(pack["products"]))
        result.update(facts=facts, products=products, roots=json.loads(pack["roots"]),canReadHistory=actor["role"]=="admin")
        return result


def scope_files(db, project):
    """Active imported originals and subsequent user uploads; other files stay in the historical area."""
    if not enabled(db, project):
        return None
    rows=db.execute("""SELECT c.file FROM case_catalog_files c JOIN case_catalog_members m
                 ON m.project=c.project AND m.sourceKey=c.sourceKey WHERE c.project=:p
        UNION SELECT a.entityId FROM biz_audit a WHERE a.projectId=:p AND a.action='cloud.upload'
        AND a.id>(SELECT MIN(id) FROM biz_audit WHERE projectId=:p AND action IN ('case.import.original','case.import.complete'))
        AND NOT EXISTS(SELECT 1 FROM case_catalog_files c WHERE c.project=:p AND c.file=a.entityId)""",{"p":project})
    return {r[0] for r in rows}


def scope_entries(db,project,files):
    """Typed evidence can establish a pre-existing entry; prose or matching amounts cannot."""
    refs={}
    for eid,fid in db.execute("SELECT adopted,file FROM ai_drafts WHERE project=? AND adopted IS NOT NULL",(project,)):
        refs.setdefault(eid,set()).add(fid)
    recent={r[0] for r in db.execute("""SELECT entityId FROM biz_audit WHERE projectId=:p AND action='entry.create'
        AND id>(SELECT MIN(id) FROM biz_audit WHERE projectId=:p AND action IN ('case.import.original','case.import.complete'))""",{"p":project})}
    active={eid for eid in recent.union(refs) if eid not in refs or refs[eid]<=files}
    for eid,opinion in db.execute("""SELECT id,json_extract(legalDetails,'$.opinionId') FROM biz_entries
        WHERE projectId=? AND type='review' AND json_extract(legalDetails,'$.opinionId') IS NOT NULL""",(project,)):
        if opinion not in active:
            active.discard(eid)
    return active


def statement_id(db,project):
    if not enabled(db,project):
        return None
    return db.execute("SELECT json_extract(facts,'$.claim.doc') FROM case_catalog_packs WHERE project=?",(project,)).fetchone()[0]


def find_current_files(db,project,cloud,ids):
    hints=db.execute("SELECT file,parentId,sourcePath FROM case_catalog_files WHERE project=?",(project,))
    return cloud.find_files_at(ids,hints)
