"""只投影当前可见的项目字段。原始候选与人工核对分开保存。"""
from collections import defaultdict
import json
import re
import unicodedata

import business


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS project_fact_reviews(
        project TEXT, fact TEXT, revision INTEGER, status TEXT NOT NULL, value TEXT NOT NULL,
        actor TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL, basis TEXT NOT NULL,
        PRIMARY KEY(project,fact,revision))""")


NAMES={
    "主体角色": ("受托人","融资方","融资主体","借款人","担保人","担保方","原告","被告","被执行人","申请执行人","权利人"),
    "合同用途": ("合同编号","合同用途","资金用途","贷款用途","约定投向","投资标的","投资项目"),
    "财产担保": ("资产名称","财产名称","资产类别","资产区域","所在地","抵押物","质押物","股权比例","持股企业","担保范围","权证编号","查封状态"),
    "诉讼执行": ("案号","执行案号","诉讼案号","执行法院","受理法院","案件状态","执行状态","执行标的"),
    "程序期限": ("开庭日期","提交日期","送达日期","受理日期","截止日期","补正期限","申报期限","复核日期","起算日期"),
    "意见争点": ("律师意见","争议焦点","争点","初步判断","法律意见","风险提示"),
}
LABELS={k:category for category,labels in NAMES.items() for k in labels}
FIELD=re.compile(r"(?:^|[ ；;，,。])("+ "|".join(sorted(LABELS,key=len,reverse=True)) +r")\s*[:：]\s*([^；;。\n]{1,400})")
AMOUNT=re.compile(r"(说明书金额|申报金额|实际递交金额|递交金额|管理人意见金额|管理人确认金额|最终确认金额|实际受偿|已受偿金额|合同金额|担保金额)\s*[:：为]?\s*")
SAME={"融资主体":"融资方","担保方":"担保人","争点":"争议焦点","实际递交金额":"递交金额","已受偿金额":"实际受偿"}
KINDS={"expense":"资金收付","income":"资金收付","movement":"资金收付","internal":"资金收付",
       "contract":"合同用途","valuation":"财产担保","disposal":"财产担保","due":"程序期限",
       "gap":"材料缺口","claim":"资金收付"}


def extract(seg, parse_date, money, parse_amount, currencies):
    rows=[]
    for loc,line in seg.items():
        # Preserve the exact wording, including exclusions. A scope is never a payment.
        scope=re.search(r"(?:^|[。；;\s])(?:本(?:信托计划|信托)的?)?(?:投资范围(?:包括|为|如下|是|[:：])|信托资金(?:主要|可)?(?:投资于|用于|运用于))",line)
        if scope and len(line.strip())<=1400:
            rows.append(dict(category="合同用途",label="投资范围",value=line.strip(),day="",unit="",
                             location=loc,quote=line.strip()))
        for match in FIELD.finditer(line):
            label,value=match.groups()
            category=LABELS[label]
            if category!="意见争点":
                value=re.split("[，,]",value,maxsplit=1)[0].strip()
            if not value:
                continue
            rows.append(dict(category=category,label=SAME.get(label,label),value=value,
                             day=parse_date(value) if category=="程序期限" else "",unit="",
                             location=loc,quote=line[max(0,match.start()-100):match.end()+100]))
        for match in AMOUNT.finditer(line):
            amount=money.match(line,match.end())
            if amount is None:
                continue
            label=SAME.get(match[1],match[1])
            value=parse_amount(amount["number"],{"万":10000,"亿":10**8,"":1}[amount["unit"]])
            if value:
                category={"合同金额":"合同用途","担保金额":"财产担保"}.get(label,"资金收付")
                rows.append(dict(category=category,label=label,value=value,
                                 day=parse_date(line),unit=currencies[amount["currency"] or amount["end"]],
                                 location=loc,quote=line[max(0,match.start()-100):amount.end()+100]))
    return rows


def _norm(text):
    return "".join(unicodedata.normalize("NFKC",text).split()).casefold()


def visible(db,project,docs,files,products,declared,facts,source,key):
    grouped={}
    conflicts=defaultdict(set)

    def add(category,label,value,day,unit,product,sources,anchor="",status="candidate",business_id=""):
        if not value or not sources:
            return
        # 未有唯一归属时只在同一来源内比对。不同交易、法律程序分别保留。
        group=(product or sources[0]["fileId"],category,label,unit,day,anchor)
        ident=key(project,group,_norm(value))
        row=grouped.setdefault(ident,dict(category=category,label=label,original=value,value=value,
                               day=day,unit=unit,productId=product,sources=[],status=status,
                               businessId=business_id,history=[],revision=0,conflict=False))
        row["sources"].extend(sources)
        if label in ("说明书金额","申报金额","递交金额","管理人意见金额","管理人确认金额","最终确认金额","实际受偿","合同金额","担保金额"):
            conflicts[group].add(ident)

    for pid,p in products.items():
        add("产品期次","信托产品"," · ".join(filter(None,(p["name"],p["term"]))),"","",pid,p["sources"])
    for fid,doc in docs.items():
        ids=declared.get(fid,set())
        pid=next(iter(ids)) if len(ids)==1 else ""
        if pid and products[pid]["ambiguous"]:
            pid=""
        fields=doc.get("fields",[])
        contracts={_norm(f["value"]) for f in fields if f["label"]=="合同编号"}
        contract=next(iter(contracts)) if len(contracts)==1 else ""
        for field in fields:
            add(field["category"],field["label"],field["value"],field["day"],field["unit"],pid,
                [source(files[fid],field)],contract)
    for f in facts:
        if f["kind"] not in KINDS:
            continue
        add(KINDS[f["kind"]],f["label"],f["amount"] or f["date"] or f["sources"][0]["quote"],
            f["date"],f["currency"],f["productId"],f["sources"],f["id"],f["status"],f["id"])
    for values in conflicts.values():
        if len(values)>1:
            for ident in values:
                grouped[ident]["conflict"]=True
    history=defaultdict(list)
    for fact,rev,status,value,actor,reason,at,basis in db.execute(
            "SELECT fact,revision,status,value,actor,reason,at,basis FROM project_fact_reviews WHERE project=? ORDER BY revision",
            (project,)):
        history[fact].append(dict(revision=rev,status=status,value=value,actor=actor,reason=reason,at=at,basis=basis))
    for ident,row in grouped.items():
        row["sources"]=list({(s["fileId"],s["etag"],s["location"],s["quote"]):s for s in row["sources"]}.values())
        basis=key(sorted((s["fileId"],s["etag"],s["location"],s["quote"]) for s in row["sources"]))
        row["id"]=key(ident,basis)
        decisions=history[ident]
        if decisions:
            row["revision"]=decisions[-1]["revision"]
            row["history"]=[{k:v for k,v in d.items() if k!="basis"} for d in decisions if d["basis"]==basis]
            if decisions[-1]["basis"]==basis:
                row.update(status=decisions[-1]["status"],value=decisions[-1]["value"])
            else:
                row["status"]="recheck"
        row["_key"]=ident
        row["_basis"]=basis
    return list(grouped.values())


def review(db,project,actor,fields,data):
    item=next((f for f in fields if f["id"]==data.get("fieldId")),None)
    if not item or item["revision"]!=data.get("revision"):
        raise business.BusinessError(409,"依据或复核版本已变化，请刷新")
    if item["businessId"]:
        raise business.BusinessError(409,"请在对应业务记录中核对")
    decision=data.get("decision")
    if decision not in ("confirmed","corrected","deferred","rejected","reset"):
        raise business.BusinessError(400,"复核操作无效")
    reason=business._string(data.get("reason"),"核对依据",500,True)
    value=item["original"]
    if decision=="corrected":
        value=business._string(data.get("value"),"更正值",400,True)
        if item["unit"] and not re.fullmatch(r"\d{1,16}(?:\.\d{1,2})?",value):
            raise business.BusinessError(400,"金额应按原币种填写，最多两位小数")
    if decision=="reset":
        decision="candidate"
    rev=item["revision"]+1
    db.execute("INSERT INTO project_fact_reviews VALUES(?,?,?,?,?,?,?,?,?)",
               (project,item["_key"],rev,decision,value,actor["id"],reason,business._now(),item["_basis"]))
    return dict(revision=rev,status=decision)
