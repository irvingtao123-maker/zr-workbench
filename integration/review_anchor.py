"""Bounded original-page rendering and version-specific review selectors."""
import base64
from pathlib import Path
import re
import subprocess
import tempfile

from server import ApiError


def checked(value, location):
    if value is None:
        return None
    if not isinstance(value, dict) or not location:
        raise ApiError(400, "证据位置无效")
    kind = value.get("kind")
    purpose = value.get("purpose")
    quote = value.get("quote")
    if purpose not in ("合同约定", "资金凭证", "待补材料", "其他依据") or not isinstance(quote, str) or len(quote) > 2000:
        raise ApiError(400, "请核对证据用途和原文摘录")
    allowed = {"kind", "purpose", "quote"}
    if kind == "page":
        allowed |= {"page", "rect"}
        page = value.get("page")
        if type(page) is not int or not 1 <= page <= 100000 or location != f"第 {page} 页":
            raise ApiError(400, "PDF 页码无效")
        if quote:
            raise ApiError(400, "引用 PDF 文字请在文字预览中选取，扫描页可记录区域和阅卷意见")
        if "rect" in value:
            rect = value["rect"]
            if (not isinstance(rect, list) or len(rect) != 4
                    or not all(type(v) in (float,int) and 0 <= v <= 1 for v in rect)
                    or min(rect[2:]) <= 0 or rect[0]+rect[2] > 1.000001 or rect[1]+rect[3] > 1.000001):
                raise ApiError(400, "选区须在原页之内")
    elif kind in ("passage", "cell"):
        allowed.add("start")
        if not quote.strip() or type(value.get("start")) is not int or not 0 <= value["start"] <= 60000:
            raise ApiError(400, "请重新选取原文")
        if kind == "cell" and not re.fullmatch(r".+![A-Z]{1,3}[1-9][0-9]{0,6}", location):
            raise ApiError(400, "请指定工作表与单元格")
    else:
        raise ApiError(400, "不支持的证据位置")
    if value.keys() - allowed:
        raise ApiError(400, "证据位置包含无效字段")
    return value


def pdf_page(body, page, *, render):
    """Poppler applies CropBox and rotation before scaling the selected page."""
    with tempfile.TemporaryDirectory() as tmp:
        if isinstance(body, Path):
            source = body
        else:
            source = Path(tmp, "file.pdf")
            source.write_bytes(body)
        try:
            info = subprocess.run(["pdfinfo", str(source)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  check=True, timeout=12)
            match = re.search(rb"^Pages:\s+(\d+)\s*$", info.stdout, re.M)
            if not match or not 1 <= page <= int(match[1]):
                raise ApiError(400, "此版本中没有该页")
            if not render:
                return
            prefix = Path(tmp, "page")
            subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile", "-cropbox",
                            "-scale-to", "1400", "-jpeg", str(source), str(prefix)],
                           check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            jpeg = prefix.with_suffix(".jpg").read_bytes()
        except FileNotFoundError:
            raise ApiError(503, "原页预览组件不可用，可下载原件查阅") from None
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            raise ApiError(422, "此 PDF 无法生成原页，请下载原件查阅") from None
    return {"pages":int(match[1]), "page":page,
            "image":"data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")}


def version_page(cloud, meta, page, *, render):
    from managed_space import UPLOAD_LIMIT_MIB
    from office_ingest import size_limit
    size = meta.get("size")
    if size is not None and size <= size_limit(meta["name"]):
        return pdf_page(read_version(cloud, meta, meta["name"]), page, render=render)
    limit = UPLOAD_LIMIT_MIB * 1024 * 1024
    if size is not None and size > limit:
        raise ApiError(413, "原件超过页面预览上限，可下载查阅")
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp, "source.pdf")
        copied = 0
        with source.open("wb") as target, cloud.download(meta["id"], meta["etag"]) as response:
            while block := response.read(1024 * 1024):
                copied += len(block)
                if copied > limit:
                    raise ApiError(413, "原件超过页面预览上限，可下载查阅")
                target.write(block)
        if size is not None and copied != size:
            raise ApiError(502, "原件传输不完整，请重新打开")
        return pdf_page(source, page, render=render)


def read_version(cloud, meta, name):
    from office_ingest import size_limit
    limit = size_limit(name)
    if (meta.get("size") or 0) > limit:
        raise ApiError(413, "文件超过预览上限，请下载后手工记录位置")
    with cloud.download(meta["id"], meta["etag"]) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ApiError(413, "文件超过预览上限，请下载后手工记录位置")
    return body


def verify(cloud, meta, name, location, anchor, *, masked=False):
    from analysis import _segments, AnalysisError
    if anchor["kind"] == "page":
        if Path(name).suffix.lower() != ".pdf":
            raise ApiError(400, "此文件没有 PDF 原页")
        version_page(cloud, meta, anchor["page"], render=False)
        return
    body = read_version(cloud, meta, name)
    try:
        segments = _segments(name, body, allow_ocr=False, cell_locations=True)
    except AnalysisError as exc:
        raise ApiError(exc.status, "无法核对原文，请下载后手工记录位置") from None
    start, quote = anchor["start"], anchor["quote"]
    if masked:
        from case_redact import display_lines
        lines = display_lines([{"location":k,"text":v} for k,v in segments.items()])
        matches = [line["text"] for line in lines if line["location"]==location]
        # Two sheets may have the same label after masking; never guess which one.
        source = matches[0] if len(matches)==1 else ""
    else:
        source = segments.get(location,"")
    if source[start:start+len(quote)] != quote:
        raise ApiError(409, "引文与此版本的位置不符，请重新选取")
