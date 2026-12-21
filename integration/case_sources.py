"""Project directory projected from active, version-bound material and its review records."""
from collections import Counter, defaultdict
import re

import asset_discovery
import asset_model
import business
import managed_space
import material_intake
from server import same_version


def add_uploads(db, project, actor, documents):
    import case_catalog
    import claim_progress
    active = case_catalog.scope_files(db, project)
    # A replaced original is never revived via the upload path.
    active.difference_update(row[0] for row in db.execute(
        "SELECT file FROM case_catalog_files WHERE project=?", (project,)))
    if not active:
        return
    index = claim_progress._file_index(db, project)
    for row in db.execute("""SELECT f.file,f.bound_etag,a.displayName,a.visibility,a.submitterId
        FROM project_files f JOIN managed_file_access a ON a.project=f.project AND a.file=f.file
        WHERE f.project=? ORDER BY a.uploadedAt,f.file""", (project,)):
        fid = row["file"]
        item = index.get(fid)
        if (fid not in active or not item or not managed_space._visible(actor, row)
                or not same_version(row["bound_etag"], item["etag"])):
            continue
        name = row["displayName"] or item["name"]
        documents.append(dict(id=fid, fileId=fid, etag=item["etag"], title=name.rsplit(".", 1)[0],
                              filename=name, sourcePath=name, kind="", group="", parentId="",
                              ext=name.rsplit(".", 1)[-1].upper() if "." in name else ""))


_ARCHIVE_KIND = {"0101":"产品合同","0102":"产品资料","0103":"产品合同","0301":"交易凭证",
                 "0302":"交易凭证","0401":"申报材料","0403":"法律意见","0501":"代理与授权"}


def _document_states(db, project, documents):
    processing = material_intake.processing(db, project)
    archive = {(row[0],row[1]): row[2] for row in db.execute(
        "SELECT file,etag,category FROM file_archive WHERE project=?", (project,))}
    files = {}
    for doc in documents:
        fid = doc["id"]
        meta = dict(id=fid, etag=doc["etag"], name=doc["filename"])
        doc["extraction"] = processing(meta, None)["extraction"]
        filed = archive.get((fid,doc["etag"]))
        if filed in _ARCHIVE_KIND:
            doc["kind"] = _ARCHIVE_KIND[filed]
        if doc["extraction"] not in ("restricted", "stale"):
            files[fid] = meta
    return files


def label_products(snap):
    """Use the same reviewed name and identity qualifier for directory, search and desk.

    Never change the original query string or grant on a public-research job.
    """
    norm = asset_discovery._norm
    reviews = {f["productId"]: f for f in snap["fields"] if f["category"] == "产品期次"}
    names = Counter(norm(p["name"]) for p in snap["products"])
    used = set()
    for p in snap["products"]:
        review = reviews.get(p["id"], {})
        name = review.get("value") or p["name"]
        if names[norm(p["name"])] > 1:
            name = " · ".join(filter(None, (name, p.get("code"), p.get("issuer"))))
        if p["ambiguous"]:
            name += " · 身份待核"
        if name in used:
            name += " · " + p["id"][-8:]
        used.add(name)
        p.update(displayName=name, reviewStatus=review.get("status","candidate"))


def _products(snap, files, prior, declaration):
    """The list is rebuilt from current evidence, never from the import-time product list.

    A legacy clause is a page citation only. It cannot introduce a product, survive a
    source replacement or attach to one arbitrarily chosen series of a shared name.
    """
    norm = asset_discovery._norm
    label_products(snap)
    clauses = defaultdict(list)
    # Even a rejected or superseded clause prevents the old page citation from
    # reintroducing it. Unassigned clauses do not establish a product identity.
    live_clause_files = {s["fileId"] for f in snap["fields"] if f["label"] == "投资范围"
                         for s in f["sources"]}
    for field in snap["fields"]:
        if (field["label"] != "投资范围" or not field["productId"] or field["conflict"]
                or field["status"] in ("rejected","deferred","recheck","corrected")):
            continue
        for src in field["sources"]:
            matched = re.search(r"第\s*(\d+)\s*页", src["location"])
            clauses[field["productId"]].append(dict(doc=src["fileId"],quote=src["quote"],
                label="投资范围原文",location=src["location"],page=int(matched[1]) if matched else 0))
    products = snap["products"]
    names = Counter(norm(p["name"]) for p in products)
    legacy = {norm(p["name"]): p for p in prior} if declaration else {}
    result = []
    for p in products:
        pid = p["id"]
        if p["reviewStatus"] == "rejected":
            continue
        sources = [s for s in p["sources"] if s["fileId"] in files]
        if not sources:
            continue
        ids = list(dict.fromkeys(s["fileId"] for s in sources))
        entry = dict(name=p["displayName"], agentProductId=pid, docs=ids, ambiguous=p["ambiguous"],
                     status=p["reviewStatus"], locator=sources[0]["location"])
        if not p["ambiguous"]:
            statement = next((s for s in sources if s["fileId"] == declaration
                              and s["location"].startswith("申报金额说明书")), None)
            primary = statement or sources[0]
            entry.update(productSourceId=primary["fileId"], locator=primary["location"])
            links = clauses[pid]
            old = legacy.get(norm(p["name"])) if names[norm(p["name"])] == 1 else None
            if old and statement:
                clause = old.get("clause")
                if (clause and clause.get("doc") in files and clause.get("quote")
                        and clause["doc"] not in live_clause_files):
                    links.append(clause)
            if links:
                entry.update(clause=links[0], clauses=links)
                ids.extend(dict.fromkeys(c["doc"] for c in links if c["doc"] not in ids))
        result.append(entry)
    return result


def project_sources(db, project, actor, documents, facts, prior):
    files = _document_states(db, project, documents)
    claim = facts.get("claim") or {}
    if claim.get("doc") not in files:
        facts.pop("claim", None)
    snap = asset_discovery.snapshot(db, project, files, allowed_models=asset_model.allowed_models(db, project),
                                    include_fields=True)
    fields = snap["fields"]
    if "opinion" not in business.READ_TYPES[actor["role"]]:
        fields = [f for f in fields if f["category"] != "意见争点"]
    products = _products(snap, files, prior, claim.get("doc"))
    states = Counter(d["extraction"] for d in documents)
    summary = dict(total=len(documents), states=dict(states), products=len(products), fields=len(fields),
                   confirmed=sum(f["status"] in ("confirmed","corrected") and not f["conflict"] for f in fields),
                   conflicts=sum(bool(f["conflict"]) for f in fields), facts=len(snap["facts"]),
                   ambiguous=sum(p["ambiguous"] for p in products))
    return products, summary
