"""Isolated process and health tests. Never open live sockets or the project DB."""
import contextlib
import io
import json
import os
import logging
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import ops_watch as ops
from ops_worker import RequestLog


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'fixture'
        self.root.mkdir()
        # Fake child processes emit untrusted material; the monitor must not log it.
        (self.root / 'ops_worker.py').write_bytes((ops.ROOT / 'ops_worker.py').read_bytes())
        for args in ops.WORKERS.values():
            (self.root / args[0]).write_text("import time;print('DO_NOT_LOG',flush=True);time.sleep(120)")
        (self.root / 'desk.html').write_text('ok')
        self.secure = self.base / 'data'
        self.secure.mkdir(mode=0o700)
        (self.base / 'socket').mkdir(mode=0o700)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.multiple(ops, BASE=self.base, ROOT=self.root, PLIST=self.base / 'test.plist'))
        self.stack.enter_context(patch.object(ops, 'connected', side_effect=lambda addr: addr[1] == 19200))
        self.stack.enter_context(patch.object(ops, 'database_check', side_effect=lambda: ('ok', [])))
        self.stack.enter_context(patch.object(ops, 'get', side_effect=lambda path: {
            '/': (200,b'ok'), '/api/home': (401,b''), '/api/healthz': (200,b''),
            '/api/opencloud/ready': (200,b'{"ready":true}')
        }[path]))
        self.stack.enter_context(patch.object(ops, 'recent_backup', return_value={'state':'ok'}))
        self.stack.enter_context(patch.object(ops.shutil, 'disk_usage',return_value=type('Usage',(),{'free':8*1024**3})))
        self.stack.enter_context(patch.object(ops, 'release_approved',return_value=True))
        self.stack.enter_context(patch.dict(os.environ, PGHOST=str(self.base/'socket')))
        self.w = ops.Supervisor(self.base, self.root)
        self.addCleanup(self.close_workers)

    def close_workers(self):
        for proc, _, fd in self.w.jobs.values():
            ops.stop_child(proc)
            with contextlib.suppress(OSError):
                os.close(fd)
        if self.w.backup:
            ops.stop_child(self.w.backup)



    def test_flask_diagnostic_logging(self):
        (self.root/'service.py').write_text("""from flask import Flask
app=Flask(__name__)
app.logger.warning('request=%s handler=%s status=%d ms=%d reason=%s','a'*24,'home',503,1,'CommitFailed')
app.logger.warning('DO_NOT_LOG')
""")
        self.assertEqual(self.w.ensure('desk', ops.WORKERS['desk']), 'starting')
        self.assertEqual(self.w.jobs['desk'][0].wait(timeout=5), 0)
        log = (self.base/'ops-requests.jsonl').read_text()
        self.assertNotIn('DO_NOT_LOG', log)
        self.assertEqual(json.loads(log)['reason'], 'CommitFailed')

    def test_request_log(self):
        path = self.base/'ops-requests.jsonl'
        log = logging.Logger('test')
        log.addHandler(RequestLog(path))
        fmt = 'request=%s handler=%s status=%d ms=%d reason=%s'
        log.warning('DO_NOT_LOG')
        log.warning(fmt, 'a'*24, 'unsafe DO_NOT_LOG', 500, 3, 'ValueError')
        self.assertFalse(path.exists())
        log.warning(fmt, 'a'*24, 'home', 503, 3, 'CommitFailed')
        record = json.loads(path.read_text())
        self.assertEqual(record['handler'], 'home')
        self.assertEqual(record['request'], 'a'*24)
        self.assertNotIn('DO_NOT_LOG', path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_changed_release_blocks_boot(self):
        with patch.object(ops.signal,'signal'), patch.object(ops,'release_approved',return_value=False):
            with patch.object(ops,'database_start') as start, patch.object(ops.time,'sleep',side_effect=lambda _: setattr(self.w, 'stopping', True)):
                self.w.run()
                start.assert_not_called()
        self.assertFalse(self.w.jobs)
        self.assertIn('database_package_mismatch', self.w.log.read_text())

    def test_cluster_guard(self):
        with patch('deployment.ready'), patch.object(ops.subprocess,'run') as run:
            with self.assertRaises(FileNotFoundError):
                ops.database_start()
            run.assert_not_called()
            (self.secure / 'PG_VERSION').write_text('15')
            with self.assertRaises(RuntimeError):
                ops.database_start()
            run.assert_not_called()
            (self.secure / 'PG_VERSION').write_text('16')
            run.return_value.returncode = 3
            ops.database_start()
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.args[0][-1], 'start')
            self.assertNotIn('initdb', str(run.call_args_list))
            self.assertNotIn('createdb', str(run.call_args_list))
        with patch.object(ops,'database_check',return_value=('migration_required', [])):
            self.assertIn('database_migration_required', self.w.tick()['alerts'])
            self.assertFalse(self.w.jobs)

    def test_stale_credentials_and_port(self):
        (self.base/'desk.pid').write_text(str(os.getpid()))
        with patch.object(ops, 'connected', return_value=True):
            self.assertEqual(self.w.ensure('desk',ops.WORKERS['desk']), 'occupied')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ops.start(), 2)
        self.assertFalse(self.w.jobs)
        with patch.object(ops, 'get', side_effect=[(200,b'ok'), (200,b'')]):
            self.assertEqual(ops.web_check()[0], 'login_guard_failed')
        with patch.object(ops, 'get', return_value=(200,b'wrong')):
            self.assertEqual(ops.web_check()[0], 'wrong_assets')
        with patch.object(ops, 'get', side_effect=[(200,b'ok'),(401,b''),(503,b'')]):
            self.assertEqual(ops.web_check()[0], 'unhealthy')
        with patch.object(ops, 'get', side_effect=[(200,b'ok'),(401,b''),(200,b''),(503,b'{"ready":true}')]):
            self.assertEqual(ops.web_check(), ('ok', ['cloud_login_unavailable']))

    def test_subprocess_owns_lock_and_self_heals(self):
        initial = self.w.tick()
        self.assertEqual(set(initial['workers'].values()), {'starting'})
        time.sleep(.35)
        ready = self.w.tick()
        self.assertEqual(set(ready['workers'].values()), {'running'})
        self.assertEqual(ready['web'], 'ok')
        self.assertEqual(ready['alerts'], [])
        with ops.exclusive(self.base / 'cloud.lock') as lock:
            self.assertIsNone(lock)
        self.assertEqual(ops.Supervisor(self.base, self.root).ensure('cloud',ops.WORKERS['cloud']), 'occupied')
        crashed = self.w.jobs['cloud'][0]
        crashed.kill()
        crashed.wait(timeout=4)
        self.assertEqual(self.w.tick()['workers']['cloud'], 'retry')
        self.assertEqual(self.w.tick()['workers']['cloud'], 'retry')
        self.w.delays['cloud'] = (1, 0)
        self.assertEqual(self.w.tick()['workers']['cloud'], 'starting')
        self.assertNotEqual(self.w.jobs['cloud'][0].pid, crashed.pid)
        with patch.object(ops,'database_check',side_effect=ValueError('DO_NOT_LOG')):
            with patch.object(ops,'database_start') as start:
                self.assertIn('database_unavailable', self.w.tick()['alerts'])
                start.assert_not_called()
        self.assertNotIn('DO_NOT_LOG', self.w.log.read_text())
        self.assertNotIn('DO_NOT_LOG', (self.base/'ops-health.json').read_text())
        self.assertEqual((self.base/'ops-health.json').stat().st_mode & 0o777, 0o600)

    def test_child_exits_when_monitor_lost(self):
        self.w.ensure('center', ops.WORKERS['center'])
        proc, _, fd = self.w.jobs['center']
        time.sleep(.3)
        self.assertIsNone(proc.poll())
        os.close(fd)
        self.assertEqual(proc.wait(timeout=5), 1)
        self.w.jobs.clear()
        with ops.exclusive(self.base / 'center.lock') as lock:
            self.assertIsNotNone(lock)

    def test_stop_latch_and_timeouts(self):
        self.w.tick()
        with patch.object(ops,'web_check',side_effect=TimeoutError()):
            for _ in range(2):
                self.w.tick()
            proc = self.w.jobs['desk'][0]
            self.assertIsNone(proc.poll())
            self.w.tick()
            self.assertIsNotNone(proc.poll())
        (self.base/'ops.stopped').touch()
        self.assertTrue(self.w.stopped())
        self.assertEqual(self.w.ensure('desk', ops.WORKERS['desk']), 'stopping')
        self.assertEqual(ops.report()['alerts'], ['stopped'])
        with ops.exclusive(self.base / 'ops.lock') as lock:
            self.assertIsNotNone(lock)
            with patch.object(ops,'database_start') as start, patch.object(ops.signal,'signal'):
                self.w.run()
                start.assert_not_called()
            ops.atomic(self.base/'ops-health.json', '{"checked":10}')
            self.assertEqual(ops.report()['alerts'], ['stale'])


    def test_disallowed_schema_stops_all_owned_jobs(self):
        self.w.tick()
        children = [job[0] for job in self.w.jobs.values()]
        self.assertEqual(len(children), len(ops.WORKERS))
        with patch.object(ops, 'database_check', return_value=('release_mismatch', [])):
            self.assertIn('database_release_mismatch', self.w.tick()['alerts'])
        self.assertFalse(self.w.jobs)
        self.assertTrue(all(c.poll() is not None for c in children))
        self.w.database_blocked = 'start_failed'
        self.assertIn('database_start_failed', self.w.tick()['alerts'])
        self.assertFalse(self.w.jobs)

    def test_running_backup_controls(self):
        (self.root/'disaster.py').write_text("import sys; sys.exit(0)")
        self.stack.enter_context(contextlib.chdir(self.root))
        self.stack.enter_context(patch.dict(os.environ, PGHOST=str(self.base/'socket'), PGPORT='55439',PGDATABASE='zr_workbench'))
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ops.main(['backups-on']), 0)
            # First tick starts workers. Running pg_dump at that point races schema installation.
            first=self.w.tick()
            self.assertEqual((first['web'],first['backup']),('waiting','waiting'))
            self.assertIsNone(self.w.backup)
            self.assertEqual(self.w.tick()['backup'], 'running')
            self.w.backup.wait(timeout=5)
            with patch.object(ops, 'recent_backup',return_value={'state':'stale','snapshots':27}):
                alerts = self.w.tick()['alerts']
                self.assertIn('backup_unverified', alerts)
                self.assertIn('backup_capacity', alerts)
            self.assertEqual(ops.main(['backups-off']), 0)
            self.assertEqual(self.w.tick()['backup'], 'off')
            self.assertFalse((self.base/'ops.backups').exists())

    def test_process_lifecycle(self):
        source = Path(ops.__file__).read_text()
        self.assertIn("if __name__ == '__main__':", source)
        # Keep the real run loop and child locks. Replace DB and HTTP before invoking main.
        fixture = """
BASE = ROOT.parent
release_approved = lambda: True
database_start = lambda: None
database_check = lambda: ('ok', [])
connected = lambda addr: addr[1] == 19200
web_check = lambda: ('ok', [])
"""
        (self.root/'ops_watch.py').write_text(source.replace("if __name__ == '__main__':", fixture + "\nif __name__ == '__main__':"))
        env = dict(os.environ,PGHOST=str(self.base/'socket'),PGPORT='55439',PGDATABASE='zr_workbench')
        def call(action, expected=0):
            result = subprocess.run([sys.executable, '-B','ops_watch.py', action], cwd=self.root, env=env,
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, expected, result.stdout)
            return result.stdout
        try:
            call('stop')
            call('run')
            self.assertFalse(ops.monitoring())
            call('start')
            self.assertTrue(ops.monitoring())
            pids = {name: (self.base / (name+'.pid')).read_text() for name in ops.WORKERS}
            call('start')
            self.assertEqual(pids,{name:(self.base/(name+'.pid')).read_text() for name in ops.WORKERS})
            self.assertEqual(json.loads(call('status'))['web'], 'ok')
            call('restart')
            self.assertTrue(all((self.base/(name+'.pid')).read_text()!=pid for name,pid in pids.items()))
            call('stop')
            self.assertEqual(json.loads(call('status', 2))['alerts'], ['stopped'])
            self.assertEqual(ops.occupied(self.base), [])
        finally:
            ops.atomic(self.base/'ops.stopped', '1')
            for _ in range(30):
                if not ops.monitoring():
                    break
                time.sleep(.1)

    def test_bad_assets_do_not_skip_due_backup_after_boot(self):
        (self.root/'disaster.py').write_text("import sys;sys.exit(0)")
        (self.base/'ops.backups').touch()
        self.assertEqual(self.w.tick()['backup'],'waiting')
        with patch.object(ops,'web_check',return_value=('wrong_assets',[])):
            result=self.w.tick()
        self.assertEqual(result['backup'],'running')
        self.assertIn('web_wrong_assets',result['alerts'])
        self.w.backup.wait(timeout=5)

    def test_backup_and_agent(self):
        self.assertEqual(self.w.backups(False,True), 'off')
        self.assertEqual(self.w.backups(True,False), 'waiting')
        (self.root/'disaster.py').write_text("import sys;sys.exit(0 if sys.argv[1:]==['backup','--if-older','12'] else 1)")
        self.assertEqual(self.w.backups(True,True), 'running')
        self.w.backup.wait(timeout=5)
        self.assertEqual(self.w.backups(True,True), 'ok')
        self.assertEqual(self.w.backups(True,True), 'ok')
        self.assertIsNone(self.w.backup)
        with contextlib.redirect_stdout(io.StringIO()):
            ops.install()
            self.assertEqual(ops.plistlib.loads(ops.PLIST.read_bytes()), ops.launch_agent())
            with self.assertRaises(FileExistsError):
                ops.install()
            with patch.object(ops.subprocess, 'run',return_value=subprocess.CompletedProcess([],1)) as run:
                ops.uninstall()
                self.assertFalse(ops.PLIST.exists())
                self.assertEqual(run.call_count,1)
                ops.PLIST.write_bytes(ops.plistlib.dumps({'Label':'unrelated'}))
                with self.assertRaises(RuntimeError):
                    ops.uninstall()
                self.assertEqual(run.call_count,1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
