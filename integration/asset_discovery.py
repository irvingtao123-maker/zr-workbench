"""Local, version-pinned discovery from a managed OpenCloud directory.

The connector selects the project directory. HTTP handlers select current readable files for
each actor. Product assignment and review status are resolved from that visible set on read.
A payment's source identity includes account, currency, date, amount and bank reference.
"""
from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
from uuid import uuid4

import analysis
import business
from server import ApiError
import discovery_pages
import project_facts


FORMAT = 3
MONEY = re.compile(r"(?<![\d.负−-])(?P<currency>人民币|美元|港元|CNY|RMB|USD|HKD)?\s*(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>[万亿]?)\s*(?P<end>美元|港元|元)(?!/)")
DAY = re.compile(r"(?<!\d)(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?")
HAN_DAY = re.compile(r"([〇○零一二三四五六七八九]{4})年([一二三四五六七八九十]{1,3})月([一二三四五六七八九十]{1,3})日")
HAN_DIGITS = dict(zip("〇○零一二三四五六七八九","000123456789"))
CASH = {"income":"实收", "expense":"实付", "internal":"内部调拨"}
CURRENCIES = {"人民币":"CNY", "元":"CNY", "RMB":"CNY", "CNY":"CNY", "USD":"USD", "美元":"USD", "HKD":"HKD", "港元":"HKD"}
CAP_BEFORE = re.compile(r"(?:上限|限额|最高(?:金额|额度)|(?:不(?:得|应)?超过|不得高于|不高于|最多))(?:暂定|设定|控制)?(?:为|是|在)?\s*[:：]?\s*$")
CAP_AFTER = re.compile(r"^\s*(?:为|作为)(?:投资|认购|出资|合同)?(?:金额|额度)?上限")
NEGATION = re.compile(r"尚未|未(?:曾|实际|能|收|付|到账|支付|确认)|拟(?:于|收|付|投资)|计划支付|预计|应付|约定支付")
LABEL = re.compile(r"(?:^|[。;；，,\s（(《])(?:信托产品(?:全称|名称)|信托计划(?:全称|名称)|产品(?:全称|名称))\s*[:：]\s*([^。；;\n，,()（）《》]{2,100})")
NAME = re.compile(r'[“《「"]([^“”《》「」"。：；，,\n]{2,80}?(?:集合资金信托计划|单一资金信托计划|资金信托计划|信托计划)(?:[（(]第?[^（）()]{1,12}期[)）])?)(?=[”》」"]|之[^。]{0,24}合同|信托合同)')
PHASE = re.compile(r'^[”》」"]?\s*[（(]?\s*(第?[一二三四五六七八九十百零〇\dA-Z]+期)(?:[）)]|[，。；]|$)')
TERM = r"([\w·－—\-（）() ]{1,90})"
ACCT = r"([A-Za-z0-9][-A-Za-z0-9*.＊-]{1,79})"
REF = re.compile(r"(?:银行流水号|交易流水号|流水号|交易编号|交易参考号)\s*[：:]\s*([\w-]{2,80})")
COLS = {"date":("交易日期","日期","记账日期","交易时间"), "subject":("付款账户","付款方","付款人","转出账户"),
        "target":("收款账户","收款方","收款人","转入账户"), "amount":("交易金额","金额","发生额"),
        "reference":("交易流水号","流水号","交易编号","银行流水号"), "currency":("币种","货币"),
        "kind":("收付口径","收付方向","借贷方向","收支类型"), "product":("产品名称","信托产品名称","信托计划名称")}
DIRECTION = {"实收":"income","收入":"income","流入":"income","实付":"expense","支出":"expense","流出":"expense","内部调拨":"internal"}
AMOUNT_KINDS = [
    ("claim","待核余额",r"待核(?:实)?余额|待确认余额"),
    ("valuation","账面价值",r"账面(?:价值|净值)"), ("valuation","评估值",r"评估(?:价(?:格)?|值|价值)|估值"),
    ("disposal","挂牌价",r"挂牌价(?:格)?"), ("disposal","起拍价",r"起拍价(?:格)?"), ("disposal","成交价",r"成交价(?:格)?|成交金额"),
    ("disposal","处置回款",r"处置回款|处置价款已收"), ("contract","合同拟投",r"约定(?:拟)?投|拟(?:向|投)|认购金额|约定投资"),
]
KIND_RX = [(kind,label,re.compile(expr)) for kind,label,expr in AMOUNT_KINDS]


