import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import business
import case_nodes
import claim_progress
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

    def progress(self, **data):
        user = dict(id="law", username="law", name="law")
        return claim_progress.dispatch(self.db, user, "POST", dict(
            projectId="P", expectedActorId="law", requestId=str(uuid4()), action="event",
            title="提交件待核", kind="沟通", stage="filing", source="小组会议",
            date="2026-01-01", note="尚缺回执") | data)

    def test_progress_revision_report_scope_and_source_withdrawal(self):
        with self.db:
            claim_progress.enable(self.db, "P")
            self.db.execute("UPDATE biz_users SET role='manager' WHERE id='peer'")
            self.db.execute("UPDATE biz_members SET access='manager' WHERE userId='peer'")
        ref = dict(fileId="proof", etag="1", location="第 2 页")
        week = dict(period="week", day="2026-01-01")
        with patch("claim_progress.project_cloud") as source, patch("managed_workflow.project_cloud") as current:
            file = dict(id="proof", name="记录.pdf", etag="1")
            source.return_value.check_read.return_value = file
            current.return_value.find_files.return_value = [file]
            self.progress(date="2025-12-28", title="上周记录")
            rid = self.progress(requestId="evt", evidence=[ref])["id"]
            self.assertEqual(self.progress(requestId="evt", evidence=[ref])["id"], rid)
            team = self.api("peer", "journal", view="work", member="law", **{"from":"2026-01-01"})
            self.assertEqual([r["id"] for r in team["progress"]], [rid])
            self.assertEqual(team["progress"][0]["evidence"][0]["location"], "第 2 页")
            self.assertEqual(self.api("law", "journal", view="work", member="peer")["progress"], [])
            self.assertEqual(self.api("law", "journal", projectId="Q", view="work")["progress"], [])
            report = self.api("peer", "journal", view="report", **week)
            self.assertEqual(report["progress"], team["progress"])
            self.assertEqual(report["summary"]["records"], 0)
            self.assertEqual(report["summary"]["completed"], 0)
            self.assertEqual(report["events"], [])
            approval = dict(action="approve-report", fingerprint=report["fingerprint"], **week)
            review = self.api("peer", "journal", "POST", **approval)
            self.progress(id=rid, revision=1, evidence=[ref], note="会后更正")
            with self.assertRaises(business.BusinessError) as stale:
                self.api("peer", "journal", "POST", **approval)
            self.assertEqual(stale.exception.status, 409)
            changed = self.api("peer", "journal", view="report", **week)
            self.assertEqual([r["note"] for r in changed["progress"]], ["会后更正"])
            signed = self.api("peer", "journal", "POST", action="export-report", reportId=review["id"])
            self.assertEqual(signed["progress"], report["progress"])
            current.return_value.find_files.return_value = [dict(file, etag="2")]
            self.assertEqual(self.api("peer", "journal", view="report", **week)["progress"], [])
            for method, options in [("GET", dict(view="report")), ("POST", dict(action="export-report"))]:
                with self.assertRaises(business.BusinessError) as inaccessible:
                    self.api("peer", "journal", method, reportId=review["id"], **options)
                self.assertEqual(inaccessible.exception.status, 404)
            with self.assertRaises(business.BusinessError):
                self.api("client", "journal", view="report", **week)

    def test_team_node_progress_kept_once_apart_from_task_changes(self):
        with self.db:
            claim_progress.enable(self.db, "P")
        from datetime import datetime
        day = datetime.now(claim_progress.ZONE).date().isoformat()
        eid = self.progress(date=day)["id"]
        tid = claim_progress.dispatch(
            self.db, dict(id="law", name="law", username="law"), "POST",
            dict(projectId="P", expectedActorId="law", action="task", requestId="new-task", stage="filing",
                 title="催办", assigneeId="law", eventId=eid, transition="start"))["id"]
        node = self.db.execute("SELECT node FROM case_actions WHERE id=?", (tid,)).fetchone()[0]
        case_nodes.dispatch(self.db, dict(id="law", name="law", username="law"), "POST",
            dict(action="publish", projectId="P", expectedActorId="law", nodeId=node, note="联系收件人"))
        work = self.api("law", "journal", view="work", task=tid, state="pending")
        self.assertEqual({e["note"] for e in work["progress"]}, {"尚缺回执", "联系收件人"})
        self.assertEqual(self.api("law", "journal", view="work", task=tid, state="done")["progress"], [])
        report = self.api("peer", "journal", view="report", period="week")
        self.assertEqual(report["progress"], work["progress"])
        self.assertEqual({e["action"] for e in report["events"]}, {"create","start"})
        self.assertEqual(report["summary"]["active"], 1)
        self.assertEqual(report["summary"]["completed"], 0)

    def test_manual_register_followup_is_not_frozen_or_counted_twice(self):
        user = dict(id="law", name="law", username="law")
        args = dict(projectId="P")
        entry = business.dispatch(self.db, user, "entries", "POST", args | dict(
            type="followup", date="2026-01-02", title="电话确认付款日", source="电话记录"))["entry"]
        scope = dict(view="report", period="month", day="2026-01-08")
        draft = self.api("peer", "journal", **scope)
        self.assertEqual([p["id"] for p in draft["progress"]], ["register-"+entry["id"]])
        self.assertEqual(draft["progress"][0]["actor"], "law")
        self.assertEqual(draft["summary"]["records"], 0)
        business.dispatch(self.db, user, "entries", "POST", args | dict(
            id=entry["id"], version=entry["version"], deleted=True))
        self.assertEqual(self.api("peer", "journal", **scope)["progress"], [])

    def test_work_records_are_versioned_and_independent_of_time_and_claims(self):
        new = dict(action="work", requestId=str(uuid4()), day="2026-01-02", description="开会协调分工")
        first = self.api("law", "journal", "POST", **new)
        self.assertEqual(first["version"], 1)
        self.assertEqual(first, self.api("law", "journal", "POST", **new))
        with self.assertRaises(business.BusinessError):
            self.api("law", "journal", "POST", **(new | dict(description="不同内容")))
        update = dict(**first, requestId=str(uuid4()), action="work", collaborators=["peer"],
                      outcome="确定分工", blocker="缺件", nextStep="周五催办")
        with self.assertRaises(business.BusinessError):
            self.api("peer", "journal", "POST", **update)
        second = self.api("law", "journal", "POST", **update)
        self.assertEqual(second["version"], 2)
        self.assertEqual(second, self.api("law", "journal", "POST", **update))
        self.assertEqual(first, self.api("law", "journal", "POST", **new))
        with self.assertRaises(business.BusinessError) as fail:
            self.api("law", "journal", "POST", **(update | dict(requestId=str(uuid4()))))
        self.assertEqual(fail.exception.status, 409)
        items = self.api("peer", "journal", view="work", member="peer")["items"]
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["description"], new["description"])
        self.assertEqual(item["collaboratorNames"], ["peer"])
        self.assertEqual(item["actor"], "law")
        self.assertEqual(item["history"][0]["createdAt"], item["createdAt"])
        self.assertNotEqual(item["day"], item["createdAt"])
        self.assertEqual([item["blocker"], item["history"][0]["blocker"]], ["缺件", ""])
        for table in ("project_time", "project_stages", "claim_progress_events", "case_actions"):
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0], 0)
        self.assertEqual(self.api("law", "journal", projectId="Q", view="work")["items"], [])

    def test_work_visibility_validates_actor_references_and_read_only_access(self):
        new = dict(action="work", day="2026-01-03", description="卷宗核对")
        for fields in (dict(task="unknown"), dict(timeId="unknown"), dict(collaborators=["client"]),
                       dict(stepId="bad"), dict(day="2999-01-01"), dict(version=1), dict(description="")):
            with self.assertRaises(business.BusinessError):
                self.api("law", "journal", "POST", requestId=str(uuid4()), **(new | fields))
        with patch("managed_workflow.project_cloud") as cloud:
            cloud.return_value.find_files.return_value = [dict(id="f", name="资料.pdf", etag="v1")]
            first = self.api("law", "journal", "POST", requestId=str(uuid4()), **new, file="f", etag="v1")
            with self.assertRaises(business.BusinessError):
                self.api("law", "journal", "POST", requestId=str(uuid4()), **new, file="f", etag="v2")
            self.db.execute("UPDATE biz_members SET access='viewer' WHERE userId='peer'")
            seen = self.api("peer", "journal", view="work")
            self.assertEqual(seen["items"][0]["evidence"][0]["name"], "资料.pdf")
            self.assertFalse(seen["canWrite"])
            with self.assertRaises(business.BusinessError):
                self.api("peer", "journal", "POST", requestId=str(uuid4()), **new)
            cloud.return_value.find_files.return_value = []
            self.assertEqual(self.api("peer", "journal", view="work")["total"], 0)
            with self.assertRaises(business.BusinessError):
                self.api("law", "journal", "POST", requestId=str(uuid4()), **new, **first)
            self.db.execute("UPDATE biz_members SET access='remove' WHERE userId='peer'")
            for person in ("peer", "client"):
                with self.assertRaises(business.BusinessError):
                    self.api(person, "journal", view="work")

    def test_paged_week_month_stage_and_revisions_do_not_truncate_or_rewrite_history(self):
        self.db.execute("UPDATE biz_users SET role='manager' WHERE id='peer'")
        self.db.execute("UPDATE biz_members SET access='manager' WHERE userId='peer'")
        self.db.commit()
        def add(day, title, **details):
            return self.api("law", "journal", "POST", action="work", requestId=str(uuid4()),
                            description=title, day=day, **details)

        add("2025-12-28", "上周沟通")
        for i in range(80):
            current = add("2025-12-31" if i < 40 else "2026-01-02", "工作 "+str(i),
                          outcome="成果" if i%2 else "", blocker="待补" if i%4==0 else "", nextStep="回访")
        add("2026-01-05", "下周工作")
        week = dict(period="week", day="2026-01-01")
        first = self.api("peer", "journal", view="report", limit="23", **week)
        self.assertEqual([first["from"],first["to"]], ["2025-12-29","2026-01-04"])
        self.assertEqual(first["summary"], dict(records=80, outcomes=40, blockers=20, nextSteps=80,
                                               completed=0, active=0, overdue=0, leads=0))
        page, names = first, []
        while page:
            names.extend(x["description"] for x in page["items"])
            self.assertEqual(page["fingerprint"], first["fingerprint"])
            offset = page["nextOffset"]
            page = self.api("peer", "journal", view="report", limit=23, offset=offset, **week) if offset else None
        self.assertEqual(len(names), 80)
        self.assertEqual(set(names), {"工作 "+str(i) for i in range(80)})
        monthly = self.api("law", "journal", view="report", period="month", day="2026-01-10")
        self.assertEqual(monthly["total"], 41)
        stage = self.api("law", "journal", view="report", period="range",
                         **{"from":"2025-12-31", "to":"2026-01-05"})
        self.assertEqual(stage["total"], 81)
        approval = dict(action="approve-report", fingerprint=first["fingerprint"], **week)
        saved = self.api("peer", "journal", "POST", **approval)
        self.assertEqual(saved, self.api("peer", "journal", "POST", **approval))
        add("2026-01-02", "补记协调")
        self.api("law", "journal", "POST", **current, action="work", requestId=str(uuid4()),
                 description="更正工作")
        with self.assertRaises(business.BusinessError) as conflict:
            self.api("peer", "journal", "POST", **approval)
        self.assertEqual(conflict.exception.status, 409)
        changed = self.api("peer", "journal", view="report", **week)
        self.assertEqual(changed["total"], 81)
        approved = self.api("peer", "journal", "POST", action="approve-report", **week,
                            fingerprint=changed["fingerprint"])
        self.assertEqual(approved["version"], 2)
        self.assertIn("更正工作", str(changed))
        restored = self.api("law", "journal", view="report", reportId=saved["id"])
        self.assertEqual(restored["total"], 80)
        self.assertNotIn("更正工作", str(restored))
        self.assertEqual(restored["summary"], first["summary"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM desk_reports").fetchone()[0], 0)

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
        client_stage=self.api("client","overview")["projects"][0]["stages"][0]
        self.assertEqual(client_stage["note"],"已收件")
        self.assertNotIn("history",client_stage)
        revisions=self.api("law","overview")["projects"][0]["stages"][0]["history"]
        self.assertEqual([(r["version"],r["note"]) for r in revisions],[(2,"已收件"),(1,"底稿")])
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
