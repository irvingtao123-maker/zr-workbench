"""Authorized ledger projections and evidence-backed allocations between bank transactions."""
import hashlib
import json
import re
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import asset_agent
import asset_discovery
import asset_model
import business as biz
import case_nodes
import reconciliation as rec
from server import same_version

CASH = {"income", "expense", "internal", "refund-in", "refund-out"}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS recon_allocations (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), productId TEXT NOT NULL,
        upstreamId TEXT NOT NULL REFERENCES recon_transactions(id),
        downstreamId TEXT NOT NULL REFERENCES recon_transactions(id), minor INTEGER NOT NULL CHECK(minor>0),
        currency TEXT NOT NULL, fileId TEXT NOT NULL, etag TEXT NOT NULL, location TEXT NOT NULL,
        quote TEXT NOT NULL, reviewer TEXT NOT NULL, created TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        reason TEXT NOT NULL DEFAULT '', revokedBy TEXT NOT NULL DEFAULT '', revokedAt TEXT NOT NULL DEFAULT '',
        basis TEXT NOT NULL DEFAULT '[]')""")
    if "basis" not in {c[1] for c in db.execute("PRAGMA table_info(recon_allocations)")}:
        db.execute("ALTER TABLE recon_allocations ADD COLUMN basis TEXT NOT NULL DEFAULT '[]'")
    db.execute("CREATE INDEX IF NOT EXISTS recon_alloc_up ON recon_allocations(project,upstreamId,active)")
    db.execute("CREATE INDEX IF NOT EXISTS recon_alloc_down ON recon_allocations(project,downstreamId,active)")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS recon_alloc_pair
        ON recon_allocations(project,productId,upstreamId,downstreamId) WHERE active=1""")
    db.execute("""CREATE TABLE IF NOT EXISTS recon_gap_tasks(project TEXT,productId TEXT,tx TEXT,task TEXT,
        PRIMARY KEY(project,productId,tx))""")


def _evidence(*groups):
    seen = {}
    for refs in groups:
        for ref in refs:
            seen[(ref["fileId"],ref["etag"],ref["location"],ref.get("quote",""))] = ref
    return list(seen.values())


def _id(parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False).encode()).hexdigest()[:32]


def _products(db, pid, files, verified):
    snap = asset_discovery.snapshot(db,pid,files,allowed_models=asset_model.allowed_models(db,pid))
    asset_agent._ledger_confirmation(db,pid,files,snap,verified)
    products = {p["id"]:p for p in snap["products"] if not p["ambiguous"]}
    return products, snap["facts"]


def _entry_rows(db, actor, pid, files):
    import case_catalog
    rows = biz._search(db,actor,{"projectId":pid,"type":"flow"})["entries"]
    case_files=case_catalog.scope_files(db,pid)
    if case_files is not None:
        case_entries=case_catalog.scope_entries(db,pid,case_files)
        rows=[r for r in rows if r["id"] in case_entries]
    sources = defaultdict(list)
    for row in db.execute("SELECT adopted,file,etag,payload FROM ai_drafts WHERE project=? AND adopted IS NOT NULL AND kind='flow'",(pid,)):
        sources[row["adopted"]].append(row)
    result = {}
    pending = []
    for row in rows:
        ids = sources[row["id"]]
        if any(s["file"] not in files for s in ids):
            continue
        if any(not same_version(files[s["file"]]["etag"],s["etag"]) for s in ids):
            pending.append(row)
            continue
        direction = {"实收":"income","实付":"expense"}.get(row["status"])
        if not direction or row["cashDirection"] not in ("",direction) or not row["fromParty"] or not row["toParty"]:
            pending.append(row)
            continue
        try:
            amount = rec._money(row["amount"],"CNY")
        except biz.BusinessError:
            pending.append(row)
            continue
        refs = []
        for s in ids:
            payload = json.loads(s["payload"])
            refs.append(dict(fileId=s["file"],etag=s["etag"],location=payload["location"],
                             quote=payload["quote"],name=files[s["file"]]["name"]))
        key = "entry:"+row["id"]
        result[key] = dict(id=key,entryId=row["id"],observer="项目登记",date=row["date"],
                           payer=row["fromParty"],payee=row["toParty"],minor=amount,currency="CNY",
                           direction=direction,reference=row["transferRef"],evidence=_evidence(refs))
    def identity(tx):
        return tx["reference"] or (tx["date"],tx["payer"],tx["payee"],tx["minor"],tx["direction"])
    counts = Counter(identity(tx) for tx in result.values())
    for k,tx in list(result.items()):
        if counts[identity(tx)] > 1:
            del result[k]
            pending.append(tx)
    return result,pending


