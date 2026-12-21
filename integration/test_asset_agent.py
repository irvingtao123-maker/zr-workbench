"""Exercise the real investigation dispatch, workbench ACLs and worker transitions offline."""
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

import ai_drafts
import asset_agent
import asset_discovery
import business
import case_nodes
import managed_space
import reconciliation
import server
import space_sync
from test_asset_discovery import Cloud, FIXTURES


class CurrentCloud(Cloud):
    def __init__(self):
        super().__init__()
        self.denied=set()

    def check_listed(self,meta):
        return self.check_read(meta["id"])

    def check_read(self,fid):
        if fid in self.denied or fid not in self.meta:
            raise server.ApiError(403,"原件不可读")
        return self.meta[fid]


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.patch(patch.dict("os.environ",WORKBENCH_MANAGED_PROJECT="P"))
        db=self.db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        for module in (business,space_sync,managed_space,case_nodes,reconciliation,asset_agent):
            module.init(db)
        asset_agent.init(db)
        db.execute("INSERT INTO biz_projects(id,name,description) VALUES('P','隔离演练',''),('Q','另一项目','')")
        self.users={}
        grants=(("law","lawyer","editor"),("other","lawyer","editor"),("viewer","lawyer","viewer"),
                ("manager","manager","manager"),("client","client","submitter"))
        for uid,role,access in grants:
            self.users[uid]=dict(id=uid,name=uid,username=uid)
            db.execute("INSERT INTO biz_users(id,name,username,role,status) VALUES(?,?,?,?,'active')",(uid,uid,uid,role))
            db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES('P',?,?)",(uid,access))
        db.commit()
        self.cloud=CurrentCloud()
        self.cloud.put("contract","产品名称：砚池一号。项目账户：YT-A。\n未附受托支付明细，下游用途待核。","合同.txt")
        self.cloud.put("statement",(FIXTURES/"02_银行交易明细.xlsx").read_bytes(),"银行交易明细.xlsx")
        self.assertEqual(asset_discovery.sync(db,"P",self.cloud),2)
        for module in (case_nodes,reconciliation,asset_agent):
            self.patch(patch.object(module,"project_cloud",return_value=self.cloud))

    def patch(self,p):
        self.addCleanup(p.stop)
        return p.start()

    def call(self,uid="law",action="",module=asset_agent,**data):
        default=dict(projectId="P",expectedActorId=uid)
        if action:
            default.update(action=action,requestId=str(uuid4()))
        return module.dispatch(self.db,self.users[uid],"POST" if action else "GET",default|data)

    def test_api_blocks_client_other_project_viewer_edits_and_stale_versions(self):
        snap=self.call()
        self.assertTrue(snap["canEdit"])
        self.assertFalse(self.call("viewer")["canEdit"])
        with self.assertRaises(server.ApiError):
            self.call("client")
        with self.assertRaises(business.BusinessError):
            self.call(projectId="Q")
        with self.assertRaises(server.ApiError):
            self.call(expectedActorId="other")
        f=next(r for r in snap["facts"] if r["kind"]=="income")
        payload=dict(factId=f["id"],productId=f["productId"],decision="confirmed")
        with self.assertRaises(business.BusinessError):
            self.call("viewer","review",**payload)
        self.cloud.meta["statement"]["etag"]="v2"
        with self.assertRaises(server.ApiError):
            self.call(action="review",**payload)
        self.cloud.denied.add("contract")
        blocked=self.call()
        self.assertFalse(blocked["products"])
        self.assertFalse(blocked["gapTasks"])
        self.assertNotIn("contract",[f["fileId"] for f in blocked["files"]])

    def test_task_replayed_once_with_original_after_new_upload(self):
        f=next(f for f in self.call()["facts"] if f["kind"]=="gap")
        args=dict(factId=f["id"],productId=f["productId"],assigneeId="other",dueDate="2026-12-02")
        first=self.call(action="task",**args)
        self.assertEqual(first["taskId"],self.call(action="task",**args)["taskId"])
        self.cloud.put("supplement","砚池一号受托支付明细\n实际到账：人民币 500 元。","明细.txt")
        asset_discovery.sync(self.db,"P",self.cloud)
        updated=self.call()
        self.assertEqual(updated["gapTasks"],{f["id"]:first["taskId"]})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM case_actions").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT file,etag FROM case_file_notes").fetchone()[:],("contract","v1"))
        self.cloud.denied.add("contract")
        self.assertFalse(self.call()["gapTasks"])

    def test_review_queue_excludes_company_assets_and_moves_assigned_fact_to_product(self):
        self.cloud.put("warehouse","资产名称：库房。\n评估值：人民币 800 万元。","库房估值.txt")
        self.cloud.put("corporate","资产名称：大厦。资产类别：公司固有资产。\n评估价值：人民币 900 万元。","自有资产.txt")
        asset_discovery.sync(self.db,"P",self.cloud)
        queue=self.call(view="attribution")
        self.assertNotIn("files",queue)
        self.assertNotIn("modelFiles",self.call(view="desk"))
        self.assertNotIn("facts",self.call(view="files"))
        self.assertFalse(self.call("viewer",view="attribution")["canEdit"])
        self.assertFalse(any(f["ownership"]=="公司固有" or f["productId"] for f in queue["facts"]))
        fact=next(f for f in queue["facts"] if f["sources"][0]["fileId"]=="warehouse")
        self.cloud.denied.add("warehouse")
        self.assertNotIn(fact["id"],[f["id"] for f in self.call(view="attribution")["facts"]])
        self.cloud.denied.clear()
        pid=queue["products"][0]["id"]
        args=dict(factId=fact["id"],productId=pid,reason="经办人核对合同附件中的库房权属条款")
        with self.assertRaises(business.BusinessError):
            self.call("viewer","assign-product",**args)
        self.call(action="assign-product",**args)
        self.assertNotIn(fact["id"],[f["id"] for f in self.call(view="attribution")["facts"]])
        self.assertTrue(any(f["productId"]==pid and f["sources"][0]["fileId"]=="warehouse" for f in self.call(view="desk")["facts"]))

    def test_post_cash_uses_the_official_register_and_preserves_evidence_on_retry(self):
        ai_drafts.init(self.db)
        self.db.commit()
        f=next(item for item in self.call()["facts"] if item["kind"]=="income" and item["currency"]=="CNY")
        args=dict(factId=f["id"],productId=f["productId"],expectedStatus=f["status"])
        with self.assertRaises(server.ApiError):
            self.call("law","post-cash",**args)
        first=self.call("manager","post-cash",**args)
        self.assertEqual(self.call("manager","post-cash",**args),first)
        actual=self.db.execute("SELECT * FROM biz_entries WHERE type='flow'").fetchall()
        self.assertEqual(len(actual),1)
        self.assertEqual((actual[0]["status"],actual[0]["amount"],actual[0]["transferRef"]),("实收",f["amount"],f["reference"]))
        saved=next(row for row in self.call()["facts"] if row["id"]==f["id"])
        self.assertEqual(saved["officialEntryId"],first["entryId"])
        refs=self.db.execute("SELECT binding,file,etag FROM ai_drafts WHERE adopted=?",(first["entryId"],)).fetchall()
        self.assertTrue(all(space_sync.source_current(self.db,*ref) for ref in refs))
        self.assertTrue({"statement"}<={ref["file"] for ref in refs})

    def auth(self):
        product=self.call()["products"][0]
        self.call("manager","authorize-public",query=product["name"],productId=product["id"],revision=0)
        return product["id"]

    def test_public_lease_revoked_before_return_cannot_publish(self):
        pid=self.auth()
        def response(query,*,allowed_terms,authorize,since):
            self.assertTrue(authorize(query))
            self.call("manager","revoke-public",productId=pid,revision=1)
            self.assertFalse(authorize(query))
            return {"complete":True,"sources":[{"id":"withdrawn"}]}
        outbound=self.patch(patch.object(asset_agent.public,"research",side_effect=response))
        asset_agent.public_tick(self.db,"P",self.cloud,self.cloud.meta)
        self.assertEqual(outbound.call_count,1)
        self.assertFalse(self.call()["publicResearch"][pid]["results"])
        self.assertFalse(self.call()["publicResearch"][pid]["enabled"])

    def test_replaced_source_prevents_public_job(self):
        self.auth()
        self.cloud.meta["contract"]["etag"]="v2"
        outbound=self.patch(patch.object(asset_agent.public,"research",return_value={"complete":True,"sources":[]}))
        asset_agent.public_tick(self.db,"P",self.cloud,self.cloud.meta)
        outbound.assert_not_called()
        self.assertEqual(self.db.execute("SELECT enabled,state FROM asset_public_jobs").fetchone()[:],(0,"stale"))

    def _watch(self):
        import claim_progress
        import project_journal
        claim_progress.init(self.db)
        project_journal.init(self.db)
        self.db.commit()
        self.cloud.find_files=lambda ids: [self.cloud.meta[i] for i in ids if i in self.cloud.meta]
        self.patch(patch("managed_workflow.project_cloud",return_value=self.cloud))
        return self.auth()

    def _journal(self,uid="manager",**fields):
        import project_journal
        payload=dict(projectId="P",expectedActorId=uid)
        if not fields:
            fields["view"]="work"
        return project_journal.dispatch(self.db,self.users[uid],"journal","POST" if "action" in fields else "GET",payload|fields)

    def _tick(self, *hits):
        with self.db:
            self.db.execute("UPDATE asset_public_jobs SET nextAt=0")
        with patch.object(asset_agent.public,"research",return_value={"complete":True,"sources":hits}) as outbound:
            asset_agent.public_tick(self.db,"P",self.cloud,self.cloud.meta)
            outbound.assert_called_once()

    def test_auction_reposts_and_changes_alert_once_and_do_not_book_assets(self):
        pid=self._watch()
        original=dict(id="a",auctionId="ab12",sha256="one",title="仓库拍卖公告",status="待核",quote="拍卖范围详见附件")
        repost=dict(original,id="b",sha256="two",url="https://example.org/b")
        self._tick(original,repost)
        self._tick(repost,original)
        sources=self.call()["publicResearch"][pid]["results"]["sources"]
        self.assertEqual({s["alertKind"] for s in sources},{"new","duplicate"})
        self.assertEqual(len({s["alertId"] for s in sources}),1)
        self.assertEqual(len(self._journal()["alerts"]),1)
        self.assertFalse(self._journal("viewer")["alerts"])
        self.assertEqual(self._journal()["alerts"][0]["sourceCount"],2)
        for count,title in enumerate(("拍卖中止公告","拍卖恢复公告","拍卖公告失效"),2):
            update=dict(original,id="new",title=title,sha256=title)
            self._tick(update)
            self._tick(update)
            self.assertEqual(len(self._journal(view="report",period="week")["alerts"]),count)
        report=self._journal(view="report",period="week")
        self.assertEqual(sorted(a["kind"] for a in report["alerts"]),["expired","new","updated","updated"])
        self.assertEqual(report["summary"]["leads"],4)
        self.assertEqual(report["summary"]["completed"],0)
        for table in ("biz_entries","case_actions","asset_public_decisions"):
            self.assertFalse(self.db.execute("SELECT 1 FROM "+table).fetchone())

    def test_reposts_share_task_and_review_evidence_journal_and_revocation(self):
        pid=self._watch()
        original=dict(id="a",sha256="one",title="拍卖公告",quote="标的清单见附件",url="https://example.org/a")
        self._tick(original,dict(original,id="b",url="https://example.org/b"))
        args=dict(productId=pid,sourceId="b",digest="one",decision="accept",revision=1,
                  assigneeId="other",dueDate="2027-01-05",requirement="核实标的是否属于该产品")
        with self.assertRaises(server.ApiError):
            self.call("manager","decide-public",**(args|dict(assigneeId="client")))
        first=self.call("manager","decide-public",**args)
        self.assertEqual(self.call("manager","decide-public",**(args|dict(sourceId="a"))),first)
        tid=first["taskId"]
        current=self._journal("other")
        self.assertEqual([a["taskId"] for a in current["alerts"]],[tid])
        self.assertEqual([t["id"] for t in current["tasks"]],[tid])
        self.assertIn(args["requirement"],current["tasks"][0]["note"])
        self.assertEqual(current["tasks"][0]["assigneeId"],"other")
        self.assertEqual(current["tasks"][0]["dueDate"],"2027-01-05")
        self.call("other","submit",case_nodes,taskId=tid,version=1,note="已核公告，尚无清单")
        self.call("manager","return",case_nodes,taskId=tid,version=2,note="补清单")
        self.call("other","submit",case_nodes,taskId=tid,version=3,note="核验附件",fileId="statement",etag="v1")
        self.cloud.denied.add("statement")
        with self.assertRaises(server.ApiError):
            self.call("manager","confirm",case_nodes,taskId=tid,version=4)
        self.cloud.denied.clear()
        self.call("manager","confirm",case_nodes,taskId=tid,version=4,note="已复核，成交待查")
        sources=self.call()["publicResearch"][pid]["results"]["sources"]
        self.assertEqual({s["task"]["conclusion"] for s in sources},{"已复核，成交待查"})
        self.assertEqual({s["task"]["reviewerName"] for s in sources},{"manager"})
        self.assertEqual({s["task"]["evidence"]["fileId"] for s in sources},{"statement"})
        self.cloud.denied.add("statement")
        redacted=self.call()["publicResearch"][pid]["results"]["sources"][0]["task"]
        self.assertTrue(redacted["evidenceUnavailable"])
        self.assertFalse(redacted["conclusion"])
        self.assertNotIn("evidence",redacted)
        self.cloud.denied.clear()
        report=self._journal(view="report",period="week")
        self.assertEqual((report["summary"]["leads"],report["summary"]["completed"]),(1,1))
        self.assertEqual(len(report["events"]),5)
        self.assertEqual({e["fileId"] for e in report["tasks"][0]["evidence"]},{"contract","statement"})
        approved=self._journal(action="approve-report",period="week",fingerprint=report["fingerprint"])
        self.cloud.denied.add("contract")
        self.assertEqual(self._journal()["alerts"],[])
        self.cloud.denied.clear()
        self.call("manager","revoke-public",productId=pid,revision=1)
        self.assertFalse(self._journal()["alerts"])
        self.assertFalse(self._journal()["tasks"])
        self.assertFalse(self.call("law",module=case_nodes,fileId="contract")["notes"])
        with self.assertRaises(business.BusinessError):
            self._journal(action="export-report",reportId=approved["id"])
        with self.assertRaises(server.ApiError):
            self.call("manager","reassign",case_nodes,taskId=tid,version=5,assigneeId="law")

    def test_disclosure_review_keeps_evidence_and_creates_one_private_task_per_version(self):
        pid=self.auth()
        source=dict(id="bulletin",sha256="edition1",title="合同履行公告",page=3,quote="相关进展",
                    url="https://example.com/report.pdf",publishedAt="2023-03-17",retrievedAt="2026-01-02")
        self.patch(patch.object(asset_agent.public,"research",return_value={"complete":True,"sources":[source]}))
        asset_agent.public_tick(self.db,"P",self.cloud,self.cloud.meta)
        args=dict(productId=pid,sourceId=source["id"],digest=source["sha256"],revision=1,decision="accept")
        with self.assertRaises(business.BusinessError):
            self.call("viewer","decide-public",**args)
        with self.assertRaises(server.ApiError):
            self.call(action="decide-public",**(args|{"digest":"stale"}))
        first=self.call(action="decide-public",**args)
        self.assertEqual(first,self.call(action="decide-public",**args))
        pub=self.call()["publicResearch"][pid]
        self.assertEqual(pub["runs"][0]["added"],1)
        self.assertEqual(pub["results"]["sources"][0]["taskId"],first["taskId"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM case_actions").fetchone()[0],1)
        note=self.db.execute("SELECT file,note FROM case_file_notes").fetchone()
        self.assertEqual(note["file"],"contract")
        self.assertIn(source["url"],note["note"])
        with self.assertRaises(server.ApiError):
            self.call(action="decide-public",**(args|{"decision":"dismiss"}))
        self.call("manager","revoke-public",productId=pid,revision=1)
        self.assertEqual(self.call()["publicResearch"][pid]["results"],{})

    def test_demote_then_restore_does_not_revive_old_public_grant(self):
        self.auth()
        for access in ("viewer","manager"):
            self.db.execute("UPDATE biz_members SET access=? WHERE userId='manager' AND projectId='P'",(access,))
        self.db.commit()
        outbound=self.patch(patch.object(asset_agent.public,"research",return_value={"complete":True,"sources":[]}))
        asset_agent.public_tick(self.db,"P",self.cloud,self.cloud.meta)
        outbound.assert_not_called()

    def test_reuses_verified_ledger_only_for_same_economic_transaction_and_source(self):
        f=next(f for f in self.call()["facts"] if f["reference"]=="ZR-REC-602")
        self.assertEqual(f["status"],"candidate")
        src=dict(fileId="statement",etag="v1",observer="砚池一号",currency="CNY")
        sampled=self.call(action="sample",module=reconciliation,**src)
        self.call(action="import",module=reconciliation,headers=sampled["headers"],mapping={
            "date":0,"payer":1,"payee":2,"amount":3,"reference":4,"direction":5,"currency":6},**src)
        row=next(r for r in self.call(module=reconciliation)["candidates"] if r["reference"]=="ZR-REC-602")
        key=self.call("other","independent",module=reconciliation,ids=[row["id"]],
                      versions={row["id"]:1},reason="经手人已核对银行明细")["id"]
        by_ref={f["reference"]:f for f in self.call()["facts"]}
        self.assertEqual((by_ref["ZR-REC-602"]["status"],by_ref["ZR-REC-602"]["ledgerTransactionId"]),("confirmed",key))
        self.assertEqual(by_ref["ZR-REC-601"]["status"],"candidate")
        ledger=self.call(module=reconciliation,transactionId=key)
        self.assertEqual([r["id"] for r in ledger["transactions"]],[key])
        self.assertEqual(ledger["observer"],"砚池一号")
        self.cloud.denied.add("statement")
        self.assertFalse(any(r["status"]=="confirmed" for r in self.call()["facts"]))


if __name__=="__main__":
    unittest.main()
