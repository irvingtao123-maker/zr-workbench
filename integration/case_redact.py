"""Versioned text-only copies. A copy grant never modifies managed_file_access."""
import hashlib
import io
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zlib
from zipfile import ZipFile, BadZipFile, ZIP_DEFLATED, ZIP_STORED

import analysis
import business
import material_intake
from office_ingest import OfficeIngestError, _zip_bounds, size_limit
from server import ApiError, same_version

_RENDER_LOCK = threading.Lock()
_MAX_FILE = 80*1024*1024
_ID_FILE = re.compile(r"身份证(?!明)|身份證(?!明)|身分證|护照|户口[本簿]|戶口簿|签[字名章]页|簽[字名章]頁")
_LABEL = re.compile(r"(?:身份证(?:件)?[号碼码]*|证件号[码]?|公民身份号码|护照号|银行卡号|银行[账帐]号|开户[账帐][户号]|"
                    r"[账帐]号|卡号|户名|开户名|收款人姓名|联系方式|手机(?:号码|号)?|(?:联系)?电话(?:号码)?|传真|电子邮[箱件]|邮箱|"
                    r"通讯地址|联系地址|家庭地址|住址|住所地?|户籍地?|送达地址|出生日期|住在|现住|姓名|签名|联系人)\s*[:：]?")
_PERSON = re.compile(r"(?:姓名|户名|联系人|签名|自然人|申请人|原告|被告|委托人|代理人|法定代表人|债权人|投资人|受益人|认购人|签字)"
                     r"\s*[:：]?\s*([\u3400-\u9fff·]{2,6})(?=$|[\s,，。、；;:：|（(])")
_NUM = re.compile(r"(?<!\d)(?:(?:\d[ \t-]?){13,19}[\dXx]|1[3-9](?:[ \t-]?\d){9}|"
                  r"\(?0\d{2,3}\)?[ -]?\d{7,8})(?!\d)")
_EMAIL = re.compile(r"[a-zA-Z0-9_.+%-]{1,100}\s*@\s*[a-zA-Z0-9.-]{1,255}\.[a-zA-Z]{2,}")
_HIDE = "〔已遮蔽〕"
_HEADERS = (("信托产品名称","债权金额(元)"),("信托产品名称","本金(元)","利息(元)","利率","起算时点","诉讼费"))


def _load_rules(path):
    if not path.exists():
        return None, "generic-v1"
    try:
        raw = path.read_bytes()
        config = json.loads(raw)
        rule = re.compile(config["pattern"], config["flags"])
        if rule.search(""):
            raise ValueError()
        return rule, hashlib.sha256(raw).hexdigest()
    except (ValueError,TypeError,KeyError,re.error,OverflowError):
        raise RuntimeError("本机脱敏规则无效，请重新准备。") from None


_ALIAS, _REVISION = _load_rules(Path("/run/workbench/aliases.json"))


def mask_aliases(value):
    if not _ALIAS:
        return value
    return _ALIAS.sub(lambda m: _HIDE + "\n"*m[0].count("\n"), value)


# The WebDAV identifiers and versions must make the round trip verbatim. All
# human-facing strings (including nested evidence, notes and path segments)
# are projected at the HTTP boundary, never on the cloud metadata itself.
_OPAQUE = frozenset({"id", "etag", "project", "file", "doc", "docs", "actor", "username",
                     "digest", "sha256", "hash", "image", "readingCopy", "caseDoc",
                     "caseEvidence", "caseEvent", "engagementDocs", "pleadingDocs"})
_MISSING = "案卷脱敏规则尚未加载，暂不能展示资料。请联系管理员。"
_IDENTITY_NUMBER = re.compile(r"(?<!\d)(?:[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])"
                              r"(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]|1[3-9]\d{9})(?!\d|\.\d)")
_IDENTITY_NAME = re.compile(r"(?:委托人|受托人|姓名|持证人|申请人|身份证明|身份证复印件|身份证)"
                            r"[：:_\-（( ]+([\u3400-\u9fff·]{2,5})(?=$|[.。，、/\\_）)\s-])")


