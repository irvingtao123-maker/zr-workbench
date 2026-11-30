"""Text from static HTML and visible PowerPoint slides; media and links are never opened."""

from html.parser import HTMLParser
import io
from pathlib import PurePosixPath
import posixpath
import re
import struct
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib


MIB = 1024 * 1024
XML_LIMIT = 4 * MIB
MAX_CHARS = 60_000
MAX_RECORDS = 3000


class OfficeIngestError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def size_limit(name):
    return (48 if PurePosixPath(name).suffix.lower() == ".pptx" else 8) * MIB


class Records:
    def __init__(self):
        self.rows = []
        self.chars = 0

    def add(self, where, text):
        text = " ".join(text.split())
        if text:
            self.chars += len(text) + len(where)
            if self.chars > MAX_CHARS or len(self.rows) >= MAX_RECORDS:
                raise OfficeIngestError("正文超过 60,000 字符或 3,000 个位置，请拆分文件。", 413)
            self.rows.append((where, text))


HIDDEN_STYLE = re.compile(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))\b", re.I)


class LocalStyles(HTMLParser):
    """Recognize hiding declarations for local tag, class and ID selectors without loading CSS."""
    def __init__(self):
        super().__init__()
        self.in_style = False
        self.hidden = set()

    def handle_starttag(self, tag, attrs):
        if tag == "style":
            self.in_style = True

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    def handle_data(self, data):
        if self.in_style:
            for rule in data.split("}"):
                selectors, mark, declarations = rule.rpartition("{")
                if mark and HIDDEN_STYLE.search(declarations):
                    for selector in selectors.split(","):
                        selector = selector.strip()
                        if re.fullmatch(r"[.#]?[\w-]+",selector):
                            self.hidden.add(selector)


class VisibleHTML(HTMLParser):
    SKIP = {"head","script","style","noscript","template","iframe","object","embed","canvas","svg","audio",
            "video","textarea","select","title","code"}
    VOID = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    BLOCK = {"address","article","aside","blockquote","dd","div","dl","dt","footer","h1","h2","h3","h4",
             "h5","h6","header","hr","li","main","nav","ol","p","pre","section","table","tr","ul","br"}

    def __init__(self, hidden_selectors):
        super().__init__(convert_charrefs=True)
        self.hidden_selectors = hidden_selectors
        self.stack = []
        self.parts = []
        self.buffer_chars = 0
        self.records = Records()

    def flush(self):
        self.records.add(f"HTML 第 {len(self.records.rows)+1} 段", "".join(self.parts))
        self.parts.clear()
        self.buffer_chars = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = bool(self.stack and self.stack[-1][1])
        style = (attrs.get("style") or "").lower()
        selectors = {tag, "#" + (attrs.get("id") or "")}
        selectors.update("." + c for c in (attrs.get("class") or "").split())
        hidden = hidden or (tag in self.SKIP or "hidden" in attrs or "inert" in attrs
                            or (attrs.get("aria-hidden") or "").lower() == "true"
                            or bool(HIDDEN_STYLE.search(style)) or bool(selectors & self.hidden_selectors))
        if not hidden:
            if tag in self.BLOCK:
                self.flush()
            elif tag in ("td","th"):
                self.parts.append(" ")
        if tag not in self.VOID:
            if len(self.stack) >= 512:
                raise OfficeIngestError("HTML 标签层次过深。",413)
            self.stack.append((tag,hidden))

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0] == tag:
                if not self.stack[i][1] and tag in self.BLOCK:
                    self.flush()
                del self.stack[i:]
                break

    def handle_data(self, data):
        if not self.stack or not self.stack[-1][1]:
            text = re.sub(r"\s+"," ",data)
            self.buffer_chars += len(text)
            if self.buffer_chars > MAX_CHARS+1024:
                raise OfficeIngestError("HTML 单段文字超过分析上限。",413)
            self.parts.append(text)


def _html(body):
    encodings = ("utf-16",) if body.startswith((b"\xff\xfe",b"\xfe\xff")) else ("utf-8-sig","gb18030")
    for charset in encodings:
        try:
            source = body.decode(charset)
            break
        except UnicodeError:
            continue
    else:
        raise OfficeIngestError("HTML 文本编码无法识别。")
    if "\x00" in source:
        raise OfficeIngestError("HTML 文本编码无效。")
    styles = LocalStyles()
    styles.feed(source)
    styles.close()
    parser = VisibleHTML(styles.hidden)
    parser.feed(source)
    parser.close()
    parser.flush()
    return parser.records.rows


def _zip_bounds(body):
    # Bound the central directory before ZipFile allocates one object per entry.
    end = body.rfind(b"PK\x05\x06", max(0,len(body)-65557))
    if end < 0 or end+22 > len(body):
        raise OfficeIngestError("演示文件 ZIP 目录无效。")
    _, disk, start, local, total, size, offset, comment = struct.unpack_from("<4s4H2LH",body,end)
    if disk or start or total != local or total > 5000 or size > 4*MIB or offset + size != end or end+22+comment != len(body):
        raise OfficeIngestError("PPTX 压缩目录异常或超出处理上限。",413)


