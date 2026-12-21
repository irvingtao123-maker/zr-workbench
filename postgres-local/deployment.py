"""Private deployment metadata. A checkout alone cannot select a live project."""
from pathlib import Path
from uuid import UUID
import json
import os
import re
import stat

REPO = Path(__file__).resolve().parents[1]
HOME = Path.home() / 'Library/Application Support/ZRLocalPG'


def private_bytes(path, limit=32768):
    path = Path(path)
    if not path.is_absolute() or path.resolve().is_relative_to(REPO) or path.resolve() != path:
        raise ValueError('需要仓库外的绝对路径，不接受软链接')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or
                meta.st_mode & 0o077 or meta.st_nlink != 1 or meta.st_size > limit):
            raise ValueError('私有文件权限或大小不符合要求')
        data = f.read(limit+1)
        if len(data)>limit:
            raise ValueError('私有文件过大')
        return data


def load():
    path = os.environ.get('ZR_DEPLOYMENT')
    if not path:
        return {}
    data = json.loads(private_bytes(path))
    if not isinstance(data, dict):
        raise ValueError('私有配置格式不正确')
    trace = data.get('trace', {})
    if not isinstance(trace, dict):
        raise ValueError('追踪配置格式不正确')
    if trace:
        seq = trace.get('sequences')
        if (not all(isinstance(trace.get(k), str) and trace[k].strip()
                    for k in ('label', 'bank', 'report_label', 'principal'))
                or not re.fullmatch(r'\d{1,18}(?:\.\d{1,2})?', trace['principal'])
                or not isinstance(seq, list) or not seq
                or any(type(i) is not int or i < 1 for i in seq)
                or sorted(set(seq)) != seq
                or not isinstance(trace.get('supporting_files', {}), dict)):
            raise ValueError('追踪配置不完整')
    return data


SETTINGS = load()
PROJECT = str(UUID(SETTINGS['project_id'])) if SETTINGS else None
ROOTS = tuple(SETTINGS.get('originals', ()))
if SETTINGS and (not isinstance(SETTINGS['originals'], list) or not ROOTS or len(ROOTS) != len(set(ROOTS)) or any(
        not isinstance(s, str) or not s or s in ('.','..','postgres-local') or
        Path(s).name != s or '\\' in s for s in ROOTS)):
    raise ValueError('原件目录名单不符合要求')


def exclusion():
    token = SETTINGS.get('private_exclusion')
    # The only substitution allowed inside a migration or a regex.
    if not isinstance(token,str) or not re.fullmatch(r'[一-龥]{2,16}', token):
        raise RuntimeError('未配置本机排除规则')
    return token


def archive_root():
    path = Path(SETTINGS.get('archive_root',''))
    if (not path.is_absolute() or not path.is_dir() or path.resolve()!=path or
            path.is_relative_to(REPO) or not ROOTS or any((path/s).resolve().is_relative_to(REPO) for s in ROOTS)):
        raise RuntimeError('案卷须位于仓库外的受控目录')
    return path


def ready():
    if not PROJECT:
        raise RuntimeError('未配置本机项目')
    exclusion()
    archive_root()


def migration(script):
    marker = '__PRIVATE_EXCLUSION__'
    if script.count(marker) != 1:
        raise ValueError('缺少唯一的受限替换标识')
    return script.replace(marker, exclusion())


OCR_ROOT = Path(os.environ.get('ZR_OCR_ROOT', HOME/'ocr'))
CLOUD_HOME = Path(os.environ.get('ZR_CLOUD_HOME', REPO/'.local'))
