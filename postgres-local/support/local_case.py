"""Read a supplied claim document without accessing any local case directories."""
from decimal import Decimal
from xml.etree import ElementTree as ET
import re
import zipfile

WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_xml(stream):
    with zipfile.ZipFile(stream) as archive:
        entry = archive.getinfo("word/document.xml")
        if entry.file_size > 18 * 1024 * 1024:
            raise ValueError("文档正文超过预览容量，请下载原件查看。")
        raw = archive.read(entry)
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
        raise ValueError("文档格式不支持预览。")
    return ET.fromstring(raw)


def word_text(element):
    return "".join(n.text or "" for n in element.iter(WORD + "t")).strip()


def money(value):
    number = value.strip().replace(",", "")
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", number):
        raise ValueError("金额表格式需要核对")
    return Decimal(number)


def money_text(value):
    return format(value, ".2f")


def claim_summary(xml, doc_id):
    body = xml.find(WORD + "body")
    paragraphs = [word_text(p) for p in body.findall(WORD + "p")]
    heading = re.search(r"申报债权总额\s*([\d.,]+)\s*元", "\n".join(paragraphs))
    claimant = re.search(r"申\s*报\s*人[：:]\s*(\S+)", "\n".join(paragraphs))
    tables = []
    for table in body.findall(WORD + "tbl"):
        tables.append([[word_text(c) for c in row.findall(WORD + "tc")] for row in table.findall(WORD + "tr")])
    if not heading or len(tables) < 2 or "债权金额（元）" not in tables[0][0] or "本金（元）" not in tables[1][0]:
        raise ValueError("申报金额说明书表格格式需要核对")
    subtotals = {}
    for row_number, cells in enumerate(tables[1][1:], start=2):
        sequence = int(cells[0].split(".")[0])
        if sequence in subtotals:
            raise ValueError("明细序号重复")
        costs = Decimal(0) if re.fullmatch(r"[-—－\s]+", cells[5]) else money(cells[5])
        subtotals[sequence] = (row_number, money(cells[1]), money(cells[2]), costs)
    items, seen = [], set()
    for row_number, cells in enumerate(tables[0][1:], start=2):
        seq, name = cells[0].split(".", 1)
        sequence = int(seq)
        if sequence in seen:
            raise ValueError("申报表序号重复")
        seen.add(sequence)
        name = re.sub(r"[_\s]", "", name)
        component_row, principal, interest, costs = subtotals[sequence]
        amount = money(cells[1])
        components = principal + interest + costs
        items.append(dict(sequence=sequence, name=name, amount=money_text(amount),
                          principal=money_text(principal), interest=money_text(interest), costs=money_text(costs),
                          componentTotal=money_text(components), difference=money_text(amount - components),
                          sourceRows={"amount": row_number, "components": component_row}))
    if not seen or seen != set(subtotals):
        raise ValueError("申报明细与金额组成行无法对应")
    sums = {key: sum((Decimal(item[key]) for item in items), Decimal(0)) for key in ("amount", "principal", "interest", "costs")}
    total = money(heading.group(1))
    component_total = sums["principal"] + sums["interest"] + sums["costs"]
    return dict(doc=doc_id, claimant=claimant.group(1) if claimant else "", amount=money_text(total),
                count=len(items), principal=money_text(sums["principal"]), interest=money_text(sums["interest"]),
                costs=money_text(sums["costs"]), tableTotal=money_text(sums["amount"]),
                componentTotal=money_text(component_total), reconciled=total == sums["amount"] == component_total,
                documentVsTable=money_text(total - sums["amount"]), documentVsComponents=money_text(total - component_total),
                differenceCount=sum(item["difference"] != "0.00" for item in items),
                items=items, locator="申报金额说明书正文「申报金额」及第 1、2 表")
