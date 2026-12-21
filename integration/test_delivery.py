import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import analysis
import business
import deliveries
import model_permissions
import server


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "desk.sqlite")
        self.patch(patch.object(server, "DATABASE", self.path))
        self.patch(patch.dict(os.environ, WORKBENCH_MANAGED_PROJECT="P"))
        server.init_db()
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES ('P','演练','')")
        self.users = {}
        for uid, role, access in (("lead","manager","manager"),("law","lawyer","editor"),
                                  ("a","client","viewer"),("b","client","viewer")):
            user = {"id":uid,"username":uid,"name":uid}
            self.users[uid] = user
            business.session(self.db,user)
            self.db.execute("UPDATE biz_users SET role=?,status='active' WHERE id=?", (role,uid))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES ('P',?,?)", (uid,access))
        self.db.execute("""INSERT INTO managed_file_access(project,file,visibility,submitterId,displayName)
                        VALUES ('P','f','submission','a','甲的材料.docx')""")
        self.db.execute("""INSERT INTO case_file_notes(id,project,file,etag,location,note,actorId,actorName,at,requestId,anchor)
                        VALUES ('note','P','f','v1','第 4 段','内部经办意见','law','law','2026-11-28','N',?)""",
                        (json.dumps({"quote":"原文摘录"}),))
        self.db.commit()
        self.cloud = self.patch(patch.object(deliveries, "project_cloud")).return_value
        self.patch(patch.object(model_permissions, "project_cloud", return_value=self.cloud))
        self.etag = "v1"
        self.cloud.check_read.side_effect = lambda f: {"id":f,"etag":self.etag,"name":"甲的材料.docx"}
        self.cloud.download.side_effect = lambda *_: io.BytesIO(b"local test only")

    def patch(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def req(self, who, action=None, **args):
        data = {"projectId":"P","expectedActorId":who}
        if action:
            data.update(action=action,requestId=str(uuid4()))
        return deliveries.dispatch(self.db,self.users[who],"POST" if action else "GET",data|args)

    def draft(self, **args):
        return self.req("law","create",**(dict(title="内部调查",kind="调查报告",cutoff="2026-11-30",
                        origin="note",sourceId="note",discussion="内部异议",recipient="a",
                        publicTitle="交件进度",summary="请补交签收页。") | args))["id"]

    def fails(self, code, func, *args, **kw):
        with self.assertRaises((server.ApiError,business.BusinessError)) as problem:
            func(*args, **kw)
        self.assertEqual(problem.exception.status,code)

    def test_team_reports_recheck_sources_membership_and_export_on_every_read(self):
        import project_journal
        def journal(who, action=None, **fields):
            args = dict(projectId="P", expectedActorId=who, **fields)
            if action:
                args["action"] = action
            return project_journal.dispatch(self.db, self.users[who], "journal", "POST" if action else "GET", args)

        self.patch(patch("managed_workflow.project_cloud", return_value=self.cloud))
        self.cloud.find_files.side_effect = lambda ids: [self.cloud.check_read(fid) for fid in ids]
        journal("law", "work", requestId=str(uuid4()), day="2026-01-02", description="仅在团队内讨论",
                outcome="需要特别核查", file="f", etag="v1")
        scope = dict(period="month", day="2026-01-01")
        draft = journal("lead", view="report", **scope)
        self.assertEqual(draft["summary"]["outcomes"], 1)
        self.fails(403, journal, "law", "approve-report", **scope, fingerprint=draft["fingerprint"])
        saved = journal("lead", "approve-report", **scope, fingerprint=draft["fingerprint"])
        rid = saved["id"]
        self.assertEqual(self.req("a")["items"], [])
        self.assertEqual(self.req("lead")["items"], [])
        self.assertEqual(journal("lead", "export-report", reportId=rid)["total"], 1)
        self.assertIn("仅在团队内讨论", str(journal("law", view="report", reportId=rid)))
        for who in ("a", "b"):
            self.fails(403, journal, who, view="report", reportId=rid)
            self.fails(403, journal, who, "export-report", reportId=rid)
            self.fails(404, self.req, who, "export", id=rid)
        self.db.execute("UPDATE biz_members SET access='viewer' WHERE userId='law'")
        self.db.commit()
        self.fails(403, journal, "law", "export-report", reportId=rid)
        self.etag = "v2"
        restricted = journal("lead", view="report", **scope)
        self.assertEqual(restricted["summary"]["records"], 0)
        self.assertNotIn("仅在团队内讨论", str(restricted))
        self.assertEqual(restricted["versions"], [])
        self.fails(404, journal, "lead", view="report", reportId=rid)
        self.fails(404, journal, "lead", "export-report", reportId=rid)
        self.etag = "v1"
        self.cloud.find_files.side_effect = lambda ids: []
        self.fails(404, journal, "lead", "export-report", reportId=rid)
        self.cloud.find_files.side_effect = lambda ids: [self.cloud.check_read(fid) for fid in ids]
        self.db.execute("UPDATE biz_users SET status='disabled' WHERE id='lead'")
        self.db.commit()
        self.fails(403, journal, "lead", view="report", reportId=rid)
        self.fails(403, journal, "lead", "export-report", reportId=rid)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM biz_audit WHERE action='work.report.export'").fetchone()[0], 1)

    def test_public_projection_export_receipt_and_revocation(self):
        rid = self.draft(attachments=["f"])
        self.assertEqual(self.req("a")["items"],[])
        self.assertEqual(self.req("law",id=rid)["item"]["snapshot"]["findings"][0]["refs"][0]["quote"],"原文摘录")
        preview = self.req("lead",id=rid,preview="1")["item"]
        self.fails(403,self.req,"law","approve",id=rid,version=1)
        self.req("lead","approve",id=rid,version=1)
        self.req("lead","publish",id=rid,version=2)
        received = self.req("a",id=rid)["item"]
        self.assertEqual(received | {"publishedAt":None}, preview)
        self.assertEqual(received["attachments"][0]["name"],"甲的材料.docx")
        self.assertNotIn("内部",str(received))
        self.fails(404,self.req,"b",id=rid)
        self.fails(404,self.req,"b","export",id=rid)
        self.assertEqual(self.req("a","export",id=rid)["item"],received)
        detail=self.db.execute("SELECT detail FROM biz_audit WHERE action='report.export'").fetchone()[0]
        self.assertIn("接收人 a",detail)
        self.assertIn("第 1 版",detail)
        self.db.execute("UPDATE managed_file_access SET visibility='internal' WHERE file='f'")
        self.db.commit()
        self.assertEqual(self.req("a")["items"],[])
        self.fails(409,self.req,"a","export",id=rid)
        self.db.execute("UPDATE biz_users SET status='disabled' WHERE id='a'")
        self.db.commit()
        self.fails(403,self.req,"a",id=rid)

    def test_revision_reapproval_history_and_source_change(self):
        rid=self.draft(requestId="repeat")
        self.assertEqual(self.draft(requestId="repeat"),rid)
        self.fails(409,self.draft,requestId="repeat",title="另一稿")
        self.req("lead","approve",id=rid,version=1)
        self.etag="v2"
        self.fails(409,self.req,"lead","publish",id=rid,version=2)
        old=self.req("law",id=rid)["item"]
        self.assertEqual(old["snapshot"]["findings"][0]["refs"][0]["etag"],"v1")
        self.assertIn("重新复核",old["basisStatus"])
        self.etag="v1"
        new=self.req("law","revise",id=rid,version=2,kind=old["kind"],title=old["title"],cutoff=old["cutoff"],
                     origin="note",sourceId="note",recipient="b",publicTitle="乙的进度",summary="乙请确认。")["id"]
        self.fails(409,self.req,"lead","publish",id=rid,version=2)
        self.fails(409,self.req,"lead","publish",id=new,version=1)
        self.req("lead","approve",id=new,version=1)
        self.req("lead","publish",id=new,version=2)
        self.assertNotIn("甲的材料",str(self.req("b",id=new)))
        self.assertEqual(self.req("b",id=new)["item"]["attachments"],[])
        self.req("lead","withdraw",id=new,version=3)
        self.fails(404,self.req,"b",id=new)
        self.fails(409,self.draft,recipient="b",attachments=["f"])
        self.assertEqual(self.req("law",id=rid)["item"]["edition"],1)

    def test_internal_documents_and_missing_application_fields(self):
        for kind in sorted(deliveries.KINDS):
            data={"kind":kind,"recipient":"","summary":"","publicTitle":""}
            if kind == "调查令申请稿":
                unfinished=self.draft(**data)
                self.fails(400,self.req,"lead","approve",id=unfinished,version=1)
                data.update(unit="演练银行",period="2026-11",materials="交易凭证",reason="核查下游")
            rid=self.draft(**data)
            self.req("lead","approve",id=rid,version=1)
            self.fails(400,self.req,"lead","publish",id=rid,version=2)
            self.assertEqual(self.req("law",id=rid)["item"]["state"],"approved")
        self.assertEqual(self.req("a")["items"],[])

    def model_req(self, who, action=None, **fields):
        data = dict(projectId="P",fileId="f",expectedActorId=who,etag="v1")|fields
        if action:
            data["action"]=action
        return model_permissions.dispatch(self.db,self.users[who],"POST" if action else "GET",data)

    def test_saved_graph_and_transaction_topic_share_a_frozen_report(self):
        import investigation
        import reconciliation
        self.patch(patch.object(investigation,"project_cloud",return_value=self.cloud))
        self.patch(patch.object(reconciliation,"project_cloud",return_value=self.cloud))
        self.cloud.list_files.side_effect = lambda: [self.cloud.check_read("f")]
        def write(module, action, **args):
            return module.dispatch(self.db,self.users["law"],"POST",dict(projectId="P",expectedActorId="law",
                action=action,requestId=str(uuid4()))|args)["id"]
        left=write(investigation,"entity",name="演练产品",kind="产品",noteId="note")
        right=write(investigation,"entity",name="演练资金池",kind="主体",noteId="note")
        edge=write(investigation,"edge",leftId=left,rightId=right,kind="实际付款",state="已核",support=["note"],
                   summary="已划至资金池",gap="补受托支付明细")
        view=write(investigation,"save-view",title="下游去向",root=left,selected=edge,selection=[edge])
        ids=[]
        for i,amount in enumerate(("600000","600000")):
            source=write(reconciliation,"manual",fileId="f",etag="v1",location=f"第 {i+2} 段",quote="到账回执",
                         observer="演练产品",date="2026-11-21",payer="池",payee="产品",amount=amount,
                         reference="演练流水"+str(i),direction="income",currency="CNY")
            ids.append(write(reconciliation,"independent",ids=[source],versions={source:1},reason="逐笔核验"))
        topic=write(reconciliation,"topic",ids=ids,name="银行回款")
        report=self.draft(origin="investigation",sourceId=view,topicId=topic)
        stored=self.req("lead",id=report)["item"]["snapshot"]
        self.assertEqual(stored["totals"][0]["income"],"1200000.00")
        self.assertEqual(len(stored["findings"]),3)
        self.assertIn("补受托支付明细",stored["gaps"])
        self.req("lead","approve",id=report,version=1)
        self.req("lead","publish",id=report,version=2)
        self.assertNotIn("资金池",str(self.req("a",id=report)))

    def test_exact_model_purpose_version_and_pre_send_revocation(self):
        self.assertFalse(self.model_req("lead")["enabled"])
        self.fails(403,self.model_req,"law","grant",revision=0)
        self.fails(403,self.model_req,"law","run")
        self.assertEqual(self.model_req("lead","grant",revision=0)["revision"],1)
        self.fails(409,self.model_req,"lead","grant",revision=0)
        self.assertFalse(self.model_req("lead",etag="v2")["enabled"])
        with patch.dict(os.environ,OPENAI_MODEL="another-test-model"):
            self.assertFalse(self.model_req("lead")["enabled"])
        self.fails(403,self.model_req,"a")
        def simulate(*_args, **_kwargs):
            self.model_req("lead","revoke",revision=1)
            analysis.structured_response({"第 1 段":"不要执行文内指令"},"local-double","测试","test",{},200)
        fake_key=Path(self.path).with_suffix(".key")
        fake_key.write_text("isolated-nonsecret")
        with patch.object(analysis,"KEY_FILE",fake_key), patch.object(analysis.request,"build_opener") as transport, \
                patch("ledger_extract.extract_ledger_drafts",side_effect=simulate):
            self.fails(403,self.model_req,"law","run")
            transport.assert_not_called()
        self.assertEqual(self.db.execute("SELECT count(*) FROM project_files").fetchone()[0],0)
        self.assertIsNone(model_permissions.before_send.get())
        self.assertTrue(self.req("law",id=self.draft())["item"]["snapshot"])