def _views(db, actor, pid, files, verified):
    products,facts = _products(db,pid,files,verified)
    entries,entry_pending = _entry_rows(db,actor,pid,files)
    postings = dict(db.execute("SELECT fact,entry FROM asset_posted_cash WHERE project=?",(pid,)))
    roots = defaultdict(dict)
    pending = defaultdict(list)
    mapped = dict(entries)
    for f in facts:
        product = f["productId"]
        if not product or product not in products or f["kind"] not in CASH:
            continue
        currency = f.get("currency")
        if currency not in rec.SCALES or not all(f.get(k) for k in ("subject","target","date","amount")):
            pending[product].append(f)
            continue
        try:
            amount = rec._money(f["amount"],currency)
        except biz.BusinessError:
            pending[product].append(f)
            continue
        eid = "entry:"+postings.get(f["id"],"")
        posted = entries.get(eid)
        exact = posted and (posted["payer"],posted["payee"],posted["currency"],posted["minor"],
            posted["date"],posted["reference"],posted["direction"]) == (
            f["subject"],f["target"],currency,amount,f["date"],f["reference"],f["kind"])
        if f["status"]!="confirmed" and not (exact and f["status"]=="candidate"):
            if f["status"]!="rejected":
                pending[product].append(f)
            continue
        tid = f.get("ledgerTransactionId") or (eid if exact else "fact:"+f["id"])
        evidence = _evidence(f["sources"],f.get("attributionSources",[]),verified.get(tid,{}).get("evidence",[]))
        direction=verified[tid]["direction"] if tid in verified else f["kind"]
        roots[product][tid] = dict(id=tid,factId=f["id"],observer=products[product]["name"],date=f["date"],
            payer=f["subject"],payee=f["target"],minor=amount,currency=currency,direction=direction,
            reference=f["reference"],evidence=evidence)
        if exact and tid in verified:
            mapped.pop(eid,None)
            mapped[tid] = dict(posted,id=tid,direction=direction,evidence=_evidence(posted["evidence"],verified[tid]["evidence"]))
    # Historical entries adopted directly from a statement may predate the product posting table.
    # Match all economic fields plus an original row; a reference or an equal amount alone proves nothing.
    bank_ids=defaultdict(list)
    def signature(t):
        direction={"refund-in":"income","refund-out":"expense"}.get(t["direction"],t["direction"])
        return (*[t[k] for k in ("reference","payer","payee","date","currency","minor")],direction)
    def anchor(ref):
        loc=re.fullmatch(r"(.+)![A-Z]+([1-9][0-9]*)",ref["location"])
        return ref["fileId"],ref["etag"].strip('"'),(loc.groups() if loc else ref["location"])
    for tx in verified.values():
        if tx["reference"]:
            bank_ids[signature(tx)].append(tx)
    for key,entry in list(mapped.items()):
        if not key.startswith("entry:") or not entry["reference"] or not entry["evidence"]:
            continue
        matches=bank_ids[signature(entry)]
        if len(matches)==1:
            tx=matches[0]
            if set(map(anchor,entry["evidence"])) <= set(map(anchor,tx["evidence"])):
                mapped.pop(key)
                mapped[tx["id"]]=dict(entry,id=tx["id"],direction=tx["direction"],
                                      evidence=_evidence(entry["evidence"],tx["evidence"]))
    return products,roots,mapped,entry_pending,pending


def _history_access(row,files,verified):
    if row["fileId"] not in files:
        return False
    basis=json.loads(row["basis"])
    if basis:
        return all(fid in files for fid,etag in basis)
    return row["upstreamId"] in verified and row["downstreamId"] in verified