def init(db):
    project_facts.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS product_alias_reviews(
        project TEXT, target TEXT, alias TEXT, basis TEXT, actor TEXT, reason TEXT, at TEXT,
        undoneBy TEXT, undoneAt TEXT, undoReason TEXT, id INTEGER PRIMARY KEY)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS product_current_alias
                  ON product_alias_reviews(project,alias) WHERE undoneAt IS NULL""")
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_versions (
        project TEXT NOT NULL, fileId TEXT NOT NULL, etag TEXT NOT NULL, format INTEGER NOT NULL,
        state TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '',
        retryAt REAL NOT NULL DEFAULT 0, token TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(project,fileId,etag,format))""")
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_decisions (
        project TEXT NOT NULL, factId TEXT NOT NULL, decision TEXT NOT NULL,
        actor TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(project,factId))""")
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_history (
        project TEXT NOT NULL, factId TEXT NOT NULL, decision TEXT NOT NULL, actor TEXT NOT NULL, at REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_enrichment (
        project TEXT NOT NULL, fileId TEXT NOT NULL, etag TEXT NOT NULL, model TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(project,fileId,etag,model))""")
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_attributions (
        project TEXT NOT NULL, binding TEXT NOT NULL, product TEXT NOT NULL, support TEXT NOT NULL,
        reason TEXT NOT NULL, actor TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(project,binding))""")


def _id(*parts):
    canonical = json.dumps(parts,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:40]


def _norm(value):
    return "".join(unicodedata.normalize("NFKC",value).split()).casefold()


def _date(value):
    m = DAY.search(value)
    try:
        if m:
            return date(*(int(v) for v in m.groups())).isoformat()
        han=HAN_DAY.search(value)
        if han:
            def ordinal(v):
                if "十" in v:
                    tens,ones=v.split("十")
                    return int(HAN_DIGITS[tens] if tens else 1)*10+int(HAN_DIGITS[ones] if ones else 0)
                return int(HAN_DIGITS[v])
            return date(int("".join(HAN_DIGITS[c] for c in han[1])),ordinal(han[2]),ordinal(han[3])).isoformat()
        return ""
    except (ValueError,KeyError):
        return ""


def _amount(value, factor=1):
    try:
        n = Decimal(value.replace(",","")) * factor
        if not n.is_finite() or n <= 0 or n >= 10**16 or n != n.quantize(Decimal(".01")):
            return ""
        return format(n, ".2f")
    except InvalidOperation:
        return ""


def _attr(text, label):
    vals={m[1].strip() for m in re.finditer(r"(?:"+label+r")\s*[:：]\s*"+TERM,text)}
    return vals.pop() if len(vals)==1 else ""


def _contract_basis(fact):
    """Classify the cited monetary expression; a product-wide limit gives no allocation to a target."""
    for source in fact["sources"]:
        quote=source["quote"]
        for match in MONEY.finditer(quote):
            currency=CURRENCIES.get(match["currency"] or match["end"])
            value=_amount(match["number"],{"万":10000,"亿":10**8,"":1}[match["unit"]])
            if value==fact["amount"] and currency==fact["currency"] and (
                    CAP_BEFORE.search(quote[:match.start()]) or CAP_AFTER.match(quote[match.end():])):
                return "ceiling"
    return "unknown"


def _asset_context(seg):
    """Document-wide ownership/date require one named object and an unqualified source line."""
    owners=[]
    objects=[]
    dates=[]
    for loc,line in seg.items():
        name=_attr(line,r"标的名称|资产名称|处置标的")
        if name:
            objects.append((name,loc,line))
        if re.search(r"待核|待确认|可能|拟认定|尚未确认|是否|不属于|并非",line):
            continue
        for owner,pattern in (("公司固有",r"(?:归属|权属|资产类别|资产性质)\s*[:：]\s*(?:公司|信托公司)(?:固有|自有)(?:资产|财产)|属于(?:该公司|本公司|公司|信托公司)(?:固有|自有)(?:资产|财产)"),
                              ("信托项下",r"(?:归属|权属|资产类别|资产性质)\s*[:：]\s*信托(?:项下资产|财产)")):
            if re.search(pattern,line):
                owners.append((owner,loc,line))
        if re.search(r"评估基准日|估值基准日",line) and _date(line):
            dates.append((_date(line),loc,line))
    def unique(rows):
        return rows[0] if len({r[0] for r in rows})==1 else ("","","")
    asset,owner,valuation=unique(objects),unique(owners),unique(dates)
    if len({r[0] for r in objects})>1:
        return ("","",""),("","",""),("","","")
    return asset,owner,valuation

SUPPLEMENTS = ("受托支付明细","银行流水","银行回单","付款凭证","签收记录","成交确认书","评估报告","权属证明")
REQUEST = re.compile(r"请(?:索取|提供|补)|须(?:补|提供)|待补|未附|缺少|尚无|无法提供|未取得|尚未|申请|资料清单")


def _fact(kind, label, loc, quote, **values):
    return dict(kind=kind,label=label,location=loc,quote=quote[:1400],**values)


def _grid(name, segments):
    sheets = defaultdict(lambda: defaultdict(dict))
    if name.lower().endswith(".csv"):
        for i,(loc,line) in enumerate(segments.items()):
            try:
                vals=next(csv.reader([line],strict=True))
            except csv.Error:
                continue
            sheets[""][i]={str(n):(loc,v.strip()) for n,v in enumerate(vals)}
    else:
        for loc,value in segments.items():
            match = re.fullmatch(r"(.+)!([A-Z]+)(\d+)",loc)
            if match:
                sheets[match[1]][int(match[3])][match[2]] = (loc,value.strip())
    for rows in sheets.values():
        fields={}
        for _,cells in sorted(rows.items()):
            mapped = {field:col for field,names in COLS.items() for col,(_,v) in cells.items() if v in names}
            if {"date","subject","target","amount"} <= mapped.keys():
                fields=mapped
                continue
            if not fields:
                continue
            vals={key:cells.get(col,("",""))[1] for key,col in fields.items()}
            amount=_amount(vals["amount"])
            when=_date(vals["date"])
            cur=CURRENCIES.get(vals.get("currency","").upper())
            if not amount or not when or not cur or not vals["subject"] or not vals["target"]:
                continue
            loc,quote=cells[fields["amount"]]
            kind=DIRECTION.get(vals.get("kind",""),"movement")
            yield _fact(kind,CASH.get(kind,"银行交易"),loc,quote,subject=vals["subject"],target=vals["target"],
                        date=when,amount=amount,currency=cur,reference=vals.get("reference",""),product=vals.get("product",""))


def extract(name,body,previous=None):
    return discovery_pages.read(name,body,previous or {},lambda seg:_extract(name,seg))


def _extract(name,seg):
    cells=name.lower().endswith((".xlsx",".xls",".csv"))
    result={"products":[],"accounts":[],"facts":[],"mentions":[],"supplements":[],"warnings":[]}
    result["fields"]=project_facts.extract(seg,_date,MONEY,_amount,CURRENCIES)
    facts=result["facts"]
    if cells:
        result["table"]=True
        facts.extend(_grid(name,seg))
        if facts:
            for label in SUPPLEMENTS:
                if label in name:
                    row=facts[0]
                    result["supplements"].append(dict(label=label,location=row["location"],quote=row["quote"]))
        # A per-row product cell locates each candidate. A multi-product spreadsheet has no document-wide owner.
        for f in facts:
            product=f.get("product")
            if product:
                loc=next((k for k,v in seg.items() if v==product),None)
                if loc:
                    result["products"].append(dict(name=product,location=loc,quote=product,issuer="",code="",term=""))
        return result
    full="\n".join(seg.values())
    issuer=_attr(full,r"受托人(?:全称|名称)?|受托机构(?:名称)?|管理人名称|受托管理人")
    code=_attr(full,r"产品(?:编号|代码)|信托登记编码")
    term=_attr(full,r"期次|产品期次")
    for loc,line in seg.items():
        for m in [*LABEL.finditer(line),*NAME.finditer(line)]:
            val=m[1].strip(" ”“《》")
            inline=re.search(r"[（(](第?[一二三四五六七八九十百零〇\dA-Z]+期)[）)]$",val)
            if inline:
                val=val[:inline.start()].rstrip()
            phase=PHASE.match(line[m.end():])
            own_term=inline[1] if inline else phase[1] if phase else term
            if val and not any(x["name"]==val and x["term"]==own_term for x in result["products"]):
                result["products"].append(dict(name=val,location=loc,quote=line[:1400],issuer=issuer,code=code,term=own_term))
    named=list({p["name"] for p in result["products"]})
    if len(named)>1:
        for p in result["products"]:
            p.update(issuer="",code="")
            if term and term not in p["quote"]:
                p["term"]=""
    for p in result["products"]:
        p["identitySources"]=[dict(location=loc,quote=line[:1400])
                for loc,line in seg.items() if loc!=p["location"] and
                ((p["issuer"] and p["issuer"] in line and re.search(r"受托|管理人名称",line)) or
                 (p["code"] and p["code"] in line and re.search(r"登记编码|产品(?:代码|编号)",line)) or
                 (p["term"] and p["term"] in line and "期次" in line))]
    doc_product=named[0] if len(result["products"])==1 else ""
    asset,owner,valuation_date=_asset_context(seg)
    parties=defaultdict(list)
    for loc,line in seg.items():
        for m in re.finditer(r"(融资方|担保方|被投资企业|抵押物|质押物)(?:的)?(统一社会信用代码|权证编号)\s*[：:]\s*([A-Za-z0-9-]{4,40})",line):
            role={"融资方":"融资","担保方":"担保","被投资企业":"股权"}.get(m[1],m[1])
            if (m[2]=="统一社会信用代码" and len(m[3])==18) or (m[2]=="权证编号" and role in ("抵押物","质押物")):
                parties[role].append((m[3].upper(),dict(location=loc,quote=line[:1400])))
    # Only explicit account ownership may assign another file to this product.
    for loc,line in seg.items():
        account=re.search(r"(?:项目账户|产品账户|信托账户)\s*[:：]\s*"+ACCT,line)
        if account and doc_product:
            result["accounts"].append(dict(owner=doc_product,account=account[1],location=loc,quote=line[:1400]))
    for i,(loc,line) in enumerate(seg.items()):
        # Limit contextual ownership to a title, never a mention in a list of transactions.
        if i < 10 and (i==0 or re.fullmatch(r"[^，。！？；：:]{2,90}(?:合同|说明|报告|确认书|明细|凭证|清册|通知)",line)):
            result["mentions"].append(dict(location=loc,quote=line[:240]))
        for label in SUPPLEMENTS:
            has_content=any(other_loc!=loc and not REQUEST.search(other_line)
                and (MONEY.search(other_line) or re.search(r"签收(?:日期|人)[：:]|权证编号[：:]|登记权利人[：:]",other_line))
                for other_loc,other_line in seg.items()) if i<10 and label in line else False
            if has_content and re.fullmatch(r"[^，。！？；：:]{0,45}"+label+r"(?:表|清单)?",line) and not REQUEST.search(line):
                result["supplements"].append(dict(label=label,location=loc,quote=line))
    for loc,line in seg.items():
        for part in re.split(r"[。；;]|[，,](?=\s*(?:成交价|起拍价|评估价|评估值|账面价值))",line):
            if not part.strip():
                continue
            local_product=next((n for n in named if n in part),"") if len(named)<=1 else ""
            for kind,label,pattern in KIND_RX:
                cue=pattern.search(part)
                if not cue:
                    continue
                amounts=list(MONEY.finditer(part))
                for m in amounts:
                    # A qualified amount must be adjacent to its label. Ambiguous multi-amount text stays unstructured.
                    if len(amounts)!=1:
                        continue
                    if re.search(r"[\d万亿]\s*(?:至|到|[-—~～])\s*(?:人民币)?\s*$",part[:m.start()]) or re.search(r"负\s*$",part[:m.start()]):
                        continue
                    if kind in ("valuation","disposal") and (NEGATION.search(part) or re.search(r"拟成交|未定|未经确认|可能|是否",part)):
                        continue
                    amount=_amount(m["number"],{"万":10000,"亿":10**8,"":1}[m["unit"]])
                    cur = CURRENCIES.get(m["currency"] or m["end"])
                    if not amount or not cur:
                        continue
                    target=re.search(r"(?:拟向|投向|投资于)\s*([\w·\-]{2,70}?)(?:投资|支付|划付|人民币|[，,。；;]|$)",part)
                    facts.append(_fact(kind,label,loc,line,product=local_product or doc_product,amount=amount,currency=cur,
                                       subject=asset[0] if kind in ("valuation","disposal") else "",
                                       ownership=owner[0] if kind in ("valuation","disposal") else "",
                                       context=[{"location":l,"quote":q} for _,l,q in
                                                ((owner,asset,valuation_date) if kind=="valuation" else
                                                 (owner,asset) if kind=="disposal" else ()) if l],
                                       target=target[1] if target else "",date=(valuation_date[0] or _date(part)) if kind=="valuation" else _date(part)))
                    break
            when=_date(part)
            is_deadline=bool(when and re.search(r"(?:前|之前|截止|截至|期限).{0,22}(?:补|提交|核对)|补.{0,15}(?:截止|期限)",part))
            needed=re.search(r"未附|缺少|尚缺|未取得|无法核实|用途待核|待补充|请索取",part)
            need_by_date=is_deadline and re.search(r"补票|补交|补齐|补充(?:提交|提供|材料)",part)
            if needed or need_by_date:
                gap_label="补交票据" if need_by_date and "补票" in part else "待补依据"
                facts.append(_fact("gap",gap_label,loc,line,product=local_product or doc_product,date=when if is_deadline else ""))
            if is_deadline:
                facts.append(_fact("due","办理期限",loc,line,product=local_product or doc_product,date=when))
            for role,expr in (("受托管理",r"受托人(?:名称)?|受托机构(?:名称)?|受托管理人"),("融资",r"融资方|融资主体"),("担保",r"担保方|担保人"),("受益权转让",r"受让人|受让方"),("约定投向",r"投资标的|投资项目|收款计划"),("抵押物",r"抵押物(?:名称)?"),("质押物",r"质押物(?:名称)?"),("股权",r"持股企业|被投资企业"),("财产",r"资产名称|处置标的")):
                entity=_attr(part,expr)
                if entity and (doc_product or role in ("抵押物","质押物","股权","财产")) and not (
                        role in ("财产","抵押物","质押物") and owner[0]=="公司固有"):
                    facts.append(_fact("relation",role,loc,line,product=doc_product,subject=doc_product,target=entity))
            if not re.search(r"尚未|未曾|未成交|未中止|拟|可能|预计|计划|待确认|若|如(?:果|未)",part):
                stage=next((label for label,pattern in (("已挂牌","已挂牌"),("已流拍","(?:已|本次)流拍"),
                            ("已中止",r"(?:已|本次|公告)中止(?:拍卖|挂牌)?|拍卖中止"),
                            ("公告拍卖","已发布.{0,12}拍卖公告"),("已成交","已成交|已签署成交确认书"))
                           if re.search(pattern,part)),None)
                if stage:
                    facts.append(_fact("disposal",stage,loc,line,subject=asset[0],ownership=owner[0],
                                 product=local_product or doc_product,date=when,
                                 context=[{"location":l,"quote":q} for _,l,q in (owner,asset) if l]))
    for role,items in parties.items():
        related=[f for f in facts if f["kind"]=="relation" and f["label"]==role]
        if len({f.get("target") for f in related})==1 and len({i[0] for i in items})==1:
            for f in related:
                f.update(reference=items[0][0],context=[items[0][1]])
    # Multi-line receipts must describe exactly one transaction and a single, definite paid amount.
    # Never combine evidence across pages or receipts.
    units=defaultdict(list)
    for loc,line in seg.items():
        unit=loc.split(" · ")[0] if name.lower().endswith(".pdf") else "document"
        units[unit].append((loc,line))
    for lines in units.values():
        text="\n".join(line for _,line in lines)
        references=REF.findall(text)
        payer=re.findall(r"付款(?:账户|账号|方)\s*[:：]\s*"+ACCT,text)
        payee=re.findall(r"收款(?:账户|账号|方)\s*[:：]\s*"+ACCT,text)
        dates={_date(v) for v in re.findall(r"(?:交易日期|付款日期|入账日期)\s*[:：]\s*([^。；\n]{1,22})",text)}
        paid=[(loc,line) for loc,line in lines if re.search(r"实际到账|实收金额|已收金额|实付金额|实际支付",line)]
        if len(references)!=1 or len(payer)!=1 or len(payee)!=1 or len(dates)!=1 or len(paid)!=1 or "" in dates:
            continue
        loc,line=paid[0]
        money=list(MONEY.finditer(line))
        if len(money)!=1 or NEGATION.search(line):
            continue
        m=money[0]
        amount=_amount(m["number"],{"万":10000,"亿":10**8,"":1}[m["unit"]])
        if amount:
            kind="expense" if re.search("实付|实际支付",line) else "income"
            facts.append(_fact(kind,CASH[kind],loc,line,date=next(iter(dates)),subject=payer[0],target=payee[0],
                               reference=references[0],currency=CURRENCIES[m["currency"] or m["end"]],amount=amount))
    return result


def _keys(project,meta):
    return project,meta["id"],meta["etag"],FORMAT


def sync(db, project, cloud, catalog=None, *, limit=8):
    """Claim bounded work and commit each version independently; interrupted leases expire."""
    rows=cloud.list_files() if catalog is None else (catalog.values() if isinstance(catalog,dict) else catalog)
    # 优先让新材料进入首轮。长扫描件按下次可重试时间排队，每轮只读尚未完成的页。
    # 快照仅用于调度。下方的原子租约、重新验权和版本验证仍是提交条件。
    now=time.time()
    versions={(fid,etag):(state,retry) for fid,etag,state,retry in db.execute(
        "SELECT fileId,etag,state,retryAt FROM discovery_versions WHERE project=? AND format=?",
        (project,FORMAT))}
    fresh,retries=[],[]
    for meta in rows:
        old=versions.get((meta["id"],meta["etag"]))
        if not old:
            fresh.append(meta)
        elif old[0] in ("processing","retry") and old[1]<=now:
            retries.append((old[1],meta))
    queue=[meta for _,meta in sorted(retries,key=lambda x:x[0])]
    # 给上轮中断的长卷保留一部分名额，避免连续上传时一直无法继续。
    cut=max(1,limit*3//4)
    done=0
    for meta in fresh[:cut]+queue+fresh[cut:]:
        if done>=limit:
            break
        keys=_keys(project,meta)
        token=uuid4().hex
        now=time.time()
        with business._transaction(db,True):
            claimed=db.execute("""INSERT INTO discovery_versions(project,fileId,etag,format,state,retryAt,token)
                VALUES(?,?,?,?,'processing',?,?) ON CONFLICT(project,fileId,etag,format)
                DO UPDATE SET state='processing',retryAt=excluded.retryAt,token=excluded.token
                WHERE discovery_versions.state IN ('processing','retry') AND discovery_versions.retryAt<=?""",
                (*keys,now+900,token,now)).rowcount
        if not claimed:
            continue
        state,err,retry,payload="ready","",0,{}
        try:
            bound=discovery_pages.size_limit(meta["name"])
            if meta.get("size",0)>bound:
                raise analysis.AnalysisError("原件超过本地取文上限，请拆分文件。",413)
            with cloud.download(meta["id"],meta["etag"]) as stream:
                body=stream.read(bound+1)
            previous=db.execute("""SELECT payload FROM discovery_versions
                WHERE project=? AND fileId=? AND etag=? AND format=?""",keys).fetchone()
            payload=extract(meta["name"],body,json.loads(previous[0]))
            if payload.get("coverage",{}).get("pending"):
                state,retry="retry",time.time()+2
            # The service account may lose access while OCR is running.
            if hasattr(type(cloud),"check_read"):
                # 查询目录中的原始标识。委托人和重名交件使用独立存储名，显示名不参与云盘寻址。
                current=cloud.check_read(meta["id"])
            elif hasattr(type(cloud),"check_listed"):
                current=cloud.check_listed(meta)
            else:
                current=next((f for f in cloud.list_files() if f["id"]==meta["id"]),None)
            if not current or current["etag"]!=meta["etag"]:
                raise ApiError(409,"已换版")
        except analysis.AnalysisError as exc:
            state,err="failed",str(exc)
        except (ApiError,business.BusinessError,OSError,TimeoutError) as exc:
            state,err,retry,payload="retry","原件暂不可读，稍后重试。",now+90,{}
        with business._transaction(db,True):
            from case_catalog import scope_files
            scope=scope_files(db,project)
            if scope is not None and meta["id"] not in scope:
                state,err,retry,payload="retry","原件已移出项目。",now+90,{}
            db.execute("""UPDATE discovery_versions SET state=?,payload=?,error=?,retryAt=?,token=''
                WHERE project=? AND fileId=? AND etag=? AND format=? AND token=?""",
                (state,json.dumps(payload,ensure_ascii=False),err,retry,*keys,token))
        done+=1
    return done


def set_enrichment(db,project,file_id,etag,model,result):
    """Store an already anchored and authorized supplement. Read-side grant is independently required."""
    with business._transaction(db,True):
        db.execute("""INSERT INTO discovery_enrichment(project,fileId,etag,model,payload) VALUES(?,?,?,?,?)
            ON CONFLICT(project,fileId,etag,model) DO UPDATE SET payload=excluded.payload""",
            (project,file_id,etag,model,json.dumps(result,ensure_ascii=False)))


def _source(f, line):
    source={"fileId":f["id"],"etag":f["etag"],"name":f["name"],"location":line["location"],"quote":line["quote"]}
    if f.get("displayPath"):
        source["path"]=f["displayPath"]
    return source


def _unique(seq):
    return list({(s["fileId"],s["etag"],s["location"],s["quote"]):s for s in seq}.values())


def _docs(db,project,files,allowed_models):
    docs={}
    listing=[]
    restricted=set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='intake_approved'").fetchone():
        restricted={tuple(r) for r in db.execute(
            "SELECT file,etag FROM intake_approved WHERE project=? AND review='masked'",(project,))}
    blocked=set()
    for fid,meta in files.items():
        row=db.execute("""SELECT state,payload,error FROM discovery_versions WHERE project=? AND fileId=? AND etag=?
                          AND format=?""",_keys(project,meta)).fetchone()
        status,data,err=row if row else ("pending","{}","")
        data=json.loads(data)
        record=dict(fileId=fid,etag=meta["etag"],name=meta["name"],status=status,error=err,
                    coverage=data.get("coverage"),warnings=data.get("warnings",[]))
        if meta.get("displayPath"):
            record["path"]=meta["displayPath"]
        listing.append(record)
        if (fid,meta["etag"]) in restricted or (data.get("coverage") or {}).get("restricted"):
            record.update(status="restricted",coverage={"restricted":True},warnings=[],error="")
            blocked.add(fid)
            continue
        if status=="ready":
            docs[fid]=data
        for model in (allowed_models or {}).get((fid,meta["etag"]),()):
            extra=db.execute("SELECT payload FROM discovery_enrichment WHERE project=? AND fileId=? AND etag=? AND model=?",
                             (project,fid,meta["etag"],model)).fetchone()
            if extra:
                d=docs.setdefault(fid,{})
                extra=json.loads(extra[0])
                for field in ("facts","products"):
                    d.setdefault(field,[]).extend(extra.get(field,[]))
    from case_catalog import add_product_sources
    add_product_sources(db, project, {k:v for k,v in files.items() if k not in blocked}, docs)
    return docs,listing


def _identity(p):
    return tuple(_norm(p.get(k,"")) for k in ("issuer","code","term"))


def _compatible(left,right):
    return all(not a or not b or a==b for a,b in zip(left,right))


def _catalog(project,docs,files):
    by_name=defaultdict(list)
    for fid,doc in docs.items():
        for p in doc.get("products",[]):
            by_name[_norm(p["name"])].append((fid,p))
    products={}
    declared=defaultdict(set)
    for name,occurrences in by_name.items():
        identities=set(_identity(p) for _,p in occurrences)
        # Join partial signatures only if every known issuer/code/series agrees.
        for fid,p in occurrences:
            signature=_identity(p)
            matches=[v for v in identities if _compatible(v,signature)]
            parts=[{v[i] for v in matches if v[i]} for i in range(3)]
            ambiguous=any(len(part)>1 for part in parts)
            # Ambiguous short names are visible as a separate identity awaiting human review.
            key=tuple(next(iter(part),"") for part in parts) if not ambiguous else signature
            # 同名时以期次区分。补齐发行人、登记编码不会给唯一产品换号。
            same_term={s for s in identities if s[2]==key[2]}
            split=any(len({s[i] for s in same_term if s[i]})>1 for i in (0,1))
            pid=_id(project,"product",name,key if split else ("","",key[2]))
            prod=products.setdefault(pid,dict(id=pid,name=p["name"],sources=[],issuer="",code="",term="",ambiguous=ambiguous))
            prod["ambiguous"] |= ambiguous
            for prop in ("issuer","code","term"):
                if p.get(prop):
                    prod[prop]=p[prop]
            declared[fid].add(pid)
            prod["sources"].append(_source(files[fid],p))
            prod["sources"].extend(_source(files[fid],s) for s in p.get("identitySources",[]))
    for prod in products.values():
        prod["sources"]=_unique(prod["sources"])
    return products,declared


def _support_ids(product):
    return sorted(_id(s["fileId"],s["etag"],s["location"],s["quote"]) for s in product["sources"])


def _alias_basis(product):
    return _id(product["id"],_identity(product),_support_ids(product))


def _apply_aliases(db,project,products,declared):
    for target,alias,basis,reason,actor,at in db.execute(
            "SELECT target,alias,basis,reason,actor,at FROM product_alias_reviews WHERE project=? AND undoneAt IS NULL",(project,)):
        if target not in products or alias not in products:
            continue
        main,other=products[target],products[alias]
        left,right=json.loads(basis)
        if (main["ambiguous"] or other["ambiguous"] or not _compatible(_identity(main),_identity(other))
                or not set(left)<=set(_support_ids(main)) or not set(right)<=set(_support_ids(other))):
            continue
        main.setdefault("aliases",[]).append(dict(id=alias,name=other["name"],reason=reason,actor=actor,at=at))
        main["sources"]=_unique(main["sources"]+other["sources"])
        for ids in declared.values():
            if alias in ids:
                ids.remove(alias)
                ids.add(target)
        del products[alias]


def revise_alias(db,project,products,actor,data):
    main=products.get(business._string(data.get("productId"),"主产品",100,True))
    alias=business._string(data.get("aliasId"),"待核产品",100,True)
    reason=business._string(data.get("reason"),"核对依据",500,True)
    if not main or main["ambiguous"] or data.get("expected")!=_alias_basis(main) or main["id"]==alias:
        raise business.BusinessError(409,"产品或依据已变化，请刷新")
    target=main["id"]
    now=business._now()
    if data.get("action")=="merge-alias":
        other=products.get(alias)
        if (not other or other["ambiguous"] or other.get("aliases") or data.get("other")!=_alias_basis(other)
                or not _compatible(_identity(main),_identity(other))):
            raise business.BusinessError(409,"产品期次、代码、发行人或版本有冲突，请先核实")
        if db.execute("""SELECT 1 FROM product_alias_reviews WHERE project=? AND undoneAt IS NULL
                          AND (alias IN (?,?) OR target=?)""",(project,target,alias,alias)).fetchone():
            raise business.BusinessError(409,"已有别名决定，请先复核原归属")
        support=json.dumps([_support_ids(main),_support_ids(other)])
        db.execute("""INSERT INTO product_alias_reviews(project,target,alias,basis,actor,reason,at)
                   VALUES(?,?,?,?,?,?,?)""",(project,target,alias,support,actor,reason,now))
    else:
        if not any(a["id"]==alias for a in main.get("aliases",[])):
            raise business.BusinessError(409,"别名或依据已变化")
        db.execute("""UPDATE product_alias_reviews SET undoneBy=?,undoneAt=?,undoReason=? WHERE
            project=? AND target=? AND alias=? AND undoneAt IS NULL""",(actor,now,reason,project,target,alias))
    db.execute("""UPDATE asset_public_jobs SET enabled=0,state='stale',revision=revision+1,
                  terms='[]',result='{}',lease='',checkedAt='' WHERE project=? AND product IN (?,?)""",
               (project,target,alias))
    return {"ok":True}


def _build_facts(docs,files,products,declared,attributions):
    by_name=defaultdict(set)
    for pid,p in products.items():
        by_name[_norm(p["name"])].add(pid)
        for alias in p.get("aliases",[]):
            by_name[_norm(alias["name"])].add(pid)
    accounts=defaultdict(lambda:defaultdict(list))
    for fid,doc in docs.items():
        for a in doc.get("accounts",[]):
            for pid in declared[fid] & by_name[_norm(a["owner"])]:
                accounts[a["account"]][pid].append(_source(files[fid],a))
    grouped={}
    supplement_files=defaultdict(list)
    for fid,doc in docs.items():
        title=doc.get("mentions",[])
        title_anchors=defaultdict(list)
        for t in title:
            for pid,p in products.items():
                if _norm(p["name"]) in _norm(t["quote"]):
                    title_anchors[pid].append(_source(files[fid],t))
        doc_pids=set() if doc.get("table") else (declared[fid] or set(title_anchors))
        file_pids=set()
        for raw in doc.get("facts",[]):
            source=_source(files[fid],raw)
            f={k:raw.get(k,"") for k in ("kind","label","subject","target","amount","currency","date","reference","ownership")}
            assigned=set()
            via=[_source(files[fid],line) for line in raw.get("context",[])]
            for account in (f["subject"],f["target"]):
                for pid,bind in accounts.get(account,{}).items():
                    assigned.add(pid)
                    via.extend(bind)
            named=by_name[_norm(raw["product"])] if raw.get("product") else set()
            if named:
                named=(named & doc_pids) or named
            candidates=(assigned | named) if named else (assigned | doc_pids)
            if f["ownership"]=="公司固有":
                candidates=set()
            pid=next(iter(candidates)) if len(candidates)==1 else ""
            blocked_identity=any(products[k]["ambiguous"] for k in candidates)
            if pid and products[pid]["ambiguous"]:
                pid=""
            binding=_id(fid,source["etag"],source["location"],source["quote"],f)
            attribution=attributions.get(binding)
            reasons=[]
            if not pid and attribution:
                chosen,support,reason,actor,at=attribution
                if chosen in products and not products[chosen]["ambiguous"] and (
                        set(json.loads(support)) <= set(_support_ids(products[chosen]))):
                    pid=chosen
                    reasons=[{"actor":actor,"reason":reason,"at":at}]
            if pid:
                # New uploads frequently repeat the product name. They cannot invalidate every
                # earlier gap/task/confirmation. Only this file's declaration bears on its identity.
                via.extend(s for s in products[pid]["sources"] if s["fileId"]==fid)
                via+=title_anchors.get(pid,[])
                file_pids.add(pid)
            if f["kind"] in (*CASH,"movement") and pid:
                # A counterparty's receipt calls an incoming transfer "实收"; from the
                # product's proven paying account exactly the same money is an expense.
                sides=[pid in accounts.get(f[side],{}) for side in ("subject","target")]
                derived={(True,False):"expense",(False,True):"income",(True,True):"internal"}.get(tuple(sides))
                if derived:
                    f["kind"],f["label"]=derived,CASH[derived]
            if f["kind"] in CASH and f["reference"] and all(f[k] for k in ("subject","target","currency","amount","date")):
                # An exact reference alone is insufficient: all economic fields must agree.
                key=(pid,f["kind"],f["reference"],f["subject"],f["target"],f["currency"],f["amount"],f["date"])
            else:
                key=(pid,fid,raw["location"],*f.values())
            if key not in grouped:
                grouped[key]={**f,"productId":pid,"sources":[],"attributionSources":[],"attributionNotes":[],
                              "attributionBlocked":blocked_identity,"_bindings":[]}
            grouped[key]["attributionBlocked"] |= blocked_identity
            grouped[key]["sources"].append(source)
            grouped[key]["attributionSources"].extend(via)
            grouped[key]["attributionNotes"].extend(reasons)
            grouped[key]["_bindings"].append(binding)
        if len(file_pids or doc_pids)==1:
            pid=next(iter(file_pids or doc_pids))
            supplement_files[pid].extend((x["label"],_source(files[fid],x)) for x in doc.get("supplements",[]))
    for f in grouped.values():
        if f["kind"]=="gap" and f["productId"]:
            f["supplementSources"]=_unique(s for label,s in supplement_files[f["productId"]]
                    if any(label in gap["quote"] and gap["fileId"]!=s["fileId"] for gap in f["sources"]))
    return list(grouped.values())


def snapshot(db,project,files,*,allowed_models=None,_include_bindings=False,include_fields=False):
    """Only versions present in the caller's fresh, access-filtered cloud directory contribute."""
    models=defaultdict(list)
    for fid,etag,model in (allowed_models or ()):
        models[(fid,etag)].append(model)
    docs,listing=_docs(db,project,files,models)
    products,declared=_catalog(project,docs,files)
    _apply_aliases(db,project,products,declared)
    for product in products.values():
        product["identityVersion"]=_alias_basis(product)
    attrs={r[0]:r[1:] for r in db.execute(
        "SELECT binding,product,support,reason,actor,at FROM discovery_attributions WHERE project=?",(project,))}
    facts=_build_facts(docs,files,products,declared,attrs)
    decisions={r[0]:r[1:] for r in db.execute("SELECT factId,decision,actor,at FROM discovery_decisions WHERE project=?",(project,))}
    by_ref=defaultdict(list)
    by_value=defaultdict(list)
    for f in facts:
        if not _include_bindings:
            del f["_bindings"]
        f["sources"]=_unique(f["sources"])
        f["attributionSources"]=_unique(f["attributionSources"])
        if f["kind"]=="relation":
            # 名称相同不能证明是同一主体。无角色对应编号的关系按证据来源分开。
            f["targetKey"]=_id(project,f["label"],_norm(f["target"]),f["reference"] or
                                (f["sources"][0]["fileId"],f["sources"][0]["etag"]))
        origins=sorted((s["fileId"],s["etag"],s["location"],s["quote"]) for s in f["sources"]+f["attributionSources"])
        f["id"]=_id(project,origins,*[f[k] for k in ("kind","label","productId","amount","currency","date","subject","target","reference")])
        if f["kind"]=="contract" and f["amount"]:
            f["amountBasis"]=_contract_basis(f)
        choice,actor,at=decisions.get(f["id"],("candidate","",None))
        f.update(status=choice,reviewedBy=actor,reviewedAt=at)
        if f["kind"] in CASH and choice!="rejected":
            # Even different accounts or products sharing a reference deserve explicit disambiguation.
            if f["reference"]:
                by_ref[f["reference"]].append(f)
            by_value[tuple(f[k] for k in ("date","currency","amount","subject","target"))].append(f)
    for group in [*by_ref.values(),*(g for g in by_value.values() if any(not f["reference"] for f in g))]:
        if len(group)>1:
            for f in group:
                f["status"]="conflict"
    fields=project_facts.visible(db,project,docs,files,products,declared,facts,_source,_id) if include_fields else []
    # A rejected identification must not remain selectable in the money, alert or
    # research APIs. Retain its review row so the team can inspect and undo it.
    # Independent transactions keep their own evidence and lose only the attribution.
    if products and db.execute("SELECT 1 FROM project_fact_reviews WHERE project=? LIMIT 1",(project,)).fetchone():
        reviews=fields if include_fields else project_facts.visible(
            db,project,{},files,products,{},[],_source,_id)
        excluded={f["productId"] for f in reviews if f["category"]=="产品期次" and f["status"]=="rejected"}
        for pid in excluded:
            products.pop(pid,None)
        for f in facts:
            if f["productId"] in excluded:
                f.update(productId="",attributionBlocked=True)
                if f["status"]=="confirmed":
                    f["status"]="candidate"
        for field in fields:
            if field["category"]!="产品期次" and field["productId"] in excluded:
                field["productId"]=""
                if field["status"] in ("confirmed","corrected"):
                    field["status"]="recheck"
    return dict(products=sorted(products.values(),key=lambda p:(p["name"],p["id"])),facts=facts,files=listing,fields=fields,
                unassigned=sum(not f["productId"] and f["ownership"]!="公司固有" for f in facts))


