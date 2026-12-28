"""Local service supervisor. Start with ./db py start.py, use ./db py ops_watch.py status."""
import argparse
import contextlib
import fcntl
import http.client
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
BASE = Path.home() / 'Library/Application Support/ZRLocalPG'
LABEL = 'local.zhongrong.workbench'
PLIST = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
PG_CTL = '/opt/homebrew/opt/postgresql@16/bin/pg_ctl'
WORKERS = {'desk': ['service.py'], 'cloud': ['hub_sync.py', 'watch'],
           'center': ['center_worker.py', 'watch'], 'cloud-input': ['cloud_worker.py', 'watch']}
WEB = ('127.0.0.1', 19312)
QUIET = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@contextlib.contextmanager
def exclusive(path):
    """A child keeps its own lock across exec. PID files are informational only."""
    with os.fdopen(os.open(path, os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_WRONLY, 0o600), 'ab') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
        else:
            yield f


def atomic(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(value.encode())
    os.replace(f.name, path)


def private(path):
    st = path.lstat()
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077


def release_approved():
    try:
        from release_manifest import ensure_release
        ensure_release()
        return True
    except Exception:
        return False


def database_start():
    if Path(__file__).with_name('deployment.py').is_file():
        from deployment import ready
        ready()
    elif not (ROOT/'local_roots.py').is_file():
        raise RuntimeError('missing local configuration')
    # Do not call ./db start, which also bootstraps an empty database on a new host.
    data = BASE / 'data'
    if not private(data) or not private(BASE / 'socket') or (data / 'PG_VERSION').read_text().strip() != '16':
        raise RuntimeError('cluster')
    cmd = [PG_CTL, '-D', str(data)]
    result = subprocess.run(cmd + ['status'], **QUIET, timeout=6)
    if result.returncode == 3:
        subprocess.run(cmd + ['-l', str(BASE / 'server.log'), '-w', '-t', '25', 'start'],
                       timeout=30, check=True, **QUIET)
    else:
        result.check_returncode()


def database_check():
    import psycopg
    with psycopg.connect(connect_timeout=3, options='-c default_transaction_read_only=on -c statement_timeout=3000') as c:
        if c.info.dbname != 'zr_workbench' or c.info.host != str(BASE / 'socket'):
            return 'wrong_database', []
        tables = ['desk.schema_release', 'desk.cloud_archive', 'desk.task_node', 'desk.case_material']
        if not c.execute('select bool_and(to_regclass(t) is not null) from unnest(%s::text[]) as tables(t)',
                         (tables,)).fetchone()[0]:
            return 'migration_required', []
        # Read-only verification reuses the same release manifest as the migration tool.
        from schema_release import ensure_schema
        try:
            ensure_schema(c, check=True)
        except (ValueError, RuntimeError, FileNotFoundError, psycopg.errors.UndefinedObject, psycopg.errors.UndefinedFunction):
            return 'release_mismatch', []
        fresh, cloud_queue, local_queue = c.execute("""
            select exists(select from hub.binding where healthy and checked > now()-interval '150 seconds'),
            exists(select from hub.job where state='需处理' or
                   state in ('处理中','排队中','待重试') and due < now() - interval '20 minutes'),
            exists(select from desk.intake_status s where
                   not exists(select from zr.version v where v.prior=s.file) and
                   (s.state='需处理' or s.state='待重试' and s.due < now() - interval '20 minutes'))
        """).fetchone()
        alerts = []
        if not fresh:
            alerts.append('cloud_sync_stale')
        if cloud_queue:
            alerts.append('cloud_queue')
        if local_queue:
            alerts.append('local_queue')
        return 'ok', alerts


def occupied(base):
    conflicts = []
    for name in WORKERS:
        with exclusive(base / (name + '.lock')) as lock:
            if not lock or name == 'desk' and connected(WEB):
                conflicts.append(name + '_occupied')
    return conflicts


def connected(address):
    try:
        with socket.create_connection(address, timeout=1):
            return True
    except OSError:
        return False


def get(path):
    conn = http.client.HTTPConnection(*WEB, timeout=2)
    try:
        conn.request('GET', path)
        r = conn.getresponse()
        return r.status, r.read(512 * 1024)
    finally:
        conn.close()


def web_check():
    if get('/') != (200, (ROOT / 'desk.html').read_bytes()):
        return 'wrong_assets', []
    if get('/api/home')[0] != 401:
        return 'login_guard_failed', []
    if get('/api/healthz')[0] != 200:
        return 'unhealthy', []
    try:
        code, body = get('/api/opencloud/ready')
        ok = code == 200 and json.loads(body).get('ready') is True
    except (ValueError, AttributeError, OSError, http.client.HTTPException):
        ok = False
    return 'ok', [] if ok else ['cloud_login_unavailable']


def recent_backup():
    try:
        from disaster import status
        return status(14)
    except Exception:
        return {'state':'invalid'}


def stop_child(child):
    # No external PIDs. Only signal children still owned by this process.
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=4)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=3)