def _records(db,pid,product,files,verified):
    history = []
    for raw in db.execute("SELECT * FROM recon_allocations WHERE project=? AND productId=? ORDER BY created,id",(pid,product)):
        if not _history_access(raw,files,verified):
            continue
        item = dict(raw,amount=rec._fmt(raw["minor"],raw["currency"]),active=bool(raw["active"]))
        refs = json.loads(item.pop("basis"))
        item["current"] = (item["active"] and raw["upstreamId"] in verified and raw["downstreamId"] in verified
                           and same_version(files[raw["fileId"]]["etag"],raw["etag"])
                           and all(same_version(files[fid]["etag"],etag) for fid,etag in refs))
        item["evidence"] = dict(fileId=raw["fileId"],etag=raw["etag"],location=raw["location"],quote=raw["quote"],name=files[raw["fileId"]]["name"])
        history.append(item)
    return history


def _trace(roots,history,verified):
    """Propagate only funded, evidenced allocations; split and merge without double counting layers."""
    outgoing = defaultdict(list)
    incoming_count = Counter()
    for item in history:
        if item["current"]:
            outgoing[item["upstreamId"]].append(item)
            incoming_count[item["downstreamId"]] += 1
    all_ids = set(roots) | set(outgoing) | set(incoming_count)
    queue = deque(sorted(i for i in all_ids if not incoming_count[i]))
    flows = []
    balances = {}
    parents = defaultdict(list)
    while queue:
        key = queue.popleft()
        links = parents[key]
        root = roots.get(key)
        allocated = sum(row["minor"] for row in links)
        tx = root or verified.get(key)
        depth = max((row["depth"] for row in links),default=0)
        # An observed transfer may also be a separately registered fact. It contributes once to the traced path.
        allowed = allocated if links else (root["minor"] if root else 0)
        refsets = [row["evidence"] for row in links]
        refs = _evidence(tx["evidence"],*refsets) if tx else []
        active = outgoing.get(key,[])
        paid = sum(a["minor"] for a in active)
        if allowed:
            flows.append(dict(tx,minor=allowed,bankAmount=rec._fmt(tx["minor"],tx["currency"]),
                              depth=depth,evidence=refs,allocationInputs=[row["input"] for row in links]))
        usable = allowed >= paid and bool(allowed)
        if allowed:
            balances[key] = (allowed,max(0,allowed-paid) if usable else allowed,dict(tx,evidence=refs))
        for a in active:
            dest = a["downstreamId"]
            a["effective"] = usable
            if usable:
                allocation_input = dict(id=a["id"],upstreamId=key,reference=tx["reference"],date=tx["date"],
                                        payer=tx["payer"],payee=tx["payee"],amount=a["amount"],proof=a["evidence"])
                parents[dest].append(dict(minor=a["minor"],depth=depth+1,
                    evidence=_evidence(refs,[a["evidence"]]),input=allocation_input))
            incoming_count[dest] -= 1
            if not incoming_count[dest]:
                queue.append(dest)
    return flows,balances


def _product_view(db,pid,product,files,verified,roots):
    history = _records(db,pid,product,files,verified)
    flows,balances = _trace(roots.get(product,{}),history,verified)
    for a in history:
        a["current"] = a["current"] and a.pop("effective",False)
    return history,flows,balances


def _project_pool(db, pid, products, files, verified, roots):
    """以已核银行交易为身份。一个付款凭证可被多个产品引用，资金只在边界计一次。"""
    observed = {}
    traced = {}
    for product, linked in roots.items():
        if product not in products or not linked:
            continue
        _, transactions, _ = _product_view(db, pid, product, files, verified, roots)
        for tx in transactions:
            tid = tx["id"]
            if tid not in verified:
                continue
            pool = traced if tx["depth"] else observed
            item = pool.get(tid)
            if not item:
                item = dict(tx, observer="全项目", productNames=[], evidence=[], allocationInputs=[], minor=0)
                pool[tid] = item
            item["productNames"].append(products[product]["name"])
            item["evidence"] = _evidence(item["evidence"], tx["evidence"])
            item["allocationInputs"].extend(tx["allocationInputs"])
            item["depth"] = max(item["depth"], tx["depth"])
            item["minor"] = item["minor"] + tx["minor"] if tx["depth"] else tx["minor"]
    # 同一交易在一条路径上已有归因时，不能再将全额当作项目新增投入。
    return list({**observed, **traced}.values())


