"""隔离项目核查范围与凭证复核闭环。"""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import business as biz
import case_catalog
import claim_progress
import server


class ScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(server, "DATABASE", str(Path(tmp.name)/"scope.db")).start()
        patch.dict(os.environ, WORKBENCH_MANAGED_PROJECT="P").start()
        server.init_db()
        server.init_db()
        db = self.db = sqlite3.connect(server.DATABASE)
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("INSERT INTO biz_projects(id,name,description) VALUES('P','测试甲',''),('Q','测试乙','')")
            for uid,role,access in (("mgr","manager","manager"),("law","lawyer","editor"),
                                    ("peer","lawyer","editor"),("reader","lawyer","viewer"),
                                    ("client","client","submitter")):
                db.execute("INSERT INTO biz_users(id,name,username,role,status) VALUES(?,?,?,?,'active')",
                           (uid,uid,uid,role))
                db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('P',?,?)", (uid,access))
            db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('Q','mgr','manager')")
            for pid in ("P","Q"):
                claim_progress.enable(db, pid)
                db.execute("INSERT INTO case_catalog_packs VALUES(?,'{}','[]','[]','now')", (pid,))
            for fid, pid in (("proof","P"), ("letter","P"), ("other","Q")):
                db.execute("INSERT INTO case_catalog_files VALUES(?,?,?,'v1','dir',?,?,'file',1,'digest')",
                           (pid,fid,fid,"资料/"+fid+".pdf",fid+".pdf"))
                db.execute("INSERT INTO case_catalog_members VALUES(?,?)",(pid,fid))
                db.execute("INSERT INTO managed_file_access(project,file,displayName) VALUES(?,?,?)",
                           (pid,fid, "已脱敏-"+fid+".pdf"))
                db.execute("INSERT INTO project_files(project,file,bound_etag) VALUES(?,?,'v1')", (pid,fid))
        self.cloud = patch("claim_progress.project_cloud").start().return_value
        patch("managed_workflow.project_cloud",return_value=self.cloud).start()
        self.versions = {"proof":"v1","letter":"v1","other":"v1"}
        self.cloud.check_read.side_effect = self.read
        self.cloud.find_files_at.side_effect = lambda ids, hints: [self.read(fid) for fid in ids if fid in self.versions]

    def read(self, fid):
        self.assertFalse(self.db.in_transaction)
        if fid not in self.versions:
            raise server.ApiError(404, "凭证已移除")
        return dict(id=fid,etag=self.versions[fid],name=fid+".pdf")

    def api(self, uid, action=None, **data):
        body = dict(projectId="P", expectedActorId=uid)
        if action:
            body.update(action=action if action in ("task","task-edit") else "scope-"+action, requestId=str(uuid4()))
        return claim_progress.dispatch(self.db, dict(id=uid, username=uid, name=uid),
                                       "POST" if action else "GET", body | data)

    def items(self, uid="mgr"):
        return self.api(uid)["progressScope"]["items"]

    def add(self, code="A1", **options):
        data = dict(track="claim",batch="首批",code=code,title="第 "+code+" 笔")
        return self.api("mgr","add", **(data | options))["id"]

    def submit(self, key, v=1, **options):
        fields = dict(id=key,version=v,evidence=[dict(fileId="proof", etag="v1",location="签收页")],
                      note="取得收件回执", next="复核凭证")
        return self.api("law","submit", **(fields | options))

    def verify(self, key, v=2, **options):
        return self.api("peer","confirm", **(dict(id=key,version=v,note="核对版本金额与笔次") | options))

    def denied(self, status, fn, *args, **kw):
        with self.assertRaises((server.ApiError,biz.BusinessError)) as exc:
            fn(*args, **kw)
        self.assertEqual(status, exc.exception.status, str(exc.exception))

    def test_isolated_batch_and_receipts(self):
        self.assertEqual(self.items(), [])
        self.assertTrue(self.api("mgr")["progressScope"]["canDefine"])
        self.assertFalse(self.api("law")["progressScope"]["canDefine"])
        one = self.add(requestId="unique")
        self.assertEqual(self.add(requestId="unique"), one)
        self.denied(409,self.add,code="A2",requestId="unique")
        self.denied(409,self.add,code="ａ１")
        two = self.add(code="A2")
        self.submit(one)
        self.assertEqual([i["status"] for i in self.items()],["submitted","pending"])
        self.assertFalse(self.items("law")[0]["canReview"])
        self.assertTrue(self.items("peer")[0]["canReview"])
        self.denied(403,self.api,"law","confirm",id=one,version=2,note="自行确认")
        self.denied(409,self.verify,one,v=1)
        self.denied(400,self.verify,one,evidence=[])
        self.verify(one, requestId="verify")
        self.verify(one, requestId="verify")
        self.denied(409,self.submit,one,3)
        first,second = self.items()
        self.assertEqual(first["status"], "confirmed")
        self.assertEqual(first["evidence"][0]["name"], "已脱敏-proof.pdf")
        self.assertEqual((second["id"],second["status"]), (two,"pending"))
        self.assertEqual([h["action"] for h in first["history"]],["scope-confirm","scope-submit","scope-add"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM biz_audit WHERE entityId=?", (one,)).fetchone()[0],3)
        self.assertEqual(self.api("mgr")["tasks"], [])
        self.assertEqual(self.api("mgr")["events"], [])

    def test_return_replacement_withdrawal_and_roles(self):
        self.denied(403,self.api,"law","add",batch="首批",track="claim",title="申请件",code="A1")
        self.assertNotIn("progressScope", self.api("client"))
        self.assertFalse(self.api("reader")["progressScope"]["canRecord"])
        key = self.add()
        self.denied(403,self.api,"reader","submit",id=key,version=1,note="检查")
        self.denied(403,self.api,"client","submit",id=key,version=1,note="检查")
        self.denied(404,self.api,"mgr","withdraw",projectId="Q",id=key,version=1,note="跨项目")
        self.submit(key)
        self.api("peer","return",id=key,version=2,note="页码不符",next="补页码")
        self.assertEqual(self.items()[0]["status"],"returned")
        self.denied(409,self.verify,key,v=3)
        self.submit(key,3,evidence=[dict(fileId="letter",etag="v1",location="第 2 页")])
        self.verify(key,4)
        self.denied(403,self.api,"law","withdraw",id=key,version=5,note="退出")
        self.api("mgr","withdraw",id=key,version=5,note="退出本批范围")
        self.assertEqual(self.items()[0]["status"], "withdrawn")
        self.denied(409,self.submit,key,6)
        self.assertNotEqual(self.add(),key)
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_stale_no_longer_counts_and_rebinds(self):
        key = self.add()
        self.submit(key)
        self.versions["proof"]="v2"
        self.denied(409,self.verify,key)
        self.assertEqual(self.items()[0]["status"],"stale")
        self.versions["proof"]="v1"
        self.verify(key)
        self.assertEqual(self.items()[0]["status"],"confirmed")
        with self.db:
            case_catalog.finish_membership(self.db,"P",["letter"])
        expired = self.items()[0]
        self.assertEqual((expired["status"],expired["evidence"],expired["canRecord"]), ("stale", [], True))
        self.denied(403,self.submit,key,3)
        self.submit(key,3,evidence=[dict(fileId="letter",etag="v1",location="第二页")])
        self.verify(key,4)
        self.assertEqual(self.items()[0]["status"],"confirmed")
        self.versions.pop("letter")
        self.assertEqual(self.items()[0]["status"],"stale")

    def test_file_grants_and_membership_rechecked_after_cloud_reads(self):
        key = self.add()
        self.denied(400,self.submit,key,evidence=[])
        self.denied(400,self.submit,key,evidence=[dict(fileId="proof",etag="v1",location="")])
        self.denied(403,self.submit,key,evidence=[dict(fileId="other",etag="v1",location="页 1")])
        with self.db:
            self.db.execute("INSERT INTO intake_approved VALUES ('P','proof','v1','f','sha','masked','')")
        self.denied(403,self.submit,key)
        self.cloud.check_read.assert_not_called()
        def revoke(fid):
            with self.db:
                self.db.execute("UPDATE biz_members SET access='viewer' WHERE userId='law'")
            return self.read(fid)
        self.cloud.check_read.side_effect = revoke
        self.denied(403,self.submit,key,evidence=[dict(fileId="letter",etag="v1",location="页 1")])
        self.assertEqual(self.items()[0]["version"],1)

    def test_each_track_and_batch_have_independent_scope(self):
        for track in ("claim","product","asset","delivery"):
            self.add(track=track)
        self.add(batch="第二批")
        self.assertEqual(len(self.items()),5)
        self.denied(400,self.add,track="unknown")
        self.denied(409,self.api,"mgr","add",expectedActorId="peer",batch="B",code="2",track="claim",title="B")

    def test_options_require_scope_grant_binding_and_current_non_restricted_version(self):
        def options():
            return self.api("law",includeFiles="1")["progressScope"]["files"]
        self.assertNotIn("files", self.api("law")["progressScope"])
        self.assertNotIn("files", self.api("reader",includeFiles="1")["progressScope"])
        self.assertEqual({r["id"] for r in options()}, {"proof","letter"})
        with self.db:
            self.db.execute("INSERT INTO intake_approved VALUES ('P','proof','v1','f','sha','masked','')")
        self.assertEqual(options(),[dict(id="letter", etag="v1", name="已脱敏-letter.pdf")])
        with self.db:
            self.db.execute("UPDATE project_files SET bound_etag='v2' WHERE file='letter'")
        self.assertEqual(options(),[])

    def test_cloud_outage_does_not_allow_substitution_of_confirmed_material(self):
        key = self.add()
        self.submit(key)
        self.verify(key)
        lost = server.ApiError(503, "暂时无法连接")
        def temporarily_down(fid):
            if fid == "proof":
                raise lost
            return self.read(fid)
        self.cloud.check_read.side_effect = temporarily_down
        with patch.object(self.cloud,"find_files_at",side_effect=lost):
            scope = self.api("peer")["progressScope"]
            self.assertTrue(scope["unavailable"])
            self.assertEqual(scope["items"][0]["evidence"], [])
            self.assertFalse(scope["items"][0]["canRecord"])
            self.denied(503,self.submit,key,3,evidence=[dict(fileId="letter",etag="v1",location="第二页")])
        item = self.items()[0]
        self.assertEqual((item["status"],item["version"]),("confirmed",3))
        self.assertEqual(item["evidence"][0]["fileId"],"proof")

    def task(self, **args):
        data = dict(title="核对两期材料", stage="", assigneeId="law", note="核对资料")
        data.update(args)
        return self.api("law", "task-edit" if "id" in args else "task", **data)["id"]

    def test_task_scope_multi_track_order_edit_omit_and_withdraw(self):
        first = self.add(track="product", title="甲产品 A 期")
        receipt = self.add(track="claim", title="申报笔次")
        second = self.add(track="product", batch="第二批", title="甲产品 B 期")
        also = self.add(track="product", batch="另一批", title="甲产品 B 期")
        setup = dict(scopeItemIds=[second,first,receipt,second,also], requestId="create-scope-task")
        task = self.task(**setup)
        self.assertEqual(task,self.task(**setup))
        self.denied(409,self.task,requestId="create-scope-task",scopeItemIds=[])
        def visible():
            return self.api("reader")["tasks"][0]
        self.assertEqual(visible()["scopeItemIds"],[second,first,receipt,also])
        self.assertEqual(visible()["products"],["甲产品 B 期","甲产品 A 期"])
        self.task(id=task, version=1, title="调整标题")
        self.assertEqual(visible()["scopeItemIds"],[second,first,receipt,also])
        patch_data = dict(id=task, version=2, scopeItemIds=[receipt,second], requestId="edit-members")
        self.task(**patch_data)
        self.task(**patch_data)
        self.assertEqual(visible()["scopeItemIds"],[receipt,second])
        self.api("mgr","withdraw",id=second,version=1,note="移出该产品期次")
        self.assertEqual(visible()["scopeItemIds"],[receipt])
        self.assertEqual(visible()["products"],[])
        self.denied(409,self.task,id=task,version=3,scopeItemIds=[second])
        self.assertEqual(visible()["version"],3)
        self.task(id=task,version=3,scopeItemIds=[])
        self.assertEqual(visible()["scopeItemIds"],[])
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_task_reuse_and_private_scope(self):
        one = self.add(track="product", title="内部产品 A 期")
        two = self.add(track="claim")
        options = dict(stepId="scope-identity",phase="s1",milestone="M11",reuseStepTask=True)
        task = self.task(scopeItemIds=[one], **options)
        self.assertEqual(self.task(**options),task)
        self.assertEqual(self.task(scopeItemIds=[one], **options),task)
        self.denied(409,self.task,scopeItemIds=[two], **options)
        self.assertEqual(self.api("law")["tasks"][0]["scopeItemIds"],[one])
        self.task(assigneeId="client", disclosed=True, scopeItemIds=[one,two])
        client = self.api("client")
        self.assertEqual(len(client["tasks"]),1)
        self.assertNotIn("scopeItemIds",client["tasks"][0])
        self.assertNotIn("内部产品 A 期",str(client))
        self.assertNotIn(one,str(client))

    def test_invalid_scope_rejects_entire_task_change(self):
        other = self.add(projectId="Q")
        self.denied(409,self.task,scopeItemIds=[other])
        self.denied(400,self.task,scopeItemIds=other)
        self.denied(400,self.task,scopeItemIds=[{}])
        self.assertEqual(self.api("law")["tasks"], [])
        key = self.task()
        self.denied(409,self.task,id=key,version=1,title="越界更新",scopeItemIds=[other])
        item = self.api("mgr")["tasks"][0]
        self.assertEqual((item["title"],item["version"],item["scopeItemIds"]),("核对两期材料",1,[]))
