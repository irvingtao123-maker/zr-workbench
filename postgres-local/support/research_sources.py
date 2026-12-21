"""Read bounded local text fragments. No external search or remote access."""
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
import re
import shutil
import subprocess
import tempfile
import zipfile

MIB = 1024 * 1024
MAX_UPLOAD = 32 * MIB
MAX_TEXT = 600_000
MAX_PDF_PAGES = 80
OFFICE_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _text(value):
    return " ".join(str(value or "").split())


def _pdf_fragments(body, warnings):
    if not body.startswith(b"%PDF-"):
        raise ValueError("文件内容与 PDF 格式不符。")
    binary = shutil.which("pdftotext")
    if not binary:
        raise ValueError("缺少 PDF 文字读取器 pdftotext，尚未读取这份文件。")
    # Use an OS-backed file so a pathological text layer cannot fill process memory.
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run([binary, "-enc", "UTF-8", "-layout", "-f", "1",
                                     "-l", str(MAX_PDF_PAGES + 1), "-", "-"], input=body,
                                    stdout=output, stderr=subprocess.DEVNULL, timeout=18)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError("PDF 文字读取失败或超时。") from exc
        if result.returncode:
            raise ValueError("PDF 无法读取，可能损坏或已加密。")
        output.seek(0)
        content = output.read(MAX_TEXT * 4 + 1)
    text = content.decode("utf-8", errors="replace")
    pages = text.split("\f")
    if len(pages) > MAX_PDF_PAGES and any(p.strip() for p in pages[MAX_PDF_PAGES:]):
        warnings.append("仅核对了 PDF 前 80 页。")
    if len(content) > MAX_TEXT * 4 or len(text) > MAX_TEXT:
        warnings.append("正文较长，仅核对了前 60 万个字符。")
    remaining = MAX_TEXT
    for index, page in enumerate(pages[:MAX_PDF_PAGES], 1):
        if remaining <= 0:
            break
        for line in page[:remaining].splitlines():
            if line.strip():
                yield "第 %d 页" % index, line.strip()
        remaining -= len(page)


def _office_fragments(body, ext, raw_cells=False, reading=False):
    try:
        archive = zipfile.ZipFile(BytesIO(body))
    except (ValueError, zipfile.BadZipFile) as exc:
        raise ValueError("Office 文件无法读取，可能已损坏或加密。") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > 1500 or sum(i.file_size for i in infos) > 96 * MIB:
            raise ValueError("Office 文件解压规模超过读取上限。")

        def xml(path):
            info = archive.getinfo(path)
            if info.file_size > 12 * MIB:
                raise ValueError("Office 正文超过读取上限。")
            raw = archive.read(info)
            if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
                raise ValueError("Office XML 含不受支持的实体。")
            return ET.fromstring(raw)

        try:
            if ext == ".docx":
                root = xml("word/document.xml")
                for i, para in enumerate(root.iterfind(".//{*}p"), 1):
                    text = "".join(t.text or "" for t in para.iterfind(".//{*}t"))
                    if text.strip():
                        yield "第 %d 段" % i, text
                return

            book = xml("xl/workbook.xml")
            relations = {r.get("Id"):r.get("Target", "") for r in xml("xl/_rels/workbook.xml.rels")
                         if r.get("TargetMode", "") != "External"}
            strings = []
            if "xl/sharedStrings.xml" in archive.namelist():
                strings = ["".join(t.text or "" for t in item.iterfind(".//{*}t"))
                           for item in xml("xl/sharedStrings.xml")]
            for sheet in book.iterfind(".//{*}sheet"):
                if reading and sheet.get("state", "visible") != "visible":
                    continue
                target = relations.get(sheet.get(OFFICE_REL), "").lstrip("/")
                path = target if target.startswith("xl/") else "xl/" + target
                if not re.fullmatch(r"xl/worksheets/[A-Za-z0-9_-]+\.xml", path):
                    continue
                headers = {}
                for index, row in enumerate(xml(path).iterfind(".//{*}row"), 1):
                    values = {}
                    for cell in row.iterfind("{*}c"):
                        column = re.match(r"[A-Z]+", cell.get("r", ""))
                        if not column:
                            continue
                        kind = cell.get("t")
                        if kind == "inlineStr":
                            value = "".join(t.text or "" for t in cell.iterfind(".//{*}t"))
                        else:
                            value = cell.findtext("{*}v", "")
                            if kind == "s":
                                n = int(value)
                                if not 0 <= n < len(strings):
                                    raise ValueError("表格字符串索引无效。")
                                value = strings[n]
                        if value:
                            values[column.group()] = _text(value)
                    location = "%s · 第 %s 行" % (sheet.get("name", "工作表"), row.get("r", index))
                    if reading:
                        # Keep the source columns alongside cell text until each row has been masked.
                        for col, val in values.items():
                            yield location + "\t" + col, val
                        continue
                    if raw_cells:
                        for value in values.values():
                            yield location, value
                        continue
                    mapped = {col:HEADER_KIND[val] for col, val in values.items() if val in HEADER_KIND}
                    if mapped:
                        headers = mapped
                        continue
                    # A single cell below a multi-column table is often a footer.
                    # Its own words may still contain candidates, but it has no row context.
                    for col, val in values.items():
                        name = headers.get(col) if len(values) > 1 or len(headers) == 1 else None
                        yield location, (name + "：" if name else "") + val
        except (KeyError, ET.ParseError, RuntimeError, zipfile.BadZipFile, IndexError) as exc:
            raise ValueError("Office 正文结构无法读取。") from exc


LABELS = {
    "product": ("信托产品名称", "信托计划名称", "产品全称", "产品名称", "信托产品", "信托计划", "产品"),
    "asset": ("底层资产名称", "处置标的名称", "标的名称", "资产名称", "底层资产", "处置标的", "投向标的", "投资标的", "标的"),
    "party": ("出售方", "出售人", "出卖人", "融资方", "借款人", "受让方", "担保方", "担保人", "项目公司", "受托人", "甲方", "乙方"),
}
HEADER_KIND = {label:{"product":"产品", "asset":"标的", "party":"项目公司"}[kind]
               for kind, labels in LABELS.items() for label in labels}


def document_fragments(filename, file_bytes, warnings, raw_cells=False, reading=False):
    if not isinstance(file_bytes, bytes) or not 0 < len(file_bytes) <= MAX_UPLOAD:
        raise ValueError("本机读取支持单份不超过 32 MiB 的非空文件。")
    name = Path(str(filename)).name
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        fragments = _pdf_fragments(file_bytes, warnings)
    elif ext in (".xlsx", ".docx"):
        fragments = _office_fragments(file_bytes, ext, raw_cells=raw_cells, reading=reading)
    elif ext == ".txt":
        try:
            content = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                content = file_bytes.decode("gb18030")
            except UnicodeDecodeError as exc:
                raise ValueError("文本编码无法读取，请使用 UTF-8。") from exc
        fragments = (("第 %d 行" % i, line) for i, line in enumerate(content.splitlines(), 1))
    else:
        raise ValueError("本机读取支持 PDF、DOCX、XLSX 和 TXT。")
    text_size = 0
    for location, line in fragments:
        remaining = MAX_TEXT - text_size
        if len(line) > remaining:
            warnings.append("正文较长，仅核对了前 60 万个字符。")
            if remaining:
                yield location, line[:remaining]
            break
        text_size += len(line)
        yield location, line