def alert(path, event, codes):
    # Only fixed status codes. Never include child output, case data, URLs or traceback text.
    if path.exists() and path.stat().st_size >= 512 * 1024:
        os.replace(path, path.with_suffix('.previous'))
    payload = dict(time=int(time.time()), event=event, codes=codes)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a') as log:
        log.write(json.dumps(payload) + '\n')


class Supervisor:
    def __init__(self, base, root):
        self.base, self.root = base, root
        self.jobs = {}
        self.delays = {}
        self.stopping = False
        self.database_blocked = None
        self.failures = 0
        self.backup = None
        self.backup_state = 'off'
        self.backup_due = 0
        self.inspect_due = 0
        self.snapshot_alerts = []
        self.previous = None
        self.log = base / 'ops-alerts.jsonl'

    def dead(self, name, duration):
        failures = 1 if duration >= 120 else self.delays.get(name, (0, 0))[0] + 1
        self.delays[name] = failures, time.monotonic() + min(300, 2 ** min(9, failures))
        alert(self.log, 'retry', [name])

    def stopped(self):
        return self.stopping or (self.base / 'ops.stopped').exists()

    def ensure(self, name, argv):
        now = time.monotonic()
        if name in self.jobs:
            proc, born, fd = self.jobs[name]
            if proc.poll() is None:
                return 'running'
            os.close(fd)
            del self.jobs[name]
            self.dead(name, now - born)
        if self.stopped():
            return 'stopping'
        if self.delays.get(name, (0, 0))[1] > now:
            return 'retry'
        with exclusive(self.base / (name + '.lock')) as lock:
            if not lock or name == 'desk' and connected(WEB):
                return 'occupied'
            rd, wr = os.pipe()
            try:
                cmd = [sys.executable, '-B', 'ops_worker.py', str(rd), str(lock.fileno()), *argv]
                proc = subprocess.Popen(cmd, cwd=self.root, pass_fds=(rd, lock.fileno()), **QUIET)
            except OSError:
                os.close(wr)
                self.dead(name, 0)
                return 'retry'
            finally:
                os.close(rd)
            self.jobs[name] = (proc, now, wr)
            atomic(self.base / (name + '.pid'), str(proc.pid))
            return 'starting'

    def backups(self, enabled, ready):
        now = time.time()
        if self.backup:
            if self.backup.poll() is None:
                return 'slow' if now - self.backup_started > 3600 else 'running'
            self.backup_state = 'ok' if self.backup.returncode == 0 else 'failed'
            self.backup = None
            self.inspect_due = 0
            self.backup_due = now + 3600
        if not enabled:
            self.backup_due = 0
            return 'off'
        if ready and not self.stopped() and now >= self.backup_due:
            self.backup_started = now
            try:
                self.backup = subprocess.Popen([sys.executable, '-B', 'disaster.py', 'backup', '--if-older', '12'],
                                               cwd=self.root, **QUIET)
            except OSError:
                self.backup_due = now + 3600
                self.backup_state = 'failed'
                return 'failed'
            return 'running'
        return self.backup_state if self.backup_due else 'waiting'

    def check_snapshots(self, state):
        if state in ('off', 'running', 'slow'):
            return []
        now = time.time()
        if now >= self.inspect_due:
            info = recent_backup()
            self.snapshot_alerts = []
            if info.get('state') != 'ok':
                self.snapshot_alerts.append('backup_unverified')
            if info.get('joint_age_days',0)>=7 or info.get('joint_members_current') is False:
                self.snapshot_alerts.append('joint_backup_due')
            if info.get('snapshots', 0) >= 27:
                self.snapshot_alerts.append('backup_capacity')
            self.inspect_due = now + 300
        return self.snapshot_alerts

    def tick(self):
        try:
            db, alerts = (self.database_blocked, []) if self.database_blocked else database_check()
        except Exception:
            db, alerts = 'unavailable', []
        if db == 'ok' and self.delays and len(self.jobs) < len(WORKERS) and not release_approved():
            db = self.database_blocked = 'package_mismatch'
        if db != 'ok':
            alerts.append('database_' + db)
        if not connected(('127.0.0.1', 19200)):
            alerts.append('cloud_offline')
        if shutil.disk_usage(self.base).free < 5 * 1024**3:
            alerts.append('low_space')
        if db in ('package_mismatch', 'migration_required', 'release_mismatch', 'wrong_database'):
            self.stop_jobs()
        workers = {}
        for name, argv in WORKERS.items():
            state = self.ensure(name, argv) if db == 'ok' else 'unchecked'
            workers[name] = state
            if state not in ('running', 'starting', 'unchecked'):
                alerts.append(name + '_' + state)
        web = 'waiting'
        if workers['desk'] == 'running':
            try:
                web, extra = web_check()
                alerts.extend(extra)
            except (OSError, http.client.HTTPException):
                web = 'timeout'
            self.failures = 0 if web == 'ok' else self.failures + 1
            if web != 'ok':
                alerts.append('web_' + web)
            if self.failures >= 3:
                stop_child(self.jobs['desk'][0])
                self.failures = 0
        backup = self.backups((self.base / 'ops.backups').exists(), db == 'ok' and workers['desk']=='running')
        alerts.extend(self.check_snapshots(backup))
        if backup in ('failed', 'slow'):
            alerts.append('backup_' + backup)
        status = dict(checked=int(time.time()), database=db, workers=workers, web=web, backup=backup, alerts=alerts)
        atomic(self.base / 'ops-health.json', json.dumps(status))
        if alerts != self.previous:
            alert(self.log, 'alert' if alerts else 'normal', alerts)
            self.previous = list(alerts)
        return status

    def stop_jobs(self):
        for proc, _, fd in self.jobs.values():
            os.close(fd)
            stop_child(proc)
        self.jobs.clear()

    def run(self):
        def request_stop(*_):
            self.stopping = True
        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
        with exclusive(self.base / 'ops.lock') as lock:
            if not lock or self.stopped():
                return
            (self.base / 'ops-health.json').unlink(missing_ok=True)
            conflicts = occupied(self.base)
            if conflicts:
                alert(self.log, 'alert', conflicts)
                return
            try:
                # One attempt on explicit start/login only. Never undo a database shutdown during monitoring.
                if not release_approved():
                    self.database_blocked = 'package_mismatch'
                else:
                    try:
                        database_start()
                    except Exception:
                        self.database_blocked = 'start_failed'
                while not self.stopped():
                    try:
                        status = self.tick()
                        interval = 1 if status['workers']['desk'] in ('starting', 'retry') else 15
                    except Exception:
                        alert(self.log, 'monitor_error', [])
                        interval = 10
                    for _ in range(interval * 4):
                        if self.stopped():
                            break
                        time.sleep(.25)
            finally:
                self.stop_jobs()
                if self.backup:
                    stop_child(self.backup)
                alert(self.log, 'stopped', [])