def assign_product(db,project,files,fact_id,product_id,reason,actor_id,*,allowed_models=None):
    reason=business._string(reason,"归属理由",800,True)
    with business._transaction(db,True):
        snap=snapshot(db,project,files,allowed_models=allowed_models,_include_bindings=True)
        p=next((p for p in snap["products"] if p["id"]==product_id),None)
        item=next((f for f in snap["facts"] if f["id"]==fact_id),None)
        if not p or p["ambiguous"] or not item or item["productId"] or item["attributionBlocked"]:
            raise business.BusinessError(409,"请选择当前未归属的记录及身份明确的产品；同名疑义需补充原件")
        if item.get("ownership")=="公司固有":
            raise business.BusinessError(409,"公司固有资产不能登记至信托产品")
        now=time.time()
        support=json.dumps(_support_ids(p))
        for binding in item["_bindings"]:
            db.execute("""INSERT INTO discovery_attributions VALUES(?,?,?,?,?,?,?) ON CONFLICT(project,binding)
                DO UPDATE SET product=excluded.product,support=excluded.support,reason=excluded.reason,
                actor=excluded.actor,at=excluded.at""",(project,binding,product_id,support,reason,actor_id,now))
        db.execute("INSERT INTO discovery_history VALUES(?,?,?,?,?)",(project,fact_id,"assign:"+product_id,actor_id,now))
    return product_id


