import os
import io
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from unittest.mock import patch

import business
import case_nodes
import server


class CaseNodesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enter_patch(patch.object(server, "DATABASE", str(Path(folder.name)/"test.sqlite")))
        self.enter_patch(patch.dict(os.environ,WORKBENCH_MANAGED_PROJECT="P"))
        server.init_db()
        server.init_db()
        self.db = sqlite3.connect(server.DATABASE)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES ('P','本地试点',''),('Q','旧项目','')")
        self.people = {}
        for uid,role,access in (("law","lawyer","editor"),("a","client","submitter"),
                                ("b","client","submitter"),("view","lawyer","viewer"),
                                ("outsider","lawyer","remove")):
            user = {"id":uid,"username":uid,"name":uid}
            self.people[uid]=user
            business.session(self.db,user)
            self.db.execute("UPDATE biz_users SET role=?,status='active' WHERE id=?",(role,uid))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('P',?,?)",(uid,access))
        self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('Q','law','editor')")
        self.originals = {}
        for f,author in (("first","a"),("second","a"),("other","b")):
            self.originals[f]={"id":f,"name":"cloud-"+f,"etag":'v1'}
            self.db.execute("""INSERT INTO managed_file_access(project,file,visibility,submitterId,displayName)
                               VALUES ('P',?,'submission',?,?)""",(f,author,f+".pdf"))
        self.cloud=self.enter_patch(patch.object(case_nodes,"project_cloud")).return_value
        self.cloud.list_files.side_effect=lambda:list(self.originals.values())
        self.cloud.check_read.side_effect=lambda f:self.originals[f] if f in self.originals else self.missing()
        self.db.commit()

    def missing(self):
        raise server.ApiError(404,"不在此项目")

    def enter_patch(self,p):
        self.addCleanup(p.stop)
        return p.start()

    def read(self, uid, **params):
        return case_nodes.dispatch(self.db,self.people[uid],"GET",dict(projectId="P")|params)

    def post(self, uid, op, **params):
        return case_nodes.dispatch(self.db,self.people[uid],"POST",
                                   dict(projectId="P",expectedActorId=uid,action=op)|params)

    def create(self, **fields):
        tasks=[dict(title="合同",kind="file",assigneeId="a"),dict(title="联系经办人",kind="action",assigneeId="b")]
        opts=dict(title="交件",dueDate="2026-11-30",tasks=tasks)|fields
        return self.post("law","create",**opts)["nodeId"]

    def task(self,uid,index=0):
        return self.read(uid)["nodes"][0]["tasks"][index]

    def expect(self, code, fn,*args,**kwargs):
        with self.assertRaises((server.ApiError,business.BusinessError)) as error:
            fn(*args,**kwargs)
        self.assertEqual(error.exception.status,code)

    def test_task_links_back_to_each_milestone_and_only_discloses_internal_links_to_team(self):
        import project_journal

        self.create(requestId="split-obligations")
        tid = self.task("a")["id"]
        for stage, title in [("债权申报", "补件送交"), ("合同交付", "交易附件归档")]:
            project_journal.dispatch(self.db, self.people["law"], "overview", "POST", {
                "projectId": "P", "expectedActorId": "law", "action": "case-save",
                "stage": stage, "title": title, "version": 0, "requestId": title, "taskIds": [tid]})
        grouped = self.read("law")["nodes"]
        self.assertEqual(len(grouped), 1)
        self.assertEqual(len(grouped[0]["tasks"]), 2)
        linked = next(t for t in grouped[0]["tasks"] if t["id"] == tid)
        self.assertEqual([m["title"] for m in linked["milestones"]], ["补件送交", "交易附件归档"])
        self.assertNotIn("milestones", self.task("a"))
        self.assertNotIn("milestones", self.task("b"))

    def test_scope_review_resubmit_history_and_published_progress(self):
        node=self.create(requestId="create")
        self.assertEqual(self.create(requestId="create"),node)
        task=self.task("a")["id"]
        self.assertEqual(len(self.read("law")["nodes"][0]["tasks"]),2)
        self.assertEqual([x["title"] for x in self.read("b")["nodes"][0]["tasks"]],["联系经办人"])
        self.assertEqual(self.read("a")["assignees"],[])
        self.expect(404,self.read,"outsider")
        self.expect(404,self.read,"law",projectId="Q")
        self.expect(404,self.post,"b","submit",taskId=task,version=1,fileId="other",etag="v1")
        self.expect(404,self.post,"a","submit",taskId=task,version=1,fileId="other",etag="v1")
        self.db.execute("UPDATE managed_file_access SET visibility='shared' WHERE file='other'")
        self.db.commit()
        self.expect(404,self.post,"a","submit",taskId=task,version=1,fileId="other",etag="v1")
        self.post("a","submit",taskId=task,version=1,fileId="first",etag="v1",note="甲私人说明")
        self.expect(403,self.post,"a","confirm",taskId=task,version=2)
        self.expect(400,self.post,"law","return",taskId=task,version=2)
        self.post("law","return",taskId=task,version=2,note="缺签字")
        self.post("a","submit",taskId=task,version=3,fileId="second",etag="v1")
        self.expect(409,self.post,"law","confirm",taskId=task,version=3)
        self.post("law","confirm",taskId=task,version=4)
        view=self.task("a")
        self.assertEqual(view["state"],"done")
        self.assertEqual(view["attachment"]["id"],"second")
        self.assertEqual([e["attachment"]["id"] for e in view["events"] if e["attachment"]],["first","second"])
        self.assertEqual(view["events"][-1]["actorName"],"law")
        self.assertEqual(self.read("a")["nodes"][0]["state"],"active")
        self.assertNotIn("甲私人说明",str(self.read("b")))
        self.post("law","publish",nodeId=node,note="项目进度",requestId="once")
        self.post("law","publish",nodeId=node,note="项目进度",requestId="once")
        self.assertEqual(len(self.read("b")["nodes"][0]["updates"]),1)
        bt=self.task("b")["id"]
        self.post("b","submit",taskId=bt,version=1)
        self.post("law","confirm",taskId=bt,version=2)
        self.assertEqual(self.read("a")["nodes"][0]["state"],"done")
        self.db.execute("UPDATE managed_file_access SET visibility='internal' WHERE file='first'")
        self.db.commit()
        self.assertIsNone(self.task("a")["events"][1]["attachment"])
        self.assertEqual(self.task("law")["events"][1]["attachment"]["name"],"first.pdf")

    def test_file_version_and_handoff_do_not_transfer_private_history(self):
        self.create(tasks=[dict(title="凭证",kind="file",assigneeId="a")])
        task=self.task("a")["id"]
        self.post("a","submit",taskId=task,version=1,fileId="first",etag="v1",note="甲的材料")
        self.originals["first"]["etag"]="v2"
        stale=self.task("law")
        self.assertTrue(stale["canReview"])
        self.assertIsNone(stale["attachment"])
        self.expect(409,self.post,"law","confirm",taskId=task,version=2)
        self.post("law","return",taskId=task,version=2,note="甲重交")
        self.post("law","reassign",taskId=task,version=3,assigneeId="b")
        self.assertEqual(self.read("a")["nodes"],[])
        self.assertEqual(self.task("b")["attachment"],None)
        self.assertEqual([e["action"] for e in self.task("b")["events"]],["reassign"])
        self.assertEqual(len(self.task("law")["events"]),4)
        self.expect(404,self.post,"a","submit",taskId=task,version=4,fileId="first",etag="v2")
        self.post("b","submit",taskId=task,version=4,fileId="other",etag="v1")
        self.db.execute("UPDATE biz_members SET access='remove' WHERE userId='b'")
        self.db.commit()
        self.expect(404,self.read,"b")

    def test_readonly_account_switch_and_atomic_invalid_task(self):
        self.expect(400,self.create,tasks=[dict(title="第一项",kind="action",assigneeId="a"),
                                           dict(title="不可办理",kind="file",assigneeId="view")])
        self.assertEqual(self.read("law")["nodes"],[])
        self.create()
        self.expect(409,self.post,"law","publish",nodeId="absent",expectedActorId="b")
        self.expect(403,self.post,"view","publish",nodeId="absent")
        task=self.task("a")["id"]
        self.db.execute("UPDATE biz_members SET access='viewer' WHERE userId='a'")
        self.db.commit()
        self.assertFalse(self.task("a")["canSubmit"])
        self.expect(403,self.post,"a","submit",taskId=task,version=1,fileId="first",etag="v1")
        self.db.execute("UPDATE biz_projects SET archived=1 WHERE id='P'")
        self.db.commit()
        self.assertFalse(self.read("law")["canManage"])
        self.expect(403,self.create)

    def test_review_handoff_keeps_original_note_in_both_views(self):
        self.db.execute("UPDATE biz_members SET access='editor' WHERE userId='view'")
        self.db.commit()
        args = dict(fileId="first",etag="v1",location="第8页",note="缺内部附件",requestId="note-1")
        note = self.post("law","add-note",**args)["noteId"]
        self.assertEqual(self.post("law","add-note",**args)["noteId"],note)
        self.expect(409,self.post,"law","add-note",**(args|{"note":"其他内容"}))
        self.expect(400,self.post,"law","note-task",noteId=note,title="核对附件",assigneeId="a",
                    dueDate="2026-11-30",requestId="invalid")
        self.assertEqual(self.read("law")["nodes"],[])
        inputs = dict(noteId=note,title="核对附件",assigneeId="law",dueDate="2026-11-30",requestId="task-1")
        made = self.post("law","note-task",**inputs)
        self.assertEqual(self.post("law","note-task",**inputs),made)
        self.expect(409,self.post,"law","note-task",**(inputs|{"title":"重复编号"}))
        task = made["taskId"]
        self.post("law","submit",taskId=task,version=1,note="已索取合同附件")
        self.post("law","reassign",taskId=task,version=2,assigneeId="view",note="请按原件第八页继续核对")
        self.assertEqual(self.post("law","note-task",**inputs),made)
        self.expect(400,self.post,"law","reassign",taskId=task,version=3,assigneeId="a")
        self.originals["first"]["etag"]="v2"
        result = self.task("view")
        self.assertEqual(result["sourceNote"],dict(id=note,fileId="first",etag="v1",currentEtag="v2",
             name="first.pdf",note="缺内部附件",location="第8页",actorId="law",actorName="law",
             at=result["sourceNote"]["at"]))
        self.assertIn("请按原件第八页继续核对",result["events"][-1]["note"])
        self.assertEqual(result["assigneeId"],"view")
        self.assertEqual([e["action"] for e in result["events"]],["create","submit","reassign"])
        self.assertIn("已索取合同附件", [e["note"] for e in result["events"]])
        self.post("view","submit",taskId=task,version=3,note="已核对")
        self.post("law","confirm",taskId=task,version=4)
        note_list = self.read("view",fileId="first")
        self.assertEqual([n["id"] for n in note_list["notes"]],[note])
        self.assertEqual(note_list["notes"][0]["tasks"],[
            dict(id=task,nodeId=made["nodeId"],title="核对附件",state="done",assigneeName="view")])
        self.expect(409,self.post,"law","add-note",**(args|{"requestId":"new"}))
        self.assertEqual(self.post("law","add-note",**args)["noteId"],note)
        self.assertEqual(self.read("a")["nodes"],[])

    def test_evidence_anchor_and_concurrent_task_handoff(self):
        self.db.execute("UPDATE managed_file_access SET displayName='证据.txt' WHERE file='first'")
        self.db.execute("UPDATE biz_members SET access='editor' WHERE userId='view'")
        self.db.commit()
        self.cloud.download.side_effect=lambda *_:io.BytesIO("甲😀公司已支付八百万元。".encode())
        anchor=dict(kind="passage",start=4,quote="已支付八百万元",purpose="资金凭证")
        args=dict(fileId="first",etag="v1",location="第 1 行",note="核实付款",anchor=anchor,requestId="cite")
        note=self.post("law","add-note",**args)["noteId"]
        self.assertEqual(self.read("view",fileId="first")["notes"][0]["anchor"],anchor)
        self.expect(409,self.post,"law","add-note",**(args|{"requestId":"typo","anchor":anchor|{"start":5}}))
        self.expect(404,self.read,"a",fileId="first")
        action=dict(noteId=note,title="补取用途凭证",assigneeId="law",dueDate="2026-11-30",
                    dueBasis="通知第 7 条",requestId="create")
        task=self.post("law","note-task",**action)["taskId"]
        self.assertEqual(self.post("law","note-task",**action)["taskId"],task)
        self.assertEqual(self.task("law")["dueBasis"],"通知第 7 条")
        barrier=Barrier(2)
        def reassign():
            conn=sqlite3.connect(server.DATABASE)
            conn.row_factory=sqlite3.Row
            try:
                barrier.wait()
                case_nodes.dispatch(conn,self.people["law"],"POST",dict(projectId="P",expectedActorId="law",
                    action="reassign",assigneeId="view",version=1,taskId=task))
                return 200
            except (server.ApiError,business.BusinessError) as e:
                return e.status
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=[pool.submit(reassign) for _ in range(2)]
        self.assertEqual(sorted(f.result() for f in replies),[200,409])
        latest=self.task("view")
        self.assertEqual(latest["sourceNote"]["anchor"],anchor)
        self.assertEqual(latest["assigneeId"],"view")
        self.assertEqual([e["action"] for e in latest["events"]],["create","reassign"])

    def test_client_never_sees_internal_work_after_role_change_or_via_shared_node(self):
        self.db.execute("UPDATE managed_file_access SET visibility='shared' WHERE file='first'")
        self.db.execute("UPDATE biz_members SET access='editor' WHERE userId='view'")
        self.db.commit()
        node = self.create(tasks=[dict(title="公开交件",kind="action",assigneeId="a")])
        n = self.post("law","add-note",fileId="first",etag="v1",note="内部意见",requestId="r")["noteId"]
        linked = self.post("law","note-task",noteId=n,title="内部复核",assigneeId="view",
                           dueDate="2026-11-30",nodeId=node,requestId="t")
        public = self.task("a")["id"]
        self.post("a","submit",taskId=public,version=1)
        self.post("law","confirm",taskId=public,version=2)
        self.assertEqual(self.read("a")["nodes"][0]["state"],"done")
        self.assertEqual(self.read("law")["nodes"][0]["state"],"active")
        self.assertNotIn("内部复核", str(self.read("a")))
        self.db.execute("UPDATE biz_users SET role='client' WHERE id='view'")
        self.db.execute("UPDATE biz_members SET access='submitter' WHERE userId='view'")
        self.db.commit()
        self.expect(404,self.read,"view",fileId="first")
        self.expect(403,self.post,"view","add-note",fileId="first",etag="v1",note="记录",requestId="r")
        self.expect(404,self.post,"view","submit",taskId=linked["taskId"],version=1)
        self.assertEqual(self.read("view")["nodes"],[])
        self.expect(404,self.read,"outsider",fileId="first")
        self.expect(404,self.post,"outsider","note-task",noteId=n,title="测试",
                    assigneeId="law",dueDate="2026-12-30",requestId="other")
        logged = [row["detail"] for row in self.db.execute("SELECT detail FROM biz_audit")]
        self.assertFalse(any("内部意见" in detail for detail in logged))

    def test_k07_review_handoff_and_client_delivery_on_same_node(self):
        from test_analysis import docx

        self.db.execute("UPDATE biz_members SET access='editor' WHERE projectId='P' AND userId='view'")
        self.db.execute("UPDATE managed_file_access SET visibility='internal',displayName=? WHERE file='first'",
                        ("K07 尾款与设备放行核对单.docx",))
        self.db.commit()
        quote = "尾款到账并取得签收联后方可放行设备"
        document = docx("<w:p><w:r><w:t>K07 交付</w:t></w:r></w:p>"
                        f"<w:p><w:r><w:t>约定：{quote}。</w:t></w:r></w:p>")
        self.cloud.download.side_effect = lambda *_: io.BytesIO(document)
        anchor = dict(kind="passage", start=3, quote=quote, purpose="合同约定")
        note_args = dict(fileId="first", etag="v1", location="第 2 段", anchor=anchor,
                         note="内部意见：须查回款凭证原件", requestId="review-k07")
        review = self.post("law", "add-note", **note_args)["noteId"]
        self.cloud.download.assert_called_with("first", "v1")
        node = self.create(title="K07 设备交件",
                           tasks=[dict(kind="file", assigneeId="a", title="提交设备签收联")])
        linked = self.post("law", "note-task", nodeId=node, noteId=review, assigneeId="law",
                           title="核对 K07 设备放行条件", dueDate="2026-12-02", dueBasis="原件第 2 段",
                           requestId="k07-internal")
        internal_task = linked["taskId"]
        self.post("law", "submit", taskId=internal_task, version=1, note="已向经办人调取凭证")
        self.post("law", "reassign", taskId=internal_task, version=2, assigneeId="view",
                  note="接手后先比对签收联")
        received = next(task for task in self.read("view")["nodes"][0]["tasks"] if task["id"] == internal_task)
        self.assertEqual(received["assigneeId"], "view")
        self.assertEqual(received["dueBasis"], "原件第 2 段")
        source = received["sourceNote"]
        self.assertEqual((source["fileId"], source["name"], source["etag"], source["location"], source["anchor"]),
                         ("first", "K07 尾款与设备放行核对单.docx", "v1", "第 2 段", anchor))
        self.assertEqual((source["actorId"], source["note"]), ("law", note_args["note"]))
        self.assertEqual([event["action"] for event in received["events"]], ["create", "submit", "reassign"])
        self.assertEqual(received["events"][1]["note"], "已向经办人调取凭证")
        self.assertIn("接手后先比对签收联", received["events"][2]["note"])
        self.post("view", "submit", taskId=internal_task, version=3, note="已核对凭证")
        self.post("law", "confirm", taskId=internal_task, version=4)
        original_review = self.read("view", fileId="first")["notes"][0]
        self.assertEqual((original_review["id"], original_review["tasks"][0]["id"],
                          original_review["tasks"][0]["state"]), (review, internal_task, "done"))

        client_node = self.read("a")["nodes"][0]
        self.assertEqual([task["title"] for task in client_node["tasks"]], ["提交设备签收联"])
        self.assertEqual(client_node["updates"], [])
        delivery = client_node["tasks"][0]["id"]
        self.post("a", "submit", taskId=delivery, version=1, fileId="second", etag="v1", note="签收联已交")
        self.post("law", "confirm", taskId=delivery, version=2)
        public_note = "签收联已收，交件核对完成。"
        for _ in range(2):
            self.post("law", "publish", nodeId=node, note=public_note, requestId="k07-publish")
        client_node = self.read("a")["nodes"][0]
        self.assertEqual(client_node["state"], "done")
        self.assertEqual(client_node["tasks"][0]["attachment"]["id"], "second")
        self.assertEqual([(item["note"], item["actorName"]) for item in client_node["updates"]],
                         [(public_note, "law")])
        for private_detail in (internal_task, quote, note_args["note"], "已向经办人调取凭证", "接手后先比对签收联"):
            self.assertNotIn(private_detail, str(client_node))
        self.expect(404, self.read, "a", fileId="first")
        self.expect(404, self.post, "a", "submit", taskId=internal_task, version=5)
        self.assertEqual(self.read("b")["nodes"], [])
        self.originals["first"]["etag"] = "v2"
        latest = next(task for task in self.read("view")["nodes"][0]["tasks"] if task["id"] == internal_task)
        self.assertEqual((latest["sourceNote"]["etag"], latest["sourceNote"]["currentEtag"]), ("v1", "v2"))

    def test_review_rechecks_membership_after_cloud_read_and_preserves_archive(self):
        def remove_after_read(file):
            self.db.execute("UPDATE biz_members SET access='remove' WHERE projectId='P' AND userId='law'")
            self.db.commit()
            return self.originals[file]
        self.cloud.check_read.side_effect = remove_after_read
        self.expect(404,self.post,"law","add-note",fileId="first",etag="v1",note="敏感信息",requestId="r")
        self.assertEqual(self.db.execute("SELECT count(*) FROM case_file_notes").fetchone()[0],0)
        self.db.execute("UPDATE biz_members SET access='editor' WHERE projectId='P' AND userId='law'")
        self.db.commit()
        self.cloud.check_read.side_effect=lambda f:self.originals[f]
        self.expect(403,self.post,"view","add-note",fileId="first",etag="v1",note="查看人",requestId="r")
        self.expect(409,self.post,"law","add-note",fileId="first",etag="v1",note="切换账号",
                    requestId="r",expectedActorId="view")
        note = self.post("law","add-note",fileId="first",etag="v1",note="存档",requestId="r")["noteId"]
        self.db.execute("UPDATE biz_projects SET archived=1 WHERE id='P'")
        self.db.commit()
        result = self.read("law",fileId="first")
        self.assertFalse(result["canManage"])
        self.assertEqual(result["notes"][0]["id"],note)
        self.expect(403,self.post,"law","note-task",noteId=note,title="归档后",assigneeId="law",
                    dueDate="2026-11-30",requestId="t")
