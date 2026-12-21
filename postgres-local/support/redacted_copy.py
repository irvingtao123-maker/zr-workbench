"""Offline OCR using macOS Vision when available."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

MAX_TEXT = 3_000_000
_HERE = Path(__file__).resolve().parent
_OCR_BUILD_LOCK = threading.Lock()


class RedactionUnavailable(ValueError):
    """Only fixed, non-identifying messages are passed to the local API."""


def _run(args, *, body=None, timeout=60, limit=MAX_TEXT * 4):
    with tempfile.TemporaryFile() as out:
        result = subprocess.run(args, input=body, stdout=out, stderr=subprocess.DEVNULL, timeout=timeout)
        if result.returncode or out.tell() > limit:
            raise RedactionUnavailable("此资料无法可靠提取纯文本，暂不提供阅读副本。")
        out.seek(0)
        return out.read()


def _ocr(source, indices, cache):
    if not indices or sys.platform != "darwin" or not shutil.which("swiftc"):
        return {}
    script = _HERE / "scan_text.swift"
    executable = cache / ("vision-" + hashlib.sha256(script.read_bytes()).hexdigest()[:16])
    try:
        with _OCR_BUILD_LOCK:
            if not executable.is_file():
                with tempfile.TemporaryDirectory(dir=cache) as build:
                    target = Path(build) / "reader"
                    _run(["/usr/bin/swiftc", "-module-cache-path", str(Path(build) / "modules"),
                          str(script), "-o", str(target)], timeout=100)
                    target.chmod(0o700)
                    os.replace(target, executable)
        # Each line represents a completed page. Preserve those pages even when a long scan times out.
        with tempfile.TemporaryFile() as out:
            try:
                subprocess.run([str(executable), str(source), ",".join(map(str, indices))], stdout=out,
                               stderr=subprocess.DEVNULL, timeout=min(240, 30 + 6 * len(indices)))
            except subprocess.TimeoutExpired:
                pass
            out.seek(0)
            result = {}
            for line in out.read(4 * MAX_TEXT).splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row["page"] in indices and len(row["text"].strip()) >= 4:
                    result[row["page"]] = row["text"].strip()
            return result
    except (OSError, subprocess.SubprocessError, RedactionUnavailable):
        return {}