def display_text(value, *, offsets=False):
    """Keep offsets intact in the legacy line/selection API and preserve directory delimiters."""
    if _ALIAS is None:
        raise ApiError(503, _MISSING)
    def hidden(match):
        return re.sub(r"[^\r\n]", "＊", match[0]) if offsets else _HIDE

    text = _ALIAS.sub(hidden, value)
    text = _IDENTITY_NUMBER.sub(hidden, text)
    text = _EMAIL.sub(hidden, text) if "@" in text else text
    def hide_name(match):
        return match[0][:-len(match[1])] + ("＊"*len(match[1]) if offsets else _HIDE)
    return _IDENTITY_NAME.sub(hide_name, text)


def display_lines(lines):
    # Match names even when a page break, a split paragraph or an OCR line
    # falls inside one. Slice at the original offsets for exact quote checks.
    text = display_text("\n".join(row["text"] for row in lines), offsets=True)
    result = []
    start = 0
    for row in lines:
        end = start + len(row["text"])
        result.append({k:text[start:end] if k=="text" else display_payload(v,k) for k,v in row.items()})
        start = end + 1
    return result


def display_payload(value, field=""):
    if isinstance(value, dict):
        return {k:display_payload(v,k) for k,v in value.items()}
    if isinstance(value, (list,tuple)):
        if field=="lines" and value and all(isinstance(d,dict) and isinstance(d.get("text"),str) for d in value):
            return display_lines(value)
        return [display_payload(item,field) for item in value]
    if not isinstance(value,str) or field in _OPAQUE or (isinstance(field,str) and field.endswith(("Id","Ids","Etag","ETag"))):
        return value
    return display_text(value, offsets=field in {"text","quote"})


def response_scope(db, user, operation, project):
    """Bind privacy to the imported project, never a caller-supplied view or UI flag."""
    if operation in {"session","users","members","directory-users","service-config"}:
        return False, frozenset()
    cases = frozenset(r[0] for r in db.execute("SELECT project FROM case_catalog_packs"))
    scoped = isinstance(project,str) and project.strip() in cases
    if scoped and _ALIAS is None:
        # Before writes, so a later display error cannot make an accepted upload look retryable.
        business.require_project(db,user,project)
        raise ApiError(503, _MISSING)
    return scoped, cases


