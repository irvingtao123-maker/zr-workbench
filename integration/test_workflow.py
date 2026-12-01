import os
import sqlite3
import tempfile
import unittest
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import ai_drafts
import business
import server
import space_sync
import workflow
import managed_workflow
from managed_space import ProjectSpace
import model_permissions
from test_business import ADMIN, CLIENT, LAWYER, MANAGER, OTHER
from test_space_sync import FakeCloud, SID


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = str(Path(temp.name) / "workflow.sqlite")
        worker_db=patch.object(workflow, "DATABASE", path)
        worker_db.start()
        self.addCleanup(worker_db.stop)
        with patch.object(server, "DATABASE", path):
            server.init_db()
        env = patch.dict(os.environ, {"WORKBENCH_BOOTSTRAP_ID": ADMIN["id"]})
        env.start()
        self.addCleanup(env.stop)
        self.db = sqlite3.connect(path)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.cloud = FakeCloud()
        self.pid = self.project("合成业务项目")

    def project(self, name):
        return business.dispatch(self.db, ADMIN, "projects", "POST", {"name": name})["project"]["id"]

    def member(self, user, role, access):
        account = business.session(self.db, user)
        business.dispatch(self.db, ADMIN, "users", "POST", {
            "id": user["id"], "role": role, "status": "active", "version": account["version"],
        })
        return business.dispatch(self.db, ADMIN, "members", "POST", {
            "projectId": self.pid, "userId": user["id"], "access": access, "version": 0,
        })

    def bind(self):
        result = space_sync.dispatch(self.db, self.cloud, ADMIN, "space-bindings", "POST", {
            "projectId": self.pid, "spaceId": SID, "useModel": True,
        })
        return result["binding"]["id"]

    def scan(self, binding):
        def extract(cloud, user, source):
            return {"method": "fixture", "findings": [], "summary": "合成文档", "tasks": [], "drafts": [{
                "entry": {"type": "flow", "title": "回款", "amount": "800.00", "status": "实收"},
                "quote": "实收八百元", "location": source["path"] + " 第一段",
            }, {
                "entry": {"type": "claim", "title": "债权申报"},
                "quote": "请申报债权", "location": source["path"] + " 第二段",
            }]}
        for _ in range(20):
            result = space_sync.tick(self.db, self.cloud, ADMIN, binding, extract, workflow.commit)
            if result["state"] == "idle":
                self.assertEqual(result["counts"]["done"], 1)
                return
        self.fail("空间未完成扫描")

    def drafts(self, actor, **query):
        return ai_drafts.list_visible(self.db, self.cloud, actor, query)

    def test_managed_scan_and_evidence_follow_platform_membership(self):
        self.member(LAWYER, "lawyer", "editor")
        member = business.dispatch(self.db, ADMIN, "members", "GET", {"projectId": self.pid})["members"]
        version = next(row["version"] for row in member if row["userId"] == LAWYER["id"])
        binding = "managed-test"
        folder = SID + "!project-folder"
        with self.db:
            self.db.execute("""INSERT INTO sync_bindings(id,projectId,spaceId,ownerId,name,rootId,enabled,useModel,state)
                            VALUES (?,?,?,?,?,?,1,1,'queued')""", (binding,self.pid,SID,ADMIN["id"],"中融信托",folder))
        file = {"id":"text", "name":"材料.txt", "etag":'"v1"', "size":120}
        connector = Mock(root_id=folder, space_id=SID)
        connector.list_files.return_value = [file]
        connector.check_read.return_value = file
        connector.download.return_value = BytesIO(b"synthetic bytes")
        result = {"summary":"一个待办", "findings":[], "tasks":[], "method":"fixture", "drafts":[{
            "entry":{"type":"followup", "title":"补交文件"}, "location":"第1段", "quote":"补交文件"
        }]}
        env = {"WORKBENCH_MANAGED_PROJECT": self.pid, "WORKBENCH_MANAGED_SPACE": SID,
               "WORKBENCH_MANAGED_ROOT": folder, "WORKBENCH_MANAGED_FOLDER_NAME":"中融信托",
               "WORKBENCH_MANAGED_SERVICE_USER": "fixture", "WORKBENCH_MANAGED_AUTO_ANALYZE": "1"}
        with patch.dict(os.environ,env), patch.object(managed_workflow.managed_space, "service_cloud", return_value=connector), \
             patch("ledger_extract.extract_ledger_drafts", return_value=result) as model:
            with self.db:
                self.db.execute("INSERT INTO model_grants VALUES(?,?,?,?,?,1,1,?,?)",
                                (*model_permissions.keys(self.pid,"text",file["etag"]),ADMIN["id"],business._now()))
            self.assertEqual(space_sync.schedule_ids(self.db,ADMIN["id"]), [])
            with patch.dict(os.environ, WORKBENCH_MANAGED_AUTO_ANALYZE="0"):
                self.assertFalse(managed_workflow.tick_due(self.db, workflow.prepare, workflow.commit))
                connector.list_files.assert_not_called()
            for _ in range(2):
                self.assertTrue(managed_workflow.tick_due(self.db, workflow.prepare, workflow.commit))
            self.assertFalse(managed_workflow.tick_due(self.db,workflow.prepare,workflow.commit))
            model.assert_called_once()
            connector.download.assert_called_once_with("text", '"v1"')
            with patch.object(self.cloud, "check_read", side_effect=AssertionError("使用了个人云盘权限")):
                self.assertEqual(len(self.drafts(LAWYER)), 1)
                self.assertEqual(self.drafts(OTHER), [])
                business.dispatch(self.db, ADMIN, "members", "POST", {"projectId": self.pid,
                    "userId": LAWYER["id"], "access": "remove", "version": version})
                self.assertEqual(self.drafts(LAWYER), [])
        with self.assertRaises(business.BusinessError) as stopped:
            managed_workflow.project_cloud(self.db, self.pid, self.cloud)
        self.assertEqual(stopped.exception.status, 503)

    def test_source_freshness_and_acl_are_checked_before_return_or_adoption(self):
        self.member(LAWYER, "lawyer", "editor")
        self.member(CLIENT, "client", "viewer")
        binding = self.bind()
        self.scan(binding)
        self.assertTrue(space_sync.source_current(self.db, binding, "text", '"v1"'))
        old, = self.drafts(LAWYER, type="claim", q="第二段")
        self.assertTrue(old["aiDraft"])
        self.assertEqual((old["sourceFileId"], old["sourceEtag"], old["clientVisible"]), ("text", '"v1"', False))
        self.assertEqual(self.drafts(CLIENT), [])
        self.assertEqual(self.drafts(OTHER), [])
        key = {"id": old["id"], "projectId": self.pid}
        with patch.object(self.cloud, "check_read", side_effect=server.ApiError(403, "已撤权")):
            self.assertEqual(self.drafts(LAWYER), [])
            with self.assertRaises(business.BusinessError) as rejected:
                ai_drafts.adopt(self.db, self.cloud, LAWYER, key)
            self.assertEqual(rejected.exception.status, 409)

        self.cloud.nodes["甲 乙/资料/文档.txt"] = ("text", '"v2"', 100)
        self.assertEqual(self.drafts(LAWYER), [])
        space_sync.dispatch(self.db, self.cloud, ADMIN, "space-sync", "POST", {"projectId": self.pid, "id": binding})
        self.scan(binding)
        self.assertFalse(space_sync.source_current(self.db, binding, "text", '"v1"'))
        self.assertTrue(space_sync.source_current(self.db, binding, "text", '"v2"'))
        current, = self.drafts(LAWYER, type="claim")
        self.assertNotEqual(current["id"], old["id"])
        with self.assertRaises(business.BusinessError) as gone:
            ai_drafts.adopt(self.db, self.cloud, LAWYER, key)
        self.assertEqual(gone.exception.status, 404)

        def revoke_during_read(file_id):
            membership = business.dispatch(self.db, ADMIN, "members", "GET", {"projectId": self.pid})["members"]
            member = next(m for m in membership if m["userId"] == LAWYER["id"])
            business.dispatch(self.db, ADMIN, "members", "POST", {
                "projectId": self.pid, "userId": LAWYER["id"], "access": "remove", "version": member["version"],
            })
            return {"etag": '"v2"'}

        with patch.object(self.cloud, "check_read", side_effect=revoke_during_read):
            self.assertEqual(self.drafts(LAWYER), [])
        self.assertEqual(len(self.drafts(ADMIN)), 2)
        space_sync.dispatch(self.db, self.cloud, ADMIN, "space-bindings", "POST",
                            {"projectId": self.pid, "id": binding, "enabled": False})
        self.assertFalse(space_sync.source_current(self.db, binding, "text", '"v2"'))
        self.assertEqual(self.drafts(ADMIN), [])

    def test_adoption_is_role_bound_idempotent_and_not_published(self):
        self.member(LAWYER, "lawyer", "editor")
        self.member(MANAGER, "manager", "editor")
        self.member(CLIENT, "client", "viewer")
        self.member(OTHER, "manager", "viewer")
        self.scan(self.bind())
        draft, = self.drafts(MANAGER, type="flow")
        key = {"projectId": self.pid, "id": draft["id"]}
        for actor in (LAWYER, CLIENT, OTHER):
            with self.subTest(actor=actor["username"]), self.assertRaises(business.BusinessError) as rejected:
                ai_drafts.adopt(self.db, self.cloud, actor, key)
            self.assertEqual(rejected.exception.status, 403)
        other = self.project("其他项目")
        with self.assertRaises(business.BusinessError) as wrong_project:
            ai_drafts.adopt(self.db, self.cloud, ADMIN, {**key, "projectId": other})
        self.assertEqual(wrong_project.exception.status, 404)
        self.assertEqual(business.dispatch(self.db, ADMIN, "entries", "GET", {})["entries"], [])

        entry = ai_drafts.adopt(self.db, self.cloud, MANAGER, key)["entry"]
        again = ai_drafts.adopt(self.db, self.cloud, MANAGER, key)["entry"]
        self.assertEqual(again["id"], entry["id"])
        self.assertNotEqual(entry["id"], draft["id"])
        self.assertFalse(entry["clientVisible"])
        self.assertFalse(entry.get("aiDraft", False))
        self.assertEqual(entry["status"], "待核实")
        self.assertIn(draft["location"], entry["notes"])
        self.assertIn(draft["quote"], entry["notes"])
        self.assertEqual(self.drafts(MANAGER, type="flow"), [])
        self.assertEqual(len(business.dispatch(self.db, ADMIN, "entries", "GET", {})["entries"]), 1)
        self.assertEqual(business.dispatch(self.db, CLIENT, "entries", "GET", {})["entries"], [])

    def cash_files(self, specs, pid=None):
        pid = pid or self.pid
        self.cloud.nodes = {"":(SID,None,None)}
        for file_id in specs:
            self.cloud.nodes[file_id+".txt"] = (file_id,'"v1"',190)
        bound = space_sync.dispatch(self.db,self.cloud,ADMIN,"space-bindings","POST",
                                    {"projectId":pid,"spaceId":SID,"useModel":True})["binding"]["id"]
        def extract(cloud, user, source):
            fid = source["fileId"]
            reference, amount, direction = specs[fid]
            quote = f"资金核对单 {reference}，{amount}元。"
            return {"method":"fixture","summary":"","tasks":[],"findings":[],"drafts":[{
                "quote":quote,"location":"第 4 行","entry":{"type":"flow","title":fid,
                "source":fid+".txt","amount":amount,"cashDirection":direction,"transferRef":reference}}]}
        for _ in range(len(specs)+5):
            if space_sync.tick(self.db,self.cloud,ADMIN,bound,extract,workflow.commit)["state"] == "idle":
                return bound
        self.fail("资金文件未处理完毕")

    def test_same_receipt_is_one_with_only_readable_sources_and_formal_idempotency(self):
        self.cash_files({"voucher":("RC-001","80000.00","income"),"memo":("RC-001","80000.00",""),
                         "other":("RC-002","80000.00","income"),"unkeyed":("","1200.00","")})
        draft, = self.drafts(ADMIN,type="flow",q="voucher")
        self.assertEqual((draft["cashDirection"],draft["amount"],draft["cashReviewReason"]),("income","80000.00",""))
        self.assertEqual({s["sourceFileId"] for s in draft["sources"]},{"memo","voucher"})
        pending = self.drafts(ADMIN,type="flow")
        self.assertEqual(len(pending),3)
        self.assertEqual(sum(float(r["amount"]) for r in pending if not r["cashReviewReason"]),160000)
        self.assertTrue(next(r for r in pending if not r["transferRef"])["cashReviewReason"])
        check = self.cloud.check_read
        def denied_voucher(fid):
            if fid == "voucher": raise server.ApiError(403,"不可读")
            return check(fid)
        with patch.object(self.cloud,"check_read",side_effect=denied_voucher):
            partial, = self.drafts(ADMIN,type="flow",q="RC-001")
            self.assertEqual([s["sourceFileId"] for s in partial["sources"]],["memo"])
            self.assertEqual(partial["cashDirection"],"")
            self.assertTrue(partial["cashReviewReason"])
        raw_ids = [r[0] for r in self.db.execute("SELECT id FROM ai_drafts WHERE transferRef='RC-001'")]
        adopted = [ai_drafts.adopt(self.db,self.cloud,ADMIN,{"id":i,"projectId":self.pid})["entry"] for i in raw_ids]
        self.assertEqual(adopted[0]["id"],adopted[1]["id"])
        self.assertEqual(adopted[0]["status"],"待核实")
        self.assertEqual(self.drafts(ADMIN,type="flow",q="RC-001"),[])
        formal = business.dispatch(self.db,ADMIN,"entries","GET",{})["entries"]
        entry, = [v for v in ai_drafts.with_evidence(self.db,self.cloud,ADMIN,{},formal) if not v.get("aiDraft")]
        self.assertEqual(len(entry["sources"]),2)
        with patch.object(self.cloud,"check_read",side_effect=denied_voucher):
            formal = business.dispatch(self.db,ADMIN,"entries","GET",{})["entries"]
            entry, = [v for v in ai_drafts.with_evidence(self.db,self.cloud,ADMIN,{},formal) if not v.get("aiDraft")]
            self.assertEqual([s["sourceFileId"] for s in entry["sources"]],["memo"])
        pid2 = self.project("独立试验")
        self.cash_files({"voucher":("RC-001","80000.00","expense")},pid2)
        other, = self.drafts(ADMIN,projectId=pid2)
        self.assertEqual(other["cashDirection"],"expense")

    def test_confirm_cash_requires_current_sources_and_books_one_economic_transaction(self):
        self.cash_files({"voucher":("BR-01","96850.00","income"),"memo":("BR-01","96850.00",""),
                         "distinct":("BR-02","96850.00","income"),"unkeyed":("","123.00","")})
        def request_for(draft):
            return {"id":draft["id"],"projectId":self.pid,"expectedActorId":ADMIN["id"],
                    "cashConfirmation":dict(sourceRevision=draft["sourceRevision"],amount=draft["amount"],
                                            transferRef=draft["transferRef"],cashDirection="income",note="按专户到账凭证核对")}
        voucher, = self.drafts(ADMIN,type="flow",q="voucher")
        req=request_for(voucher)
        for changes in [{"sourceRevision":"old"},{"amount":"0"},{"transferRef":"WRONG"},{"note":""}]:
            with self.assertRaises(business.BusinessError):
                ai_drafts.adopt(self.db,self.cloud,ADMIN,{**req,"cashConfirmation":req["cashConfirmation"]|changes})
        unkeyed, = self.drafts(ADMIN,type="flow",q="unkeyed")
        with self.assertRaises(business.BusinessError):
            ai_drafts.adopt(self.db,self.cloud,ADMIN,request_for(unkeyed))
        with self.assertRaises(business.BusinessError):
            ai_drafts.adopt(self.db,self.cloud,MANAGER,req)
        req["cashConfirmation"].update(date="2026-09-25",fromParty="出租方代收账户",toParty="栖港二号专户")
        first=ai_drafts.adopt(self.db,self.cloud,ADMIN,req)["entry"]
        self.assertEqual((first["date"],first["fromParty"],first["toParty"]),("2026-09-25","出租方代收账户","栖港二号专户"))
        self.assertEqual((first["status"],first["amount"]),("实收","96850.00"))
        self.assertEqual(ai_drafts.adopt(self.db,self.cloud,ADMIN,req)["entry"]["id"],first["id"])
        distinct, = self.drafts(ADMIN,type="flow",q="distinct")
        second=ai_drafts.adopt(self.db,self.cloud,ADMIN,request_for(distinct))["entry"]
        self.assertNotEqual(first["id"],second["id"])
        other=request_for(unkeyed)
        other["cashConfirmation"]["transferRef"]="BR-01"
        with self.assertRaises(business.BusinessError) as inconsistent:
            ai_drafts.adopt(self.db,self.cloud,ADMIN,other)
        self.assertEqual(inconsistent.exception.status,409)
        records=business.dispatch(self.db,ADMIN,"entries","GET",{})["entries"]
        self.assertEqual(len(records),2)
        merged=next(r for r in ai_drafts.with_evidence(self.db,self.cloud,ADMIN,{},records) if r["id"]==first["id"])
        self.assertEqual({x["sourceFileId"] for x in merged["sources"]},{"voucher","memo"})

    def test_confirm_missing_cash_fields_preserves_verification_for_flow_diagram(self):
        self.cash_files({"remittance":("","96850.00","")})
        draft, = self.drafts(ADMIN,type="flow")
        self.assertTrue(draft["cashReviewReason"])
        payload=dict(sourceRevision=draft["sourceRevision"],amount="96850.00",transferRef="BR-0925-01",
                     date="2026-09-25",fromParty="甲账户",toParty="乙专户",cashDirection="income",note="已查银行到账凭证")
        first=ai_drafts.adopt(self.db,self.cloud,ADMIN,dict(id=draft["id"],projectId=self.pid,expectedActorId=ADMIN["id"],cashConfirmation=payload))["entry"]
        result,=ai_drafts.with_evidence(self.db,self.cloud,ADMIN,{},[first])
        self.assertEqual((result["cashReviewReason"],result["status"],result["fromParty"],result["toParty"]),("","实收","甲账户","乙专户"))

    def test_old_workbook_draft_recovers_only_from_current_exact_row_and_posts_idempotently(self):
        import json
        from asset_discovery import FORMAT
        self.cash_files({"sheet":("", "", ""), "receipt":("R-11", "96000.00", "income")})
        source = self.db.execute("SELECT * FROM ai_drafts WHERE file='sheet'").fetchone()
        payload = json.loads(source["payload"])
        loc="专户 · 第 3 行"
        quote="2026-11-01 | A | B | 96000 | R-11 | 实收 | CNY | 租金到账"
        payload.update(quote=quote, location=loc)
        payload["entry"].update(source="收支.xlsx · "+loc,date="2026-11-01")
        fact=dict(kind="income", quote="96000", location="专户!D3", date="2026-11-01", subject="A",
                  target="B", reference="R-11", amount="96000.00", currency="CNY")
        with self.db:
            self.db.execute("UPDATE ai_drafts SET payload=? WHERE id=?", (json.dumps(payload),source["id"]))
            self.db.execute("""INSERT INTO discovery_versions(project,fileId,etag,format,state,payload)
                            VALUES (?,?,?,?,'ready',?)""", (self.pid,"sheet",source["etag"],FORMAT,json.dumps({"table":True,"facts":[fact]})))
        initial=self.db.total_changes
        draft, = self.drafts(ADMIN,type="flow")
        self.assertEqual((draft["id"],draft["transferRef"],draft["toParty"],draft["date"]),(source["id"],"R-11","B","2026-11-01"))
        self.assertEqual({s["sourceFileId"] for s in draft["sources"]},{"receipt","sheet"})
        self.assertEqual(self.db.total_changes,initial)
        request=dict(id=draft["id"],projectId=self.pid,expectedActorId=ADMIN["id"],
                     cashConfirmation=dict(sourceRevision=draft["sourceRevision"],amount="96000",transferRef="R-11",
                                           cashDirection="income",note="银行行号与回单已核对"))
        with self.db:
            self.db.execute("UPDATE discovery_versions SET payload=? WHERE fileId='sheet'",
                            (json.dumps({"table":True,"facts":[dict(fact,location="专户!D4")]}),))
        self.assertEqual(len(self.drafts(ADMIN,type="flow")),2)
        with self.assertRaises(business.BusinessError):
            ai_drafts.adopt(self.db,self.cloud,ADMIN,request)
        with self.db:
            self.db.execute("UPDATE discovery_versions SET payload=? WHERE fileId='sheet'",
                            (json.dumps({"table":True,"facts":[fact]}),))
        first=ai_drafts.adopt(self.db,self.cloud,ADMIN,request)["entry"]
        self.assertEqual(ai_drafts.adopt(self.db,self.cloud,ADMIN,request)["entry"]["id"],first["id"])
        self.assertEqual(first["amount"],"96000.00")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ai_drafts WHERE adopted=? AND transferRef='R-11'",(first["id"],)).fetchone()[0],2)
        self.assertEqual(self.drafts(ADMIN,type="flow"),[])

    def test_ledger_scans_project_once_and_checks_live_file_access(self):
        files = ("readable", "revoked", "replaced", "missing")
        self.cash_files({fid: ("", "10.00", "income") for fid in files})
        space = ProjectSpace(self.cloud, SID, SID)
        listing = [{"id": fid, "etag": '"v2"' if fid == "replaced" else '"v1"'} for fid in files[:-1]]
        def check(meta):
            if meta["id"] == "revoked":
                raise server.ApiError(403, "不可读")
            return meta
        with patch.object(managed_workflow, "project_cloud", return_value=space) as connect, \
             patch.object(space, "_walk", return_value=[((), [], listing)]) as walk, \
             patch.object(space, "check_listed", side_effect=check) as probe:
            result = self.drafts(ADMIN)
            self.assertEqual([r["sourceFileId"] for r in result], ["readable"])
            connect.assert_called_once()
            walk.assert_called_once()
            self.assertCountEqual([call.args[0]["id"] for call in probe.call_args_list], files[:-1])
            probe.side_effect = server.ApiError(403, "不可读")
            self.assertEqual(self.drafts(ADMIN), [])
            self.assertEqual(walk.call_count, 2)

    def test_concurrent_adoption_and_later_evidence_cannot_duplicate_cash(self):
        self.cash_files({"one":("RE-110","5678.00","income"),"two":("RE-110","5678.00","")})
        ids = [r[0] for r in self.db.execute("SELECT id FROM ai_drafts WHERE transferRef='RE-110'")]
        path = self.db.execute("PRAGMA database_list").fetchone()[2]
        barrier = threading.Barrier(2)
        def save(draft_id):
            with closing(sqlite3.connect(path,timeout=10)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys=ON")
                barrier.wait(timeout=10)
                return ai_drafts.adopt(conn,self.cloud,ADMIN,{"projectId":self.pid,"id":draft_id})["entry"]["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            entries = list(pool.map(save,ids))
        self.assertEqual(entries[0],entries[1])
        self.assertEqual(self.db.execute("SELECT count(*) FROM biz_entries").fetchone()[0],1)
        binding = self.db.execute("SELECT id FROM sync_bindings WHERE projectId=?",(self.pid,)).fetchone()[0]
        with self.db:
            self.db.execute("UPDATE sync_bindings SET nextAt=0 WHERE id=?",(binding,))
        self.cash_files({"one":("RE-110","5678.00","income"),"two":("RE-110","5678.00",""),
                         "later":("RE-110","5678.00","")})
        self.assertEqual(self.drafts(ADMIN),[])
        official = business.dispatch(self.db,ADMIN,"entries","GET",{})["entries"]
        entry, = ai_drafts.with_evidence(self.db,self.cloud,ADMIN,{},official)
        self.assertEqual(len(entry["sources"]),3)

    def test_conflicting_receipt_cannot_be_summed_or_adopted(self):
        self.cash_files({"one":("RE-9","80000.00","income"),"two":("RE-9","90000.00","income")})
        item, = self.drafts(ADMIN)
        self.assertIn("金额",item["cashReviewReason"])
        self.assertEqual(item["amount"],"")
        with self.assertRaises(business.BusinessError) as err:
            ai_drafts.adopt(self.db,self.cloud,ADMIN,{"id":item["id"],"projectId":self.pid})
        self.assertEqual(err.exception.status,409)
        self.cloud.nodes["two.txt"] = ("two",'"v2"',191)
        item, = self.drafts(ADMIN)
        self.assertEqual((len(item["sources"]),item["amount"],item["cashReviewReason"]),(1,"80000.00",""))

    def test_adopted_receipts_need_reference_and_amount_before_confirmation(self):
        self.cash_files({"statement":("","80000.00","income"),"report":("","80000.00","income"),
                         "fee":("OUT-92","","expense")})
        by_title = {d["title"]: ai_drafts.adopt(self.db,self.cloud,ADMIN,{"projectId":self.pid,
                    "id":d["id"]})["entry"] for d in self.drafts(ADMIN)}
        def update(row, **data):
            return business.dispatch(self.db,ADMIN,"entries","POST",{
                "projectId":self.pid,"id":row["id"],"version":row["version"],**data})["entry"]
        for name,status in (("statement","实收"),("report","实收"),("fee","实付")):
            with self.assertRaises(business.BusinessError) as err:
                update(by_title[name],status=status)
            self.assertEqual(err.exception.status,400)
        confirmed = update(by_title["statement"],transferRef="RC-41",status="实收")
        with self.assertRaises(business.BusinessError) as err:
            update(by_title["report"],transferRef="RC-41",status="实收")
        self.assertEqual(err.exception.status,409)
        with self.assertRaises(business.BusinessError):
            update(confirmed,transferRef="")
        with self.assertRaises(business.BusinessError):
            update(confirmed,amount="")
        paid = update(by_title["fee"],amount="760",status="实付")
        self.assertEqual((paid["cashDirection"],paid["amount"]),("expense","760.00"))
        # Existing manual ledgers lacking an original receipt can still be edited.
        legacy = business.dispatch(self.db,ADMIN,"entries","POST",{"type":"flow","projectId":self.pid,
                 "title":"手工记录","amount":"120","status":"实收"})["entry"]
        self.assertEqual(update(legacy,title="补充说明")["status"],"实收")

    def test_manual_and_adopted_cash_entries_share_the_unique_voucher(self):
        self.cash_files({"a":("RF-001","85000.00","expense")})
        candidate, = self.drafts(ADMIN)
        data = {"projectId":self.pid,"type":"flow","title":"发票核对","amount":"85000.00",
                "transferRef":"ｒｆ-００１","status":"实付"}
        existing = business.dispatch(self.db,ADMIN,"entries","POST",data)["entry"]
        self.assertEqual((existing["transferRef"],existing["cashDirection"]),("RF-001","expense"))
        self.assertEqual(self.drafts(ADMIN),[])
        self.assertEqual(ai_drafts.adopt(self.db,self.cloud,ADMIN,{"projectId":self.pid,"id":candidate["id"]})["entry"]["id"], existing["id"])
        with self.assertRaises(business.BusinessError) as err:
            business.dispatch(self.db,ADMIN,"entries","POST",data)
        self.assertEqual(err.exception.status,409)

    @patch.dict(os.environ, WORKBENCH_AUTO_DISCOVER_PROJECTS="0")
    def test_disabled_discovery_preserves_sync_for_existing_binding(self):
        binding = self.bind()
        with patch.object(space_sync, "options") as list_drives:
            workflow.discover(self.db, self.cloud, ADMIN)
            list_drives.assert_not_called()
        self.assertEqual([p["id"] for p in business.visible_projects(self.db, ADMIN)], [self.pid])
        self.scan(binding)

    @patch.dict(os.environ, WORKBENCH_AUTO_DISCOVER_PROJECTS="1")
    def test_discovery_skips_personal_and_ambiguous_names_and_preserves_pauses(self):
        same_project = "同名业务项目"
        self.project(same_project)
        self.project(same_project)
        def drive(sid, name, kind="project"):
            return {"id": sid, "name": name, "driveType": kind, "root": {"id": sid}}
        options = [
            drive("me", "用户的个人资料", "personal"),
            drive("a", "同名云盘空间"), drive("b", "同名云盘空间"),
            drive("c", same_project), drive(SID, "合成业务项目"),
        ]
        self.cloud.pages[space_sync.GRAPH] = {"value": options}
        workflow.discover(self.db, self.cloud, ADMIN)
        bindings = self.db.execute("SELECT * FROM sync_bindings").fetchall()
        self.assertEqual([(b["projectId"], b["spaceId"], b["useModel"]) for b in bindings], [(self.pid, SID, 0)])
        names = [r["name"] for r in business.visible_projects(self.db, ADMIN)]
        self.assertCountEqual(names, ["合成业务项目", same_project, same_project])
        space_sync.dispatch(self.db, self.cloud, ADMIN, "space-bindings", "POST",
                            {"projectId": self.pid, "id": bindings[0]["id"], "enabled": False})
        workflow.discover(self.db, self.cloud, ADMIN)
        self.assertEqual(tuple(self.db.execute("SELECT count(*),sum(enabled) FROM sync_bindings").fetchone()), (1, 0))


if __name__ == "__main__":
    unittest.main()
