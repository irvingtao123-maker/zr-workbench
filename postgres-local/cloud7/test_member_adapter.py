"""Offline checks for the directory used by the Linux file bridge."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from member_adapter import DIRECTORY


class DirectoryTest(unittest.TestCase):
    def test_live_wal_and_binding(self):
        with tempfile.TemporaryDirectory() as work:
            live = sqlite3.connect(Path(work) / 'platform.sqlite3')
            live.execute('pragma journal_mode=wal')
            live.executescript("""
                create table biz_projects(id, archived);
                insert into biz_projects values('project',0);
                create table sync_bindings(projectId,id,spaceId,ownerId,enabled);
                insert into sync_bindings values('project','managed-a','space','owner',0);
                create table biz_users(role);
                insert into biz_users values('lawyer');
            """)
            private = sqlite3.connect(':memory:')
            private.executescript("""
                create table sync_bindings(projectId,id,ownerId,enabled);
                insert into sync_bindings values('project','managed-b','owner',1);
            """)
            env = dict(db=private, require=self.assertTrue, pid='project',
                       scope=['project','space'], sqlite3=sqlite3)
            exec(DIRECTORY.replace('/directory/',work+'/'),env)
            try:
                def role():
                    return env['directory'].execute('select role from biz_users').fetchone()[0]
                self.assertEqual(role(),'lawyer')
                with self.assertRaises(sqlite3.OperationalError):
                    env['directory'].execute('delete from biz_users')
                with live:
                    live.execute("update biz_users set role='case_reader'")
                env['check_directory']()
                self.assertEqual(role(),'case_reader')
                live.close()
                env['check_directory']()
                self.assertEqual(role(),'case_reader')
                env['scope'][1]='other'
                with self.assertRaises(AssertionError):
                    env['check_directory']()
            finally:
                env['directory'].close()
                env['scratch'].cleanup()
                private.close()
                live.close()


if __name__ == '__main__':
    unittest.main()
