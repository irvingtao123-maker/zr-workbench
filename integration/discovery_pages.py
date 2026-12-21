"""本地卷宗阅读。大文件按页提取，不改变外部模型的输入限制。"""
import csv
import io
from pathlib import Path
import re
import subprocess
import tempfile
import sys
import time

import analysis
import case_redact
from ocr import OcrError, extract_scan_page
from server import ApiError

MAX_PAGES = 2000
MAX_TEXT = 4_000_000


def size_limit(name):
    return case_redact._limit(name)


def _run(command, target, seconds=15):
    try:
        with target.open("wb") as out:
            memory = "ulimit -v 786432 && " if sys.platform.startswith("linux") else ""
            subprocess.run(["sh", "-c", memory + 'ulimit -t 12 && ulimit -f 4096 && exec "$@"',
                            "read-pages", *command], stdout=out, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, timeout=seconds, check=True, env={"PATH":"/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin","LC_ALL":"C"})
        return target.read_text(encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        raise analysis.AnalysisError("本地 PDF 解析失败，请检查格式、加密状态或工具。") from None


def _range(path, target, start, end):
    """分段失败时缩小到单页，不丢弃同一批次的其他页。"""
    try:
        raw = _run(["pdftotext","-f",str(start),"-l",str(end),"-enc","UTF-8","-layout",str(path),"-"],target)
        pages = raw.split("\f")
        if pages and not pages[-1].strip():
            pages.pop()
        if len(pages) != end-start+1:
            raise analysis.AnalysisError("页数与正文不符")
        yield from enumerate(pages,start)
    except analysis.AnalysisError:
        if start == end:
            yield start,None
        else:
            mid = (start+end)//2
            yield from _range(path,target,start,mid)
            yield from _range(path,target,mid+1,end)


def _pdf(body, previous, extract):
    # 仅在同项目、同版本、同解析器的重试中复用已提取的结构化候选。
    parts = dict(previous.get("_readPages",{}))
    blank = set(previous.get("coverage",{}).get("blank",[])) if parts else set()
    failed, pending = [], []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder,"read.pdf")
        path.write_bytes(body)
        target = Path(folder,"text")
        info = _run(["pdfinfo",str(path)],target)
        count = re.search(r"^Pages:\s+(\d+)",info,re.M)
        if not count or not 0 < int(count[1]) <= MAX_PAGES:
            raise analysis.AnalysisError("无法确定页数或超过单卷 2000 页，请分卷。",413)
        total = int(count[1])
        deadline = time.monotonic()+90
        cursor, used, scans = 1, 0, 0
        while cursor <= total:
            if str(cursor) in parts or cursor in blank:
                cursor+=1
                continue
            end=cursor
            while end < min(total,cursor+15) and str(end+1) not in parts and end+1 not in blank:
                end+=1
            for page,text in _range(path,target,cursor,end):
                if text is None:
                    failed.append(page)
                    continue
                if text.strip():
                    seg = {f"第 {page} 页 · 第 {i} 行":line.strip() for i,line in enumerate(text.splitlines(),1) if line.strip()}
                elif scans>=8 or time.monotonic()>=deadline:
                    pending.append(page)
                    continue
                else:
                    scans+=1
                    try:
                        seg=dict(extract_scan_page(path,page,folder,deadline))
                    except OcrError:
                        failed.append(page)
                        continue
                used+=sum(map(len,seg.values()))
                if used > MAX_TEXT or any(len(v)>60000 for v in seg.values()):
                    failed.append(page)
                elif not seg:
                    blank.add(page)
                else:
                    parts[str(page)]=extract(seg)
            cursor=end+1
    result = {key:[] for key in ("products","accounts","facts","mentions","supplements","warnings","fields")}
    for page in sorted(parts,key=int):
        for key in result:
            result[key].extend(parts[page].get(key,[]))
    result["coverage"] = dict(total=total, read=len(parts), failed=failed, pending=pending,
                              blank=sorted(blank), restricted=False)
    if failed or pending:
        result["_readPages"]=parts
    if failed or blank:
        result["warnings"].append(f"未读 {len(failed)} 页，空白或未识别 {len(blank)} 页，请核查。")
    return result


