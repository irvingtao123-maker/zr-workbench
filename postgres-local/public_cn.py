"""Bounded CNINFO research. Only the explicitly approved names leave the workbench."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import html
from http.client import HTTPException
import json
import re
import time
import unicodedata
from urllib import error, parse, request

import public_pages


SEARCH_URL = "https://www.cninfo.com.cn/new/fulltextSearch/full"
DOCUMENT_HOST = "https://static.cninfo.com.cn/"
RESULT_WINDOW = 16
DOCUMENT_LIMIT = 5
MAX_HOPS = 1
PDF_PATH = re.compile(r"finalpage/(\d{4}-\d{2}-\d{2})/(\d{3,18})\.pdf", re.I)
PUBLIC_NAME = re.compile(r"[\w\u3400-\u9fff·•.（）()\-－—ⅠⅡⅢ 号]{3,100}")
ROLE = re.compile(
    r"(受让方|受让人|融资方|借款人|担保方|担保人|受托人|管理人|项目公司)"
    r"(?:名称)?(?:为|系|[：:])\s*"
    r"([\u3400-\u9fffA-Za-z0-9（）()·]{2,60}?(?:股份有限公司|有限责任公司|有限公司|有限合伙[)）]))"
)


class ResearchUnavailable(RuntimeError):
    """A failed retrieval must not be reported as a negative search result."""


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch(url, byte_limit):
    opener = request.build_opener(_NoRedirect())
    req = request.Request(url, headers={"User-Agent": "Zhongrong-Workbench/1.0", "Accept-Encoding": "identity"})
    try:
        with opener.open(req, timeout=8) as response:
            data = response.read(byte_limit + 1)
    except (error.URLError, TimeoutError, OSError, HTTPException) as exc:
        raise ResearchUnavailable("巨潮资讯暂未返回可读取的内容，请稍后重试。") from exc
    if len(data) > byte_limit:
        raise ResearchUnavailable("巨潮资讯返回内容超出单次读取上限。")
    return data


def _clean(value):
    return html.unescape(re.sub(r"<[^>]{0,100}>", "", str(value or ""))).strip()


def _name(value):
    if not isinstance(value, str) or not PUBLIC_NAME.fullmatch(value) or re.search(r"\d{11,}|[\n\r\t]", value):
        raise ValueError("外查词仅支持经批准的公开产品或机构名称。")
    return value


def _compact(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def _excerpts(page, name):
    # Keep a mapping back to the original characters even when PDF lines split a name.
    compact, positions = [], []
    for index, char in enumerate(page):
        for c in _compact(char):
            compact.append(c)
            positions.append(index)
    needle = _compact(name)
    text = "".join(compact)
    start = 0
    for _ in range(24):
        offset = text.find(needle, start)
        if offset < 0:
            return
        start = offset + len(needle)
        left = max(0, positions[offset] - 70)
        right = min(len(page), positions[start - 1] + 185)
        yield re.sub(r"\s+", " ", page[left:right]).strip()


def _findings(pages, query):
    categories = (
        ("受益权转让", r"转让协议|转让价款|受让方|受让人为"),
        ("认购披露", r"出资[人民币\s]*[\d,]+|认购资金总额|认购金额"),
        ("担保安排", r"担保方[：为]|担保人[：为]|质押登记|提供增信"),
        ("合同约定投向", r"投资范围[：:]|资金用途[：:]|约定投向"),
    )
    best = {}
    for number, page in pages.items():
        for quote in _excerpts(page, query[0]):
            if len(query) > 1 and _compact(query[1]) not in _compact(quote):
                continue
            condensed = re.sub(r"\s+", "", quote)
            matches = [label for label, regex in categories if re.search(regex, condensed)]
            score = len(matches) + int(bool(ROLE.search(condensed)))
            for kind in matches or ["提及产品"]:
                if kind not in best or score > best[kind][0]:
                    best[kind] = (score, {"kind": kind, "page": number, "quote": quote})
    return [fact for _, fact in sorted(best.values(), key=lambda v: -v[0])][:3]


def _pages(pdf):
    if not pdf.startswith(b'%PDF'):raise ValueError()
    return {i:t for i,t in enumerate(public_pages.pages(pdf),1)}

def _metadata(terms, since):
    params = {"searchkey": " ".join(terms), "isfulltext": "true", "pageNum": 1, "pageSize": RESULT_WINDOW}
    if since:
        params.update(sdate=since, edate=datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
                      sortName="pubdate", sortType="desc")
    try:
        listing = json.loads(_fetch(SEARCH_URL + "?" + parse.urlencode(params), 2 * 1024 * 1024))
    except (ValueError, UnicodeError) as exc:
        raise ResearchUnavailable("巨潮资讯未返回有效的公告清单。") from exc
    if not isinstance(listing, dict) or not isinstance(listing.get("totalAnnouncement"), int):
        raise ResearchUnavailable("巨潮资讯公告查询格式发生变化。")
    rows = listing.get("announcements")
    if rows is None and listing["totalAnnouncement"] == 0:
        return [], False
    if not isinstance(rows, list):
        raise ResearchUnavailable("巨潮资讯公告列表不完整。")
    return rows, listing["totalAnnouncement"] > len(rows)


def _document(row):
    if not isinstance(row, dict):
        return None
    path = str(row.get("adjunctUrl", ""))
    match = PDF_PATH.fullmatch(path)
    if not match:
        return None
    published, identifier = match.groups()
    try:
        date.fromisoformat(published)
    except ValueError:
        return None
    return {"id": "cninfo:" + identifier, "title": _clean(row.get("announcementTitle"))[:300],
            "publisher": _clean(row.get("secName"))[:150], "url": DOCUMENT_HOST + path,
            "publishedAt": published}


def research(product_name, *, allowed_terms, since=None, authorize=None):
    """Return review candidates, never posted transactions. authorize(term) must return True if supplied."""
    product_name = _name(product_name)
    if isinstance(allowed_terms, str):
        raise ValueError("须提供逐项获准的外查名称。")
    terms = {_name(term) for term in allowed_terms}
    if product_name not in terms or not _compact(product_name):
        raise ValueError("产品名称尚未获准对外检索。")
    if since is not None:
        date.fromisoformat(since)

    def check(names):
        if any(name not in terms or (authorize is not None and not authorize(name)) for name in names):
            raise PermissionError("此公开名称的外查授权已失效。")

    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sources, suggestions, searches, notices = [], {}, [], []
    seen, followed = set(), set()
    queue = [(product_name,)]
    started = time.monotonic()
    retry = False
    while queue:
        query = queue.pop(0)
        check(query)
        try:
            rows, truncated = _metadata(query, since)
        except ResearchUnavailable:
            if not searches:
                raise
            notices.append("关联主体的后续查询暂未完成。")
            retry = True
            break
        searches.append(" ".join(query))
        if truncated or len(rows) > DOCUMENT_LIMIT:
            notices.append("本次核对相关度靠前的公告，检索范围有限。")
        # The portal tokenizes Chinese names: prefer exact label matches before opening originals.
        def rank(row):
            return sum(_compact(n) in _compact(_clean((row or {}).get("announcementTitle"))
                                                  + _clean((row or {}).get("announcementContent"))) for n in query)
        candidates = sorted((r for r in rows if isinstance(r, dict)), key=rank, reverse=True)
        attempted = 0
        for row in candidates:
            doc = _document(row)
            if not doc or (since and doc["publishedAt"] < since) or doc["id"] in seen:
                continue
            if attempted >= DOCUMENT_LIMIT or time.monotonic() - started >= 45:
                notices.append("已达到本次公告读取上限。")
                break
            check(query)
            attempted += 1
            try:
                pdf = _fetch(doc["url"], 8 * 1024 * 1024)
                if not pdf.startswith(b"%PDF-"):
                    raise ResearchUnavailable("公告地址未返回 PDF。")
                digest=hashlib.sha256(pdf).hexdigest()
                folder=public_pages.CACHE/'downloads'
                folder.mkdir(mode=0o700,exist_ok=True)
                target=folder/(digest+'.pdf')
                if not target.exists():target.write_bytes(pdf)
                pages = _pages(pdf)
            except (ValueError, ResearchUnavailable):
                notices.append("有公告原文暂时无法读取，须重查或人工核对。")
                retry = True
                continue
            if not pages:
                notices.append("有公告未提取到可核验文字。")
            findings = _findings(pages, query)
            if findings:
                first = findings[0]
                seen.add(doc["id"])
                sources.append({**doc, "page": first["page"], "quote": first["quote"], "matchedTerm": product_name,
                                "sha256": hashlib.sha256(pdf).hexdigest(), "retrievedAt": stamp,
                                "via": query[-1], "status": "待核", "findings": findings,
                                "contribution": "、".join(f["kind"] for f in findings if f["kind"] != "提及产品")
                                                or "公告原文提及产品"})
                for fact in findings:
                    for role, entity in ROLE.findall(re.sub(r"\s+", "", fact["quote"])):
                        suggestions.setdefault(entity, {"name": entity, "reason": role,
                                                       "sourceId": doc["id"], "page": fact["page"]})
        if len(query) == 1:
            for entity in suggestions:
                if entity in terms and entity != product_name and len(followed) < MAX_HOPS:
                    queue.append((product_name, entity))
                    followed.add(entity)
    check({product_name, *followed})
    return {"provider": "巨潮资讯", "query": product_name, "searchedAt": stamp, "complete": not notices,
            "searches": searches, "sources": sources, "nextTerms": list(suggestions.values()),
            "retryable": retry, "notices": list(dict.fromkeys(notices))}
