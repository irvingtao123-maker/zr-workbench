"""Link redacted court receipts to a contract for inspection, never for posting.

Only the pleading names a contract. A receipt must independently identify the
same plaintiff and litigation amount. A court order additionally needs
the receipt's exact, anonymized case reference. A demand for payment proves
neither payment nor ultimate liability.
"""
import re
from decimal import Decimal

from origin_inputs import ALIAS, NUM, amount, compact, iso_date, product_name


PLEADING = "诉状合同依据"
TICKET = "诉讼费票据"
ORDER = "案件申请费"
CASE = r"案号代号[:：]([A-F0-9]{16})。"
INVALID = re.compile(r"作废|冲红|已退|退费|撤销|负数票|样本|样表|模板|申报金额说明书|计算底稿")
HEADINGS = ("民事起诉状", "非税电子票据", "民事裁定书")
LIABILITY = '费用承担依据'


def parse_award(pages):
    """Explicit adjudicated amount for manual verification, never an invoice total."""
    if len(pages) != 1:
        return {}
    page, lines = next(iter(pages.items()))
    text = compact(''.join(lines))
    match = re.fullmatch(
        rf'生效裁判费用承担[（(]摘录[）)]合同编号[:：]([A-Z0-9一-龥_-]{{2,80}})。'
        rf'(?:合同核验码[:：](K[A-F0-9]{{16}})。)?权利人[:：]({ALIAS})。'
        rf'承担方[:：]([^。]{{3,80}})。应返还权利人诉讼费用[:：]({NUM})元。', text)
    if not match or not amount(match[5]) or INVALID.search(text):
        return {}
    from origin_inputs import institution
    if institution('受托人：'+match[4]) != match[4]:
        return {}
    return dict(kind=LIABILITY, number=match[1], contractTag=match[2], owner=match[3],
                trustee=match[4], value=amount(match[5]), page=page)


def attach_award(row, files):
    awards = [a for a in files if a.get('kind')==LIABILITY and a.get('number')==row['number']]
    if len(awards)!=1 or row.get('conflicts'):
        return
    item=awards[0]
    if (item.get('owner') and item['owner']==(row.get('owner') or row.get('ownerCandidate'))
            and item.get('trustee') and item['trustee']==row.get('trustee')
            and item.get('contractTag')==row.get('contractTag') and item.get('file')):
        row['feeAward']=dict(file=item['file'], page=item['page'], value=item['value'])


def _single(pattern, text):
    hits = re.findall(pattern, text)
    return hits[0] if len(hits) == 1 else None


def _money(label, text):
    raw = _single(label + rf"({NUM})元", text)
    return amount(raw) if raw else None


def is_excerpt(pages):
    """A damaged pleading must not be reclassified as a trust contract."""
    return any(re.search(r"(?:民事起诉状|非税电子票据|民事裁定书)[（(]摘录[）)]",
                         compact("".join(lines)[:350])) for lines in pages.values())


def parse_evidence(pages):
    """Read only explicit anonymized excerpts with source page attribution."""
    texts = {n: compact("".join(lines)).split("本机原件提取", 1)[0]
             for n, lines in pages.items()}
    titles = [(n, h) for n, s in texts.items() for h in HEADINGS
              if h + "（摘录）" in s or h + "(摘录)" in s]
    if len(titles) != 1 or any(INVALID.search(s) for s in texts.values()):
        return {}
    page, title = titles[0]
    s = texts[page]
    if title == "民事起诉状":
        owner = _single(rf"原告[:：]({ALIAS})。", s)
        product = product_name(s)
        suffix = _single(r"合同编号[:：]〔已遮蔽〕-E-([0-9]{8})。", s)
        tag = _single(r"合同核验码[:：](K[A-F0-9]{16})(?![A-Za-z0-9_-])", s)
        if "合同核验码" in s and (not tag or s.count("合同核验码") != 1):
            return {}
        principal = _money("合同约定原告出资人民币", s)
        target = _money("暂合计", s)
        if (owner and product and suffix and principal and target and s.count("原告：") + s.count("原告:") == 1
                and s.count("合同编号") == 1 and s.count("集合资金信托计划") == 1):
            return dict(kind=PLEADING, page=page, owner=owner, product=product, contractTag=tag,
                        number=product + "-E-" + suffix, principal=principal, target=target)
        return {}
    case = _single(CASE, s)
    if not case or any(code != case for t in texts.values() for code in re.findall(CASE, t)):
        return {}
    if title == "非税电子票据":
        owner = _single(rf"交款人[:：]({ALIAS})。", s)
        target = _money(r"标的金额[:：]", s)
        value = _money(r"诉讼费[（(]金额小写[）)]", s)
        billed = iso_date(_single(r"开票日期[:：]([0-9-]+)。", s) or "")
        paid = iso_date(_single(r"交费日期[:：]([0-9-]+)。", s) or "")
        if (owner and target and value and billed and paid and paid <= billed
                and s.count("交款人") == s.count("诉讼费") == 1):
            return dict(kind=TICKET, page=page, owner=owner, caseCode=case, target=target,
                        value=value, billed=billed, paid=paid)
        return {}
    hits = [(n, v, o) for n, t in texts.items() if n >= page
            for v, o in re.findall(rf"案件申请费({NUM})元[，,]({ALIAS})已预交。", t)]
    if len(hits) == 1 and sum(t.count("案件申请费") for t in texts.values()) == 1:
        n, raw, owner = hits[0]
        value = amount(raw)
        if value:
            return dict(kind=ORDER, page=n, owner=owner, caseCode=case, value=value)
    return {}


def attach_evidence(row, all_files):
    """Suppress conflicting identities, duplicated fees and ambiguous case links."""
    row.pop("feeSources", None)
    if row.get("conflicts") or not row.get("owner") or not row.get("principal"):
        return
    docs = sorted((d for d in all_files if d.get("kind") in (PLEADING, TICKET, ORDER)
                   and d.get("file")), key=lambda d: str(d["file"]))
    sources = []
    seen = set()
    for receipt in docs:
        if receipt["kind"] != TICKET or receipt["owner"] != row["owner"]:
            continue
        code = receipt["caseCode"]
        if any(d["kind"] == TICKET and d["owner"] == row["owner"]
               and d["target"] == receipt["target"] and d["caseCode"] != code for d in docs):
            continue
        related = [d for d in docs if d.get("caseCode") == code]
        if any(d["owner"] != row["owner"] for d in related):
            continue
        if len({(d["target"], d["value"], d["paid"], d["billed"])
                for d in related if d["kind"] == TICKET}) != 1:
            continue
        bridges = [d for d in docs if d["kind"] == PLEADING and d["owner"] == row["owner"]
                   and d["target"] == receipt["target"]]
        if not bridges or any(d["number"] != row.get("number") or d["product"] != row.get("product")
                              or d.get("contractTag") != row.get("contractTag")
                              or Decimal(d["principal"]) != Decimal(row["principal"]) for d in bridges):
            continue
        bridge = bridges[0]
        for source in related:
            key = (code, source["kind"])
            if key in seen:
                continue
            if source["kind"] == ORDER and len({d["value"] for d in related if d["kind"] == ORDER}) != 1:
                continue
            seen.add(key)
            sources.append(dict(file=source["file"], page=source["page"], kind=source["kind"],
                                value=source["value"], caseCode=code, bridgeFile=bridge["file"],
                                bridgePage=bridge["page"], ticketFile=receipt["file"],
                                ticketPage=receipt["page"]))
    if sources:
        row["feeSources"] = sorted(sources, key=lambda d: (d["caseCode"], d["kind"]))
