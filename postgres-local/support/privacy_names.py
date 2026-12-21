"""Mask configured names and aliases for this deployment. No built-in identities."""
import json
import os
from pathlib import Path
import re
import stat
import unicodedata
from urllib.parse import quote, unquote

ALIAS = "[已遮盖]"
_ROOT = Path(__file__).resolve().parents[2]
_ENCODED = re.compile(
    r"%(?:[0-7][a-f0-9]|[cd][a-f0-9]%[89ab][a-f0-9]|e[a-f0-9](?:%[89ab][a-f0-9]){2}|"
    r"f[0-4](?:%[89ab][a-f0-9]){3})|\\u([a-f0-9]{4})|&#(?:x([a-f0-9]{1,6})|(\d{1,7}));",
    re.I,
)


class PrivacyRulesUnavailable(RuntimeError):
    """Stop preview, review and release until local rules are available."""


def _read():
    path = Path(os.environ.get("ZR_PRIVACY_RULES", ""))
    if not path.is_absolute() or path.resolve().is_relative_to(_ROOT):
        raise ValueError()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError()
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError()
    return json.loads(raw.decode("utf-8"))


def _flatten(value):
    """Return searchable characters and the corresponding spans in the original."""
    letters, spans = [], []
    pos = 0
    while pos < len(value):
        char = value[pos]
        end = pos + 1
        match = _ENCODED.match(value, pos) if char in "%&\\" else None
        if match:
            if char == "%":
                char = unquote(match[0])
            else:
                number = int(match[3], 10) if match[3] else int(match[1] or match[2], 16)
                char = chr(number) if number <= 0x10ffff else ""
            end = match.end()
        for normalized in unicodedata.normalize("NFKD", char).casefold():
            if normalized.isalnum():
                letters.append(normalized)
                spans.append((pos, end))
        pos = end
    return "".join(letters), spans


def _names():
    try:
        data = _read()
        if not isinstance(data, dict) or set(data) != {"names"}:
            raise ValueError()
        values = data["names"]
        if not isinstance(values, list) or not 1 <= len(values) <= 256:
            raise ValueError()
        names = set()
        for text in values:
            if not isinstance(text, str) or not text.isprintable() or len(text) > 128:
                raise ValueError()
            name = _flatten(text)[0]
            if len(name) < 2 or name in _flatten(ALIAS)[0]:
                raise ValueError()
            names.add(name)
        return names
    except (OSError, RuntimeError, ValueError, UnicodeError):
        raise PrivacyRulesUnavailable("项目脱敏规则未就绪，已暂停共享") from None


def mask_text(value):
    names = _names()
    folded, spans = _flatten(value)
    # Combine overlaps across aliases before editing the text. Unmatched encoded
    # text is copied verbatim and never decoded into executable markup.
    ranges = {}
    for name in names:
        at = folded.find(name)
        while at != -1:
            left = spans[at][0]
            right = spans[at + len(name) - 1][1]
            ranges[left] = max(right, ranges.get(left, 0))
            at = folded.find(name, at + 1)
    output = []
    offset = 0
    for left, right in sorted(ranges.items()):
        if left >= offset:
            output.extend([value[offset:left], quote(ALIAS) if value[left] == "%" else ALIAS])
        offset = max(offset, right)
    output.append(value[offset:])
    return "".join(output)
