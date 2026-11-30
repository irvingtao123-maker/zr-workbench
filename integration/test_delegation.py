"""Delegated credential lifecycle with temporary files, synthetic tokens and isolated state."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email.message import Message
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import gateway


class DelegationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"app.sqlite"
        self.secrets = Path(tmp.name)/"grants"
        self.secrets.mkdir(mode=0o700)
        self.uid = "synthetic-account"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE sync_bindings (id TEXT, ownerId TEXT, enabled INTEGER)")
            db.execute("INSERT INTO sync_bindings VALUES ('synthetic-binding',?,1)",(self.uid,))
        self.set_patch(patch.object(gateway,"grant_dir",self.secrets))
        self.set_patch(patch.object(gateway.workflow,"connection",side_effect=lambda: closing(sqlite3.connect(self.path))))
        for key in ("sessions","pending","online","due_discovery","grants"):
            self.set_patch(patch.object(gateway,key,{}))
        self.set_patch(patch.object(gateway,"wake",threading.Event()))

    def set_patch(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def session(self, refresh="fixture-r1"):
        return gateway.Session("fixture-a1",refresh,0,time.monotonic()+3600,owner=self.uid)

    def set_enabled(self, enabled):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE sync_bindings SET enabled=? WHERE ownerId=?",(enabled,self.uid))

    def remember(self, session):
        gateway.remember_binding(self.uid,session,True)

    def logout(self, sid, login=None):
        request = object.__new__(gateway.Workbench)
        request.path = gateway.PREFIX+"logout"
        request.headers = Message()
        request.headers["Cookie"] = gateway.COOKIE+"="+sid+(("; "+gateway.PENDING_COOKIE+"="+login) if login else "")
        request.headers["Origin"] = gateway.ORIGIN
        responses = []
        request.reply = lambda code,*a,**kw: responses.append((code,kw))
        request.do_POST()
        self.assertEqual(responses[0][0],200)
        self.assertTrue(all("Max-Age=0" in c for c in responses[0][1]["cookies"]))
        self.assertFalse(request.authenticated())
        self.assertEqual(responses[1][0],401)

    def test_refresh_rotation_is_serial_and_survives_restart(self):
        session=self.session()
        self.remember(session)
        wait=threading.Barrier(6)
        def concurrent():
            wait.wait(3)
            return gateway.access_for(session)
        with patch.object(gateway,"tokens",return_value={"access_token":"fixture-a2","refresh_token":"fixture-r2","expires_in":600}) as swap:
            with ThreadPoolExecutor(max_workers=6) as pool:
                values=[pool.submit(concurrent) for _ in range(6)]
                self.assertEqual([f.result(timeout=3) for f in values],["fixture-a2"]*6)
            swap.assert_called_once_with({"grant_type":"refresh_token","refresh_token":"fixture-r1"})
        path=gateway.grant_file(self.uid)
        self.assertEqual(path.read_text(),"fixture-r2")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
        self.assertEqual(list(self.secrets.iterdir()),[path])
        gateway.grants.clear()
        restored=gateway.sync_session(self.uid)
        self.assertEqual(restored.owner,self.uid)
        with patch.object(gateway,"tokens",return_value={"access_token":"fixture-a3","expires_in":600}) as swap:
            self.assertEqual(gateway.access_for(restored),"fixture-a3")
            swap.assert_called_once_with({"grant_type":"refresh_token","refresh_token":"fixture-r2"})
        self.assertEqual(path.read_text(),"fixture-r2")

    def test_logout_keeps_authorized_sync_but_clears_browser_access(self):
        session=self.session()
        self.remember(session)
        gateway.sessions["sid"]=session
        gateway.online[self.uid]=session
        gateway.pending["pending-key"]=("unused",)
        self.logout("sid","pending-key")
        self.assertNotIn(self.uid,gateway.online)
        self.assertNotIn("pending-key",gateway.pending)
        self.assertIs(gateway.sync_session(self.uid),session)
        self.assertTrue(gateway.grant_file(self.uid).exists())
        self.set_enabled(False)
        # An old caller that observed an enabled binding cannot recreate its grant.
        gateway.remember_binding(self.uid,session,True)
        self.assertFalse(gateway.grant_file(self.uid).exists())
        self.assertIsNone(gateway.sync_session(self.uid))

    def test_project_managed_binding_does_not_save_a_personal_refresh_token(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE sync_bindings SET id='managed-trial' WHERE ownerId=?", (self.uid,))
        self.remember(self.session())
        self.assertFalse(gateway.grant_file(self.uid).exists())
        self.assertIsNone(gateway.sync_session(self.uid))

    def test_failed_persistence_retries_without_reusing_consumed_token(self):
        session=self.session()
        self.remember(session)
        save=gateway.save_refresh
        with patch.object(gateway,"tokens",return_value={"access_token":"fixture-a2","refresh_token":"fixture-r2","expires_in":600}) as swap:
            with patch.object(gateway,"save_refresh",side_effect=OSError("synthetic disk outage")):
                with self.assertRaises(OSError):
                    gateway.access_for(session)
            with patch.object(gateway,"save_refresh",wraps=save) as persist:
                self.assertEqual(gateway.access_for(session),"fixture-a2")
                persist.assert_called_once_with(self.uid,"fixture-r2")
            self.assertEqual(swap.call_count,1)
        self.assertEqual(gateway.grant_file(self.uid).read_text(),"fixture-r2")

    def test_older_session_refresh_and_logout_do_not_clobber_new_grant(self):
        old, newer=self.session(), self.session("second-session-refresh")
        self.remember(old)
        gateway.sessions["older"]=old
        gateway.online[self.uid]=newer
        entered,finish=threading.Event(),threading.Event()
        def rotate(_):
            entered.set()
            if not finish.wait(3):
                raise TimeoutError()
            return {"access_token":"older-new-access","refresh_token":"older-new-refresh","expires_in":600}
        with patch.object(gateway,"tokens",side_effect=rotate), ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(gateway.access_for,old)
            try:
                self.assertTrue(entered.wait(3))
                self.remember(newer)
            finally:
                finish.set()
            self.assertEqual(future.result(timeout=3),"older-new-access")
        self.logout("older")
        self.assertIs(gateway.online[self.uid],newer)
        self.assertIs(gateway.sync_session(self.uid),newer)
        self.assertEqual(gateway.grant_file(self.uid).read_text(),"second-session-refresh")

    def test_new_access_only_login_keeps_previous_durable_grant(self):
        original=self.session()
        self.remember(original)
        gateway.grants.clear()  # service restarted before the new login.
        self.remember(self.session(""))
        self.assertEqual(gateway.grant_file(self.uid).read_text(),"fixture-r1")
        self.assertEqual(gateway.sync_session(self.uid).refresh,"fixture-r1")


if __name__=="__main__":
    unittest.main()