def monitoring():
    if not (BASE / 'ops.lock').exists():
        return False
    with exclusive(BASE / 'ops.lock') as lock:
        return lock is None


def report():
    if not monitoring():
        return dict(alerts=['stopped' if (BASE / 'ops.stopped').exists() else 'not_running'])
    try:
        data = json.loads((BASE / 'ops-health.json').read_text())
        if not 0 <= time.time() - data['checked'] <= 60:
            return dict(alerts=['stale'])
        return data
    except (OSError, KeyError, ValueError, TypeError):
        return dict(alerts=['no_heartbeat'])


def stop():
    atomic(BASE / 'ops.stopped', '1')
    for _ in range(180):
        if not monitoring():
            print('已暂停工作台托管。数据库和云盘容器保留当前状态。')
            return
        time.sleep(.25)
    raise RuntimeError('stop timeout')


def start():
    if not monitoring():
        conflicts = occupied(BASE)
        if conflicts:
            print('服务已被占用，请核对原服务。', '、'.join(conflicts))
            return 2
        (BASE / 'ops.stopped').unlink(missing_ok=True)
        subprocess.Popen([sys.executable, '-B', 'ops_watch.py', 'run'], cwd=ROOT, start_new_session=True, **QUIET)
    for _ in range(180):
        time.sleep(.25)
        state = report()
        if state.get('database') in ('package_mismatch', 'migration_required', 'release_mismatch', 'wrong_database', 'unavailable', 'start_failed') or any(
                alert.endswith('_occupied') for alert in state['alerts']):
            break
        if state.get('web') == 'ok' and not (BASE / 'ops.stopped').exists():
            try:
                if web_check()[0] != 'ok':
                    continue
            except (OSError, http.client.HTTPException):
                continue
            print('本机工作台已就绪，登录保护已启用。')
            if state['alerts']:
                print('需要检查', '、'.join(state['alerts']))
            return 0
    print('工作台未就绪。请检查数据库、迁移和服务占用。', '、'.join(state['alerts']))
    return 2


