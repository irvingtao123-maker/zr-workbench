"""在隔离 SQLite 与合成 WebDAV 中验证日常交件。"""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import sqlite3
import threading
import unittest
from unittest.mock import Mock
from urllib.parse import urlencode, urlsplit

import archive_auto
import asset_agent
import asset_discovery
import business
import managed_space
import server
import test_project_folders


class IntakeTests(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = test_project_folders.ProjectFolderConsumers()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.db = fixture.db
        self.call = fixture.result
        with self.db:
            self.db.execute("INSERT INTO case_catalog_packs VALUES('P','{}','[]','[]','now')")
            business.append_audit(self.db,fixture.user("mgr"),"case.import.complete","P","","首次导入")

    def submit(self, who="law", name="材料.txt"):
        return self.call("managed-upload",who,requestId="submit-001",name=name,
                         body="产品名称：青松一号。".encode())["file"]

    def files(self,who="law"):
        return [f for f in self.call("managed-files",who)["files"] if f.get("caseSource")]

    def status(self):
        return self.files()[0]["processing"]

    def test_concurrent_retry_and_two_lawyers_same_filename(self):
        start=threading.Barrier(2)
        def run():
            db=sqlite3.connect(server.DATABASE)
            db.row_factory=sqlite3.Row
            try:
                start.wait(5)
                handler=Mock(headers={"Content-Type":"application/octet-stream","Content-Length":"5"},
                             rfile=io.BytesIO(b"hello"))
                params=dict(projectId="P",expectedActorId="law",name="材料.txt",requestId="submit-001")
                managed_space.handle(handler,"managed-upload",urlsplit("/?"+urlencode(params)),db,self.fixture.user("law"))
                return handler.write_json.call_args.args[0]
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(lambda _:run(),range(2))),[200,201])
        self.assertEqual(self.fixture.dav.writes.count("PUT"),1)
        self.submit("mgr")
        files=self.files()
        self.assertEqual(len({f["id"] for f in files}),2)
        self.assertEqual({f["uploadedBy"] for f in files},{"law","mgr"})
        self.assertEqual([f["name"] for f in files],["材料.txt","材料.txt"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM managed_upload_requests").fetchone()[0],2)

    def test_two_clients_keep_own_submission_and_no_archive_contents(self):
        for uid in ("client","other"):
            self.submit(uid)
        for uid in ("client","other"):
            [file]=self.files(uid)
            self.assertEqual(file["uploadedBy"],uid)
            self.assertEqual(file["processing"]["receipt"],"ready")
            self.assertNotIn("archive",file)
        self.assertEqual(len(self.files()),2)

    def test_private_storage_names_on_final_version_check(self):
        for uid in ("law","mgr","client","other"):
            self.submit(uid, "交件.txt" if uid in ("client","other") else "材料.txt")
        cloud=self.fixture.connector
        files=asset_agent.catalog(self.db,"P",cloud)
        self.assertEqual(len(files),4)
        self.assertEqual({m["name"] for m in files.values()},{"材料.txt","交件.txt"})
        self.assertEqual(asset_discovery.sync(self.db,"P",cloud,files),4)
        self.assertEqual([row[0] for row in self.db.execute("SELECT state FROM discovery_versions")],["ready"]*4)
        snap=asset_discovery.snapshot(self.db,"P",files)
        self.assertEqual(len(snap["products"]),1)
        self.assertEqual({s["fileId"] for s in snap["products"][0]["sources"]},set(files))
        self.assertEqual(asset_discovery.sync(self.db,"P",cloud,files),0)
        self.assertEqual(len(self.files("client")),1)

    def test_incremental_status_preview_and_retry_revocation(self):
        file=self.submit()
        key={"id":file["id"],"etag":file["etag"]}
        self.assertEqual(self.status(),dict(receipt="ready",archive="queued",preview="onDemand",
                                            extraction="queued",investigation="queued"))
        self.call("managed-preview","law",**key)
        self.assertEqual(self.status()["preview"],"ready")
        self.assertEqual(archive_auto.tick(self.db,"P"),1)
        self.assertEqual(self.status()["archive"],"review")
        with self.db:
            self.db.execute("""INSERT INTO discovery_versions(project,fileId,etag,format,state,payload)
                              VALUES('P',?,?,?,'ready',?)""",
                            (file["id"],file["etag"],asset_discovery.FORMAT,json.dumps({
                                "coverage":{"read":3,"total":4,"failed":[4],"blank":[]}})))
        self.assertEqual(self.status()["extraction"],"partial")
        self.assertEqual(self.status()["missing"],1)
        with self.assertRaises((business.BusinessError,server.ApiError)):
            self.call("managed-retry","client",step="extraction",**key)
        self.call("managed-retry","law",step="extraction",**key)
        self.assertEqual(self.status()["extraction"],"queued")
        with self.assertRaises(server.ApiError):
            self.call("managed-retry","law",step="extraction",**key)
        self.assertIn("coverage",self.db.execute("SELECT payload FROM discovery_versions").fetchone()[0])
        with self.db:
            self.db.execute("UPDATE discovery_versions SET state='failed'")
        self.assertEqual(self.status()["investigation"],"blocked")
        with self.db:
            self.db.execute("UPDATE project_files SET bound_etag='v2'")
        self.assertEqual(self.status()["receipt"],"stale")
        with self.assertRaises(server.ApiError):
            self.call("managed-retry","law",step="extraction",**key)
        with self.db:
            self.db.execute("DELETE FROM biz_members WHERE userId='law'")
        with self.assertRaises(business.BusinessError):
            self.files()

    def test_failed_archive_retry_is_specific_to_file_and_revalidates_version(self):
        file=self.submit()
        self.submit("mgr","另件.txt")
        with self.db:
            self.db.execute("INSERT INTO intake_steps VALUES('P',?,?,'archive','failed',2,'',0)",
                            (file["id"],file["etag"]))
        self.assertEqual({f["processing"]["archive"] for f in self.files()},{"failed","queued"})
        self.call("managed-retry","law",id=file["id"],etag=file["etag"],step="archive")
        self.assertEqual(archive_auto.tick(self.db,"P"),2)
        self.assertEqual({f["processing"]["archive"] for f in self.files()},{"review"})
        with self.assertRaises(server.ApiError):
            self.call("managed-retry","law",id=file["id"],etag="old",step="archive")
