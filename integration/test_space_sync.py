from contextlib import closing, contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote
import xml.etree.ElementTree as ET

import business
import space_sync as sync


ADMIN = {"id": "00000000-0000-0000-0000-000000000001", "username": "one", "name": "甲"}
SECOND = {"id": "00000000-0000-0000-0000-000000000002", "username": "two", "name": "乙"}
SID = "storage$test"


class FakeCloud:
    def __init__(self):
        self.pages = {sync.GRAPH: {"value": [{"id": SID, "name": "测试", "driveType": "project", "root": {"id": SID}},
                                             {"id": "home", "name": "个人", "driveType": "personal"},
                                             {"id": "shares", "name": "共享", "driveType": "virtual"}]}}
        self.nodes = {"": (SID, None, None), "甲 乙": ("d1", None, None),
                      "甲 乙/资料": ("d2", None, None), "甲 乙/资料/文档.txt": ("text", '"v1"', 120),
                      ".space": ("system", None, None), ".space/ignore.txt": ("secret", '"v1"', 10),
                      "超大.pdf": ("large", '"v1"', sync.FILE_LIMIT+1), "不支持.pem": ("secret-key", '"v1"', 12)}
        self.denied = set()
        self.calls = []

    @contextmanager
    def response(self, method, path, body, headers, accepted):
        self.calls.append((method, path, headers.get("Depth")))
        if method == "GET":
            if path not in self.pages:
                raise sync.Error(404, "无此端点")
            yield BytesIO(json.dumps(self.pages[path]).encode())
            return
        self.assert_dav(method, path)
        parent = unquote(path.partition("/dav/spaces/")[2]).split("/", 1)[1]
        if parent in self.denied or parent not in self.nodes:
            raise sync.Error(403, "拒绝")
        root = ET.Element(sync.DAV+"multistatus")
        for name, (fid, etag, size) in self.nodes.items():
            if name != parent and (headers["Depth"] != "1" or name.rpartition("/")[0] != parent or not name):
                continue
            row = ET.SubElement(root, sync.DAV+"response")
            ET.SubElement(row, sync.DAV+"href").text = "/dav/spaces/" + SID + "/" + name
            stat = ET.SubElement(row, sync.DAV+"propstat")
            ET.SubElement(stat, sync.DAV+"status").text = "HTTP/1.1 200 OK"
            props = ET.SubElement(stat, sync.DAV+"prop")
            ET.SubElement(props, sync.OC+"fileid").text = fid
            ET.SubElement(props, sync.OC+"name").text = name.rsplit("/",1)[-1] or "根"
            rtype = ET.SubElement(props, sync.DAV+"resourcetype")
            if etag is None:
                ET.SubElement(rtype, sync.DAV+"collection")
            else:
                ET.SubElement(props, sync.DAV+"getetag").text = etag
                ET.SubElement(props, sync.DAV+"getcontentlength").text = str(size)
        yield BytesIO(ET.tostring(root))

    def assert_dav(self, method, path):
        if method != "PROPFIND" or not path.startswith("/dav/spaces/storage%24test/"):
            raise AssertionError("非预期或越界请求")

    def check_read(self, fid):
        for path, (item, etag, size) in self.nodes.items():
            if fid == item and path not in self.denied:
                return {"name": path.rsplit("/",1)[-1], "etag":etag,"size":size}
        raise sync.Error(403, "拒绝")


class SpaceSyncTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dbpath = str(Path(temp.name)/"unit.sqlite")
        self.db = sqlite3.connect(self.dbpath)
        self.addCleanup(self.db.close)
        patcher = patch.dict(os.environ, {"WORKBENCH_BOOTSTRAP_ID": ADMIN["id"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        business.init(self.db)
        sync.init(self.db)
        self.cloud = FakeCloud()
        self.project = business.dispatch(self.db, ADMIN, "projects", "POST", {"name":"合成项目"})["project"]["id"]
        self.history = []
        self.db.execute("CREATE TABLE drafts(file TEXT,etag TEXT)")
        self.db.commit()

    def route(self, op, data=None, method="POST", user=ADMIN):
        return sync.dispatch(self.db, self.cloud, user, op, method, {"projectId":self.project, **(data or {})})

    def bind(self, model=False):
        self.bid = self.route("space-bindings", {"spaceId":SID, "useModel":model})["binding"]["id"]

    def prepare(self, cloud, user, source):
        self.assertFalse(self.db.in_transaction)
        self.history.append(dict(source))
        return (source["fileId"], source["etag"])

    def commit(self, db, user, source, result):
        self.assertTrue(db.in_transaction)
        db.execute("INSERT INTO drafts VALUES (?,?)", result)

    def turn(self, prepare=None, commit=None):
        return sync.tick(self.db, self.cloud, ADMIN, self.bid, prepare or self.prepare, commit or self.commit)

    def drain(self, prepare=None, commit=None):
        for _ in range(30):
            status = self.turn(prepare, commit)
            if status["state"] in ("idle","error","revoked","paused"):
                return status
        self.fail("扫描队列没有清空")

    def test_account_change_and_authorized_explicit_reanalysis(self):
        with patch.dict(os.environ, {"WORKBENCH_TRAINING_PROJECT": self.project,"WORKBENCH_TRAINING_SPACE":SID}):
            self.bind(True)
            self.drain()
            self.assertTrue(self.history[-1]["training"])
            self.assertTrue(sync.training_project(self.db,self.project))
            self.assertFalse(sync.training_scope(self.project,"another-space"))
            self.assertFalse(sync.training_scope("P-other",SID))
            self.route("space-bindings",{"id":self.bid,"accountingEntity":" 示例供应 "})
            self.drain()
            self.assertEqual(self.history[-1]["accountingEntity"],"示例供应")
            self.route("space-sync",{"id":self.bid,"reanalyze":True})
            self.drain()
            self.assertEqual(len(self.history),3)
            self.route("space-sync",{"id":self.bid})
            self.drain()
            self.assertEqual(len(self.history),3)
            self.route("space-sync",{"id":self.bid,"reanalyze":True,"fileId":"text"})
            self.drain()
            self.assertEqual(len(self.history),4)
            with self.assertRaises(sync.Error):
                self.route("space-sync",{"id":self.bid,"reanalyze":True,"fileId":"another-case"})
            with self.assertRaises(sync.Error):
                self.route("space-sync",{"id":self.bid,"reanalyze":"yes"})
            with self.assertRaises(sync.Error):
                self.route("space-bindings",{"id":self.bid,"accountingEntity":"x"*241})

    def test_project_account_propagates_without_enabling_other_owners_space(self):
        self.bind(True)
        self.db.execute("""INSERT INTO sync_bindings(id,projectId,spaceId,ownerId,name,rootId,enabled,useModel,state)
            VALUES ('second',?,'other-space',?,'乙','other-space',0,0,'paused')""",(self.project,ADMIN["id"]))
        self.db.commit()
        self.route("space-bindings",{"id":self.bid,"accountingEntity":"甲公司"})
        second = self.db.execute("SELECT accountingEntity,enabled,useModel,state FROM sync_bindings WHERE id='second'").fetchone()
        self.assertEqual(tuple(second),("甲公司",0,0,"paused"))

    def test_switching_provider_pauses_previously_authorized_sync(self):
        self.bind(True)
        with patch.dict(os.environ,WORKBENCH_MODEL_PROVIDER="deepseek",DEEPSEEK_MODEL="unit-model"):
            sync.init(self.db)
            row=self.db.execute("SELECT state,enabled,useModel FROM sync_bindings WHERE id=?",(self.bid,)).fetchone()
            self.assertEqual(tuple(row),("paused",0,0))
            self.assertEqual(sync.schedule_ids(self.db,ADMIN["id"]),[])
            self.route("space-bindings",{"id":self.bid,"enabled":True,"useModel":True})
            sync.init(self.db)
            row=self.db.execute("SELECT enabled,useModel,modelTarget FROM sync_bindings WHERE id=?",(self.bid,)).fetchone()
            self.assertEqual(tuple(row),(1,1,"deepseek:unit-model"))

    def test_deep_scan_survives_reopen_skips_large_and_deduplicates(self):
        self.bind(True)
        self.turn()
        self.db.close()
        self.db = sqlite3.connect(self.dbpath)
        self.addCleanup(self.db.close)
        sync.init(self.db)
        self.assertEqual(sync.schedule_ids(self.db, ADMIN["id"]), [self.bid])
        summary = self.drain()
        self.assertEqual(summary["counts"], {"pending":0, "done":1,"failed":0,"skipped":2})
        self.assertEqual(self.history[0]["path"], "甲 乙/资料/文档.txt")
        self.assertTrue(self.history[0]["useModel"])
        self.assertTrue(sync.source_current(self.db,self.bid,"text",'"v1"'))
        self.assertEqual(sync.schedule_ids(self.db, ADMIN["id"]), [])
        self.route("space-sync", {"id":self.bid})
        self.drain()
        self.assertEqual(len(self.history),1)
        self.cloud.nodes["甲 乙/资料/文档.txt"] = ("text",'"v2"',100)
        self.route("space-sync", {"id":self.bid})
        self.drain()
        self.assertFalse(sync.source_current(self.db,self.bid,"text",'"v1"'))
        self.assertTrue(sync.source_current(self.db,self.bid,"text",'"v2"'))
        del self.cloud.nodes["甲 乙/资料/文档.txt"]
        self.route("space-sync", {"id":self.bid})
        self.assertEqual(self.drain()["counts"]["done"],0)
        self.assertFalse(sync.source_current(self.db,self.bid,"text",'"v2"'))
        self.assertFalse(any(".space" in url for _,url,_ in self.cloud.calls))

    def test_failure_does_not_block_other_file_and_rolls_back_commit(self):
        self.cloud.nodes["故障.txt"] = ("bad",'"e"',1)
        self.bind()
        def partial(db,user,source,result):
            self.commit(db,user,source,result)
            if source["fileId"]=="bad":
                raise RuntimeError("sensitive diagnostic")
        out = self.drain(commit=partial)
        self.assertEqual((out["counts"]["done"],out["counts"]["failed"]), (1,1))
        self.assertNotIn("sensitive",out["error"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts").fetchone()[0],1)
        self.route("space-sync", {"id":self.bid,"retry":True})
        self.assertEqual(self.drain()["counts"]["done"],2)

    def test_concurrent_claim_version_change_and_midflight_pause(self):
        self.bind(True)
        def changing(cloud,user,source):
            with closing(sqlite3.connect(self.dbpath)) as other, other:
                self.assertEqual(sync.schedule_ids(other,ADMIN["id"]),[])
                sync.tick(other,cloud,user,self.bid,lambda *_:self.fail("双领"),self.commit)
            self.cloud.nodes[source["path"]] = (source["fileId"],'"changed"',50)
            return self.prepare(cloud,user,source)
        self.assertEqual(self.drain(prepare=changing)["counts"]["failed"],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts").fetchone()[0],0)
        self.route("space-sync", {"id":self.bid})
        def pause(cloud,user,source):
            self.route("space-bindings", {"id":self.bid, "enabled":False})
            return self.prepare(cloud,user,source)
        self.assertEqual(self.drain(prepare=pause)["state"],"paused")
        self.assertEqual(self.db.execute("SELECT count(*) FROM drafts").fetchone()[0],0)
        self.route("space-bindings", {"id":self.bid,"enabled":True,"useModel":False})
        self.assertEqual(self.drain()["counts"]["done"],1)
        self.assertFalse(self.history[-1]["useModel"])

    def test_binding_requires_manager_explicit_model_choice_and_space_grant(self):
        for args in ({"spaceId":SID},{"spaceId":SID,"useModel":"false"},{"spaceId":"private","useModel":False}):
            with self.assertRaises(sync.Error):
                self.route("space-bindings",args)
        options = self.route("space-options",method="GET")["spaces"]
        self.assertEqual({item["type"] for item in options},{"project","personal"})
        applicant = business.session(self.db, SECOND)
        business.dispatch(self.db,ADMIN,"users","POST",{"id":applicant["id"],"version":applicant["version"],"role":"manager","status":"active"})
        business.dispatch(self.db,ADMIN,"members","POST",{"projectId":self.project,"userId":SECOND["id"],"version":0,"access":"editor"})
        with self.assertRaises(sync.Error):
            self.route("space-bindings",{"spaceId":SID,"useModel":False},user=SECOND)
        self.bind()
        self.drain()
        self.route("space-sync", {"id":self.bid})
        self.cloud.pages[sync.GRAPH]={"value":[]}
        self.assertEqual(self.turn()["state"],"revoked")
        self.assertFalse(sync.source_current(self.db,self.bid,"text",'"v1"'))

    def test_inaccessible_subtree_and_model_reconfiguration(self):
        self.bind(False)
        self.drain()
        self.route("space-bindings",{"id":self.bid,"useModel":True})
        self.drain()
        self.assertEqual([x["useModel"] for x in self.history],[False,True])
        self.cloud.denied.add("甲 乙/资料")
        self.route("space-sync", {"id":self.bid})
        summary=self.drain()
        self.assertEqual(summary["counts"]["failed"],1)
        self.assertFalse(sync.source_current(self.db,self.bid,"text",'"v1"'))

    def test_graph_beta_fallback_pagination_stays_on_fixed_origin(self):
        page = self.cloud.pages.pop(sync.GRAPH)
        self.cloud.pages[sync.GRAPH_BETA]={"value":[],"@odata.nextLink":"https://localhost:19200"+sync.GRAPH_BETA+"?page=2"}
        self.cloud.pages[sync.GRAPH_BETA+"?page=2"]=page
        self.assertEqual(len(sync.options(self.cloud)),2)
        self.cloud.pages[sync.GRAPH_BETA]["@odata.nextLink"]="https://other.invalid"+sync.GRAPH_BETA+"?page=2"
        with self.assertRaises(sync.Error):
            sync.options(self.cloud)
        self.assertFalse(any("other.invalid" in url for _,url,_ in self.cloud.calls))

    def test_model_failures_are_capped_and_manual_retry_is_explicit(self):
        self.bind(True)
        calls = []
        def provider(cloud,user,source):
            calls.append(source["etag"])
            raise sync.Error(502,"OpenAI 请求失败（HTTP 429）。")
        with patch.object(sync.time,"time",return_value=1000):
            out = self.drain(prepare=provider)
            self.assertIn({"reason":"模型服务返回 HTTP 429","count":1},out["issues"])
            self.route("space-sync",{"id":self.bid})
            self.drain(prepare=provider)
            self.assertEqual(len(calls),1)
        for clock in (1100,1300,1500,2000,200000):
            with patch.object(sync.time,"time",return_value=clock):
                self.route("space-sync",{"id":self.bid})
                self.drain(prepare=provider)
        self.assertEqual(len(calls),3)
        self.route("space-sync",{"id":self.bid,"retry":True})
        self.assertEqual(self.drain()["counts"]["done"],1)

    def test_deterministic_diagnostics_do_not_resubmit_until_changed(self):
        self.bind(True)
        def unreadable(*args):
            self.history.append(1)
            raise sync.Error(422,"扫描件 synthetic-sensitive-private")
        self.assertEqual(self.drain(prepare=unreadable)["counts"]["failed"],1)
        self.route("space-sync",{"id":self.bid})
        summary=self.drain(prepare=unreadable)
        self.assertEqual(len(self.history),1)
        self.assertNotIn("synthetic-sensitive",str(summary))
        self.assertIn({"reason": sync.NO_TEXT, "count": 1}, summary["issues"])
        self.cloud.nodes["甲 乙/资料/文档.txt"]=("text",'"new"',100)
        self.route("space-sync",{"id":self.bid})
        self.assertEqual(self.drain()["counts"]["done"],1)

    def test_failure_names_require_current_file_space_and_owner_access(self):
        self.cloud.nodes["材料/来图.jpg"] = ("photo", '"v1"', 10)
        self.cloud.nodes["材料"] = ("docs", None, None)
        self.bind()
        self.drain()
        self.db.execute("UPDATE sync_files SET state='failed',error=? WHERE id='photo'", (sync.LEGACY_NO_TEXT,))
        self.db.commit()
        query = {"id": self.bid}
        def failures():
            return self.route("space-failures", query, "GET")["files"]
        self.assertIn({"reason": sync.NO_TEXT, "count": 1}, self.route("space-bindings", method="GET")["bindings"][0]["issues"])
        self.assertEqual(failures()[0]["path"], "材料/来图.jpg")
        self.assertIn("OCR", failures()[0]["reason"])
        with self.assertRaises(sync.Error):
            self.route("space-failures", query, "GET", user=SECOND)
        self.cloud.denied.add("材料/来图.jpg")
        self.assertEqual(failures(), [])
        self.cloud.denied.clear()
        self.cloud.nodes["材料/来图.jpg"] = ("photo", '"v2"', 10)
        self.assertEqual(failures(), [])
        self.cloud.pages[sync.GRAPH] = {"value": []}
        with self.assertRaises(sync.Error):
            failures()

    def test_project_root_link_matches_one_binding_and_current_viewer_drive(self):
        self.bind()
        viewer = business.session(self.db, SECOND)
        business.dispatch(self.db, ADMIN, "users", "POST", {"id": viewer["id"], "version": viewer["version"],
                                                          "role": "client", "status": "active"})
        def link():
            return self.route("project-space", method="GET", user=SECOND)["space"]
        with self.assertRaises(sync.Error):
            link()
        business.dispatch(self.db, ADMIN, "members", "POST", {"projectId": self.project, "userId": viewer["id"],
                                                            "version": 0, "access": "viewer"})
        drive = self.cloud.pages[sync.GRAPH]["value"][0]
        for url in ("", "https://elsewhere/f/"+SID, "https://localhost:19200/f/home",
                    "https://localhost:19200/f/"+SID+"?next=other"):
            drive["webUrl"] = url
            self.assertIsNone(link())
        drive["webUrl"] = "https://localhost:19200/f/storage%24test"
        self.assertIsNone(link())
        drive["driveAlias"] = "project/星汀"
        self.assertEqual(link(), {"name": "测试", "rootId": SID, "slug": "星汀"})
        self.cloud.pages[sync.GRAPH]["value"].append(dict(drive, id="another"))
        self.assertIsNone(link())
        self.cloud.pages[sync.GRAPH]["value"].pop()
        self.route("space-bindings", {"id": self.bid, "enabled": False})
        self.assertIsNone(link())
        self.route("space-bindings", {"id": self.bid, "enabled": True})
        self.db.execute("""INSERT INTO sync_bindings(id,projectId,spaceId,ownerId,name,rootId,enabled,useModel,state)
            VALUES ('second',?,'other-space',?,'乙','other-space',1,0,'idle')""",(self.project,ADMIN["id"]))
        self.assertIsNone(link())
        def choices():
            return self.route("project-space", method="GET", user=SECOND)["spaces"]
        self.assertEqual([item["rootId"] for item in choices()], [SID])
        self.cloud.pages[sync.GRAPH]["value"].append(
            {"driveType":"project","id":"other-space","name":"乙","webUrl":"https://localhost:19200/f/other-space","driveAlias":"project/乙"})
        self.assertIsNone(link())
        self.assertEqual({item["rootId"] for item in choices()}, {SID,"other-space"})
        self.db.execute("DELETE FROM sync_bindings WHERE id='second'")
        self.cloud.pages[sync.GRAPH] = {"value":[]}
        self.assertIsNone(link())


if __name__ == "__main__":
    unittest.main()