def launch_agent():
    paths = {k: os.environ[k] for k in ('ZR_DEPLOYMENT', 'ZR_OCR_ROOT', 'ZR_CLOUD_HOME',
             'ZR_PYTHON', 'ZR_PRIVACY_RULES', 'ZR_DEEPSEEK_KEY_FILE')
             if os.environ.get(k) and Path(os.environ[k]).is_absolute()}
    return dict(Label=LABEL, ProgramArguments=[str(ROOT / 'db'), 'py', 'ops_watch.py', 'run'],
                WorkingDirectory=str(ROOT), RunAtLoad=True, KeepAlive={'SuccessfulExit':False},
                ThrottleInterval=60, EnvironmentVariables={**paths, 'PATH':'/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin'})


def install():
    # Do not replace someone else's agent. User Login applies the setting on the next session.
    PLIST.parent.mkdir(exist_ok=True)
    with PLIST.open('xb') as out:
        plistlib.dump(launch_agent(), out)
    print('已配置当前用户下次登录时启动。若曾主动停机，请先执行 start。')


def uninstall():
    if not PLIST.exists():
        print('未配置登录项。')
        return
    if PLIST.is_symlink() or PLIST.lstat().st_uid != os.getuid() or plistlib.loads(PLIST.read_bytes()) != launch_agent():
        raise RuntimeError('different agent')
    domain = 'gui/' + str(os.getuid())
    if subprocess.run(['/bin/launchctl','print',domain + '/' + LABEL], **QUIET, timeout=5).returncode == 0:
        subprocess.run(['/bin/launchctl','bootout',domain,str(PLIST)], check=True, **QUIET, timeout=15)
    PLIST.unlink()
    print('已移除本项目登录项。')


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['run','start','stop','restart','status','install','uninstall','backups-on','backups-off'])
    action = parser.parse_args(argv).action
    if not private(BASE) or Path.cwd() != ROOT or os.environ.get('PGHOST') != str(BASE / 'socket') or (
        os.environ.get('PGDATABASE'), os.environ.get('PGPORT')) != ('zr_workbench', '55439'):
        raise RuntimeError('incorrect local environment')
    if action == 'run':
        Supervisor(BASE, ROOT).run()
        return 0
    if action == 'status':
        current = report()
        print(json.dumps(current, ensure_ascii=False))
        return (0 if not current['alerts'] else 1) if current.get('web') == 'ok' else 2
    with exclusive(BASE / 'ops-command.lock') as lock:
        if not lock:
            print('已有启停操作在执行，请稍后重试。')
            return 2
        if action in ('stop', 'restart'):
            stop()
        if action in ('start', 'restart'):
            return start()
        if action == 'install':
            install()
        if action == 'uninstall':
            uninstall()
        if action == 'backups-on':
            if not (ROOT / 'disaster.py').is_file():
                raise RuntimeError('missing backup module')
            atomic(BASE / 'ops.backups', '1')
            print('已启用托管期间的定时备份。')
        if action == 'backups-off':
            (BASE / 'ops.backups').unlink(missing_ok=True)
            print('已关闭后续定时备份，正在进行的备份会继续。')
    return 0


def cli(argv=None):
    try:
        return main(argv)
    except Exception as exc:
        print('操作失败，请核查本机运行环境、目录权限及服务状态。', type(exc).__name__)
        return 2


if __name__ == '__main__':
    sys.exit(cli())
