"""Bounded local Tesseract OCR for raster images and blank PDF text layers."""
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import subprocess
import tempfile
import threading
import time


MAX_PIXELS = 18_000_000
MAX_SIDE = 10_000
MAX_SCAN_PAGES = 8
PDF_OCR_SECONDS = 90
_OCR_WORKERS = threading.BoundedSemaphore(2)


class OcrError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def _dimensions(body, suffix):
    if suffix == ".png" and body[:8] == b"\x89PNG\r\n\x1a\n" and body[12:16] == b"IHDR" and len(body) >= 33:
        if b"acTL" in body[:body.find(b"IDAT")]:
            raise OcrError("动画 PNG 不支持逐帧识别，请导出静态图片。")
        return struct.unpack_from(">II", body, 16)
    if suffix in (".jpg", ".jpeg") and body.startswith(b"\xff\xd8"):
        off = 2
        while off + 4 <= len(body) and body[off] == 255:
            while off < len(body) and body[off] == 255:
                off += 1
            if off + 3 > len(body):
                break
            code = body[off]
            off += 1
            if code in (0xda, 0xd9):  # The frame dimensions precede entropy data.
                break
            size = int.from_bytes(body[off:off+2], "big")
            if size < 2 or off + size > len(body):
                break
            if code in (0xc0, 0xc1, 0xc2) and size >= 8:
                height, width = struct.unpack_from(">HH", body, off + 3)
                return width, height
            off += size
    raise OcrError("图片格式损坏或不支持，请提供有效的 PNG 或 JPEG。")


def _run(tool, args, seconds):
    binary = shutil.which(tool)
    if not binary:
        raise OcrError(f"当前服务未安装本地 OCR 组件 {tool}。", 503)
    if seconds < 1:
        raise OcrError("本地 OCR 达到时间上限，请按页拆分后重试。", 413)
    # Limit individual native decoders without applying process-wide limits inside the threaded web server.
    limits = ["ulimit -t 25", "ulimit -f 32768"]
    if sys.platform.startswith("linux"):
        limits.append("ulimit -v 786432")
    limit_cmd = " && ".join([*limits, 'exec "$@"'])
    deadline = time.monotonic() + seconds
    if not _OCR_WORKERS.acquire(timeout=min(3, seconds)):
        raise OcrError("本地 OCR 正忙，请稍后重试。", 503)
    try:
        result = subprocess.run(["sh", "-c", limit_cmd, "local-ocr", binary, *args],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=max(0.01, min(30, deadline - time.monotonic())), env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    except subprocess.TimeoutExpired:
        raise OcrError("本地 OCR 达到时间上限，请裁剪图片或按页拆分后重试。", 413) from None
    finally:
        _OCR_WORKERS.release()
    if result.returncode:
        raise OcrError("本地 OCR 无法读取图像，请检查图片、PDF 及中英文识别语言包。")


def _recognize(image, prefix, label, deadline):
    output = prefix.with_suffix(".txt")
    # Auto layout for pages, sparse mode if automatic layout missed all words on a screenshot.
    for mode in ("3", "11"):
        _run("tesseract", [str(image), str(prefix), "-l", "chi_sim+eng", "--psm", mode], deadline - time.monotonic())
        if not output.is_file():
            raise OcrError("本地 OCR 没有生成文字结果。")
        if output.stat().st_size > 256_000:
            raise OcrError("单页 OCR 文字超过上限，请拆分图片。", 413)
        content = output.read_text(encoding="utf-8")
        if any(char.isalnum() for char in content):
            break
    else:
        return []
    lines = []
    for i, raw in enumerate(content.splitlines(), 1):
        text = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", raw.strip())
        if text:
            lines.append((f"{label} · OCR 第 {i} 行", text))
    return lines


def extract_image(body, suffix):
    width, height = _dimensions(body, suffix)
    if min(width, height) < 1 or max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise OcrError("图片超过 OCR 尺寸上限（最长边 10,000 像素、总计 1,800 万像素）。", 413)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / ("source" + suffix)
        source.write_bytes(body)
        return _recognize(source, Path(folder) / "recognized", "图片", time.monotonic() + 30)


def extract_scan_page(pdf, page, folder, deadline):
    prefix = Path(folder) / "scan"
    _run("pdftoppm", ["-f", str(page), "-l", str(page), "-singlefile", "-scale-to", "2200", "-gray",
                      str(pdf), str(prefix)], deadline - time.monotonic())
    image = prefix.with_suffix(".pgm")
    if not image.is_file():
        raise OcrError(f"第 {page} 页无法生成为 OCR 图像。")
    return _recognize(image, Path(folder) / "recognized", f"第 {page} 页", deadline)