def _xls(body,extract):
    """仅接纳完整解码的行。转换器不保证保留空行，不能冒充原工作表坐标。"""
    try:
        text=case_redact._legacy_output(".xls",body).decode("utf-8",errors="replace")
    except ApiError as exc:
        raise analysis.AnalysisError("旧版表格转换失败，请核对原表。",exc.status) from None
    if len(text)>MAX_TEXT:
        raise analysis.AnalysisError("旧版表格超过本机阅读上限。",413)
    cells,failed,blank={},[],[]
    n=0
    def column(num):
        code=""
        while num:
            num,digit=divmod(num-1,26)
            code=chr(65+digit)+code
        return code
    try:
        for page,sheet in enumerate(text.split("\f"),1):
            if not sheet.strip():
                continue
            for row in csv.reader(io.StringIO(sheet),strict=True):
                n+=1
                if n>100000 or len(row)>16384:
                    raise analysis.AnalysisError("旧版表格行列超过读取上限。",413)
                if any(len(v)>60000 or re.search(r"[\x00-\x08\x0b\x0e-\x1f\ufffd]",v) for v in row):
                    failed.append(n)
                    continue
                if not any(v.strip() for v in row):
                    blank.append(n)
                for i,v in enumerate(row,1):
                    if v.strip():
                        if len(cells)>=100000:
                            raise analysis.AnalysisError("旧版表格单元格超过读取上限。",413)
                        cells[f"转换表{page}!{column(i)}{n}"]=v.strip()
    except csv.Error:
        raise analysis.AnalysisError("旧版表格无法确定记录边界，请核对原表。") from None
    if not n:
        raise analysis.AnalysisError("旧版表格没有可读取记录。")
    result=extract(cells)
    result["warnings"].append("按旧表转换结果顺序编号，须核对原件。含乱码的行已整行排除。")
    result["coverage"]=dict(unit="row",total=n,read=n-len(failed)-len(blank),failed=failed,
                            pending=[],blank=blank,restricted=False)
    return result


def read(name,body,previous,extract):
    suffix=Path(name).suffix.lower()
    if not body or len(body)>size_limit(name):
        raise analysis.AnalysisError("原件为空或超出本地读取上限。",413)
    restricted=bool(case_redact._ID_FILE.search(name))
    if restricted:
        result=extract({})
    elif suffix==".pdf":
        return _pdf(body,previous,extract)
    elif suffix==".xls":
        return _xls(body,extract)
    elif suffix in (".doc",".zip",".tif",".tiff"):
        try:
            try:
                rows=case_redact._records(name,body)
                converted=False
            except ApiError as exc:
                # 只在本机发现流程兼容有 Word 主流的旧 OLE 文档，不改变签发和阅读副本流程。
                if (suffix!=".doc" or exc.status!=422 or not body.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
                        or "WordDocument".encode("utf-16-le") not in body
                        or any(n.encode("utf-16-le") in body for n in ("EncryptedPackage","EncryptionInfo"))):
                    raise
                rows=case_redact._legacy(".doc",body,alternate_word=True)
                converted=True
            result=extract(dict(rows))
            if converted:
                result["warnings"].append("旧版 Word 由备用转换器取文，请对照原件复核内容和位置。")
        except ApiError as exc:
            raise analysis.AnalysisError("旧版文档或压缩件不可读，请转换后重试。",exc.status) from None
    else:
        if suffix in (".png",".jpeg",".jpg"):
            if body.startswith(b"\xff\xd8"):
                name="source.jpg"
            elif body.startswith(b"\x89PNG\r\n\x1a\n"):
                name="source.png"
        warnings=[]
        seg=analysis._segments(name,body,warnings=warnings,cell_locations=suffix in (".xlsx",".csv"),
                               local_discovery=True)
        result=extract(seg)
        result["warnings"].extend(warnings)
    result["coverage"]=dict(total=1,read=int(not restricted),blank=[],failed=[],pending=[],restricted=restricted)
    return result
