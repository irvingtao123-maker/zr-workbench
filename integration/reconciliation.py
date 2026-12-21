"""Versioned source rows, economic transactions and scoped reconciliation for investigation topics."""
import csv
import hashlib
import io
import json
import posixpath
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import business as biz
import managed_space
from managed_workflow import project_cloud

KINDS = {"income":"实收", "expense":"实付", "internal":"内部调拨",
         "refund-in":"收到退款", "refund-out":"退回款项", "contract":"合同约定", "claim":"待核余额"}
FIELDS = ("date", "payer", "payee", "amount", "currency", "reference", "direction", "credit", "debit")
SCALES = {"CNY":2,"HKD":2,"USD":2,"EUR":2,"GBP":2,"JPY":0,"SGD":2,"AUD":2,"CAD":2,"CHF":2,"KRW":0,"KWD":3}
MAX_ROWS = 10000

def init(db):
    statements = [
        """CREATE TABLE IF NOT EXISTS recon_transactions(
            id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), master TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1)""",
        """CREATE TABLE IF NOT EXISTS recon_rows(
            id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), fileId TEXT NOT NULL,
            etag TEXT NOT NULL, location TEXT NOT NULL, quote TEXT NOT NULL, observer TEXT NOT NULL,
            date TEXT NOT NULL, payer TEXT NOT NULL, payee TEXT NOT NULL, currency TEXT NOT NULL, minor INTEGER NOT NULL,
            direction TEXT NOT NULL, reference TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
            transactionId TEXT REFERENCES recon_transactions(id), version INTEGER NOT NULL DEFAULT 1,
            UNIQUE(project,fileId,etag,location))""",
        "CREATE INDEX IF NOT EXISTS recon_row_tx ON recon_rows(project,transactionId)",
        """CREATE TABLE IF NOT EXISTS recon_topics(id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id),
            name TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS recon_members(topic TEXT REFERENCES recon_topics(id),
            tx TEXT REFERENCES recon_transactions(id), PRIMARY KEY(topic,tx))""",
        """CREATE TABLE IF NOT EXISTS recon_periods(id TEXT PRIMARY KEY,project TEXT NOT NULL REFERENCES biz_projects(id),
            observer TEXT NOT NULL, account TEXT NOT NULL,currency TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,
            opening INTEGER,closing INTEGER,fileId TEXT NOT NULL,etag TEXT NOT NULL,location TEXT NOT NULL,
            missing TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1,UNIQUE(project,fileId,etag,location,observer,account,currency,start,end))""",
        """CREATE TABLE IF NOT EXISTS recon_requests(project TEXT,actor TEXT,request TEXT,fingerprint TEXT,
            result TEXT,PRIMARY KEY(project,actor,request))"""
    ]
    for sql in statements:
        db.execute(sql)
    import fund_flows
    fund_flows.init(db)

def _s(d,k,n=160,required=True):
    return biz._string(d.get(k,""), k, n, required)

def _iso(s):
    try:
        return date.fromisoformat(s).isoformat()
    except (ValueError,TypeError):
        raise biz.BusinessError(400,"日期须为完整年月日") from None

def _money(s, currency, signed=False):
    scale=SCALES[currency]
    pattern=r"-?\d{1,14}" if signed else r"\d{1,14}"
    if scale:
        pattern += r"(?:\.\d{1,"+str(scale)+"})?"
    if not isinstance(s,str) or not re.fullmatch(pattern,s.strip()):
        raise biz.BusinessError(400,"金额或币种精度不正确")
    value=int(Decimal(s.strip())*10**scale)
    if not signed and value<=0:
        raise biz.BusinessError(400,"交易金额须大于零，冲正请按实际反向收付登记")
    return value

def _fmt(minor,currency):
    return format(Decimal(minor).scaleb(-SCALES[currency]),f".{SCALES[currency]}f")

def _scope(db,uid,pid,write=False):
    actor=biz._active(biz._user(db,uid))
    biz._project(db,actor,pid,write)
    if actor["role"]=="client":
        raise biz.BusinessError(403,"资金核对仅向项目办理团队开放")
    return actor