def review(db,project,files,factId,decision,actorId,*,allowed_models=None):
    if decision not in ("confirmed","rejected","reset"):
        raise business.BusinessError(400,"无效的复核操作")
    with business._transaction(db,True):
        facts=snapshot(db,project,files,allowed_models=allowed_models)["facts"]
        f=next((item for item in facts if item["id"]==factId),None)
        if not f:
            raise business.BusinessError(409,"调查记录或原件版本已变化，请重新查看")
        company_asset=f["kind"] in ("valuation","disposal") and f["ownership"]=="公司固有"
        if decision=="confirmed" and (f["status"]=="conflict" or (not f["productId"] and not company_asset)):
            raise business.BusinessError(409,"请先核对归属或排除冲突凭证")
        if decision=="confirmed" and f["kind"] in CASH and not all(f[k] for k in ("date","subject","target","amount","currency")):
            raise business.BusinessError(409,"资金记录缺少交易日期、收付方、金额或币种，请补齐交易依据")
        new_status="candidate" if decision=="reset" else decision
        if f["status"]==new_status:
            return new_status
        now=time.time()
        db.execute("""INSERT INTO discovery_decisions(project,factId,decision,actor,at) VALUES(?,?,?,?,?)
            ON CONFLICT(project,factId) DO UPDATE SET decision=excluded.decision,actor=excluded.actor,at=excluded.at""",
            (project,factId,new_status,actorId,now))
        db.execute("INSERT INTO discovery_history(project,factId,decision,actor,at) VALUES(?,?,?,?,?)",
                   (project,factId,new_status,actorId,now))
    return new_status