def response_payload(value, scoped, projects):
    if scoped:
        return display_payload(value)
    if not projects or not isinstance(value,dict):
        return value
    # The older dashboard can request all projects in a single call. Do not
    # touch the session object or records belonging to unrelated projects.
    def row(item, project_row=False):
        if not isinstance(item,dict):
            return item
        pid = item.get("projectId") or item.get("project") or (item.get("id") if project_row else None)
        if not isinstance(pid,str) or pid not in projects:
            return item
        if _ALIAS is None and project_row and item.get("caseWorkbench"):
            return dict(item,name="本地案卷",description="")
        return display_payload(item)
    out = dict(value)
    for key in ("projects","entries","records","audit"):
        if isinstance(value.get(key),list):
            out[key] = [row(v,key=="projects") for v in value[key]]
    if isinstance(value.get("project"),dict):
        out["project"] = row(value["project"],True)
    return out


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS managed_reading_copies(
        project TEXT NOT NULL REFERENCES biz_projects(id), file TEXT NOT NULL,
        etag TEXT NOT NULL, id TEXT NOT NULL UNIQUE, published TEXT NOT NULL,
        lines TEXT NOT NULL, pdf BLOB NOT NULL, ruleVersion TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(project,file))""")
    if "ruleVersion" not in {r[1] for r in db.execute("PRAGMA table_info(managed_reading_copies)")}:
        db.execute("ALTER TABLE managed_reading_copies ADD COLUMN ruleVersion TEXT NOT NULL DEFAULT ''")


def _current(db, project, file_id, etag):
    row = db.execute("SELECT id,etag FROM managed_reading_copies WHERE project=? AND file=? AND ruleVersion=?",
                     (project, file_id, _REVISION)).fetchone()
    return row if row and same_version(row["etag"], etag) else None


def shared(db, project, file_id, etag):
    """Caller must check project membership and supply a current cloud version."""
    row = _current(db, project, file_id, etag)
    return row["id"] if row else None


def shared_text(db, project, file_id, etag):
    copy_id = shared(db, project, file_id, etag)
    if not copy_id:
        return ""
    row = db.execute("SELECT lines FROM managed_reading_copies WHERE id=? AND project=?",
                     (copy_id, project)).fetchone()
    return "\n".join(v["text"] for v in json.loads(row["lines"])) if row else ""


def listing(db, project, files, manager):
    current = {m["id"]:m["etag"] for m in files}
    result = []
    for row in db.execute("SELECT file,etag,id,published,ruleVersion FROM managed_reading_copies WHERE project=? ORDER BY published DESC", (project,)):
        valid = row["ruleVersion"]==_REVISION and same_version(current.get(row["file"]), row["etag"])
        if valid or manager:
            result.append(dict(id=row["id"], published=row["published"], stale=not valid))
    return result


def _normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKC",value) if c.isprintable() or c in "\n\t")


def _mask(records, extra):
    # Treat page/paragraph breaks as whitespace so manual terms also cover split runs.
    rows = [_normalize(value).replace("\n"," ") for _,value in records]
    joined = mask_aliases("\n".join(rows))
    rows = joined.split("\n")
    names = {_normalize(s).strip() for s in extra}
    for line in rows:
        names.update(_PERSON.findall(line))
    if len(names)>250:
        raise ApiError(413,"遮蔽词过多，请拆分后重试。")
    compact = "".join(joined.split())
    positions = [i for i,c in enumerate(joined) if not c.isspace()]
    hidden = bytearray(len(joined))
    # Contact numbers split by page, OCR or paragraph boundaries are still sensitive.
    for match in _NUM.finditer(joined.replace("\n"," ")):
        hidden[match.start():match.end()] = b"\x01"*len(match[0])
    for name in names:
        term = "".join(name.split())
        if not term:
            continue
        start = 0
        while (at := compact.find(term, start)) >= 0:
            first, last = positions[at], positions[at+len(term)-1]
            hidden[first:last+1] = b"\x01"*(last-first+1)
            start = at + 1
    marked = "".join(c if not hidden[i] or c=="\n" else "█" for i,c in enumerate(joined))
    output = []
    suppress_next = False
    for (loc,_), line in zip(records, marked.split("\n")):
        label = _LABEL.search(line)
        if suppress_next:
            value = _HIDE
        elif label:
            value = line[:label.end()] + _HIDE
        else:
            value = line
        suppress_next = bool(label and not line[label.end():].strip())
        value = re.sub("█+", _HIDE, value)
        value = _EMAIL.sub("〔邮箱已遮蔽〕",value)
        output.append(dict(location=mask_aliases(loc), text=mask_aliases(value)))
    return output


def _word_rows(body, parts):
    """Replace only verified declaration table paragraphs with stable sequence locations."""
    with ZipFile(io.BytesIO(body)) as archive:
        root = analysis._xml(archive, "word/document.xml")
    indexes = {p:i for i,p in enumerate(root.findall(".//{*}body//{*}p"),1)}
    mapped = {}
    for table in root.findall(".//{*}body//{*}tbl"):
        which = 0
        for row in table.findall("./{*}tr"):
            groups = [cell.findall(".//{*}p") for cell in row.findall("./{*}tc")]
            keys = [[f"第 {indexes[p]} 段" for p in group] for group in groups]
            cells = [" ".join(parts.get(k,"") for k in ks).strip() for ks in keys]
            if not cells:
                continue
            normalized = tuple("".join(_normalize(c).split()) for c in cells)
            if normalized in _HEADERS:
                which = _HEADERS.index(normalized)+1
                continue
            seq = re.match(r"^(\d{1,7})[.、]", normalized[0])
            if not which or not seq or len(cells)!=len(_HEADERS[which-1]):
                continue
            first = next((key for ks in keys for key in ks if key in parts), None)
            if first:
                for ks in keys:
                    for key in ks:
                        mapped[key] = None
                mapped[first] = (f"表 {which} 序号 {int(seq[1])}", " | ".join(mask_aliases(_normalize(c)) for c in cells))
    return [entry for key,value in parts.items() if (entry:=mapped.get(key,(key,value))) is not None]


def _limit(name):
    return _MAX_FILE if Path(name).suffix.lower() in {".pdf",".zip",".doc",".xls",".tif",".tiff"} else size_limit(name)


def _legacy_output(suffix,body,*,alternate_word=False):
    # Fixed program arguments, temporary filenames and bounded files, never a shell
    # interpolation of a user-controlled name. No embedded image or macro is copied.
    tiff = suffix in (".tif",".tiff")
    tool = "tiff2pdf" if tiff else ("catdoc" if alternate_word else "antiword") if suffix==".doc" else "xls2csv"
    executable = shutil.which(tool)
    if not executable:
        raise ApiError(415,"当前环境缺少旧格式转换组件，请另存为 PDF 或 Office 新格式。")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder,"input"+suffix)
        target = Path(folder,"converted")
        source.write_bytes(body)
        flags = [] if tiff else ["-m","UTF-8.txt"] if tool=="antiword" else ["-d","utf-8"]
        limits = "ulimit -v 524288 && " if sys.platform.startswith("linux") else ""
        try:
            with target.open("wb") as out:
                result = subprocess.run(["sh","-c",limits+'ulimit -t 15 && ulimit -f 32768 && exec "$@"',
                                         "reading-copy",executable,*flags,str(source)],cwd=folder,
                                        env={"LANG":"C.UTF-8","HOME":folder,"PATH":"/usr/bin:/bin"},
                                        stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.DEVNULL,timeout=20)
        except subprocess.TimeoutExpired:
            raise ApiError(413,"文件转换超时，请拆分后重试。") from None
        if result.returncode or not target.stat().st_size:
            raise ApiError(422,"无法转换旧格式文件，请另存为新格式。")
        return target.read_bytes()


def _legacy(suffix,body,*,alternate_word=False):
    raw=_legacy_output(suffix,body,alternate_word=alternate_word)
    if suffix in (".tif",".tiff"):
        return _pdf_rows(raw)
    if alternate_word:
        try:
            text=raw.decode("utf-8")
        except UnicodeError:
            raise ApiError(422,"旧版文档转换编码无效。") from None
        if "\x00" in text or "\ufffd" in text or not any(c.isalnum() for c in text):
            raise ApiError(422,"未获得可核对的旧版文档文字。")
    parts = analysis._segments("converted.txt",raw,local_discovery=alternate_word)
    return list(parts.items())


def _pdf_rows(body):
    rows = []
    total = 0
    for loc,raw in analysis._pdf(body,[],allow_ocr=True):
        if not raw.strip():
            continue
        total += len(raw)+len(loc)
        if total>analysis.MAX_CHARS or len(rows)>=3000:
            raise ApiError(413,"PDF 正文超过阅读副本上限，请拆分后处理。")
        rows.append((loc,raw.strip()))
    if not rows:
        raise ApiError(422,"未取得可核对的 PDF 正文。")
    return rows


def _bundle(body, word_scans=False):
    # Read selected members in memory only. Never extract paths or allow nested archives.
    try:
        _zip_bounds(body)
        with ZipFile(io.BytesIO(body)) as archive:
            members = [m for m in archive.infolist() if not m.is_dir() and not m.filename.startswith((".","__MACOSX/"))]
            if word_scans:
                members = [m for m in members if m.filename.startswith("word/media/") and
                           Path(m.filename).suffix.lower() in (".png",".jpg",".jpeg",".tiff",".tif")]
            if len(members)>60 or sum(m.file_size for m in members)>_MAX_FILE:
                raise ApiError(413,"压缩包展开后超过 80 MiB 或 60 个文件。")
            rows,readable,total = [],False,0
            start = time.monotonic()
            for index,entry in enumerate(members,1):
                if time.monotonic()-start>55:
                    raise ApiError(413,"多文件转换超时，请拆分后处理。")
                name = Path(entry.filename.replace("\\","/")).name
                if entry.flag_bits&1 or entry.compress_type not in (ZIP_STORED,ZIP_DEFLATED) or entry.file_size>_limit(name):
                    raise ApiError(422,"包内含加密或超出解析范围的文件，请分开处理。")
                try:
                    if name.lower().endswith(".zip"):
                        raise ApiError(415,"不展开嵌套压缩包。")
                    part = _records(name,archive.read(entry),nested=True)
                    readable = True
                except (ApiError,analysis.AnalysisError):
                    part = [("提示","本项未取得可核对文字，未附原件。")]
                for location,value in part:
                    total += len(location)+len(value)
                    if len(rows)>=3000 or total>analysis.MAX_CHARS:
                        raise ApiError(413,"合并正文超出阅读副本上限，请拆分后处理。")
                    rows.append((("内嵌图" if word_scans else "包内文件")+f" {index} · {location}",value))
            if readable:
                return rows
            raise ApiError(422,"未取得可阅读的包内正文。")
    except (BadZipFile,RuntimeError,UnicodeError,EOFError,OfficeIngestError,zlib.error):
        raise ApiError(422,"压缩文件已损坏或格式无法读取。") from None


def _records(name,body,nested=False):
    placeholder = [("证件或签字页","不展示证件、签字及影像。")]
    if _ID_FILE.search(name):
        return placeholder
    suffix = Path(name).suffix.lower()
    if suffix in (".doc",".xls",".tif",".tiff"):
        return _legacy(suffix,body)
    if suffix==".zip" and not nested:
        return _bundle(body)
    if suffix==".pdf":
        return _pdf_rows(body)
    try:
        parts = analysis._segments(name, body)
    except analysis.AnalysisError as exc:
        if suffix==".docx" and not nested and str(exc).startswith("未提取到"):
            return _bundle(body,word_scans=True)
        raise ApiError(exc.status,"无法生成脱敏正文，请检查格式、扫描质量或拆分文件。") from None
    if suffix==".docx":
        rows = _word_rows(body, parts)
    elif suffix==".xlsx":
        # Worksheet names can contain personal data. Never pass them on as labels.
        rows = [(f"工作表记录 {i}",v) for i,v in enumerate(parts.values(),1)]
    else:
        rows = list(parts.items())
    return rows


def lines_for(name, body, terms):
    try:
        rows = _records(name,body)
    except analysis.AnalysisError as exc:
        raise ApiError(exc.status,"正文提取未完成，请检查格式、扫描质量或拆分文件。") from None
    compact = "".join("".join(v for _,v in rows).split())
    if "中华人民共和国居民身份证" in compact or ("公民身份号码" in compact and "出生" in compact):
        rows = [("证件材料","不展示证件、签字及影像。")]
    return _mask(rows, terms)


def _mapped_lines(db, project, meta, body, terms):
    """Restore original labels only when the reviewed PDF, signed map and page text agree."""
    fid, etag = meta["id"], meta["etag"]
    record = db.execute("""SELECT digest,map FROM intake_approved
                    WHERE project=? AND file=? AND etag=?""", (project, fid, etag)).fetchone()
    if not record:
        if (material_intake.protected(db, project) or
                db.execute("SELECT 1 FROM intake_approved WHERE project=? AND file=?", (project, fid)).fetchone()):
            raise ApiError(409, "此版本缺少经复审的定位表，请重新核对材料版本。")
        return lines_for(meta["name"], body, terms)
    if hashlib.sha256(body).hexdigest() != record["digest"]:
        raise ApiError(409, "阅读副本与复审版本不符，已停止定位。")
    invalid = ApiError(422, "副本正文与定位表不一致，无法唯一定位，请重新核对材料。")
    try:
        routes = json.loads(record["map"])
        if (not isinstance(routes, list) or not routes or
                any(not isinstance(r, list) or len(r) != 2 or not material_intake.LOCATION.fullmatch(r[0])
                    or type(r[1]) is not int or r[1] < 1 for r in routes)):
            raise invalid
    except (ValueError, TypeError, RecursionError):
        raise invalid from None
    # Poppler 根据字形间距恢复空格，同一份副本可读成「第 1 段」或「第1段」。
    # 只对标签内空格做等价比较，顺序、数值、标签类型和物理页仍逐项核对。
    start = re.compile(r"^(" + material_intake.LOCATION.pattern.replace(" ", r"\s*") + r")(?:\s+|$)")
    grouped, positions = [], []
    warnings = []
    try:
        for physical, raw in analysis._pdf(body, warnings, allow_ocr=False):
            if not raw.strip():
                continue
            page = int(physical.split()[1])
            if physical.endswith(" · 第 1 行") and "".join(raw.split()).startswith("脱敏阅读副本·文字重排"):
                continue
            text = " ".join(raw.split())
            label = start.match(text)
            if label:
                if len(grouped) >= len(routes):
                    raise invalid
                expected, expected_page = routes[len(grouped)]
                if page != expected_page or label[1].replace(" ", "") != expected.replace(" ", ""):
                    raise invalid
                grouped.append([expected, text[label.end():]])
                positions.append([physical])
            elif grouped:
                # Continuation of the preceding wrapped row, including a page break.
                grouped[-1][1] += text
                positions[-1].append(physical)
            else:
                raise invalid
    except analysis.AnalysisError as exc:
        raise ApiError(exc.status,"无法核对脱敏副本的文字层。") from None
    if len(grouped) != len(routes) or warnings:
        raise invalid
    lines = _mask(grouped, terms)
    for row, route, locations in zip(lines, routes, positions):
        row.update(intakePage=route[1], intakeLocations=locations)
    return lines


def make_pdf(lines):
    """Create a fresh document without source attachments, images, metadata or hidden layers."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.textsplit import wordSplit
    font = "ReadingCopyCJK"
    fonts = ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc","/System/Library/Fonts/STHeiti Light.ttc")
    with _RENDER_LOCK:
        if font not in pdfmetrics.getRegisteredFontNames():
            path = next((p for p in fonts if Path(p).is_file()),None)
            if path:
                pdfmetrics.registerFont(TTFont(font,path))
            else:
                from reportlab.pdfbase.cidfonts import UnicodeCIDFont
                font = "STSong-Light"
                pdfmetrics.registerFont(UnicodeCIDFont(font))
        target = io.BytesIO()
        pdf = Canvas(target, pagesize=A4, pageCompression=1, invariant=1)
        pdf.setTitle("案卷脱敏阅读副本")
        pdf.setAuthor("中融工作台")
        width,height = A4
        y = 0
        for row in lines:
            text = row["location"]+"    "+row["text"]
            for _,line in wordSplit(text,width-90,font,10):
                if y<45:
                    if y:
                        pdf.showPage()
                    pdf.setFont(font,9)
                    pdf.drawString(45,height-38,"脱敏阅读副本　·　文字重排，仅供核对，不附图像、印章或签名")
                    pdf.drawRightString(width-45,height-38,f"第 {pdf.getPageNumber()} 页")
                    pdf.line(45,height-46,width-45,height-46)
                    pdf.setFont(font,10)
                    y = height-70
                row.setdefault("page",pdf.getPageNumber())
                pdf.drawString(45,y,line)
                y -= 16
        pdf.save()
        return target.getvalue()


