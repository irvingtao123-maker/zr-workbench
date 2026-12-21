"""Exercise claim-progress and journal projections against the same isolated database."""
import unittest
from unittest.mock import patch
from uuid import uuid4

import business
import case_nodes
import claim_progress
import test_project_journal


class ProjectTaskDataTest(unittest.TestCase):
    def setUp(self):
        self.case = test_project_journal.ProjectJournalTest()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.db = self.case.db
        with self.db:
            claim_progress.enable(self.db, "P")
            claim_progress.enable(self.db, "Q")
        self.user = lambda actor: dict(id=actor, name=actor, username=actor)

    def feed(self, uid="law", pid="P"):
        return claim_progress.dispatch(self.db, self.user(uid), "GET", dict(projectId=pid, expectedActorId=uid))

    def task(self, **args):
        return claim_progress.dispatch(self.db, self.user("law"), "POST", dict(
            projectId="P", expectedActorId="law", action="task", requestId=str(uuid4()), stage="filing",
            title="催办收件回执", assigneeId="law", reviewerId="peer") | args)["id"]

    def log(self, **args):
        return self.case.api("law", "journal", "POST", **(dict(
            action="work", requestId=str(uuid4()), day="2026-01-04", description="寄送材料") | args))

    def transition(self, tid, who, op, version, at, text):
        with patch.object(business, "_now", return_value=at):
            case_nodes.dispatch(self.db, self.user(who), "POST", dict(
                projectId="P", expectedActorId=who, taskId=tid, version=version, action=op, note=text))

    def test_explicit_links_latest_version_and_actor(self):
        event = self.case.progress()["id"]
        tid = self.task(eventId=event)
        self.assertEqual(self.feed()["tasks"][0]["lastUpdate"], "尚缺回执")
        first = self.log(task=tid, collaborators=["peer"], product="甲一期", nextStep="等签收")
        self.log(task=tid, day="2026-01-05", product="甲二期", description="已收到第二期回执", nextStep="核金额")
        self.log(**first, day="2026-01-02", task=tid, product="甲三期", nextStep="等回邮")
        self.log(day="2026-01-06", description="独立工作记录", product="乙一期")
        data = self.feed("peer")
        self.assertEqual([r["actor"] for r in data["workRecords"]], ["law"] * 3)
        self.assertEqual([r["version"] for r in data["workRecords"]], [1, 1, 2])
        task = data["tasks"][0]
        self.assertEqual(task["products"], ["甲二期", "甲三期"])
        self.assertEqual((task["lastUpdate"], task["lastDate"], task["nextStep"]),
                         ("已收到第二期回执", "2026-01-05", "核金额"))
        self.assertEqual(task["reviewerName"], "peer")
        self.assertFalse(task["doneDate"])
        self.assertEqual(self.feed("law", "Q")["workRecords"], [])
        client = self.feed("client")
        self.assertNotIn("workRecords", client)
        self.assertNotIn("甲三期", str(client))

    def test_only_confirm_counts_and_reopening_removes_completion(self):
        tid = self.task()
        self.log(task=tid, outcome="文书定稿", nextStep="核对后寄出")
        self.transition(tid, "law", "submit", 1, "2026-01-05T12:00:00Z", "已送审")
        pending = self.feed("peer")["tasks"][0]
        self.assertEqual((pending["lastUpdate"], pending["doneDate"], pending["nextStep"]), ("已送审", "", ""))
        self.transition(tid, "peer", "return", 2, "2026-01-05T13:00:00Z", "请补证")
        returned = self.feed()["tasks"][0]
        self.assertEqual((returned["lastUpdate"], returned["doneDate"]), ("请补证", ""))
        self.transition(tid, "law", "submit", 3, "2026-01-05T15:00:00Z", "已补")
        self.transition(tid, "peer", "confirm", 4, "2026-01-05T16:01:00Z", "通过")
        data = self.feed()
        self.assertEqual(data["tasks"][0]["doneDate"], "2026-01-06")
        self.assertEqual(data["tasks"][0]["lastUpdate"], "通过")
        self.assertEqual({e["note"]: e["at"] for e in data["events"]}["通过"], "2026-01-05T16:01:00Z")
        self.transition(tid, "peer", "reopen", 5, "2026-01-06T16:00:00Z", "发现新的证据")
        reopened = self.feed()["tasks"][0]
        self.assertEqual((reopened["lastUpdate"], reopened["doneDate"]), ("发现新的证据", ""))

    def test_replacement_revocation_and_outage_are_not_product_attribution(self):
        tid = self.task()
        self.log(description="与云盘无关")
        with patch("managed_workflow.project_cloud") as cloud:
            query = cloud.return_value.find_files
            source = dict(id="f", name="资料.pdf", etag="v1")
            query.return_value = [source]
            self.log(task=tid, file="f", etag="v1", product="敏感产品", description="内部意见")
            self.assertEqual(self.feed("peer")["tasks"][0]["products"], ["敏感产品"])
            for items in ([dict(source, etag="v2")], []):
                query.return_value = items
                data = self.feed()
                self.assertEqual(data["tasks"][0]["products"], [])
                self.assertNotIn("内部意见", str(data))
            query.side_effect = business.BusinessError(503, "连接失败")
            data = self.feed()
            self.assertTrue(data["workUnavailable"])
            self.assertEqual([r["description"] for r in data["workRecords"]], ["与云盘无关"])

    def test_membership_checked_after_cloud_read(self):
        with patch("managed_workflow.project_cloud") as cloud:
            query = cloud.return_value.find_files
            query.return_value = [dict(id="f", name="资料.pdf", etag="v1")]
            self.log(file="f", etag="v1", product="受限产品")

            def revoke(ids):
                with self.db:
                    self.db.execute("UPDATE biz_members SET access='remove' WHERE projectId='P' AND userId='peer'")
                return query.return_value

            query.side_effect = revoke
            with self.assertRaises(business.BusinessError) as denied:
                self.feed("peer")
            self.assertEqual(denied.exception.status, 404)

    def test_asset_assignment_only_links_its_current_product(self):
        import asset_agent
        import asset_discovery
        from test_asset_agent import CurrentCloud

        cloud = CurrentCloud()
        cloud.put("contract", "产品名称：砚池一号。项目账户：YT-A。\n未附受托支付明细，下游用途待核。", "合同.txt")
        cloud.put("unrelated", "产品名称：墨池二号。项目账户：MT-A。", "另一份合同.txt")
        cloud.find_files = lambda ids: [cloud.meta[i] for i in ids if i in cloud.meta]
        asset_discovery.sync(self.db, "P", cloud)
        data = dict(projectId="P", expectedActorId="law")
        with patch("asset_agent.project_cloud", return_value=cloud), \
             patch("case_nodes.project_cloud", return_value=cloud), \
             patch("managed_workflow.project_cloud", return_value=cloud):
            desk = asset_agent.dispatch(self.db, self.user("law"), "GET", data)
            gap = next(f for f in desk["facts"] if f["kind"] == "gap")
            task = asset_agent.dispatch(self.db, self.user("law"), "POST", dict(
                data, action="task", requestId=str(uuid4()), factId=gap["id"], productId=gap["productId"],
                assigneeId="peer", dueDate="2026-12-02"))
            result = self.feed("peer")["tasks"][0]
            self.assertEqual(result["id"], task["taskId"])
            self.assertEqual(result["products"], ["砚池一号"])
            cloud.meta["contract"]["etag"] = "v2"
            self.assertFalse(self.feed("peer")["tasks"][0]["products"])
