"""从当前获准的资料版本归集标的和处置轮次。实收只认有明确标的的入账凭证。"""
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
import re
import unicodedata

from server import same_version


def _identity(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False).encode()).hexdigest()[:24]


def _normal(value):
    return "".join(unicodedata.normalize("NFKC",value or "").split()).casefold()


def _single(values):
    values=set(filter(None,values))
    return next(iter(values)) if len(values)==1 else ""


def _round(sources):
    return _single(match[0] for source in sources for match in
                   re.finditer(r"第[一二三四五六七八九十百0-9]+(?:轮|次)(?:拍卖|挂牌)?|[一二三]拍|再拍",
                               source.get("quote","")))


def snapshot(db, project, snap, files):
    """扫描现有案卷关联和经办人判断，按证据关系归集，不按同名跨产品合并。"""
    links=defaultdict(list)
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_asset_links'").fetchone():
        for fid,etag,raw in db.execute("""SELECT file,etag,payload FROM case_asset_links
                WHERE project=? AND type='material' AND revoked IS NULL""",(project,)):
            if fid in files and same_version(files[fid]["etag"],etag):
                links[fid].append(json.loads(raw))
    return build(snap,files,links)


def build(snap,files,links):
    attrs=defaultdict(list)
    titles=defaultdict(set)
    assets={}
    source_keys=defaultdict(set)
    receipts=defaultdict(list)
    source_names=defaultdict(set)
    title_labels=("资产名称","财产名称","抵押物","质押物")
    verified={"confirmed","corrected"}
    products={p["id"]:p for p in snap["products"]}

    def visible(row):
        return [s for s in row["sources"] if s["fileId"] in files and
                same_version(s["etag"],files[s["fileId"]]["etag"])]

    for field in snap.get("fields",[]):
        if field["category"]!="财产担保" or field["status"]=="rejected":
            continue
        for s in visible(field):
            fid=s["fileId"]
            attrs[fid].append((field,s))
            if field["label"] in title_labels:
                source_names[fid].add(_normal(field["value"]))
            if field["label"]=="权证编号" and field["status"] in verified:
                titles[fid].add(_normal(field["value"]))

    def group(fid,name,product,approved=False,manual=None):
        title=_single(titles[fid]) if len(source_names[fid])<=1 else ""
        # 跨产品归并只能由已复核的权证编号或律师逐件关联确立。
        if manual:
            key=manual["asset"]
        elif title and name and _normal(name) in source_names[fid]:
            key=_identity("title",title)
        else:
            key=_identity("source",fid,_normal(name))
        item=assets.setdefault(key,dict(id=key,name=name or "标的待核",verified=False,
                                        products=set(),events={},regions=set(),categories=set(),sources={}))
        if product and product in products:
            item["products"].add(product)
        if manual or (approved and name):
            item["verified"]=True
        source_keys[fid].add(key)
        return item

    def cite(asset,s):
        asset["sources"][(s["fileId"],s["etag"],s["location"])]=s

    def linked(fid,name):
        matches={m["asset"]:m for m in links.get(fid,[]) if not name or _normal(name)==_normal(m["name"])}
        return _single(matches)

    for fid,rows in links.items():
        if fid not in files:
            continue
        for m in rows:
            item=group(fid,m["name"],"",manual=m)
            cite(item,dict(fileId=fid,etag=files[fid]["etag"],name=files[fid]["name"],
                           location=m.get("ref") or "关联材料",quote="人工关联"))
            if m["kind"]=="receipt":
                receipts[fid].append(m)
    for fid,rows in attrs.items():
        for field,src in rows:
            if field["label"] not in title_labels:
                continue
            name=field["value"]
            linked_id=linked(fid,name)
            item=assets[linked_id] if linked_id else group(fid,name,field["productId"],field["status"] in verified)
            if field["productId"] in products:
                item["products"].add(field["productId"])
            cite(item,src)

    cash=defaultdict(list)
    for f in snap["facts"]:
        if f["status"]=="rejected" or f["kind"] not in ("income","valuation","disposal"):
            continue
        sources=visible(f)
        if not sources:
            continue
        is_receipt=f["kind"]=="income"
        if is_receipt:
            # 多笔流水共用一份凭证时，须由明确的引文位置指定该笔。
            for src in sources:
                if src["fileId"] in receipts:
                    cash[src["fileId"]].append((f,src))
            continue
        for src in sources:
            fid=src["fileId"]
            name=f["subject"]
            existing=linked(fid,name)
            if not existing and not name:
                existing=_single(source_keys[fid])
            item=assets[existing] if existing else group(fid,name,f["productId"],f["status"]=="confirmed")
            if f["productId"] in products:
                item["products"].add(f["productId"])
            if name and f["status"]=="confirmed":
                item["verified"]=True
            item["events"][f["id"]]=dict(id=f["id"],label=f["label"],date=f["date"],
                status=f["status"],amount=f["amount"],currency=f["currency"],sources=sources,
                round=_round(sources),received=False)
            cite(item,src)

    # 同一证据中存在多个标的时不推断地区或分类，保留全部独立来源。
    for fid,rows in attrs.items():
        k=_single(source_keys[fid])
        if not k:
            continue
        item=assets[k]
        for f,s in rows:
            attr={"资产区域":"regions","所在地":"regions","资产类别":"categories"}.get(f["label"])
            if attr and f["status"] in verified:
                item[attr].add(f["value"])
                cite(item,s)

    transactions=defaultdict(list)
    for fid,entries in cash.items():
        single=len({f["id"] for f,s in entries})==1
        for f,s in entries:
            for receipt in receipts[fid]:
                if not single and (not receipt["ref"] or _normal(receipt["ref"])!=_normal(s["location"])):
                    continue
                ref=f.get("ledgerTransactionId") or f.get("officialEntryId")
                transactions[ref or ("candidate:"+f["id"])].append((receipt["asset"],f,s))
    for ref,entries in transactions.items():
        keys={key for key,_,_ in entries}
        values={(f["amount"],f["currency"],f["date"]) for _,f,_ in entries}
        for key in keys:
            records=[(f,s) for k,f,s in entries if key==k]
            f=records[0][0]
            confirmed=(len(keys)==1 and len(values)==1 and not ref.startswith("candidate:") and
                       all(row["status"]=="confirmed" for row,s in records) and f["date"] and f["currency"] and
                       bool(re.fullmatch(r"[0-9]{1,19}(?:\.[0-9]{1,2})?",f["amount"])))
            item=assets[key]
            sources=[s for row,s in records]
            for s in sources:
                cite(item,s)
            item["events"][ref]=dict(id=ref,label="实收" if confirmed else "待核回款",date=f["date"],
                status="confirmed" if confirmed else "candidate",amount=f["amount"],currency=f["currency"],
                sources=sources,round="",received=bool(confirmed))

    result=[]
    for item in assets.values():
        events=sorted(item["events"].values(),key=lambda e:(not e["date"],e["date"],e["id"]))
        totals=defaultdict(Decimal)
        for event in events:
            if event["received"]:
                totals[event["currency"]]+=Decimal(event["amount"])
        item.update(products=sorted(item["products"]),events=events,sources=list(item["sources"].values()),
                    region=_single(item.pop("regions")),category=_single(item.pop("categories")),
                    received={currency:format(value,".2f") for currency,value in totals.items()})
        result.append(item)
    return sorted(result,key=lambda item:(not item["verified"],item["name"],item["id"]))