def _pdf(handler, data):
    handler.send_response(200)
    for key,value in (("Content-Type","application/pdf"),("Content-Disposition",'attachment; filename="reading-copy.pdf"'),
                      ("Cache-Control","private, no-store"),("X-Content-Type-Options","nosniff"),("Content-Length",str(len(data)))):
        handler.send_header(key,value)
    handler.end_headers()
    handler._source_started = True
    handler.wfile.write(data)


def _manager(db, user, project):
    access = business.require_file_access(db,user,project)
    if access["access"]!="manager" or access["archived"] or business.session(db,user)["role"]=="client":
        raise ApiError(403,"仅在办项目负责人可管理脱敏副本。")


def _version(cloud,file_id,etag):
    meta = cloud.check_read(file_id)
    if not same_version(meta["etag"],etag):
        raise ApiError(409,"原件已更新，请重新生成并核对副本。")


def generate(handler, db, user, project, cloud, meta):
    import managed_space
    if business.session(db,user)["role"]=="client":
        raise ApiError(403,"请从共享目录查阅已发布副本。")
    length = handler.headers.get("Content-Length","")
    if (not re.fullmatch(r"\d{1,5}",length) or int(length)>8192 or handler.headers.get("Transfer-Encoding")
            or handler.headers.get("Content-Type","").split(";")[0]!="application/json"):
        raise ApiError(400,"副本请求格式无效。")
    try:
        opts = json.loads(handler.rfile.read(int(length)))
    except (ValueError,UnicodeError):
        raise ApiError(400,"副本请求格式无效。") from None
    if not isinstance(opts,dict) or opts.get("action") not in ("preview","download","share"):
        raise ApiError(400,"副本操作无效。")
    terms,action = opts.get("terms",[]),opts["action"]
    if (not isinstance(terms,list) or len(terms)>100 or
            any(not isinstance(s,str) or not s.strip() or len(s)>100 or not s.isprintable() for s in terms)):
        raise ApiError(400,"每行一个遮蔽词，最多 100 行，每行最多 100 字。")
    if action=="share":
        _manager(db,user,project)
        if opts.get("reviewed") is not True or not opts.get("digest"):
            raise ApiError(400,"请先完整核对拟共享的副本。")
    name,file_id,etag = meta["name"],meta["id"],meta["etag"]
    limit = _limit(name)
    if (meta.get("size") or 0)>limit:
        raise ApiError(413,"文件超过本地解析上限，请拆分后处理。")
    if not managed_space._preview_slots.acquire(blocking=False):
        raise ApiError(503,"副本生成中，请稍后再试。")
    token=None
    state="failed"
    try:
        if action=="preview":
            with business._transaction(db,True):
                token=material_intake.lease(db,(project,file_id,etag),"preview")
        with cloud.download(file_id, etag) as source:
            body = source.read(limit+1)
        if len(body)>limit:
            raise ApiError(413,"文件超过本地解析上限。")
        lines = _mapped_lines(db, project, meta, body, terms)
        pdf = make_pdf(lines)
        payload = json.dumps(lines,ensure_ascii=False,separators=(",",":"))
        digest = hashlib.sha256((_REVISION+payload).encode()).hexdigest()
        if action!="preview" and opts.get("digest")!=digest:
            raise ApiError(409,"副本内容已变化，请重新预览并核对。")
        _version(cloud,file_id,etag)
        with business._transaction(db,True):
            business.require_file_access(db,user,project)
            managed_space.require_reference(db,user,project,file_id)
            if business.session(db,user)["role"]=="client":
                raise ApiError(403,"当前账号不可制作副本。")
            result = {"actorId":user["id"],"etag":etag}
            if action=="share":
                _manager(db,user,project)
                policy = managed_space._policy(db,project,file_id)
                if policy and policy["visibility"]=="shared":
                    raise ApiError(409,"原件已向全体成员开放。请先调整原件范围，再单独共享副本。")
                if db.execute("SELECT 1 FROM managed_reading_copies WHERE project=? AND file=?",(project,file_id)).fetchone():
                    raise ApiError(409,"已有发布记录，请先撤回原副本。")
                result["copyId"] = secrets.token_hex(16)
                db.execute("INSERT INTO managed_reading_copies(project,file,etag,id,published,lines,pdf,ruleVersion) VALUES(?,?,?,?,?,?,?,?)",
                           (project,file_id,etag,result["copyId"],business._now(),payload,pdf,_REVISION))
            if action=="preview":
                result.update(lines=lines,digest=digest)
            business.append_audit(db,user,"copy."+action,project,file_id,
                                  f"版本 {etag} · 副本 {digest}" + (" · "+result["copyId"] if action=="share" else ""))
        if action=="download":
            return _pdf(handler,pdf)
        state="ready"
        return handler.write_json(200,result)
    finally:
        managed_space._preview_slots.release()
        if token:
            with business._transaction(db,True):
                material_intake.finish(db,(project,file_id,etag),"preview",token,state)