def _catalog(db,pid,flow=None):
    import case_catalog
    cloud=project_cloud(db,pid,None)
    if cloud is None:
        raise biz.BusinessError(409,"未绑定项目资料目录")
    allowed=case_catalog.scope_files(db,pid)
    if flow is not None and allowed is not None and isinstance(cloud,managed_space.ProjectSpace):
        from fund_flows import required_files
        refs=required_files(db,pid,flow)
        if refs is not None:
            files=case_catalog.find_current_files(db,pid,cloud,allowed&refs)
            return cloud,{f["id"]:f for f in files}
    return cloud,{f["id"]:f for f in cloud.list_files() if allowed is None or f["id"] in allowed}

def _permitted_files(db,pid,actor,catalog):
    return {fid:managed_space.display_metadata(db,pid,fid,f) for fid,f in catalog.items()
            if managed_space.can_reference(db,actor,pid,fid)}

def _fresh(files,row):
    return row["fileId"] in files and files[row["fileId"]]["etag"]==row["etag"]

def _ref(row,files):
    return {k:row[k] for k in ("fileId","etag","location","quote")} | {"name":files[row["fileId"]]["name"]}

def _values(d):
    cur=biz._choice(_s(d,"currency").upper(),SCALES,"币种")
    kind=_s(d,"direction")
    kind=next((k for k,label in KINDS.items() if kind==label),kind)
    cash=kind not in ("contract","claim")
    occurred=_s(d,"date",20,cash)
    return (_s(d,"observer"),_iso(occurred) if occurred else "",_s(d,"payer",160,cash),_s(d,"payee",160,cash),cur,
            _money(_s(d,"amount"),cur),biz._choice(kind,KINDS,"金额口径"),_s(d,"reference",160,False))

