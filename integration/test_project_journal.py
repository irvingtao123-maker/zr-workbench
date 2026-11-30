import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import business
import project_journal
import server


class ProjectJournalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(server, "DATABASE", str(Path(tmp.name)/"work.db")).start()
        patch.dict(os.environ, WORKBENCH_MANAGED_PROJECT="P").start()
        server.init_db()
        server.init_db()
        self.db = sqlite3.connect(server.DATABASE)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES ('P','项目甲',''),('Q','项目乙','')")
        for person,role,access in (("law","lawyer","editor"),("client","client","submitter"),("peer","lawyer","editor")):
            self.db.execute("INSERT INTO biz_users(id,name,username,role,status) VALUES(?,?,?,?, 'active')",
                            (person,person,person,role))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('P',?,?)",(person,access))
        self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('Q','law','editor')")
        self.db.commit()

    def api(self, person, operation, method="GET", **data):
        user={"id":person,"username":person,"name":person}
        return project_journal.dispatch(self.db,user,operation,method,{"projectId":"P","expectedActorId":person,**data})

    def test_time_replay_conflict_correction_and_24_hour_total(self):
        values=dict(team="甲团队",minutes=60,day="2026-01-02",description="核对附件",task="",requestId=str(uuid4()))
        first=self.api("law","journal","POST",**values)
        self.assertEqual(first,self.api("law","journal","POST",**values))
        with self.assertRaises(business.BusinessError):
            self.api("law","journal","POST",**(values|{"minutes":3}))
        for person in ("client","peer"):
            with self.assertRaises(business.BusinessError):
                self.api(person,"journal","POST",**values,**first,version=1)
        with self.assertRaises(business.BusinessError):
            self.api("law","journal","POST",**(values|{"requestId":str(uuid4()),"minutes":1440,"projectId":"Q"}))
        self.api("law","journal","POST",**(values|first|{"minutes":90,"version":1}))
        with self.assertRaises(business.BusinessError):
            self.api("law","journal","POST",**(values|first|{"minutes":99,"version":1}))
        self.assertEqual([r["minutes"] for r in self.api("peer","journal")["logs"]],[90])
        with self.assertRaises(business.BusinessError):
            self.api("client","journal")

    def test_stage_publication_revocation_and_scope(self):
        fields=dict(stage="签约",status="办理中",day="",note="底稿",published=False,version=0)
        self.api("law","overview","POST",**fields)
        self.assertFalse(self.api("client","overview")["projects"][0]["stages"])
        self.api("law","overview","POST",**(fields|{"published":True,"note":"已收件","version":1}))
        self.assertEqual(self.api("client","overview")["projects"][0]["stages"][0]["note"],"已收件")
        self.api("law","overview","POST",**(fields|{"version":2}))
        self.assertFalse(self.api("client","overview")["projects"][0]["stages"])
        for op in ("journal","overview"):
            with self.assertRaises(business.BusinessError):
                self.api("peer",op,projectId="Q")
            with self.assertRaises(business.BusinessError):
                self.api("law",op,expectedActorId="peer")
        self.db.execute("UPDATE biz_projects SET archived=1 WHERE id='P'")
        with self.assertRaises(business.BusinessError):
            self.api("law","overview","POST",**(fields|{"version":3}))

    def test_review_task_keeps_its_file_boundary_in_overview_history_and_time_picker(self):
        import case_nodes
        user={"id":"law","username":"law","name":"law"}
        def case(action,**fields):
            return case_nodes.dispatch(self.db,user,"POST",dict(projectId="P",expectedActorId="law",action=action,**fields))
        with patch("case_nodes.project_cloud") as cloud, patch("managed_workflow.project_cloud") as journal_cloud:
            cloud.return_value.check_read.return_value={"id":"file1","name":"阅卷.pdf","etag":"v1"}
            journal_cloud.return_value.list_files.return_value=[{"id":"file1"}]
            note=case("add-note",fileId="file1",etag="v1",note="内部意见",location="",requestId="note")
            node=case("create",title="申报准备",dueDate="2026-12-01",tasks=[dict(title="普通待办",kind="action",assigneeId="law")])
            case("note-task",noteId=note["noteId"],nodeId=node["nodeId"],title="核对原件",dueDate="2026-12-02",assigneeId="law",requestId="task")
            self.assertIn("核对原件",str(self.api("law","overview")))
            self.assertNotIn("核对原件",str(self.api("client","overview")))
            journal_cloud.return_value.list_files.side_effect=server.ApiError(503,"资料暂不可读")
            self.assertNotIn("核对原件",str(self.api("law","overview")))
            self.assertNotIn("核对原件",str(self.api("law","journal")))
            self.assertIn("普通待办",str(self.api("law","overview")))
