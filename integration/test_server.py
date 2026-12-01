import io
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import server
import business


class FakeCloud:
    def __init__(self):
        self.etag = '"v1"'
        self.user = "00000000-0000-4000-8000-000000000001"
        self.denied = False

    def identity(self):
        return {"id": self.user, "name": self.user, "username": self.user}

    def check_read(self, file_id):
        if self.denied:
            raise server.ApiError(403, "权限已撤销")
        return {"name": "contract.txt", "etag": self.etag}

    @contextmanager
    def download(self, file_id, etag):
        self.check_read(file_id)
        yield io.BytesIO(b"project sample")


def analysis(*args):
    return {"summary": "分析结论", "findings": [],
            "tasks": [{"text": "复核", "quote": "sample", "location": "第1行"}],
            "method": "rules"}


class RecordsTest(unittest.TestCase):
    def test_service_configuration_requires_an_active_admin(self):
        replies = []
        handler = SimpleNamespace(path=server.API+"service-config", command="GET",
                                  cloud_client=lambda: self.cloud, write_json=lambda status, value: replies.append((status,value)))
        with patch("analysis.service_configuration", return_value={"keyConfigured":False}) as settings:
            server.Handler.dispatch(handler)
            self.assertEqual(replies, [(200, {"keyConfigured":False})])
            self.cloud.user = "another-account"
            with self.assertRaises(server.ApiError) as denied:
                server.Handler.dispatch(handler)
            self.assertEqual(denied.exception.status, 403)
            settings.assert_called_once()

    def test_shared_record_does_not_expose_its_storage_folder(self):
        data=server.record_for({"project":"P","file":"F","analyzed_etag":"","bound_etag":"v1","analysis":None},
                               {"name":"告知书.pdf","etag":"v1","size":10,"parentId":"private","path":"内部/告知书.pdf"})
        self.assertEqual(data["name"],"告知书.pdf")
        self.assertNotIn("parentId",data)
        self.assertNotIn("path",data)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patcher = patch.object(server, "DATABASE", str(Path(temp.name) / "db.sqlite"))
        patcher.start()
        self.addCleanup(patcher.stop)
        server.init_db()
        self.cloud = FakeCloud()
        bootstrap = patch.dict(os.environ, WORKBENCH_BOOTSTRAP_ID=self.cloud.user)
        bootstrap.start()
        self.addCleanup(bootstrap.stop)
        self.owner = self.cloud.identity()
        self.data = {"projectId": "P-01", "fileId": "space!sample", "etag": "v1"}
        self.api("projects", "POST", {"id":"P-01","name":"测试项目"})

    def api(self, path, method, data):
        with closing(sqlite3.connect(server.DATABASE)) as db:
            return business.dispatch(db, self.owner, path, method, data)

    def call(self, op, **overrides):
        with closing(sqlite3.connect(server.DATABASE)) as db, db:
            db.row_factory = sqlite3.Row
            return server.operate(db, self.cloud, self.cloud.identity(), op, self.data | overrides)

    def list_records(self):
        handler = object.__new__(server.Handler)
        handler.path = "/workbench-api/records"
        handler.command = "GET"
        handler.cloud_client = lambda: self.cloud
        output = []
        handler.write_json = lambda status, data: output.append(data)
        handler.dispatch()
        return output[0]["records"]

    @patch.object(server, "analyze", side_effect=analysis)
    def test_owner_and_version_isolation(self, mock):
        self.call("records", name="forged", user={"id": "B"})
        row = self.call("analyze", useModel=False)
        self.assertEqual(row["name"], "contract.txt")
        self.assertEqual(row["summary"], "分析结论")
        self.cloud.user = "B"
        with self.assertRaises(business.BusinessError):
            self.list_records()
        self.api("users","POST",{"id":"B","role":"lawyer","status":"active","version":1})
        self.assertEqual(self.list_records(), [])
        with self.assertRaises(business.BusinessError) as other:
            self.call("task", done=True, index=0)
        self.assertEqual(other.exception.status, 404)
        self.api("members","POST",{"projectId":"P-01","userId":"B","access":"viewer","version":0})
        self.assertEqual(self.list_records()[0]["summary"], "分析结论")
        with self.assertRaises(business.BusinessError):
            self.call("task", done=True, index=0)
        self.cloud.denied = True
        self.assertEqual(self.list_records(), [])
        self.cloud.denied = False
        self.cloud.user = self.owner["id"]
        self.cloud.etag = '"v2"'
        rendered = self.list_records()[0]
        self.assertTrue(rendered["stale"])
        self.assertEqual((rendered["summary"], rendered["tasks"]), ("", []))
        with self.assertRaises(server.ApiError) as conflict:
            self.call("analyze", useModel=False)
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(mock.call_count, 1)

    def test_updated_during_analysis_never_saved(self):
        self.call("records")
        def change(*args):
            self.cloud.etag = '"v2"'
            return analysis()
        with patch.object(server, "analyze", side_effect=change):
            with self.assertRaises(server.ApiError) as err:
                self.call("analyze", useModel=False)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(self.list_records()[0]["summary"], "")

    def test_new_projects_get_distinct_bindings(self):
        for project in ("P-31", "P-100", "中融-归集2"):
            self.api("projects","POST",{"id":project,"name":project})
            self.assertEqual(self.call("records", projectId=project)["projectId"], project)
        self.assertEqual(len(self.list_records()), 3)
        for invalid in ("", " ", "P-31\n", "P" * 129):
            with self.assertRaises(server.ApiError):
                self.call("records", projectId=invalid)

    def test_concurrent_refresh_preserves_confirmed_task(self):
        self.call("records")
        with patch.object(server, "analyze", side_effect=analysis):
            self.call("analyze", useModel=False)
        entered, finish = threading.Event(), threading.Event()
        def wait_for_task(*args):
            entered.set()
            if not finish.wait(5):
                raise TimeoutError()
            return analysis() | {"method": "model"}
        outcome = []
        def upgrade():
            outcome.append(self.call("analyze", useModel=True))
        with patch.object(server, "analyze", side_effect=wait_for_task):
            thread = threading.Thread(target=upgrade)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                self.call("task", done=True, index=0)
            finally:
                finish.set()
                thread.join(5)
        self.assertTrue(outcome[0]["tasks"][0]["done"])
        self.assertTrue(self.call("analyze", useModel=True)["tasks"][0]["done"])
        self.assertEqual(self.call("records")["method"], "model")


if __name__ == "__main__":
    unittest.main()
