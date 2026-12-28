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
LEGACY = not Path(__file__).with_name('deployment.py').is_file()
if LEGACY:
    # Installed copies predate deployment.py. Private paths stay outside the source tree.
    import local_roots
    ORIGINALS = local_roots.ORIGINALS
    OCR_ROOT = Path(getattr(local_roots, 'OCR_ROOT', BASE/'ocr'))

    def archive_root():
        return WORK
else:
    from deployment import ROOTS as ORIGINALS, archive_root, OCR_ROOT

LEGACY_SUPPORT = '中融工作台演示版'
LEGACY_FILES = ('archive_classification.py', 'research_sources.py', 'privacy_names.py', 'archive-taxonomy.json',
                'redacted_copy.py', 'case_reading.py', 'local_case.py', 'case_evidence.py', 'scan_text.swift')
FORMAT = 4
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
    if LEGACY and not (programs/'support').exists():
        for name in LEGACY_FILES:
            yield f'{LEGACY_SUPPORT}/{name}'
    for path in sorted((programs/'support').glob('*')):
        if not path.name.startswith('test_') and (path.suffix in ('.py','.swift') or path.name=='archive-taxonomy.json'):
            yield path.relative_to(work).as_posix()


def dependencies(base, work):
    paths = {'compose':work/('OpenCloud联调/compose.yaml' if LEGACY else 'compose.yaml'),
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


def databases(data):
    projects = data.get('projects', {})
    if data['format'] >= 4:
        require('projects' in data and 'registry' in data, 'incomplete_manifest')
    require(isinstance(projects, dict) and all(disaster_db.PROJECT.fullmatch(name)
            for name in projects), 'unexpected_project')
    return {disaster_db.DB: data, **projects}


def registry_paths(names):
    paths = {'projects/active-project', 'projects/zr_workbench.since'}
    for name in names:
        require(disaster_db.PROJECT.fullmatch(name), 'unexpected_project')
        paths.add(f'projects/{name}.since')
        paths.update(f'projects/{name}/{leaf}' for leaf in ('owner.json', 'work-project', 'trial'))
    return paths


def registry(base, names):
    """Read only routing metadata. In particular, never walk legacy password files."""
    entries = {}
    owners = set()
    required = set()
    folder = base/'projects'
    if folder.is_symlink():
        raise Failure('unsafe_registry')
    if folder.exists():
        for path in folder.iterdir():
            if disaster_db.PROJECT.fullmatch(path.name):
                require(not path.is_symlink() and path.is_dir(), 'unsafe_registry')
                if (path/'owner.json').exists() or (path/'work-project').exists():
                    require(path.name in names, 'missing_project_database')
    for path in sorted(registry_paths(names)):
        try:
            with source(base, path) as handle:
                body = handle.read(8193)
                require(len(body) <= 8192, 'invalid_registry')
        except FileNotFoundError:
            continue
        if path == 'projects/active-project':
            active = body.decode().strip()
            require(active in names, 'missing_active_project')
            required.add(active)
        elif path.endswith('.since'):
            datetime.fromisoformat(body.decode().strip())
        elif path.endswith('/owner.json'):
            info = json.loads(body)
            require(isinstance(info, dict) and set(info) == {'login','cloud'}
                    and isinstance(info['login'], str) and bool(info['login'].strip())
                    and isinstance(info['cloud'], bool), 'invalid_owner')
            owners.add(path.split('/')[1])
        else:
            require(body == b'', 'invalid_project_marker')
            # A historical trial may intentionally have no owner. Preserve it
            # offline without importing old credentials or creating a grant.
            if path.endswith('/work-project'):
                required.add(path.split('/')[1])
        entries[path] = body
    require(required <= owners, 'missing_owner')
    return entries


def metadata(entries):
    return [dict(path=path, **describe(io.BytesIO(body))) for path, body in entries.items()]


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
            self.writing=write
            try:
                yield self
            finally:
                self.writing=False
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

    def read(self, name, digest=None, *, folder=None):
        require(ID.fullmatch(name), 'bad_id')
        folder = folder or self.index
        path = folder/(name + '.enc')
        require(regular(path) < 128 * BLOCK, 'manifest_size')
        with source(folder, path.name) as f:
            actual = describe(f)['sha']
        require(digest is None or hmac.compare_digest(actual, digest), 'wrong_digest')
        out = io.BytesIO()
        decrypt(self.key, name, path, out)
        data = json.loads(out.getvalue())
        require(data['format'] in (1, 2, 3, FORMAT) and data['id'] == name, 'bad_manifest')
        return data, actual

    def check(self, data, deep=True):
        seen = set()
        items = [*data['programs'], *data.get('registry', [])]
        for part in databases(data).values():
            items.extend([part['database'], *part['originals']])
        if data.get('platform'):
            items.extend(data['platform']['objects'].values())
        allowed = registry_paths(data.get('projects', {}))
        for entry in data.get('registry', []):
            require(entry['path'] in allowed, 'invalid_registry_path')
            allowed.remove(entry['path'])
        for item in items:
            path = self.object(item)
            require(regular(path) == item['size'] + OVERHEAD, 'object_size')
            if item['sha'] not in seen:
                if deep:
                    require(decrypt(self.key, path.name, path) == item['sha'], 'object_mismatch')
                seen.add(item['sha'])

    def result(self, data, digest, state):
        parts = databases(data).values()
        originals = [x for part in parts for x in part['originals']]
        return dict(state=state, format=data['format'], legacy=data['format']<FORMAT, id=data['id'], sha256=digest, snapshots=len(self.ids()),
                    age_seconds=int(time.time()-data['created']), databases=len(parts),
                    projects=len(parts)-1, registry_files=len(data.get('registry', [])),
                    tables=sum(len(p['tables']) for p in parts),
                    rows=sum(t[0] for p in parts for t in p['tables'].values()), originals=len(originals),
                    unique_originals=len({x['sha'] for x in originals}), uploads=sum(p['uploads'] for p in parts),
                    programs=len(data['programs']), cloud_unlinked=sum(p['cloud_unlinked'] for p in parts),
                    cloud_volumes_backed_up=bool(data.get("platform")), separate_key_required=True,
                    missing_external=[k for k,v in data['dependencies']['external'].items() if not v])

    def latest(self, hours):
        ids = self.ids()
        require(ids, 'no_backup')
        # The suffix is random. Compare the authenticated sub-second times of
        # all manifests from the last second, including an immediate retry.
        newest_second=ids[-1].split('-',1)[0]
        data, digest = self.read(ids[-1])
        ambiguous=False
        for candidate in reversed(ids[:-1]):
            if not candidate.startswith(newest_second+'-'):
                break
            other,checksum=self.read(candidate)
            if other['created']>data['created']:
                data,digest,ambiguous=other,checksum,False
            elif other['created']==data['created']:
                ambiguous=True
        require(not ambiguous, 'ambiguous_snapshot_time')
        self.check(data, deep=False)
        age = time.time()-data['created']
        require(age >= 0, 'clock_reversed')
        current = data['format'] == FORMAT and age <= hours * 3600
        if current:
            # Older snapshots can be verified/unpacked even if a dependency
            # wasn't in their program allowlist. Do not count them as current.
            saved = {item['path'] for item in data['programs']}
            current = set(runtime(self.work)).issubset(saved)
        if current:
            names = disaster_db.project_names(self.base)
            current = sorted(names) == sorted(data['projects']) and metadata(registry(self.base, names)) == data['registry']
            current = current and data.get('auth_version') == disaster_db.authorization_version(self.base)
        return self.result(data, digest, 'ok' if current else 'stale')

    def backup(self, hours=0):
        try:
            return self._backup(hours)
        except Failure as exc:
            if str(exc) != 'authorization_changed_during_backup':
                raise
            return self._backup(0)

    def _backup(self, hours, platform=None):
        ids = self.ids()
        if ids:
            latest = self.latest(hours)
            if hours and latest['state'] == 'ok':
                return dict(latest, state='recent')
        # At capacity reserve one joint drill slot, then at most one post-restart
        # online refresh. Never evict the last backup to make room for a new one.
        if len(ids)>=LIMIT:
            import retention
            proof=retention.verified(self)
            joint=platform is not None and len(ids)==LIMIT
            refresh=(platform is None and proof and len(ids)<=LIMIT+1 and
                     proof['id']==latest['id'] and proof['digest']==latest['sha256']
                     and latest['cloud_volumes_backed_up'])
            require(joint or refresh,'snapshot_limit')
        check_space(self.base, 256*BLOCK)
        now = time.time()
        name = datetime.fromtimestamp(now, timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + os.urandom(6).hex()
        names = disaster_db.project_names(self.base)
        entries = registry(self.base, names)
        data = self.snapshot(disaster_db.DB)
        data.update(format=FORMAT, id=name, created=now, projects={}, registry=metadata(entries),
                    programs=[], dependencies=dependencies(self.base, self.work))
        if platform is not None:
            require(data['auth_version']==platform['authorization'],'platform_authorization_changed')
            data['platform']=platform
        for project in names:
            data['projects'][project] = self.snapshot(project)
        for item in data['registry']:
            self.store(item, io.BytesIO(entries[item['path']]))
        for path in runtime(self.work):
            with source(self.work, path) as f:
                item = dict(path=path, **describe(f))
                self.store(item, f)
                data['programs'].append(item)
        self.check(data)
        require(names == disaster_db.project_names(self.base) and registry(self.base, names) == entries,
                'projects_changed_during_backup')
        require(data.get('auth_version') == disaster_db.authorization_version(self.base),
                'authorization_changed_during_backup')
        with publish(self.index/(name + '.enc')) as out:
            encrypt(self.key, name, io.BytesIO(json.dumps(data).encode()), out)
        saved, digest = self.read(name)
        require(data == saved, 'manifest_mismatch')
        return self.result(data, digest, 'created')

    def snapshot(self, dbname):
        with tempfile.TemporaryFile(dir=self.root) as dump:
            data = disaster_db.snapshot(self.base, dump, dbname)
            data['database'] = describe(dump)
            missing = {x['sha']:x['size'] for x in data['originals'] if not self.object(x).exists()}
            check_space(self.base, sum(missing.values()) + data['database']['size'] + 64*BLOCK)
            self.store(data['database'], dump)
        for item in data['originals']:
            external = item['path'] == f"case-files/{dbname}/{item['sha']}"
            require(external or item['path'].split('/')[0] in ORIGINALS, 'outside_archive')
            with source(self.base if external else archive_root(), item['path']) as f:
                require(describe(f) == dict(sha=item['sha'], size=item['size']), 'original_changed')
                self.store(item, f)
        return data

    def unpack(self, item, target):
        if not target.parent.exists():
            target.parent.mkdir(parents=True, mode=0o700)
        target.parent.chmod(0o700)
        path = self.object(item)
        with target.open('xb') as dest:
            os.fchmod(dest.fileno(), 0o600)
            require(decrypt(self.key, path.name, path, dest) == item['sha'], 'object_mismatch')
        with source(target.parent, target.name) as f:
            require(describe(f) == dict(sha=item['sha'], size=item['size']), 'write_mismatch')

    def restore(self, name, digest, retain=False):
        data, digest = self.read(name, digest)
        require(data['format'] in (3, FORMAT) or (data['format']==2 and 'desk.cloud_archive' not in data['tables']), 'legacy_controls_verify_only')
        self.check(data, deep=False)
        parts = databases(data)
        amounts = sum(x['size'] for x in data['programs'] + data.get('registry', []))
        for part in parts.values():
            amounts += sum(x['size'] for x in part['originals']) + part['database']['size'] + 3*part['db_size']
        check_space(self.base, amounts + 256*BLOCK)
        stage = Path(tempfile.mkdtemp(prefix='dr-', dir=self.base))
        keep = False
        try:
            dump = stage/'database.dump'
            db_home = stage/'pg'
            db_home.mkdir(mode=0o700)
            self.unpack(data['database'], dump)
            projects = {}
            restored = {}
            for dbname, part in parts.items():
                if dbname != disaster_db.DB:
                    projects[dbname] = stage/(dbname+'.dump')
                    self.unpack(part['database'], projects[dbname])
                for item in part['originals']:
                    path = item['path']
                    if path == f"case-files/{dbname}/{item['sha']}":
                        target = stage/'state'/path
                    else:
                        segments = path.split('/')
                        require(segments[0] in ORIGINALS and all(p not in ('', '.', '..') for p in segments),
                                'unsafe_restore_path')
                        target = stage/('workspace' if LEGACY else 'originals')/path
                    if target in restored:
                        require(restored[target] == item['sha'], 'conflicting_originals')
                    else:
                        self.unpack(item, target)
                        restored[target] = item['sha']
            for item in data.get('registry', []):
                self.unpack(item, stage/'state'/item['path'])
            if data['format'] >= 4:
                require(metadata(registry(stage/'state', projects)) == data['registry'], 'registry_mismatch')
            for item in data['programs']:
                segments = item['path'].split('/')
                legacy_file = len(segments) == 2 and segments[0] == LEGACY_SUPPORT and segments[1] in LEGACY_FILES
                require((segments[0] == 'postgres-local' or legacy_file)
                        and all(p not in ('', '.', '..') for p in segments),
                        'unsafe_restore_path')
                self.unpack(item, stage/'workspace'/item['path'])
            disaster_db.restore(db_home, data, dump, projects)
            for path in projects.values():
                path.unlink()
            dump.unlink()
            result = self.result(data, digest, 'restored' if retain else 'drilled')
            if retain:
                # Restore is peer-only and stopped. A stale or unverifiable
                # image must remain offline until access has been reconciled.
                try:
                    names = disaster_db.project_names(self.base)
                    current = (sorted(names) == sorted(projects)
                               and metadata(registry(self.base, names)) == data.get('registry')
                               and data.get('auth_version') == disaster_db.authorization_version(self.base))
                except (Failure, OSError, disaster_db.psycopg.Error):
                    current = False
                if not current:
                    (stage/'state').mkdir(mode=0o700,exist_ok=True)
                    (stage/'state'/'authorization-hold').touch(mode=0o600)
                    hba = db_home/'data/pg_hba.conf'
                    hba.write_text("local all zr_web reject\n" + hba.read_text())
                result['authorization'] = 'matched' if current else 'hold'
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
            info = repo.latest(hours)
            marker=repo.root/'last-full-drill.enc'
            if marker.exists():
                import retention
                proof=retention.verified(repo)
                full,_=repo.read(proof['id'],proof['digest'])
                require(full.get('platform'),'not_a_joint_snapshot')
                repo.check(full,deep=False)
                info['joint_id']=proof['id']
                info['joint_age_days']=int((time.time()-full['created'])/86400)
                current=repo.read(info['id'])[0]
                info['joint_members_current']=all(current['tables'].get(k)==full['tables'].get(k)
                    for k in ('hub.team','hub.signin','hub.principal','desk.project_reviewer'))
            if info['state'] == 'stale':
                try:
                    names = disaster_db.project_names(repo.base)
                    info['current_projects'] = len(names)
                    entries = registry(repo.base, names)
                    info['current_owners'] = sum(path.endswith('/owner.json') for path in entries)
                    info['reason'] = 'legacy_format' if info['legacy'] else 'refresh_needed'
                except Failure as exc:
                    info['reason'] = str(exc)
                except Exception as exc:
                    info['reason'] = type(exc).__name__
            return info
    except FileNotFoundError:
        return dict(state='missing')
    except BlockingIOError:
        return dict(state='busy')
    except Failure as exc:
        return dict(state='invalid', reason=str(exc))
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
            result=repo.backup(args.if_older)
            # Retention is enabled only after a verified joint restore. If a previous
            # rotation failed, retry even on a recent snapshot, under the same lock.
            if (repo.root/'last-full-drill.enc').exists():
                import retention
                proof=retention.verified(repo)
                require(proof and proof['id'] in repo.ids(),'missing_recovery_point')
                if result['state']=='created' or len(repo.ids())>20:
                    result['retention']=retention.rotate(repo,apply=True)
                    result['snapshots']=len(repo.ids())
            return result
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
