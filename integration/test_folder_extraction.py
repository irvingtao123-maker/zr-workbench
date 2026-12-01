"""The ledger queue uses a local DAV double, isolated SQLite and a stubbed external service."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
import os
import sqlite3
import tempfile
import threading
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import unittest
from unittest.mock import patch

import asset_model
import business
import folder_extraction as queue
import managed_space
import model_permissions
import server
from space_sync import DAV, OC
from test_folder_cloud import DAVStore, Reply

QUOTE = "复核差异涉及人民币125元。"


class VersionedStore(DAVStore):
    def __init__(self):
        super().__init__()
        self.versions = {}

    def multistatus(self,path):
        tree = ET.fromstring(super().multistatus(path))
        for prop in tree.iter(DAV+"prop"):
            fid = prop.findtext(OC+"fileid")
            if fid in self.versions:
                prop.find(DAV+"getetag").text = self.versions[fid]
        return ET.tostring(tree,encoding="utf-8")

    @contextmanager
    def response(self,method,endpoint,body=None,headers=None,accepted=()):
        if method == "GET":
            fid,content = self.files[unquote(endpoint[len(self.base):])]
            if fid in self.versions:
                assert headers["If-Match"] == self.versions[fid]
                yield Reply(content,ETag=self.versions[fid],**{"OC-FileId":fid})
                return
        with super().response(method,endpoint,body,headers,accepted) as response:
            yield response


class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.database = str(Path(tmp.name)/"queue.sqlite")
        self.swap(patch.object(server,"DATABASE",self.database))
        self.swap(patch.dict(os.environ,WORKBENCH_MANAGED_PROJECT="P",WORKBENCH_MANAGED_SPACE="drive"))
        server.init_db()
        self.db = sqlite3.connect(self.database)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.user = {"id":"lead","name":"lead","username":"lead"}
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES ('P','测试项目','')")
        for uid,role,scope in (("lead","manager","manager"),("law","lawyer","editor"),("client","client","viewer")):
            business.session(self.db,dict(id=uid,name=uid,username=uid))
            self.db.execute("UPDATE biz_users SET role=?,status='active' WHERE id=?",(role,uid))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('P',?,?)",(uid,scope))
        self.db.commit()
        self.store = VersionedStore()
        self.cloud = managed_space.ProjectSpace(self.store,"drive",self.store.root)
        self.swap(patch.object(model_permissions,"project_cloud",return_value=self.cloud))
        self.swap(patch.object(queue,"project_cloud",return_value=self.cloud))
        self.remote = self.swap(patch("ledger_extract.structured_response",side_effect=self.result))
        self.folder = self.store.add("产品")
        self.sub = self.store.add("产品/合同")
        self.file = self.store.add("产品/合同/合同.txt",QUOTE.encode())
        self.other = self.store.add("外部.txt",QUOTE.encode())

    def swap(self, ctx):
        val = ctx.start()
        self.addCleanup(ctx.stop)
        return val

    def result(self, *args):
        model_permissions.before_send.get()()
        return {"records":[{"type":"review","location":"第 1 行","quote":QUOTE,"title":QUOTE,
                            "fields":[{"field":"amount","raw":"人民币125元"}]}],"overflow":False}

    def call(self, action=None, folder=None, uid="lead", revision=0, **kwargs):
        data = dict(projectId="P",folderId=folder or self.folder,expectedActorId=uid)
        if action:
            data.update(action=action,revision=revision,consent=True)
        if action == "batch":
            data["batchSnapshot"] = self.call(folder=folder,uid=uid)["batchSnapshot"]
        return queue.dispatch(self.db,dict(id=uid,name=uid,username=uid),
                              "POST" if action else "GET",data|kwargs)

    def scan_due(self):
        with self.db:
            self.db.execute("UPDATE extraction_folders SET nextAt=0")
        self.assertTrue(queue.tick(self.db))

    def test_provider_switch_requires_fresh_consent_and_keeps_file_exclusions(self):
        self.call("batch",folder="root")
        old_snapshot = self.call(folder="root")["batchSnapshot"]
        with self.db:
            self.db.execute("INSERT INTO model_grants VALUES(?,?,?,?,?,0,1,'lead','')",
                            model_permissions.keys("P",self.other,"v1"))
        with patch.dict(os.environ,WORKBENCH_MODEL_PROVIDER="deepseek",DEEPSEEK_MODEL="test-chat"):
            self.assertFalse(queue.tick(self.db))
            self.remote.assert_not_called()
            self.assertEqual(self.db.execute("SELECT count(*) FROM extraction_jobs WHERE state='cancelled'").fetchone()[0],2)
            with self.assertRaises(server.ApiError):
                self.call("batch",folder="root",batchSnapshot=old_snapshot)
            self.assertEqual(self.call("batch",folder="root")["counts"]["queued"],2)
            self.assertTrue(queue.tick(self.db))
            self.assertTrue(queue.tick(self.db))
            snapshot=self.call(folder="root")
            self.assertEqual((snapshot["counts"]["done"],snapshot["counts"]["cancelled"]),(1,1))
            self.assertEqual(self.remote.call_count,1)
            self.assertEqual(self.remote.call_args.args[1],"test-chat")
            with self.db:
                self.assertEqual(model_permissions._processed_count(self.db,"P",self.file,"v1",model_permissions.model()),1)
        self.assertIsNone(model_permissions._processed_count(self.db,"P",self.file,"v1",model_permissions.model()))

    def test_batch_recurses_deduplicates_and_stages_candidates(self):
        self.store.add("产品/空白.bin",b"x")
        snapshot = self.call("batch")
        self.assertEqual(snapshot["counts"]["skipped"],1)
        self.assertEqual(snapshot["counts"]["queued"],1)
        self.call("batch",folder=self.sub)
        self.assertTrue(queue.tick(self.db))
        self.assertEqual(self.call()["counts"]["done"],1)
        self.assertEqual(self.db.execute("SELECT file,etag,kind FROM ai_drafts").fetchone()[:],
                         (self.file,'"v1"',"review"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM biz_entries").fetchone()[0],0)
        self.assertEqual(self.call("batch")["counts"]["queued"],0)
        self.assertFalse(queue.tick(self.db))
        self.assertEqual(self.remote.call_count,1)
        self.assertEqual(self.call(folder="root")["counts"]["done"],1)
        self.assertEqual(self.call(uid="law")["canManage"],False)
        for uid, action in (("law","batch"),("client",None)):
            with self.assertRaises((business.BusinessError,server.ApiError)):
                self.call(action,uid=uid)
        with self.assertRaises(server.ApiError):
            self.call("batch",consent=False)

    def test_upload_setting_skips_baseline_and_stops_inflight(self):
        self.assertTrue(self.call("enable")["autoEnabled"])
        self.assertEqual(self.call(folder=self.sub)["inheritedFrom"],"产品")
        self.scan_due()
        self.remote.assert_not_called()
        self.store.add("产品/合同/新.txt",QUOTE.encode())
        def revoke(*args):
            with closing(sqlite3.connect(self.database)) as db:
                db.row_factory = sqlite3.Row
                queue.dispatch(db,self.user,"POST",dict(projectId="P",folderId=self.folder,
                    expectedActorId="lead",action="disable",revision=1))
            return self.result(*args)
        self.remote.side_effect = revoke
        self.scan_due()
        self.assertEqual(self.call()["counts"]["cancelled"],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ai_drafts").fetchone()[0],0)
        self.assertFalse(self.call()["autoEnabled"])
        with self.assertRaises(server.ApiError):
            self.call("enable",revision=0)

    def test_job_rechecks_scope_version_grant_and_owner(self):
        self.call("batch")
        self.store.files["移走.txt"] = self.store.files.pop("产品/合同/合同.txt")
        self.assertTrue(queue.tick(self.db))
        self.remote.assert_not_called()
        self.assertEqual(self.call(folder="root")["counts"]["cancelled"],1)
        self.store.files["产品/合同/合同.txt"] = self.store.files.pop("移走.txt")
        self.call("batch")
        with self.db:
            self.db.execute("INSERT INTO model_grants VALUES(?,?,?,?,?,0,1,'lead','')",
                            model_permissions.keys("P",self.file,"v1"))
        self.assertTrue(queue.tick(self.db))
        self.remote.assert_not_called()
        self.assertEqual(self.call()["counts"]["cancelled"],1)
        self.call("batch")
        with self.db:
            self.db.execute("UPDATE biz_users SET status='disabled' WHERE id='lead'")
            self.db.execute("UPDATE biz_users SET status='active' WHERE id='lead'")
        self.assertFalse(queue.tick(self.db))
        self.remote.assert_not_called()

    def test_failed_job_survives_restart_and_only_retries_target(self):
        from analysis import AnalysisError
        self.remote.side_effect = AnalysisError("无法连接 OpenAI 或请求超时。",502)
        self.call("batch",folder="root")
        self.assertTrue(queue.tick(self.db))
        self.assertTrue(queue.tick(self.db))
        self.assertEqual(self.call(folder="root")["counts"]["failed"],2)
        self.remote.side_effect = self.result
        self.call("retry",folder="root",fileId=self.file)
        with closing(sqlite3.connect(self.database)) as reopened:
            reopened.row_factory = sqlite3.Row
            self.assertTrue(queue.tick(reopened))
        result=self.call(folder="root")
        self.assertEqual(result["counts"]["failed"],1)
        self.assertEqual(result["counts"]["done"],1)

    def test_auto_processes_just_the_new_version_and_rejects_old_jobs(self):
        self.call("enable")
        self.call("batch",revision=1)
        self.store.versions[self.file] = '"v2"'
        self.assertTrue(queue.tick(self.db))
        self.remote.assert_not_called()
        self.scan_due()
        self.assertEqual(self.call()["jobs"][0]["etag"], '"v2"')
        self.assertEqual(self.call()["counts"]["done"],1)
        self.scan_due()
        self.assertEqual(self.remote.call_count,1)
        self.assertEqual(self.db.execute("SELECT etag FROM ai_drafts").fetchone()[0], '"v2"')

    def test_asset_snapshot_scope_is_explicit_and_never_revives_revoked_grants(self):
        self.call("batch")
        self.assertEqual(self.db.execute("SELECT count(*) FROM asset_model_jobs").fetchone()[0],0)
        before = self.call()
        self.assertEqual(before["assetCandidateCount"],1)
        self.store.add("产品/合同/额外.txt",QUOTE.encode())
        with self.assertRaises(server.ApiError):
            self.call("batch",batchSnapshot=before["batchSnapshot"])
        with self.assertRaises(server.ApiError) as changed:
            self.call("asset-batch",assetSnapshot=before["assetSnapshot"])
        self.assertEqual(changed.exception.status,409)
        current = self.call()
        granted = self.call("asset-batch",assetSnapshot=current["assetSnapshot"])
        self.assertEqual(granted["assetGranted"],2)
        self.assertEqual(granted["assetCandidateCount"],0)
        self.assertEqual(granted["counts"]["queued"],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM model_grants").fetchone()[0],0)
        self.assertEqual(self.call("asset-batch",assetSnapshot=granted["assetSnapshot"])["assetGranted"],0)
        meta = self.cloud.check_read(self.file)
        asset_model.set_grant(self.db,self.user,"P",meta,False,1)
        self.assertEqual(self.call()["assetCandidateCount"],0)
        self.store.versions[self.file] = '"v2"'
        self.assertEqual(self.call()["assetCandidateCount"],1)
        self.assertFalse(asset_model.status(self.db,"P",self.cloud.check_read(self.file))["enabled"])
        self.assertFalse(asset_model.status(self.db,"P",self.cloud.check_read(self.other))["enabled"])

    def test_single_file_and_queue_share_one_live_execution(self):
        target = dict(projectId="P",fileId=self.file,expectedActorId="lead",etag='"v1"')
        model_permissions.dispatch(self.db,self.user,"POST",dict(target,action="grant",revision=0))
        self.call("batch")
        entered,release = threading.Event(),threading.Event()
        def pause(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return self.result(*args)
        self.remote.side_effect = pause
        def worker():
            with closing(sqlite3.connect(self.database)) as db:
                db.row_factory = sqlite3.Row
                queue.tick(db)
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(worker)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaises(model_permissions.InProgress):
                    model_permissions.dispatch(self.db,self.user,"POST",dict(target,action="run"))
            finally:
                release.set()
            future.result()
        self.assertEqual(model_permissions.dispatch(self.db,self.user,"POST",dict(target,action="run"))["count"],1)
        self.assertEqual(self.remote.call_count,1)

    def test_older_file_analysis_reused_after_interrupted_finish(self):
        self.call("batch")
        self.assertTrue(queue.tick(self.db))
        with self.db:
            self.db.execute("UPDATE extraction_jobs SET state='running',token='lost-worker',leaseUntil=0")
        self.assertTrue(queue.tick(self.db))
        self.assertEqual(self.call()["counts"]["done"],1)
        self.assertEqual(self.remote.call_count,1)
        self.assertEqual(self.call()["jobs"][0]["count"],1)

if __name__ == "__main__":
    unittest.main()