def _paragraphs(xml):
    # Exclude hidden shapes and groups, slide notes, embedded objects and XML extension payloads.
    pending = [xml]
    while pending:
        node = pending.pop()
        kind = node.tag.rsplit("}",1)[-1]
        if kind in {"extLst","oleObj","AlternateContent"}:
            continue
        if kind in {"sp","grpSp","graphicFrame","pic","cxnSp"}:
            hidden = any(prop.get("hidden") in ("1","true") for child in node
                         if child.tag.rsplit("}",1)[-1].startswith("nv")
                         for prop in child.findall("{*}cNvPr"))
            if hidden:
                continue
        if kind == "p" and node.tag.startswith(("{http://schemas.openxmlformats.org/drawingml/2006/main}",
                                                 "{http://purl.oclc.org/ooxml/drawingml/main}")):
            yield "".join(" " if el.tag.endswith("}br") else el.text or "" for el in node.iter()
                          if el.tag.rsplit("}",1)[-1] in ("t","br"))
        else:
            pending.extend(reversed(list(node)))


def _pptx(body):
    _zip_bounds(body)
    records = Records()
    try:
        with ZipFile(io.BytesIO(body)) as z:
            infos = z.infolist()
            if (len(infos)>5000 or sum(i.file_size for i in infos)>512*MIB
                    or len({i.filename for i in infos}) != len(infos)
                    or any(i.file_size>128*MIB or i.flag_bits & 1 or i.compress_type not in (ZIP_DEFLATED,ZIP_STORED)
                           or i.filename.startswith("/") or "\\" in i.filename or ".." in i.filename.split("/") for i in infos)):
                raise OfficeIngestError("PPTX 压缩目录异常或超出处理上限。",413)
            budget = 32*MIB
            def xml(member):
                nonlocal budget
                info = z.getinfo(member)
                if info.file_size>min(budget,XML_LIMIT) or (info.file_size>512*1024 and info.file_size>500*max(1,info.compress_size)):
                    raise OfficeIngestError("PPTX 页面 XML 超出安全解压上限。",413)
                with z.open(info) as src:
                    raw = src.read(min(budget,XML_LIMIT)+1)
                if len(raw)!=info.file_size:
                    raise OfficeIngestError("PPTX 页面大小与目录不一致。")
                budget -= len(raw)
                encoding = "utf-16" if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig"
                text = raw.decode(encoding)
                if "\x00" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b",text,re.I):
                    raise OfficeIngestError("PPTX 含不支持的 XML 声明。")
                return ET.fromstring(text)
            slides = xml("ppt/presentation.xml").findall("./{*}sldIdLst/{*}sldId")
            if len(slides)>500:
                raise OfficeIngestError("演示文稿超过 500 页，请拆分文件。",413)
            rels = {}
            for rel in xml("ppt/_rels/presentation.xml.rels"):
                if rel.get("Type","").endswith("/slide") and rel.get("TargetMode") != "External":
                    target = rel.get("Target","")
                    member = posixpath.normpath(posixpath.join("ppt",target)).lstrip("/")
                    if not re.fullmatch(r"ppt/slides/[^/#?\\]+\.xml",member) or rel.get("Id") in rels:
                        raise OfficeIngestError("PPTX 页面引用无效。")
                    rels[rel.get("Id")] = member
            for page, slide in enumerate(slides,1):
                rid = next((v for k,v in slide.attrib.items() if k.endswith("}id")),None)
                if rid not in rels:
                    raise OfficeIngestError("PPTX 缺少本地页面引用。")
                root = xml(rels[rid])
                if root.get("show") in ("0","false"):
                    continue
                for n, text in enumerate(_paragraphs(root),1):
                    records.add(f"幻灯片 {page} · 第 {n} 段",text)
    except OfficeIngestError:
        raise
    except (BadZipFile,UnicodeError,RuntimeError,KeyError,ET.ParseError,ValueError,OSError,EOFError,zlib.error):
        raise OfficeIngestError("演示文件损坏、加密或结构不受支持。") from None
    return records.rows


def extract_office_records(name,body):
    if not isinstance(name,str) or not isinstance(body,bytes) or not body:
        raise OfficeIngestError("文件为空或文件名无效。")
    if len(body)>size_limit(name):
        raise OfficeIngestError(f"文件超过 {size_limit(name)//MIB} MiB，请拆分文件。",413)
    suffix = PurePosixPath(name).suffix.lower()
    if suffix == ".pptx":
        rows = _pptx(body)
    elif suffix in {".html",".htm"}:
        rows = _html(body)
    else:
        raise OfficeIngestError("不支持的文档格式。",415)
    if not rows:
        raise OfficeIngestError("未取得可见的静态文字，请提交含可复制正文的版本。")
    return rows