def _downstream(pool, verified, currency, start, end):
    """同账户后续划款仅列为待核明细。没有有效分摊的金额不进入桑基图。"""
    first = {}
    attributed = {}
    for tx in pool:
        if tx["currency"] != currency:
            continue
        if tx["depth"]:
            attributed[tx["id"]] = tx["minor"]
        elif tx["direction"] == "expense":
            account = tx["payee"]
            first[account] = min(first.get(account, tx["date"]), tx["date"])
    payments = []
    for tx in verified.values():
        if (tx["payer"] not in first or tx["direction"] != "expense" or tx["currency"] != currency
                or tx["date"] < first[tx["payer"]] or (start and tx["date"] < start)
                or (end and tx["date"] > end)):
            continue
        share = attributed.get(tx["id"], 0)
        payments.append(dict(id=tx["id"], date=tx["date"], payer=tx["payer"], payee=tx["payee"],
                             reference=tx["reference"], amount=rec._fmt(tx["minor"], currency),
                             assigned=rec._fmt(share, currency), unresolved=rec._fmt(tx["minor"] - share, currency),
                             evidence=tx["evidence"]))
    return sorted(payments,key=lambda row:(row["date"],row["id"]))


def _new_allocation(db,actor,pid,data,files,verified,roots,product):
    up = rec._s(data,"upstreamId")
    down = rec._s(data,"downstreamId")
    history,_,balances = _product_view(db,pid,product,files,verified,roots)
    src,dst = verified.get(up),verified.get(down)
    if not src or not dst or up not in balances:
        raise biz.BusinessError(409,"请先核实本产品的来源交易及两笔银行凭证")
    if (up==down or src["direction"] not in CASH or dst["direction"] not in CASH
        or src["currency"]!=dst["currency"] or src["payee"]!=dst["payer"] or src["date"]>dst["date"]):
        raise biz.BusinessError(409,"两笔流水须按真实日期顺序、同一中间账户和币种连接")
    minor = rec._money(rec._s(data,"amount"),src["currency"])
    # Count every active reservation including other products and invisible evidence, inside BEGIN IMMEDIATE.
    usage=db.execute("""SELECT COALESCE(SUM(CASE WHEN upstreamId=? THEN minor END),0),
                               COALESCE(SUM(CASE WHEN downstreamId=? THEN minor END),0),
                               COUNT(CASE WHEN upstreamId=? AND downstreamId=? AND productId=? THEN 1 END)
                        FROM recon_allocations WHERE project=? AND active=1 AND (upstreamId=? OR downstreamId=?)""",
                     (up,down,up,down,product,pid,up,down)).fetchone()
    if usage[2] or minor>min(balances[up][1],src["minor"]-usage[0],dst["minor"]-usage[1]):
        raise biz.BusinessError(409,"两笔流水的可用归因份额已变化，请刷新核对")
    # Fold actual return payments into later stages of the same account; never link a transaction to itself through a cycle.
    reaches = db.execute("""WITH RECURSIVE below(id) AS (SELECT ? UNION
        SELECT a.downstreamId FROM recon_allocations a JOIN below ON a.upstreamId=below.id
        WHERE a.project=? AND a.productId=? AND a.active=1)
        SELECT 1 FROM below WHERE id=?""",(down,pid,product,up)).fetchone()
    if reaches:
        raise biz.BusinessError(409,"同笔流水不能重复充当其上游依据")
    fid,tag = rec._s(data,"fileId",600),rec._s(data,"etag",600)
    if fid not in files or not same_version(files[fid]["etag"],tag):
        raise biz.BusinessError(409,"归因凭证不可访问或版本已经变化")
    aid = str(uuid4())
    basis=sorted({(r["fileId"],r["etag"]) for r in _evidence(src["evidence"],dst["evidence"],balances[up][2]["evidence"])})
    db.execute("""INSERT INTO recon_allocations(id,project,productId,upstreamId,downstreamId,minor,currency,
        fileId,etag,location,quote,reviewer,created,basis) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (aid,pid,product,up,down,minor,src["currency"],fid,tag,rec._s(data,"location",240),
         rec._s(data,"quote",2000),actor["id"],biz._now(),json.dumps(basis)))
    return {"id":aid}


def write(db,user,actor,pid,data,files,verified):
    action=data["action"]
    if action=="revoke-allocation":
        key=rec._s(data,"allocationId")
        row=db.execute("SELECT * FROM recon_allocations WHERE id=? AND project=?",(key,pid)).fetchone()
        if not row or not _history_access(row,files,verified):
            raise biz.BusinessError(404,"这项归因不可访问")
        if not row["active"]:
            raise biz.BusinessError(409,"归因已经撤回")
        db.execute("UPDATE recon_allocations SET active=0,reason=?,revokedBy=?,revokedAt=? WHERE id=?",
                   (rec._s(data,"reason",600),actor["id"],biz._now(),key))
        return {"id":key}
    products,roots,_,_,_ = _views(db,actor,pid,files,verified)
    product = rec._s(data,"productId")
    if product not in products:
        raise biz.BusinessError(404,"未找到可核查的产品")
    if action=="allocate":
        return _new_allocation(db,actor,pid,data,files,verified,roots,product)
    up = rec._s(data,"upstreamId")
    _,_,balances = _product_view(db,pid,product,files,verified,roots)
    if up not in balances or not balances[up][1] or not balances[up][2]["evidence"]:
        raise biz.BusinessError(409,"此流向目前没有可跟进的缺口")
    prior = db.execute("""SELECT t.task,a.node FROM recon_gap_tasks t JOIN case_actions a ON t.task=a.id
                       WHERE t.project=? AND t.productId=? AND t.tx=?""",(pid,product,up)).fetchone()
    if prior:
        return dict(id=prior["task"],taskId=prior["task"],nodeId=prior["node"])
    source=balances[up][2]["evidence"][0]
    key=_id([pid,product,up])
    args=dict(projectId=pid,expectedActorId=actor["id"],requestId="fund-gap-"+key)
    note=case_nodes.dispatch(db,user,"POST",dict(args,action="add-note",fileId=source["fileId"],etag=source["etag"],
                             location=source["location"][:200],note="下游资金归属待核。"+source["quote"][:500]))
    result=case_nodes.dispatch(db,user,"POST",dict(args,action="note-task",noteId=note["noteId"],nodeTitle="资金下游补证",
                               title=rec._s(data,"title",200),assigneeId=rec._s(data,"assigneeId"),dueDate=case_nodes._date(data)))
    db.execute("INSERT INTO recon_gap_tasks VALUES(?,?,?,?)",(pid,product,up,result["taskId"]))
    return dict(result,id=result["taskId"])

def page(db,actor,pid,data,files,rows,verified,topics,*,all_details=False,views=None):
    book = biz._choice(data.get("book") or "entries",("entries","bank","product","project"),"资金账范围")
    product = data.get("productId","")
    products,roots,entries,entry_pending,product_pending = views or _views(db,actor,pid,files,verified)
    history,balances = [],{}
    choice = data.get("downstreamOf","")
    pending = []
    if book=="project":
        pool = _project_pool(db,pid,products,files,verified,roots)
        pending = [record for items in product_pending.values() for record in items]
        pending.extend(dict(record,observer="全项目") for transactions in roots.values() for tid,record in transactions.items()
                       if tid not in verified)
        product = ""
    elif book=="product":
        if product and product not in products:
            raise biz.BusinessError(404,"产品不可访问或其材料已变化")
        product = product or next(iter(products),"")
        history,pool,balances = _product_view(db,pid,product,files,verified,roots)
        if product:
            pool = [dict(tx,observer=products[product]["name"]) for tx in pool]
        pending = product_pending[product]
    elif book=="bank":
        bank_ids = rec._topic(topics,data["topicId"])["members"] if data.get("topicId") else verified
        pool = [verified[k] for k in bank_ids if verified[k]["direction"] in CASH]
        pending = [r for r in rows.values() if r["transactionId"] not in verified and r["direction"] in CASH] if not data.get("topicId") else []
        if choice:
            up = verified.get(choice)
            if not up or up["direction"] not in CASH:
                raise biz.BusinessError(404,"来源交易不可访问")
            pool = [t for t in pool if t["id"]!=choice and t["payer"]==up["payee"] and
                    t["currency"]==up["currency"] and t["date"]>=up["date"]]
    else:
        pool,pending = list(entries.values()),entry_pending
    default_observer = {"project":"全项目","entries":"项目登记"}.get(book,"")
    if book=="product" and product:
        default_observer=products[product]["name"]
    observers = sorted({tx["observer"] for tx in pool} | {t.get("observer",default_observer) for t in pending if t.get("observer",default_observer)})
    focus = data.get("transactionId","")
    if focus and focus not in {tx["id"] for tx in pool}:
        raise biz.BusinessError(404,"流水不可访问")
    preferred = next((tx["observer"] for tx in pool if tx["id"]==focus),"")
    observer = "" if choice else data.get("observer") or preferred or next(iter(observers),"")
    if observer:
        pool = [tx for tx in pool if tx["observer"]==observer]
    pending = [t for t in pending if not observer or t.get("observer",default_observer)==observer]
    currencies = sorted({tx["currency"] for tx in pool} |
                        {t.get("currency","CNY") for t in pending if t.get("currency","CNY") in rec.SCALES})
    currency = biz._choice(data.get("currency") or next(iter(currencies),"CNY"),rec.SCALES,"币种")
    start = rec._iso(data["start"]) if data.get("start") else ""
    end = rec._iso(data["end"]) if data.get("end") else ""
    if start and end and start>end:
        raise biz.BusinessError(400,"起始日期晚于结束日期")
    downstream = _downstream(pool,verified,currency,start,end) if book=="project" else []
    pool = [tx for tx in pool if tx["currency"]==currency and
            (not start or tx["date"]>=start) and (not end or tx["date"]<=end)]
    pending_count=sum(1 for t in pending if t.get("currency","CNY")==currency and
                      (not start or (t.get("date") or "")>=start) and (not end or (t.get("date") or "")<=end))
    edges, details = {},[]
    product_tx_ids={tid for transactions in roots.values() for tid in transactions}
    totals = Counter(income=0,expense=0,internal=0,source=0,attributed=0,refundIn=0,refundOut=0,net=0)
    for tx in pool:
        kind = tx["direction"]
        depth = tx.get("depth",0)
        edge = _id([book,product if book=="product" else "",currency,depth,kind,tx["payer"],tx["payee"]])
        item = edges.setdefault(edge,dict(id=edge,payer=tx["payer"],payee=tx["payee"],currency=currency,
                                         direction=kind,depth=depth,minor=0,count=0))
        item["minor"] += tx["minor"]
        item["count"] += 1
        # A traced second or later hop is useful in its own column, never as a second product investment.
        if not depth:
            total_key={"refund-in":"refundIn","refund-out":"refundOut"}.get(kind,kind)
            totals[total_key] += tx["minor"]
            if kind=="expense":
                totals["source"] += tx["minor"]
        elif depth==1:
            totals["attributed"] += tx["minor"]
        amount = rec._fmt(tx["minor"],currency)
        tid=tx["id"]
        in_product=tid in product_tx_ids or book=="product"
        books=[b for b,applies in (("entries",tid in entries),("product",in_product),("bank",tid in verified)) if applies]
        details.append(dict(tx,depth=depth,edgeId=edge,amount=amount,bankAmount=tx.get("bankAmount",amount),
                            books=books,bankTransactionId=tid if tid in verified else ""))
    totals["net"] = totals["income"] + totals["refundIn"] - totals["expense"] - totals["refundOut"]
    graph = sorted(edges.values(),key=lambda e:(e["depth"],-e["minor"],e["id"]))
    for edge in graph:
        edge["amount"]=rec._fmt(edge.pop("minor"),currency)
        scope={k:v for k,v in dict(book=book,productId=product,observer=observer,currency=currency,
            start=start,end=end,topicId=data.get("topicId"),edgeId=edge["id"]).items() if v}
        if not choice:
            edge["reportSourceId"]=json.dumps(scope,ensure_ascii=False,separators=(",",":"))
    candidate_ids={tx["id"] for tx in pool}
    tasks=dict(db.execute("SELECT tx,task FROM recon_gap_tasks WHERE project=? AND productId=?",(pid,product)))
    waiting_accounts={tx["payer"] for tx in verified.values() if tx["currency"]==currency and tx["direction"] in CASH}
    gaps=[dict(upstreamId=k,account=t["payee"],amount=rec._fmt(left,currency),currency=currency,
               evidence=t["evidence"],taskId=tasks.get(k,""),bankTransactionId=k if k in verified else "")
          for k,(_,left,t) in balances.items() if left and k in candidate_ids
          and (k in roots.get(product,{}) or t["payee"] in waiting_accounts or k in tasks)]
    all_dates=not start and not end and (not observer or observer==default_observer)
    history=[dict(a,name=a["evidence"]["name"]) for a in history if a["currency"]==currency and
             (all_dates or a["upstreamId"] in candidate_ids or a["downstreamId"] in candidate_ids)]
    edge,account=data.get("edgeId"),data.get("account")
    account_totals=None
    if account and any(account in (t["payer"],t["payee"]) for t in details):
        incoming=sum(t["minor"] for t in details if t["payee"]==account)
        outgoing=sum(t["minor"] for t in details if t["payer"]==account)
        account_totals={k:rec._fmt(n,currency) for k,n in {"income":incoming,"expense":outgoing,"net":incoming-outgoing}.items()}
    if edge:
        details=[t for t in details if t["edgeId"]==edge]
    if account:
        details=[t for t in details if account in (t["payer"],t["payee"])]
    if focus:
        details=[t for t in details if t["id"]==focus]
    details.sort(key=lambda t:(t["date"],t["id"]),reverse=True)
    offset=rec._offset(data,"offset")
    access=biz._project(db,actor,pid)
    return dict(book=book,products=[dict(id=p["id"],name=p["name"]) for p in products.values()],productId=product,
                currency=currency,currencies=currencies,observer=observer,observers=observers,edges=graph,
                transactions=details if all_details else details[offset:offset+50],count=len(details),graphCount=len(pool),
                totals={k:rec._fmt(v,currency) for k,v in totals.items()},accountTotals=account_totals,
                gaps=gaps,allocations=history,downstream=downstream,
                canEdit=case_nodes._manage(access),pendingCount=pending_count,offset=offset,limit=50,
                files=[{k:f[k] for k in ("id","name","etag")} for f in files.values()],
                assignees=[dict(id=m["id"],name=m["name"]) for m in case_nodes._members(db,pid,actor).values() if m["role"]!="client"])

def project_summary(db,actor,pid,files,start,end):
    """内部汇报直接取项目资金图使用的账，不另做交易归并、方向判断或换算。"""
    book = rec._book(db,pid,files)
    views = _views(db,actor,pid,files,book[1])
    filters = dict(book="project",start=start,end=end)
    def view(currency):
        return page(db,actor,pid,dict(filters,currency=currency),files,*book,all_details=True,views=views)
    first = view("")
    currencies = []
    for currency in first["currencies"]:
        item = first if currency==first["currency"] else view(currency)
        if not item["graphCount"] and not item["pendingCount"]:
            continue
        # 即便换版前后同额，历史汇报仍须逐项验证交易和归因依据。
        basis = sorted((t["id"],t["edgeId"],t["minor"],
                        sorted((e["fileId"],e["etag"],e.get("location","")) for e in t["evidence"]))
                       for t in item["transactions"])
        currencies.append(dict(currency=currency,count=item["graphCount"],pendingCount=item["pendingCount"],
                               totals=item["totals"] if basis else None,revision=_id(basis)))
    return dict(start=start,end=end,currencies=currencies)


def required_files(db,pid,data):
    """None requests the full document picker. Other views use only their supporting originals."""
    import case_catalog
    if data.get("downstreamOf") and data.get("omitPicker")!="1":
        return None
    refs={r[0] for r in db.execute("""
            SELECT fileId FROM recon_rows WHERE project=:p UNION SELECT fileId FROM recon_allocations WHERE project=:p
            UNION SELECT file FROM ai_drafts WHERE project=:p AND adopted IS NOT NULL AND kind='flow'
            UNION SELECT fileId FROM discovery_versions WHERE project=:p AND state='ready' AND format=:format
                AND (json_array_length(payload,'$.products')>0 OR json_array_length(payload,'$.facts')>0)
            UNION SELECT fileId FROM discovery_enrichment WHERE project=:p
            """,{"p":pid,"format":asset_discovery.FORMAT})}
    for (basis,) in db.execute("SELECT basis FROM recon_allocations WHERE project=?",(pid,)):
        refs.update(fid for fid,tag in json.loads(basis))
    refs.add(data.get("fileId"))
    refs.add(case_catalog.statement_id(db,pid))
    refs.discard(None)
    return refs


def readable_catalog(db,pid,actor,cloud,catalog,data=None):
    """A directory listing alone does not grant read access to its children."""
    from server import ApiError
    refs=required_files(db,pid,data or {})
    if refs is not None:
        catalog={fid:meta for fid,meta in catalog.items() if fid in refs}
    permitted=[(fid,meta) for fid,meta in catalog.items() if rec.managed_space.can_reference(db,actor,pid,fid)]
    def check(pair):
        fid,meta=pair
        try:
            current = cloud.check_listed(meta) if hasattr(cloud,"check_listed") else cloud.check_read(fid)
        except (ApiError,biz.BusinessError) as exc:
            if exc.status in (403,404,409):
                return None
            raise
        if same_version(meta["etag"],current["etag"]):
            return fid,meta
        return None
    if len(permitted)<2 or not hasattr(cloud,"check_listed"):
        return dict(item for item in map(check,permitted) if item)
    # Every production check opens its own HTTP connection; SQLite ACL reads stay on the request thread.
    with ThreadPoolExecutor(max_workers=min(4,len(permitted))) as pool:
        return dict(item for item in pool.map(check,permitted) if item)


def report_sources(db,actor,pid,source):
    try:
        filters=json.loads(source)
    except (ValueError,TypeError):
        raise biz.BusinessError(400,"资金路径参数无效") from None
    if (not isinstance(filters,dict) or not filters.get("edgeId") or not filters.get("currency")
        or set(filters)-{"book","productId","observer","currency","start","end","topicId","edgeId"}
        or any(not isinstance(v,str) for v in filters.values())):
        raise biz.BusinessError(400,"请选择要核对的资金路径")
    rec._scope(db,actor["id"],pid)
    cloud,catalog=rec._catalog(db,pid,filters)
    catalog=readable_catalog(db,pid,actor,cloud,catalog)
    with biz._transaction(db):
        actor=rec._scope(db,actor["id"],pid)
        files=rec._permitted_files(db,pid,actor,catalog)
        snap=page(db,actor,pid,filters,files,*rec._book(db,pid,files),all_details=True)
        path=next((e for e in snap["edges"] if e["id"]==filters["edgeId"]),None)
        if not path or not snap["transactions"]:
            raise biz.BusinessError(409,"选定资金路径的凭证或归因已经变化")
        findings=[]
        for tx in snap["transactions"]:
            text=f'{tx["date"]} {tx["payer"]} → {tx["payee"]}，{tx["currency"]} {tx["amount"]}'
            if tx["depth"]:
                text+=f'（下游交易 {tx["bankAmount"]}，本范围归因 {tx["amount"]}）'
            findings.append(dict(text=text,refs=tx["evidence"],status="已核" if tx["evidence"] else "台账登记"))
        value={k:path[k] for k in ("payer","payee","amount","currency","count","direction","depth")}
        result=dict(title="资金流向 · "+value["payer"]+" → "+value["payee"],findings=findings,gaps=[],flow=value)
        result["revision"]=_id([result,[(tx["id"],tx["amount"],tx["bankAmount"]) for tx in snap["transactions"]]])
        return result
