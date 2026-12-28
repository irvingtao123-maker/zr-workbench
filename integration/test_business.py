import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import business as b


def identity(number, name):
    return {"id": str(UUID(int=number)), "name": name, "username": f"user{number}"}


ADMIN = identity(1, "管理员")
MANAGER = identity(2, "项目经理")
LAWYER = identity(3, "经办律师")
CLIENT = identity(4, "客户")
OTHER = identity(5, "其他用户")


class BusinessTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = str(Path(temp.name) / "test.sqlite")
        env = patch.dict(os.environ, {"WORKBENCH_BOOTSTRAP_ID": ADMIN["id"]})
        env.start()
        self.addCleanup(env.stop)
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE records(legacy TEXT)")
        self.db.execute("INSERT INTO records VALUES ('preserved')")
        self.db.commit()
        b.init(self.db)
        b.session(self.db, ADMIN)

    def call(self, actor, op, method="GET", **data):
        return b.dispatch(self.db, actor, op, method, data)

    def approve(self, account, role):
        user = b.session(self.db, account)
        return self.call(ADMIN, "users", "POST", id=user["id"], role=role,
                         status="active", version=user["version"])["user"]

    def layout(self):
        for actor, role in [(MANAGER, "manager"), (LAWYER, "lawyer"), (CLIENT, "client"), (OTHER, "lawyer")]:
            self.approve(actor, role)
        pid = self.call(MANAGER, "projects", "POST", name="甲项目")["project"]["id"]
        other_pid = self.call(ADMIN, "projects", "POST", name="乙项目")["project"]["id"]
        for user, access in [(LAWYER, "editor"), (CLIENT, "viewer")]:
            self.call(MANAGER, "members", "POST", projectId=pid, userId=user["id"], access=access, version=0)
        return pid, other_pid

    def denied(self, expected_status, actor, op, method="GET", **data):
        with self.assertRaises(b.BusinessError) as error:
            self.call(actor, op, method, **data)
        self.assertEqual(error.exception.status, expected_status)

    def test_full_case_viewer_is_not_a_shared_client_or_editor(self):
        pid, other = self.layout()
        who = identity(97,"委托人")
        self.approve(who,"case_reader")
        self.denied(403,ADMIN,"members","POST",projectId=pid,userId=who["id"],access="editor",version=0)
        self.call(ADMIN,"members","POST",projectId=pid,userId=who["id"],access="viewer",version=0)
        self.assertFalse(b.require_file_access(self.db,who,pid)["canUpload"])
        self.assertEqual([p["id"] for p in b.visible_projects(self.db,who)],[pid])
        with self.assertRaises(b.BusinessError):
            b.require_file_access(self.db,who,pid,upload=True)
        self.denied(403,who,"projects","POST",name="禁止")
        self.call(ADMIN,"members","POST",projectId=pid,userId=who["id"],access="remove",version=1)
        self.assertEqual(b.visible_projects(self.db,who),[])

    def test_registration_is_identity_bound_and_bootstrap_is_once_per_database(self):
        forged = OTHER | {"name": ADMIN["name"], "username": ADMIN["username"], "role": "admin", "status": "active"}
        pending = self.call(forged, "session")["user"]
        self.assertEqual((pending["role"], pending["status"]), ("client", "pending"))
        self.denied(403, forged, "projects")
        self.assertIn(OTHER["id"], {u["id"] for u in self.call(ADMIN, "users")["users"]})
        admin = self.call(ADMIN, "session")["user"]
        self.denied(409, ADMIN, "users", "POST", id=ADMIN["id"], role="lawyer", version=admin["version"])
        self.approve(MANAGER, "admin")
        changed = self.call(MANAGER, "users", "POST", id=ADMIN["id"], status="disabled", version=admin["version"])["user"]
        self.assertEqual(changed["status"], "disabled")
        self.assertEqual(self.call(ADMIN, "session")["user"]["status"], "disabled")
        self.denied(403, ADMIN, "users")
        with patch.dict(os.environ, {"WORKBENCH_BOOTSTRAP_ID": CLIENT["id"]}):
            self.assertEqual(self.call(CLIENT, "session")["user"]["status"], "pending")
        b.init(self.db)
        with closing(sqlite3.connect(self.path)) as fresh:
            self.assertEqual(b.session(fresh, ADMIN)["status"], "disabled")
            self.assertEqual(fresh.execute("SELECT legacy FROM records").fetchone()[0], "preserved")

    def test_profile_updates_keep_acl_and_unknown_accounts_cannot_be_invented(self):
        approved = self.approve(LAWYER, "lawyer")
        renamed = self.call(LAWYER | {"name": "新显示名"}, "session")["user"]
        self.assertEqual((renamed["role"], renamed["status"], renamed["name"]), ("lawyer", "active", "新显示名"))
        self.assertGreater(renamed["version"], approved["version"])
        self.denied(409, ADMIN, "users", "POST", id=LAWYER["id"], status="disabled", version=approved["version"])
        self.denied(404, ADMIN, "users", "POST", id="missing", role="admin", status="active", version=0)
        self.denied(403, LAWYER, "users")

    def test_retired_project_ids_are_never_reassigned(self):
        with self.db:
            self.db.executemany("INSERT INTO biz_meta(key,value) VALUES (?,?)",
                                [("retired-project:P-01", "1"), ("retired-project:OLD-PILOT", "1")])
        for retired in ("P-01", "OLD-PILOT"):
            self.denied(409, ADMIN, "projects", "POST", id=retired, name="新项目")
        project = self.call(ADMIN, "projects", "POST", name="新项目")["project"]
        self.assertEqual(project["id"], "P-02")

    def test_project_access_archive_and_membership_versions(self):
        pid, other_pid = self.layout()
        self.assertEqual([p["id"] for p in b.visible_projects(self.db, CLIENT)], [pid])
        self.assertEqual(b.require_project(self.db, LAWYER, pid, write=True)["access"], "editor")
        self.denied(404, LAWYER, "entries", projectId=other_pid)
        self.denied(403, CLIENT, "entries", "POST", projectId=pid, type="flow", title="写")
        self.denied(403, LAWYER, "members", "POST", projectId=pid, userId=OTHER["id"], access="viewer", version=0)
        self.denied(400, MANAGER, "members", "POST", projectId=pid, userId=CLIENT["id"], access="editor", version=1)
        self.denied(409, MANAGER, "members", "POST", projectId=pid, userId=MANAGER["id"], access="remove", version=1)
        self.call(MANAGER, "members", "POST", projectId=pid, userId=LAWYER["id"], access="remove", version=1)
        self.denied(404, LAWYER, "entries", projectId=pid)
        members = self.call(MANAGER, "members", "POST", projectId=pid, userId=LAWYER["id"], access="editor", version=0)
        refreshed = next(m for m in members["members"] if m["userId"] == LAWYER["id"])
        self.assertEqual(refreshed["version"], 3)
        self.denied(409, MANAGER, "members", "POST", projectId=pid, userId=LAWYER["id"], access="remove", version=1)
        self.call(MANAGER, "projects", "POST", id=pid, version=1, archived=True)
        self.assertTrue(b.require_project(self.db, LAWYER, pid)["archived"])
        self.denied(403, ADMIN, "entries", "POST", projectId=pid, type="event", title="归档中")
        self.denied(403, ADMIN, "members", "POST", projectId=pid, userId=LAWYER["id"], access="remove", version=3)
        self.denied(403, ADMIN, "projects", "POST", id=pid, version=2, name="归档中改名")
        self.call(MANAGER, "projects", "POST", id=pid, version=2, archived=False)
        self.assertFalse(b.require_project(self.db, LAWYER, pid, True)["archived"])
        self.approve(LAWYER, "client")
        self.denied(403, LAWYER, "entries", "POST", projectId=pid, type="action", title="已降权")

    def test_entries_shared_search_scoped_and_versions_validated(self):
        pid, other_pid = self.layout()
        self.call(ADMIN, "entries", "POST", projectId=other_pid, type="claim", title="保密检索")
        for kind in sorted(b.TYPES):
            created = self.call(ADMIN, "entries", "POST", projectId=pid, type=kind, title="项目检索",
                                clientVisible=kind in b.CLIENT_TYPES,
                                date="2024-02-29", dueDate="2025-02-28", amount="-123.40", source="合同一",
                                fromParty="甲方", toParty="乙方", assignee="同事", notes="A%_q")["entry"]
            self.assertEqual(created["amount"], "-123.40")
        self.assertEqual(len(self.call(CLIENT, "entries", q="检索")["entries"]), len(b.CLIENT_TYPES))
        self.assertEqual(len(self.call(CLIENT, "entries", q="%_", type="claim")["entries"]), 1)
        self.assertEqual(self.call(OTHER, "entries", q="检索"), {"entries": []})
        key = {"id": created["id"], "projectId": pid}
        updated = self.call(MANAGER, "entries", "POST", **key, version=1, status="已复核")["entry"]
        self.assertEqual(updated["status"], "已复核")
        self.denied(409, MANAGER, "entries", "POST", **key, version=1, deleted=True)
        self.denied(404, ADMIN, "entries", "POST", id=key["id"], projectId=other_pid, version=2, status="越项目")
        for invalid in [{"date": "2023-02-29"}, {"amount": "NaN"}, {"amount": "1.005"}, {"ownerId": ADMIN["id"]}]:
            self.denied(400, MANAGER, "entries", "POST", **key, version=2, **invalid)
        self.denied(409, MANAGER, "entries", "POST", **key, version=True, title="布尔版本")
        self.call(MANAGER, "entries", "POST", **key, version=2, deleted=True)
        self.denied(404, MANAGER, "entries", "POST", **key, version=3, title="已删除")
        self.assertEqual(len(self.call(CLIENT, "entries")["entries"]), len(b.CLIENT_TYPES) - 1)
        audit = self.call(MANAGER, "audit", projectId=pid)["audit"]
        self.assertEqual((audit[0]["action"], audit[0]["actorId"]), ("entry.delete", MANAGER["id"]))
        self.assertTrue(all(item["projectId"] == pid for item in audit))
        self.denied(403, MANAGER, "audit")
        self.denied(403, CLIENT, "audit", projectId=pid)

    def test_audit_and_cloud_write_share_a_rollback_boundary(self):
        pid, _ = self.layout()
        with self.assertRaises(RuntimeError):
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                b.require_project(self.db, LAWYER, pid, write=True)
                self.db.execute("INSERT INTO records VALUES ('rollback')")
                b.append_audit(self.db, LAWYER, "cloud.reference", pid, "file1")
                raise RuntimeError("模拟写入中断")
        self.assertNotIn("cloud.reference", [r["action"] for r in self.call(ADMIN, "audit")["audit"]])
        self.assertEqual(self.db.execute("SELECT count(*) FROM records").fetchone()[0], 1)

    def test_duties_and_explicit_publication_filter_every_query(self):
        pid, _ = self.layout()
        def create(actor, kind, **data):
            return self.call(actor, "entries", "POST", projectId=pid, type=kind, title="案件条目", **data)["entry"]
        review = create(LAWYER, "review")
        draft = create(LAWYER, "claim")
        asset = create(MANAGER, "asset")
        for blocked_type in ("claim", "review", "opinion"):
            self.denied(403, MANAGER, "entries", "POST", projectId=pid, type=blocked_type, title="越权")
        for blocked_type in ("asset", "valuation", "flow", "event"):
            self.denied(403, LAWYER, "entries", "POST", projectId=pid, type=blocked_type, title="越权")
        self.denied(404, MANAGER, "entries", "POST", projectId=pid, id=review["id"], version=1, deleted=True)
        self.denied(403, MANAGER, "entries", "POST", projectId=pid, id=draft["id"], version=1, deleted=True)
        self.denied(403, LAWYER, "entries", "POST", projectId=pid, id=asset["id"], version=1, clientVisible=True)
        self.denied(400, LAWYER, "entries", "POST", projectId=pid, id=review["id"], version=1, clientVisible=True)
        self.assertEqual(self.call(CLIENT, "entries", q="案件"), {"entries": []})
        self.assertEqual(self.call(MANAGER, "entries", projectId=pid, type="review"), {"entries": []})
        self.assertNotIn(review["id"], [e["entityId"] for e in self.call(MANAGER, "audit", projectId=pid)["audit"]])
        self.call(LAWYER, "entries", "POST", projectId=pid, id=draft["id"], version=1, clientVisible=True)
        for query in ({}, {"type": "claim"}, {"q": "案件"}, {"projectId": pid}):
            rows = self.call(CLIENT, "entries", **query)["entries"]
            self.assertEqual([e["id"] for e in rows], [draft["id"]])
            self.assertIs(rows[0]["clientVisible"], True)
        self.call(LAWYER, "entries", "POST", projectId=pid, id=draft["id"], version=2, clientVisible=False)
        self.assertEqual(self.call(CLIENT, "entries", projectId=pid), {"entries": []})

    def test_v1_migration_preserves_existing_entries_as_private(self):
        with closing(sqlite3.connect(":memory:")) as db:
            for statement in b.DDL:
                db.execute(statement)
            db.execute("INSERT INTO biz_meta VALUES ('schema','1')")
            db.execute("INSERT INTO biz_projects(id,name,description) VALUES ('P-OLD','旧','')")
            db.execute("""INSERT INTO biz_entries(id,projectId,type,title,date,dueDate,amount,assignee,status,
                       notes,fromParty,toParty,source,createdAt,updatedAt)
                       VALUES ('old','P-OLD','claim','旧记录','','','','','','','','','','','')""")
            db.commit()
            b.init(db)
            self.assertEqual(tuple(db.execute("SELECT title,clientVisible FROM biz_entries").fetchone()), ("旧记录", 0))
            b.init(db)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM biz_entries").fetchone()[0], 1)

    def test_v2_migration_preserves_prior_valuations_and_other_records(self):
        with closing(sqlite3.connect(":memory:")) as db:
            for statement in b.DDL:
                db.execute(statement)
            db.execute("ALTER TABLE biz_entries ADD COLUMN clientVisible INTEGER NOT NULL DEFAULT 0")
            db.execute("INSERT INTO biz_meta VALUES ('schema','2')")
            db.execute("INSERT INTO biz_projects(id,name,description) VALUES ('P-OLD','旧','')")
            for kind in ["valuation", "asset", "claim"]:
                db.execute("""INSERT INTO biz_entries(id,projectId,type,title,date,dueDate,amount,assignee,status,
                           notes,fromParty,toParty,source,createdAt,updatedAt,version,clientVisible)
                           VALUES (?,'P-OLD',?,'旧记录','','','123456789012345678.90','','','','','','','','',7,1)""",
                           (kind, kind))
            db.commit()
            b.init(db)
            b.init(db)
            self.assertEqual(db.execute("SELECT value FROM biz_meta WHERE key='schema'").fetchone()[0], "5")
            rows = db.execute("SELECT type,amount,auctionAmount,version,clientVisible FROM biz_entries ORDER BY type")
            self.assertEqual([tuple(row) for row in rows],
                             [(kind, "123456789012345678.90", "", 7, 1) for kind in ("asset", "claim", "valuation")])

    def test_legal_evidence_independent_fields_and_authorized_review(self):
        pid, other = self.layout()
        def create(kind, **data):
            return self.call(LAWYER, "entries", "POST", projectId=pid, type=kind, **data)["entry"]
        claim = create("claim", title="货款", amount="120", outstandingAmount="110",
                       legalDetails={"interest":"12","confirmedAmount":"0","receipt":"R1"})
        self.assertEqual(claim["legalDetails"], {"interest":"12.00","confirmedAmount":"0.00","receipt":"R1"})
        self.denied(400, LAWYER, "entries", "POST", projectId=pid, type="claim", title="测试",
                    legalDetails={"support":"其他类别字段"})
        opinion = create("opinion", title="交付条件", notes="初稿", legalDetails={"counter":"尚缺签收单"})
        fields = {"opinionId":opinion["id"],"submittedVersion":"1","submittedText":"客户端自行填写",
                  "submitter":"自填身份"}
        review = create("review", title="交付条件", status="待审查", legalDetails=fields)
        contents = review["legalDetails"]
        self.assertIn("初稿", contents["submittedText"])
        self.assertIn("尚缺签收单", contents["submittedText"])
        self.assertNotIn("自行填写", contents["submittedText"])
        self.assertEqual(contents["submitter"], LAWYER["name"])
        self.denied(409, LAWYER, "entries", "POST", projectId=pid, type="review", title="重复", legalDetails=fields)
        self.denied(404, ADMIN, "entries", "POST", projectId=other, type="review", title="跨项目", legalDetails=fields)
        self.call(LAWYER, "entries", "POST", projectId=pid, id=opinion["id"], version=1, notes="修订稿")
        self.denied(409, LAWYER, "entries", "POST", projectId=pid,type="review",title="旧版",legalDetails=fields)
        ref = dict(projectId=pid,id=review["id"],version=1)
        self.denied(400, LAWYER, "entries", "POST", **ref, status="已复核")
        self.denied(404, MANAGER, "entries", "POST", **ref, status="已复核")
        self.denied(400, LAWYER, "entries", "POST", **ref, clientVisible=True)
        self.denied(400, LAWYER, "entries", "POST", projectId=pid, type="claim",title="混入内部送审稿",
                    legalDetails={"submittedText":"仅律师可见"})
        result = self.call(ADMIN, "entries", "POST", **ref, status="需补充",legalDetails={**contents,
            "decision":"补签收单","submittedText":"试图替换原文"})["entry"]
        self.assertEqual(result["legalDetails"]["submittedText"],contents["submittedText"])
        self.assertEqual(result["legalHistory"][0]["actorId"],ADMIN["id"])
        self.assertEqual(result["legalHistory"][0]["decision"],"补签收单")
        self.db.execute("CREATE TABLE ai_drafts (adopted TEXT,project TEXT,file TEXT)")
        self.db.execute("INSERT INTO ai_drafts VALUES(?,?,?)",(opinion["id"],pid,"被撤回的原件"))
        self.db.commit()
        with patch("managed_space.can_reference",return_value=True):
            self.denied(400,LAWYER,"entries","POST",projectId=pid,type="review",title="未经律师研判",
                        legalDetails={**fields,"submittedVersion":"2"})
        with patch("managed_space.can_reference",return_value=False):
            self.assertNotIn(review["id"],[r["id"] for r in self.call(LAWYER,"entries",projectId=pid)["entries"]])
            self.denied(404, LAWYER,"entries","POST",projectId=pid,id=review["id"],version=2,notes="伪造旧版本")
        self.db.execute("DROP TABLE ai_drafts")
        self.denied(409,LAWYER,"entries","POST",**ref,status="已复核")
        self.assertFalse(self.call(CLIENT,"entries",projectId=pid)["entries"])

    def test_auction_amount_is_optional_positive_and_valuation_only(self):
        pid, _ = self.layout()
        data = {"projectId": pid, "type": "valuation", "title": "拍卖评估", "amount": "987654321098765432.56"}
        value = self.call(MANAGER, "entries", "POST", **data)["entry"]
        self.assertEqual(value["auctionAmount"], "")
        def update(price, version):
            return self.call(MANAGER, "entries", "POST", projectId=pid, id=value["id"],
                             version=version, auctionAmount=price)["entry"]
        first = update("987654321098765432.55", 1)
        self.assertEqual((first["amount"], first["auctionAmount"]), (data["amount"], "987654321098765432.55"))
        match = self.call(MANAGER, "entries", q="987654321098765432.55")["entries"]
        self.assertEqual([row["id"] for row in match], [value["id"]])
        for invalid in ["0.00", "-0.01", False, "NaN", "1.001", "1e4", "9999999999999999999.00"]:
            self.denied(400, MANAGER, "entries", "POST", projectId=pid, id=value["id"], version=2, auctionAmount=invalid)
        self.assertEqual(update("0.01", 2)["auctionAmount"], "0.01")
        self.assertEqual(update(1, 3)["auctionAmount"], "1.00")
        self.assertEqual(update("", 4)["auctionAmount"], "")
        for kind in b.TYPES - {"valuation"}:
            with self.subTest(kind=kind):
                self.denied(400, ADMIN, "entries", "POST", projectId=pid, type=kind, title="非估值", auctionAmount="5")
                empty = self.call(ADMIN, "entries", "POST", projectId=pid, type=kind, title="其他类型", auctionAmount="")["entry"]
                self.assertEqual(empty["auctionAmount"], "")

    def simultaneous(self, actor_requests):
        barrier = threading.Barrier(len(actor_requests))
        def submit(spec):
            actor, op, data = spec
            with closing(sqlite3.connect(self.path, timeout=5)) as db:
                barrier.wait(5)
                try:
                    b.dispatch(db, actor, op, "POST", data)
                    return 200
                except b.BusinessError as err:
                    return err.status
        with ThreadPoolExecutor(max_workers=len(actor_requests)) as pool:
            return sorted(pool.map(submit, actor_requests))

    def test_confirmed_direction_and_separate_claim_balance(self):
        pid,_ = self.layout()
        claim = self.call(ADMIN,"entries","POST",projectId=pid,type="claim",title="债权申报",
                          amount="480000",outstandingAmount="400000")["entry"]
        self.assertEqual((claim["amount"],claim["outstandingAmount"]),("480000.00","400000.00"))
        self.assertIn(claim["id"],[r["id"] for r in self.call(LAWYER,"entries",q="400000")["entries"]])
        base = dict(projectId=pid,type="flow",title="回款核对",amount="80000",transferRef="rc-123",
                    cashDirection="income",status="待核实")
        flow = self.call(ADMIN,"entries","POST",**base)["entry"]
        confirmed = self.call(ADMIN,"entries","POST",projectId=pid,id=flow["id"],version=flow["version"],status="实收")["entry"]
        self.assertEqual((confirmed["status"],confirmed["cashDirection"],confirmed["transferRef"]),("实收","income","RC-123"))
        self.denied(400,ADMIN,"entries","POST",**{**base,"transferRef":"XYZ","status":"实付"})
        self.denied(400,ADMIN,"entries","POST",**{**base,"transferRef":"XYZ","outstandingAmount":"400000"})
        self.denied(400,ADMIN,"entries","POST",projectId=pid,type="claim",title="债权",outstandingAmount="-20")
        self.denied(400,ADMIN,"entries","POST",projectId=pid,type="claim",title="债权",transferRef="Q123")

    def test_competing_updates_and_admin_demotion(self):
        pid, _ = self.layout()
        entry = self.call(LAWYER, "entries", "POST", projectId=pid, title="并发变更", type="action")["entry"]
        data = {"projectId": pid, "id": entry["id"], "version": 1}
        self.assertEqual(self.simultaneous([(LAWYER, "entries", data | {"title": "甲"}),
                                            (MANAGER, "entries", data | {"title": "乙"})]), [200, 409])
        second = self.approve(MANAGER, "admin")
        first = self.call(ADMIN, "session")["user"]
        requests = [(actor, "users", {"id": actor["id"], "status": "disabled", "version": local["version"]})
                    for actor, local in ((MANAGER, second), (ADMIN, first))]
        self.assertEqual(self.simultaneous(requests), [200, 409])
        self.assertEqual(self.db.execute("SELECT count(*) FROM biz_users WHERE status='active' AND role='admin'").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