def access_copy(handler, db, user, project, cloud, copy_id, mode):
    if mode not in ("preview","download","revoke") or not re.fullmatch("[0-9a-f]{32}",copy_id):
        raise ApiError(400,"副本参数无效。")
    if mode=="revoke":
        _manager(db,user,project)
        if handler.headers.get("Transfer-Encoding") or handler.headers.get("Content-Length","0")!="0":
            raise ApiError(400,"撤回请求应为空。")
    prior = db.execute("SELECT file,etag FROM managed_reading_copies WHERE id=? AND project=?",(copy_id,project)).fetchone()
    if not prior:
        raise ApiError(404,"副本不存在或已撤回。")
    if mode!="revoke":
        _version(cloud,prior["file"],prior["etag"])
    with business._transaction(db,True):
        business.require_file_access(db,user,project)
        row = db.execute("SELECT * FROM managed_reading_copies WHERE id=? AND project=?",(copy_id,project)).fetchone()
        if not row:
            raise ApiError(404,"副本不存在或已撤回。")
        if mode!="revoke" and row["ruleVersion"]!=_REVISION:
            raise ApiError(409,"遮蔽规则已变化，请重新核对副本。")
        if mode=="revoke":
            _manager(db,user,project)
            db.execute("DELETE FROM managed_reading_copies WHERE project=? AND id=?",(project,copy_id))
        business.append_audit(db,user,"copy."+("read" if mode=="preview" else "fetch" if mode=="download" else "revoke"),project,copy_id,"脱敏副本")
    if mode=="download":
        return _pdf(handler,row["pdf"])
    result = {"actorId":user["id"],"copyId":copy_id}
    if mode=="preview":
        result["lines"] = json.loads(row["lines"])
    return handler.write_json(200,result)
