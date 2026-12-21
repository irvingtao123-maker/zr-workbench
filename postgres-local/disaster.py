"""Local-only encrypted backups. See README.md before moving a recovery set."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.exceptions import InvalidTag

import disaster_db
from disaster_db import Failure, require

BASE = Path.home()/'Library/Application Support/ZRLocalPG'
WORK = Path(__file__).resolve().parent.parent
from deployment import ROOTS as ORIGINALS, archive_root, OCR_ROOT
FORMAT = 3
LIMIT = 30
RESERVE = 5 * 1024**3
ID = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}')
BLOCK = 1024**2
OVERHEAD = 12 + 16  # nonce + tag
MANUAL = ['cloud-config', 'cloud-data', 'platform-data', 'space-grants', 'integration-data']


def directory(path):
    meta = path.lstat()
    require(path.resolve() == path and stat.S_ISDIR(meta.st_mode) and
            meta.st_uid == os.getuid() and not meta.st_mode & 0o077, 'unsafe_directory')


def regular(path):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid == os.getuid()
            and not meta.st_mode & 0o077 and meta.st_nlink == 1, 'unsafe_file')
    return meta.st_size


@contextmanager
def source(root, relative):
    parts = relative.split('/')
    require(parts and all(p not in ('', '.', '..') for p in parts), 'unsafe_path')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open(root, flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    with os.fdopen(handle, 'rb') as f:
        require(stat.S_ISREG(os.fstat(f.fileno()).st_mode), 'unsafe_source')
        yield f


@contextmanager
def publish(path):
    """Commit by link, never clobber an existing object or snapshot."""
    with tempfile.NamedTemporaryFile(dir=path.parent) as handle:
        yield handle
        handle.flush()
        os.fsync(handle.fileno())
        os.link(handle.name, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def describe(stream):
    stream.seek(0)
    h = hashlib.file_digest(stream, 'sha256')
    size = stream.seek(0, os.SEEK_END)
    stream.seek(0)
    return dict(size=size, sha=h.hexdigest())


def encrypt(key, name, src, dest):
    nonce = os.urandom(12)
    enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    enc.authenticate_additional_data(name.encode())
    dest.write(nonce)
    while chunk := src.read(BLOCK):
        dest.write(enc.update(chunk))
    dest.write(enc.finalize())
    dest.write(enc.tag)


def decrypt(key, name, path, dest=None):
    remaining = regular(path) - OVERHEAD
    require(remaining >= 0, 'truncated')
    digest = hashlib.sha256()
    with source(path.parent, path.name) as f:
        nonce = f.read(12)
        dec = Cipher(algorithms.AES(key), modes.GCM(nonce)).decryptor()
        dec.authenticate_additional_data(name.encode())
        while remaining:
            chunk = f.read(min(remaining, BLOCK))
            require(chunk, 'truncated')
            remaining -= len(chunk)
            raw = dec.update(chunk)
            digest.update(raw)
            if dest is not None:
                dest.write(raw)  # private staging only; not used until authentication succeeds
        dec.finalize_with_tag(f.read(16))
    return digest.hexdigest()


def runtime(work):
    # Named business rules and program files only. Never walk credentials, logs or cloud storage.
    programs = work/'postgres-local'
    allowed = {'db', 'release-v6.json', 'requirements.txt', 'requirements.lock', 'milestones.json', 'govern-advice.json', 'semantic-terms.json',
               'original_readings.json', 'semantic-reviews.json', 'amount_alerts.json'}
    files = {p.name for p in programs.iterdir() if not p.name.startswith(('.', 'test_'))
             and (p.suffix in ('.py', '.sql', '.swift', '.js', '.css', '.html', '.command')
                  or p.name in allowed)}
    require({'db', 'service.py', 'desk.html', 'desk.js', 'desk.css', 'disaster.py',
             'disaster_db.py', 'milestones.json'} <= files, 'missing_runtime')
    for name in sorted(files):
        yield 'postgres-local/' + name
    frontend = programs/'frontend'
    if frontend.exists():
        for name in ('package.json','package-lock.json','tsconfig.json','build.mjs'):
            yield 'postgres-local/frontend/' + name
        for path in sorted((frontend/'src').rglob('*')):
            if path.suffix in ('.ts','.js','.css','.vue'):
                yield path.relative_to(work).as_posix()
    for path in sorted((programs/'support').glob('*')):
        if not path.name.startswith('test_') and (path.suffix in ('.py','.swift') or path.name=='archive-taxonomy.json'):
            yield path.relative_to(work).as_posix()


def dependencies(base, work):
    paths = {'compose':work/'compose.yaml',
             'det':base/'pp6-pages/det.onnx', 'rec':base/'pp6-pages/rec.onnx',
             'labels':OCR_ROOT/'data/ocr-models/PP-OCRv6_medium_rec_infer/inference.yml'}
    out = {}
    for name, path in paths.items():
        if path.is_file() and not path.is_symlink():
            with source(path.parent, path.name) as handle:
                out[name] = describe(handle)
        else:
            out[name] = None
    return dict(manual_volumes=MANUAL, external=out, python=sys.version.split()[0])


def check_space(path, extra):
    require(shutil.disk_usage(path).free >= RESERVE + extra, 'space_reserve')


@contextmanager
def locked(folder, write):
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


class Repository:
    def __init__(self, base=BASE, work=WORK):
        self.base, self.work = base, work
        self.root, self.secret = base/'recovery', base/'recovery.key'
        self.objects, self.index = self.root/'objects', self.root/'manifests'

    @contextmanager
    def opened(self, write=False):
        directory(self.base)
        for folder in (self.root, self.objects, self.index):
            if write:
                folder.mkdir(mode=0o700, exist_ok=True)
            directory(folder)
        with locked(self.root, write):
            if write and not self.secret.exists():
                require(not any(self.index.iterdir()) and not any(self.objects.iterdir()), 'key_missing')
                with publish(self.secret) as f:
                    f.write(os.urandom(32))
            require(regular(self.secret) == 32, 'key_invalid')
            with source(self.base, self.secret.name) as f:
                self.key = f.read()
            try:
                yield self
            finally:
                del self.key

    def ids(self):
        return sorted(p.stem for p in self.index.glob('*.enc') if ID.fullmatch(p.stem))

    def object(self, item):
        require(re.fullmatch('[a-f0-9]{64}', item['sha']) and item['size'] >= 0, 'bad_object')
        return self.objects/hmac.digest(self.key, item['sha'].encode(), 'sha256').hex()

    def store(self, item, src):
        path = self.object(item)
        if path.exists():
            require(regular(path) == item['size'] + OVERHEAD, 'object_size')
            return False
        with publish(path) as out:
            encrypt(self.key, path.name, src, out)
        return True

    def read(self, name, digest=None):
        require(ID.fullmatch(name), 'bad_id')
        path = self.index/(name + '.enc')
        require(regular(path) < 128 * BLOCK, 'manifest_size')
        with source(self.index, path.name) as f:
            actual = describe(f)['sha']
        require(digest is None or hmac.compare_digest(actual, digest), 'wrong_digest')
        out = io.BytesIO()
        decrypt(self.key, name, path, out)
        data = json.loads(out.getvalue())
        require(data['format'] in (1, 2, FORMAT) and data['id'] == name, 'bad_manifest')
        return data, actual

    def check(self, data, deep=True):
        seen = set()
        for item in [data['database'], *data['originals'], *data['programs']]:
            path = self.object(item)
            if item['sha'] not in seen:
                require(regular(path) == item['size'] + OVERHEAD, 'object_size')
                if deep:
                    require(decrypt(self.key, path.name, path) == item['sha'], 'object_mismatch')
                seen.add(item['sha'])

    def result(self, data, digest, state):
        return dict(state=state, format=data['format'], legacy=data['format']<FORMAT, id=data['id'], sha256=digest, snapshots=len(self.ids()),
                    age_seconds=int(time.time()-data['created']), tables=len(data['tables']),
                    rows=sum(t[0] for t in data['tables'].values()), originals=len(data['originals']),
                    unique_originals=len({x['sha'] for x in data['originals']}), uploads=data['uploads'],
                    programs=len(data['programs']), cloud_unlinked=data['cloud_unlinked'],
                    cloud_volumes_backed_up=False, separate_key_required=True,
                    missing_external=[k for k,v in data['dependencies']['external'].items() if not v])

    def latest(self, hours):
        ids = self.ids()
        require(ids, 'no_backup')
        data, digest = self.read(ids[-1])
        self.check(data, deep=False)
        age = time.time()-data['created']
        require(age >= 0, 'clock_reversed')
        return self.result(data, digest, 'ok' if data['format'] == FORMAT and age <= hours * 3600 else 'stale')

    def backup(self, hours=0):
        ids = self.ids()
        if ids:
            latest = self.latest(hours)
            if hours and latest['state'] == 'ok':
                return dict(latest, state='recent')
        require(len(ids) < LIMIT, 'snapshot_limit')
        check_space(self.base, 256*BLOCK)
        now = time.time()
        name = datetime.fromtimestamp(now, timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + os.urandom(6).hex()
        with tempfile.TemporaryFile(dir=self.root) as dump:
            data = disaster_db.snapshot(self.base, dump)
            data.update(format=FORMAT, id=name, created=now, database=describe(dump),
                        programs=[], dependencies=dependencies(self.base, self.work))
            missing = {x['sha']:x['size'] for x in data['originals'] if not self.object(x).exists()}
            check_space(self.base, sum(missing.values()) + data['database']['size'] + 64*BLOCK)
            self.store(data['database'], dump)
        for item in data['originals']:
            external=item['path']=='case-files/zr_workbench/'+item['sha']
            require(external or item['path'].split('/')[0] in ORIGINALS, 'outside_archive')
            with source((__import__('case_store').BASE) if external else archive_root(), item['path']) as f:
                require(describe(f) == dict(sha=item['sha'], size=item['size']), 'original_changed')
                self.store(item, f)
        for path in runtime(self.work):
            with source(self.work, path) as f:
                item = dict(path=path, **describe(f))
                self.store(item, f)
                data['programs'].append(item)
        self.check(data)
        with publish(self.index/(name + '.enc')) as out:
            encrypt(self.key, name, io.BytesIO(json.dumps(data).encode()), out)
        saved, digest = self.read(name)
        require(data == saved, 'manifest_mismatch')
        return self.result(data, digest, 'created')

    def unpack(self, item, target):
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.object(item)
        with target.open('xb') as dest:
            require(decrypt(self.key, path.name, path, dest) == item['sha'], 'object_mismatch')
        with source(target.parent, target.name) as f:
            require(describe(f) == dict(sha=item['sha'], size=item['size']), 'write_mismatch')

    def restore(self, name, digest, retain=False):
        data, digest = self.read(name, digest)
        require(data['format']==FORMAT or (data['format']==2 and 'desk.cloud_archive' not in data['tables']), 'legacy_controls_verify_only')
        self.check(data, deep=False)
        amounts = sum(x['size'] for x in data['originals'] + data['programs'])
        check_space(self.base, amounts + data['database']['size'] + 3*data['db_size'] + 256*BLOCK)
        stage = Path(tempfile.mkdtemp(prefix='dr-', dir=self.base))
        keep = False
        try:
            dump = stage/'database.dump'
            db_home = stage/'pg'
            db_home.mkdir(mode=0o700)
            self.unpack(data['database'], dump)
            for item in data['originals'] + data['programs']:
                if item['path']=='case-files/zr_workbench/'+item['sha']:
                    target=stage/'state'/item['path']
                    if not target.exists():self.unpack(item,target)
                    continue
                parts = item['path'].split('/')
                require(parts[0] in (*ORIGINALS, 'postgres-local') and
                        all(p not in ('', '.', '..') for p in parts), 'unsafe_restore_path')
                folder = 'workspace' if parts[0]=='postgres-local' else 'originals'
                self.unpack(item, stage/folder/item['path'])
            disaster_db.restore(db_home, data, dump)
            dump.unlink()
            result = self.result(data, digest, 'restored' if retain else 'drilled')
            if retain:
                (stage/'workspace/postgres-local/db').chmod(0o700)
                result['staging'] = stage.name
                keep = True
            return result
        finally:
            if not keep and not (stage/'pg/data/postmaster.pid').exists():
                shutil.rmtree(stage)


def status(hours=26):
    try:
        with Repository().opened() as repo:
            return repo.latest(hours)
    except FileNotFoundError:
        return dict(state='missing')
    except BlockingIOError:
        return dict(state='busy')
    except Exception:
        return dict(state='invalid')


def main():
    cli = argparse.ArgumentParser(description='本机加密备份和独立恢复演练')
    sub = cli.add_subparsers(dest='command', required=True)
    sub.add_parser('status').add_argument('--max-hours', type=int, default=26)
    sub.add_parser('backup').add_argument('--if-older', type=int, default=0)
    for command in ('verify', 'drill', 'restore'):
        subcli = sub.add_parser(command)
        subcli.add_argument('id')
        subcli.add_argument('digest')
    args = cli.parse_args()
    if args.command == 'status':
        return status(args.max_hours)
    with Repository().opened(args.command == 'backup') as repo:
        if args.command == 'backup':
            require(0 <= args.if_older <= 720, 'bad_interval')
            return repo.backup(args.if_older)
        if args.command == 'verify':
            data, digest = repo.read(args.id, args.digest)
            repo.check(data)
            return repo.result(data, digest, 'verified')
        return repo.restore(args.id, args.digest, args.command == 'restore')


if __name__ == '__main__':
    os.umask(0o077)
    for name in tuple(os.environ):
        if name.startswith("PG"):
            os.environ.pop(name)
    try:
        result = main()
    except Failure as exc:
        result = dict(state='failed', reason=str(exc))
    except Exception as exc:
        result = dict(state='failed', reason='tag' if isinstance(exc, InvalidTag) else type(exc).__name__)
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result['state'] in ('ok', 'created', 'recent', 'verified', 'drilled', 'restored') else 1)