def _insert(db,pid,fid,tag,row):
    where=_s(row,"location",240)
    quote=_s(row,"quote",1500)
    vals=(quote,*_values(row))
    old=db.execute("""SELECT id,quote,observer,date,payer,payee,currency,minor,direction,reference FROM recon_rows
        WHERE project=? AND fileId=? AND etag=? AND location=?""",(pid,fid,tag,where)).fetchone()
    if old:
        if tuple(old)[1:]!=vals:
            raise biz.BusinessError(409,"该原件位置已有不同记录，请核对原行或为不同记录指定精确位置")
        return old["id"]
    rid=str(uuid4())
    db.execute("""INSERT INTO recon_rows(id,project,fileId,etag,location,quote,observer,date,payer,payee,currency,
        minor,direction,reference) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(rid,pid,fid,tag,where,*vals))
    return rid

def _table(name,body,sheet):
    from analysis import _decode,_xml,AnalysisError
    suffix=Path(name).suffix.lower()
    if suffix==".csv":
        stream=csv.reader(io.StringIO(_decode(body)))
        try:
            data=[]
            for row in stream:
                if any(row):
                    data.append((f"CSV 第 {stream.line_num} 行",row))
                if len(data)>MAX_ROWS+1 or len(row)>200:
                    raise biz.BusinessError(413,"明细超过 10000 行或 200 列，请分表")
        except csv.Error:
            raise biz.BusinessError(422,"CSV 格式错误") from None
        sheets=[]
    elif suffix==".xlsx":
        try:
            with ZipFile(io.BytesIO(body)) as z:
                info=z.infolist()
                if len(info)>1500 or sum(i.file_size for i in info)>24*1024*1024 or any(i.file_size>8*1024*1024 for i in info):
                    raise biz.BusinessError(413,"工作簿过大，请分表")
                book=_xml(z,"xl/workbook.xml")
                tabs=book.findall(".//{*}sheet")
                sheets=[t.get("name") for t in tabs]
                target=next((t for t in tabs if t.get("name")==sheet),None) if sheet else next(iter(tabs),None)
                if target is None:
                    raise biz.BusinessError(400,"没有该工作表")
                sheet=target.get("name")
                rel=next(v for k,v in target.attrib.items() if k.endswith("}id"))
                nodes=_xml(z,"xl/_rels/workbook.xml.rels")
                ref=next(r.get("Target") for r in nodes if r.get("Id")==rel and r.get("TargetMode")!="External")
                path=posixpath.normpath(posixpath.join("xl",ref)).lstrip("/")
                if not path.startswith("xl/worksheets/"):
                    raise biz.BusinessError(400,"请选择普通工作表")
                strings=[]
                if "xl/sharedStrings.xml" in z.namelist():
                    strings=["".join(t.text or "" for t in el.iterfind(".//{*}t")) for el in _xml(z,"xl/sharedStrings.xml").findall("{*}si")]
                data=[]
                previous_row=0
                for row in _xml(z,path).findall(".//{*}sheetData/{*}row"):
                    number=int(row.get("r",previous_row+1))
                    if not previous_row<number<=1048576:
                        raise biz.BusinessError(422,"工作表存在重复或无效行号")
                    previous_row=number
                    line=[]
                    for cell in row.findall("{*}c"):
                        col=len(line)+1
                        if cell.get("r"):
                            coordinate=re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})",cell.get("r"))
                            if not coordinate or int(coordinate[2])!=number:
                                raise biz.BusinessError(422,"工作表存在无效的单元格位置")
                            col=0
                            for ch in coordinate[1]:
                                col=26*col+ord(ch)-64
                            if col<=len(line):
                                raise biz.BusinessError(422,"工作表存在重复或乱序的单元格")
                        if not 1<=col<=200:
                            raise biz.BusinessError(413,"列数超过 200，请分表")
                        while len(line)<col: line.append("")
                        value=cell.findtext("{*}v","")
                        if cell.get("t")=="s": value=strings[int(value)]
                        if cell.get("t")=="inlineStr": value="".join(t.text or "" for t in cell.iterfind(".//{*}t"))
                        line[col-1]=value
                    if any(line):
                        data.append((f"{sheet}!A{number}",line))
        except (BadZipFile,KeyError,StopIteration,IndexError,ValueError,AttributeError,AnalysisError) as exc:
            raise biz.BusinessError(422,"无法读取银行工作表，请检查原件或导出 CSV") from exc
    else:
        raise biz.BusinessError(415,"表格映射支持 CSV 或 XLSX，其他凭证可手工登记")
    if len(data)<2 or len(data)>MAX_ROWS+1 or max(len(r) for _,r in data)>200:
        raise biz.BusinessError(413,"请选择含表头和 1 至 10000 笔明细、至多 200 列的工作表")
    return sheets,data[0][1],data[1:]

def bank_columns(headers):
    # Each proposed mapping must name one unambiguous column.
    aliases = {
        "date": ("日期", "交易日期", "记账日期"), "payer": ("付款账户", "付款方", "付款人", "转出账户"),
        "payee": ("收款账户", "收款方", "收款人", "转入账户"), "amount": ("金额", "交易金额", "发生额"),
        "reference": ("流水号", "交易流水号", "银行流水号", "交易编号"), "direction": ("收付口径", "收付方向", "收支类型"),
        "currency": ("币种", "货币"), "credit": ("流入", "流入金额"), "debit": ("流出", "流出金额"),
    }
    proposed = {}
    for field, labels in aliases.items():
        indexes = [i for i, label in enumerate(headers) if label.strip() in (*labels, field)]
        if len(indexes) == 1:
            proposed[field] = indexes[0]
    return proposed


def _mapped(data,headers,rows):
    mapping=data.get("mapping")
    if not isinstance(mapping,dict) or set(mapping)-set(FIELDS):
        raise biz.BusinessError(400,"请确认表头映射")
    for field,i in mapping.items():
        if type(i) is not int or not 0<=i<len(headers): raise biz.BusinessError(400,"映射列无效")
    split=("credit" in mapping or "debit" in mapping)
    if split and (not {"credit","debit"}<=mapping.keys() or "amount" in mapping or "direction" in mapping):
        raise biz.BusinessError(400,"分别映射流入和流出列时，请清空单列金额、收付口径映射")
    if len(set(mapping.values()))!=len(mapping):
        raise biz.BusinessError(400,"一个表头只能对应一个字段")
    if not all(k in mapping for k in ("date","payer","payee")) or not (split or "amount" in mapping):
        raise biz.BusinessError(400,"请映射日期、付款方、收款方，以及金额或一组流入和流出列")
    for loc,values in rows:
        d={k:(values[i] if i<len(values) else "") for k,i in mapping.items()}
        d.setdefault("currency",data.get("currency","CNY"))
        d.setdefault("direction",data.get("direction",""))
        if split:
            entries=[(kind,value.strip()) for kind,value in (("income",d["credit"]),("expense",d["debit"]))
                     if value.strip() and not re.fullmatch(r"0+(?:\.0+)?",value.strip())]
            if len(entries)!=1:
                raise biz.BusinessError(422,f"{loc}：流入与流出须有且仅有一笔非零金额")
            d["direction"],d["amount"]=entries[0]
        money=d["amount"].strip()
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?",money):
            d["amount"]=money.replace(",","")
        # Numeric date cells have no visible ISO value in the source XML. Convert only when the
        # reviewer has explicitly chosen the workbook's date system.
        if re.fullmatch(r"\d{1,6}",d["date"]) and data.get("dateSystem") in ("1900","1904"):
            serial=int(d["date"])
            if data["dateSystem"]=="1900" and serial==60:
                raise biz.BusinessError(422,f"{loc}：Excel 日期 1900-02-29 不存在")
            epoch=date(1904,1,1) if data["dateSystem"]=="1904" else date(1899,12,30 if serial>60 else 31)
            d["date"]=(epoch+timedelta(days=serial)).isoformat()
        d["observer"]=data.get("observer","")
        d["location"]=loc
        d["quote"]=" | ".join(values)[:1500]
        try:
            _values(d)
        except biz.BusinessError as e:
            raise biz.BusinessError(422,f"{loc}：{e}") from None
        yield d

def _current_rows(db,pid,files):
    allrows=db.execute("SELECT * FROM recon_rows WHERE project=? ORDER BY date DESC,id",(pid,))
    present={}
    hidden_groups=set()
    for r in allrows:
        if r["fileId"] in files:
            present[r["id"]]=dict(r)
        else:
            hidden_groups.add(r["transactionId"])
    return {k:r for k,r in present.items() if not r["transactionId"] or r["transactionId"] not in hidden_groups}

def _ids(data,key,max_count):
    ids=data.get(key)
    if not isinstance(ids,list) or not 1<=len(ids)<=max_count or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):
        raise biz.BusinessError(400,"选择记录无效")
    return ids

def _decision(db,pid,data,rows,files):
    action=data["action"]
    ids=_ids(data,"ids",100)
    selected=[rows.get(k) for k in ids]
    if any(r is None for r in selected): raise biz.BusinessError(404,"记录不可访问")
    versions=data.get("versions")
    if not isinstance(versions,dict) or any(type(versions.get(r["id"])) is not int or versions[r["id"]]!=r["version"] for r in selected):
        raise biz.BusinessError(409,"核验状态已变化，请刷新")
    groups={r["transactionId"] for r in selected if r["transactionId"]}
    group_rows=[r for r in rows.values() if r["transactionId"] in groups]
    if action=="undo":
        if len(groups)!=1 or len(selected)!=1: raise biz.BusinessError(409,"请选择一笔已核交易")
        tx=next(iter(groups))
        db.execute("UPDATE recon_transactions SET active=0,version=version+1 WHERE id=? AND project=?",(tx,pid))
        db.execute("UPDATE recon_rows SET state='pending',transactionId=NULL,version=version+1 WHERE transactionId=?",(tx,))
        return {"id":tx}
    if any(not _fresh(files,r) for r in selected+group_rows):
        raise biz.BusinessError(409,"请先核对新版原件")
    if action=="hold":
        if groups: raise biz.BusinessError(409,"先解除已核匹配")
        for k in ids:
            db.execute("UPDATE recon_rows SET state='hold',version=version+1 WHERE id=?",(k,))
        return {"id":ids[0]}
    if len(groups)>1 or (action=="independent" and (len(ids)!=1 or groups)):
        raise biz.BusinessError(409,"已有核验记录，请先解除或选择待核行")
    if action=="match" and (len(ids)<2 or all(r["transactionId"] for r in selected)):
        raise biz.BusinessError(400,"请选择待核凭证与另一份依据")
    primary=selected[0]
    if action=="independent" and primary["reference"] and db.execute("""SELECT 1 FROM recon_rows
            WHERE project=? AND observer=? AND reference=? AND payer=? AND payee=? AND currency=? AND minor=?
            AND date=? AND direction=? AND transactionId IS NOT NULL LIMIT 1""",
            (pid,*(primary[k] for k in ("observer","reference","payer","payee","currency","minor","date","direction")))).fetchone():
        raise biz.BusinessError(409,"此流水已登记。核对相同流水号的凭证后可确认同笔。")
    for r in selected+group_rows:
        if any(primary[k]!=r[k] for k in ("currency","minor","payer","payee","direction","observer")):
            raise biz.BusinessError(409,"账户、币种、方向或金额冲突，不能认作同笔")
    if groups:
        tx=next(iter(groups))
        db.execute("UPDATE recon_transactions SET version=version+1 WHERE id=?",(tx,))
    else:
        tx=str(uuid4())
        db.execute("INSERT INTO recon_transactions(id,project,master) VALUES(?,?,?)",(tx,pid,primary["id"]))
    for rid in set(ids)|{r["id"] for r in group_rows}:
        db.execute("UPDATE recon_rows SET state='verified',transactionId=?,version=version+1 WHERE id=?",(tx,rid))
    return {"id":tx}

def _book(db,pid,files):
    rows=_current_rows(db,pid,files)
    groups=defaultdict(list)
    for r in rows.values():
        if r["transactionId"]: groups[r["transactionId"]].append(r)
    verified={}
    for item in db.execute("SELECT * FROM recon_transactions WHERE project=? AND active=1",(pid,)):
        anchor=rows.get(item["master"])
        sources=groups.get(item["id"],[])
        if not anchor or not all(_fresh(files,r) for r in sources): continue
        transaction={k:anchor[k] for k in ("observer","date","payer","payee","currency","minor","direction","reference")}
        transaction.update(id=item["id"],master=anchor["id"],version=anchor["version"],transactionVersion=item["version"],
                           amount=_fmt(anchor["minor"],anchor["currency"]),evidence=[_ref(r,files) for r in sources])
        verified[item["id"]]=transaction
    topics={}
    for r in db.execute("""SELECT t.id,t.name,m.tx FROM recon_topics t JOIN recon_members m ON m.topic=t.id
        WHERE t.project=? ORDER BY t.name,m.tx""",(pid,)):
        topics.setdefault(r["id"],{"id":r["id"],"name":r["name"],"members":[]})["members"].append(r["tx"])
    # A topic name is also derived from its materials. Hide it if any member can no longer be verified.
    topics={k:t for k,t in topics.items() if all(i in verified for i in t["members"])}
    return rows,verified,topics

def _aggregate(transactions):
    totals=defaultdict(lambda:dict.fromkeys(KINDS,0))
    edges=defaultdict(int)
    for tx in transactions:
        c,d=tx["currency"],tx["direction"]
        totals[c][d]+=tx["minor"]
        if d not in ("contract","claim"):
            edges[(c,d,tx["payer"],tx["payee"])]+=tx["minor"]
    return ([{"currency":c,**{d:_fmt(amount,c) for d,amount in vals.items()}} for c,vals in sorted(totals.items())],
            [{"currency":c,"direction":d,"payer":p,"payee":q,"amount":_fmt(amount,c)}
             for (c,d,p,q),amount in sorted(edges.items(),key=lambda v:-v[1])])

def _topic(topics,topic):
    t=topics.get(topic)
    if not t: raise biz.BusinessError(404,"专题不存在或其依据需重新核验")
    return t

def topic_snapshot(db,user,project_id,topic_id):
    actor=biz._active(biz.session(db,user))
    _scope(db,actor["id"],project_id)
    _,catalog=_catalog(db,project_id)
    with biz._transaction(db):
        actor=_scope(db,actor["id"],project_id)
        files=_permitted_files(db,project_id,actor,catalog)
        _,verified,topics=_book(db,project_id,files)
        topic=_topic(topics,topic_id)
        transactions=[verified[i] for i in topic["members"]]
        totals,_=_aggregate(transactions)
        return {"topic":{"id":topic_id,"name":topic["name"]},"transactions":transactions,"totals":totals}

def report_sources(db,actor,project,topic_id):
    snap=topic_snapshot(db,actor,project,topic_id)
    sig=hashlib.sha256(json.dumps(snap,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    findings=[{"text":f'{tx["date"]} {tx["payer"]} → {tx["payee"]}，{tx["observer"]}口径：{KINDS[tx["direction"]]} {tx["currency"]} {tx["amount"]}',
               "refs":tx["evidence"],"status":"已核"} for tx in snap["transactions"]]
    return {"title":snap["topic"]["name"],"findings":findings,"gaps":[],"revision":sig,"totals":snap["totals"]}

def _period_views(db,pid,files,txs,rows):
    records=[dict(r) for r in db.execute("SELECT * FROM recon_periods WHERE project=? ORDER BY start DESC",(pid,))
             if _fresh(files,r)]
    result=[]
    for p in records:
        account=p["account"]
        inc=out=0
        for tx in txs:
            if tx["direction"] in ("contract","claim") or tx["observer"]!=p["observer"] or tx["currency"]!=p["currency"] or not p["start"]<=tx["date"]<=p["end"]:
                continue
            if tx["payee"]==account: inc+=tx["minor"]
            if tx["payer"]==account: out+=tx["minor"]
        expected=None if p["opening"] is None else p["opening"]+inc-out
        delta=None if expected is None or p["closing"] is None else expected-p["closing"]
        overlaps=any(q["id"]!=p["id"] and (q["observer"],q["account"],q["currency"])==(p["observer"],account,p["currency"])
                     and q["start"]<=p["end"] and p["start"]<=q["end"] for q in records)
        pending=any(r["direction"] not in ("contract","claim") and r["observer"]==p["observer"] and
                    r["currency"]==p["currency"] and account in (r["payer"],r["payee"]) and
                    p["start"]<=r["date"]<=p["end"] and
                    (not r["transactionId"] or not _fresh(files,r)) for r in rows)
        status="资料不全" if delta is None or p["missing"] else "账期重叠" if overlaps else "有差额" if delta else "存在待核凭证" if pending else "已对平"
        p.update(income=inc,expense=out,expected=expected,delta=delta,status=status,overlap=overlaps,pending=pending)
        for k in ("opening","closing","income","expense","expected","delta"):
            p[k]=_fmt(p[k],p["currency"]) if p[k] is not None else None
        result.append(p)
    return result

def _offset(data,k):
    try: return max(0,min(int(data.get(k,0)),100000000))
    except (TypeError,ValueError): raise biz.BusinessError(400,"分页参数无效") from None

def _page(data,pid,db,files,rows,verified,topics):
    pool=list(verified.values())
    tid=data.get("topicId")
    if tid:
        pool=[verified[i] for i in _topic(topics,tid)["members"]]
    transaction_id=data.get("transactionId")
    if transaction_id:
        pool=[t for t in pool if t["id"]==transaction_id]
        if not pool: raise biz.BusinessError(404,"这笔已核流水当前不可见")
    observers=sorted({r["observer"] for r in rows.values()})
    # One observation perimeter per total: two teams may have recorded opposing views of the same transfer.
    observer=data.get("observer") or (pool[0]["observer"] if (tid or transaction_id) and pool else next(iter(observers),""))
    pool=[t for t in pool if t["observer"]==observer]
    allowed=("currency","direction")
    for k in allowed:
        if data.get(k): pool=[t for t in pool if t[k]==data[k]]
    for k in ("start","end"):
        if data.get(k):
            day=_iso(data[k]); pool=[t for t in pool if (t["date"]>=day if k=="start" else t["date"]<=day)]
    for k in ("payer","payee"):
        if data.get(k): pool=[t for t in pool if t[k]==data[k]]
    totals,edges=_aggregate(pool)
    currencies={t["currency"] for t in totals}
    graph_currency=data.get("graphCurrency")
    if graph_currency not in currencies:
        graph_currency=totals[0]["currency"] if totals else ""
    edges=[edge for edge in edges if edge["currency"]==graph_currency]
    pool.sort(key=lambda t:(t["date"],t["id"]),reverse=True)
    candidates=[]
    focus=rows.get(data.get("compareId",""))
    if data.get("compareId") and not focus: raise biz.BusinessError(404,"待核行已不可见")
    for r in rows.values():
        if focus:
            if r["id"]==focus["id"]: continue
            if not ((r["minor"],r["currency"])==(focus["minor"],focus["currency"]) or (r["reference"] and r["reference"]==focus["reference"])): continue
        elif r["transactionId"] in verified: continue
        candidate=dict(r,amount=_fmt(r["minor"],r["currency"]),evidence=_ref(r,files),stale=not _fresh(files,r))
        candidates.append(candidate)
    offset=_offset(data,"offset"); candidate_offset=_offset(data,"candidateOffset")
    return {"totals":totals,"edges":edges[:100],"edgeCount":len(edges),"transactions":pool[offset:offset+50],
            "count":len(pool),"candidates":candidates[candidate_offset:candidate_offset+50],"candidateCount":len(candidates),
            "topics":[{"id":t["id"],"name":t["name"]} for t in topics.values()],
            "files":[{"id":f["id"],"name":f["name"],"etag":f["etag"]} for f in files.values()],
            "observer":observer,"observers":observers,
            "periods":_period_views(db,pid,files,verified.values(),rows.values())}

def dispatch(db,user,method,data):
    write=method=="POST"
    actor=biz._active(biz.session(db,user))
    uid=actor["id"]
    if data.get("expectedActorId")!=uid: raise biz.BusinessError(409,"账号已变化")
    pid=_s(data,"projectId")
    action=data.get("action","")
    _scope(db,uid,pid,write)
    is_flow=data.get("view") in ("flow","flows") or action in ("allocate","revoke-allocation","flow-gap-task")
    cloud,catalog=_catalog(db,pid,data if is_flow else None)
    if is_flow:
        import fund_flows
        catalog=fund_flows.readable_catalog(db,pid,actor,cloud,catalog,data)
    fid=tag=None
    tab=None
    if write and action in ("sample","import","manual","period","allocate"):
        fid=_s(data,"fileId",600); tag=_s(data,"etag",600)
        managed_space.require_reference(db,user,pid,fid)
        current=catalog.get(fid)
        if not current or current["etag"]!=tag: raise biz.BusinessError(409,"原件版本已变化")
        if action in ("sample","import"):
            if current.get("size",0)>8*1024*1024: raise biz.BusinessError(413,"请分拆表格后导入")
            with cloud.download(fid,tag) as response: body=response.read(8*1024*1024+1)
            if len(body)>8*1024*1024: raise biz.BusinessError(413,"表格超过导入上限")
            tab=_table(current["name"],body,data.get("sheet"))
        elif action!="allocate":
            if cloud.check_read(fid)["etag"]!=tag: raise biz.BusinessError(409,"原件版本已变化")
    with biz._transaction(db,write):
        actor=_scope(db,uid,pid,write)
        files=_permitted_files(db,pid,actor,catalog)
        if fid and fid not in files: raise biz.BusinessError(404,"资料不可见")
        if action=="sample" and write:
            sheets,headers,bodyrows=tab
            return {"sheets":sheets,"headers":headers,"mapping":bank_columns(headers),"samples":[v for _,v in bodyrows[:3]],"count":len(bodyrows)}
        if not write:
            if data.get("view") in ("flow","flows"):
                import fund_flows
                return fund_flows.page(db,actor,pid,data,files,*_book(db,pid,files))
            return _page(data,pid,db,files,*_book(db,pid,files))
        key=_s(data,"requestId",100)
        digest=hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        replay=db.execute("SELECT fingerprint,result FROM recon_requests WHERE project=? AND actor=? AND request=?",(pid,uid,key)).fetchone()
        if replay:
            if replay["fingerprint"]!=digest: raise biz.BusinessError(409,"请求编号重复使用")
            return json.loads(replay["result"])
        if action=="import":
            _,headers,bodyrows=tab
            if data.get("headers")!=headers: raise biz.BusinessError(409,"表头与预览不符")
            ids=[_insert(db,pid,fid,tag,d) for d in _mapped(data,headers,bodyrows)]
            result={"count":len(ids),"id":ids[0]}
        elif action=="manual":
            result={"id":_insert(db,pid,fid,tag,data)}
        elif action=="period":
            account=_s(data,"account"); observer=_s(data,"observer"); cur=biz._choice(data.get("currency"),SCALES,"币种")
            a,b=_iso(data.get("start")),_iso(data.get("end"))
            if a>b: raise biz.BusinessError(400,"起始日期晚于结束日期")
            amounts=[_money(data[k],cur,True) if data.get(k) not in (None,"") else None for k in ("opening","closing")]
            loc=_s(data,"location",240);missing=_s(data,"missing",400,False); key_values=(pid,fid,tag,loc,observer,account,cur,a,b)
            old=db.execute("""SELECT * FROM recon_periods WHERE project=? AND fileId=? AND etag=? AND location=? AND observer=? AND account=? AND currency=? AND start=? AND end=?""",key_values).fetchone()
            if old:
                biz._check_version(data,old["version"])
                db.execute("UPDATE recon_periods SET opening=?,closing=?,missing=?,version=version+1 WHERE id=?",(*amounts,missing,old["id"]))
                result={"id":old["id"]}
            else:
                tid=str(uuid4())
                db.execute("""INSERT INTO recon_periods(id,project,fileId,etag,location,observer,account,currency,start,end,opening,closing,missing)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",(tid,*key_values,*amounts,missing))
                result={"id":tid}
        elif action in ("allocate","revoke-allocation","flow-gap-task"):
            import fund_flows
            _,verified,_=_book(db,pid,files)
            result=fund_flows.write(db,user,actor,pid,data,files,verified)
        elif action in ("match","independent","undo","hold"):
            reason=_s(data,"reason",600)
            result=_decision(db,pid,data,_current_rows(db,pid,files),files)
        elif action=="topic":
            ids=_ids(data,"ids",10000);name=_s(data,"name")
            _,verified,_=_book(db,pid,files)
            if any(i not in verified for i in ids): raise biz.BusinessError(409,"专题只能选入可见的已核记录")
            if len({verified[i]["observer"] for i in ids})!=1:
                raise biz.BusinessError(400,"一个专题须使用同一观察主体")
            tid=str(uuid4())
            db.execute("INSERT INTO recon_topics VALUES(?,?,?)",(tid,pid,name))
            db.executemany("INSERT INTO recon_members VALUES(?,?)",((tid,i) for i in ids))
            result={"id":tid}
        else: raise biz.BusinessError(400,"未知核验操作")
        biz._audit(db,actor,"reconciliation."+action,pid,result["id"],data.get("reason","") if action in ("match","independent","undo","hold") else "")
        db.execute("INSERT INTO recon_requests VALUES(?,?,?,?,?)",(pid,uid,key,digest,json.dumps(result)))
        return result
