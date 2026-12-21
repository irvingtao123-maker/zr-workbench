import json
import sqlite3
import unittest
from unittest.mock import patch

import ai_drafts
import business
import case_nodes
import case_catalog
import claim_progress as progress
import managed_space
import space_sync
from server import ApiError


def insert_legacy_pack(db, project, actor, facts, doc_versions):
    """Only tests reproduce the retired import behavior, using explicit synthetic data."""
    if not db.execute("INSERT OR IGNORE INTO claim_progress_projects VALUES (?)",(project,)).rowcount:
        return
    people = case_nodes._members(db,project,actor)
    staff = [p for p in people.values() if p["role"]!="client"]
    if not staff:
        raise business.BusinessError(400,"导入前请为项目开通经办成员")
    lead = next((p for p in staff if p["role"]=="lawyer"), next(iter(staff)))
    colleague = next((p for p in staff if p["id"]!=lead["id"] and p["role"]=="lawyer"),lead)
    briefing = facts.get("briefing") or {}
    event_id = None
    if briefing.get("date") and briefing.get("source"):
        event_id = progress._event(db,project,"案卷导入",dict(title=briefing["title"],stage="filing",kind="沟通",
            date=briefing["date"],source=briefing["source"],note=briefing.get("note",""),scheduled="",
            currentStage="followup",phase="s3",currentPhase="s3",milestone="claim-filing",disclosed=False,evidence=[]))
    tasks = [
        ("filing","向申报团队补取正式提交件及回执","取得实际提交版本、提交日期及收件凭证。",lead,[],event_id),
        ("preparation","对照既有诉讼请求与本次申报范围","按诉讼文书逐项核对请求对象及其依据。",colleague,(facts.get("pleadingDocs") or [])[:2],None),
        ("filing","将金额说明与实际提交版本对照","核对本金、利息及费用，记录采用版本和分差。",colleague,[(facts.get("claim") or {}).get("doc")],None),
        ("followup","核实管理人是否已反馈补正或审查意见","收到意见后核对送达日及办理期限。",colleague,[],None),
        ("followup","核实第一次债权人会议通知","核实最新会议通知、参会安排及授权要求。",lead,[],event_id)]
    for stage,title,note,owner,doc_ids,source in tasks:
        refs = [{"fileId":fid,"etag":doc_versions[fid],"location":""} for fid in doc_ids if fid in doc_versions]
        _,phase,milestone,step = progress.LEGACY_POSITIONS[title]
        progress._task(db,project,actor,dict(stage=stage,phase=phase,milestone=milestone,stepId=step,title=title,note=note,assigneeId=owner["id"],
              eventId=source,evidence=refs,disclosed=False))


class ClaimProgressTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        business.init(self.db);space_sync.init(self.db);managed_space.init(self.db);case_nodes.init(self.db);progress.init(self.db)
        self.people={}
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES('P','测试项目','')")
        for uid,role,access in [("law","lawyer","editor"),("colleague","lawyer","editor"),("client","client","submitter"),
                                ("other","client","submitter"),("view","lawyer","viewer"),("out","lawyer","remove")]:
            self.people[uid]={"id":uid,"name":uid,"username":uid}
            business.session(self.db,self.people[uid])
            self.db.execute("UPDATE biz_users SET status='active',role=? WHERE id=?",(role,uid))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES('P',?,?)",(uid,access))
        case_catalog.init(self.db)
        self.db.execute("CREATE TABLE IF NOT EXISTS project_files(project TEXT,file TEXT,bound_etag TEXT)")
        for fid,vis in [("fileA","internal"),("fileB","shared")]:
            self.db.execute("INSERT INTO case_catalog_files VALUES('P',?,?,'v1','folder',?,?,'file',1,'digest')",
                            (fid,fid,"资料/"+fid+".pdf",fid+".pdf"))
            self.db.execute("INSERT INTO case_catalog_members VALUES('P',?)",(fid,))
            self.db.execute("INSERT INTO managed_file_access(project,file,visibility) VALUES('P',?,?)",(fid,vis))
        self.actor=business._user(self.db,"law")
        self.facts={"briefing":{"date":"2026-01-01","source":"模拟会议","title":"经办沟通","note":"口头反馈"},
                    "claim":{"doc":"fileA"},"pleadingDocs":["fileB"]}
        insert_legacy_pack(self.db,"P",self.actor,self.facts,{"fileA":"v1","fileB":"v1"})
        self.cloud_patch=patch("claim_progress.project_cloud")
        self.cloud=self.cloud_patch.start().return_value
        self.addCleanup(self.cloud_patch.stop)
        self.cloud.check_read.side_effect=lambda fid:{"id":fid,"name":fid+".pdf","etag":"v1"}
        self.cloud.find_files.side_effect=lambda ids:[{"id":fid,"etag":"v1"} for fid in ids]
        self.managed=patch("managed_space.configured_project",return_value="P");self.managed.start();self.addCleanup(self.managed.stop)
        self.db.commit()

    def call(self,uid,body=None,**q):
        data={"projectId":"P","expectedActorId":uid,**(body or {}),**q}
        return progress.dispatch(self.db,self.people[uid],"GET" if body is None else "POST",data)

    def event(self,**extra):
        return dict(action="event",requestId="event",title="核对资料",stage="filing",date="2026-01-03",
                    kind="沟通",source="经办沟通",note="已核对",**extra)

    def denied(self,status,fn):
        with self.assertRaises((ApiError,business.BusinessError)) as exc:fn()
        self.assertEqual(exc.exception.status,status)

    def upgrade_legacy(self):
        import asset_discovery
        import project_journal
        import reconciliation
        with self.db:
            ai_drafts.init(self.db)
            asset_discovery.init(self.db)
            reconciliation.init(self.db)
            project_journal.init(self.db)
            self.db.execute("INSERT INTO case_catalog_packs VALUES('P',?,'[]','[]','now')",
                            (json.dumps(self.facts),))
            case_catalog.seed_progress(self.db)
            case_catalog.seed_progress(self.db)

    def test_retired_import_is_not_work_and_does_not_accept_stale_mutations(self):
        import asset_parity
        import project_journal
        original = self.call("law")
        task = original["tasks"][0]
        event = original["events"][0]
        self.upgrade_legacy()
        for table, expected in (("case_nodes",5), ("case_actions",5), ("case_history",5),
                                ("claim_progress_events",1), ("case_import_templates",5),
                                ("claim_import_templates",1)):
            self.assertEqual(self.db.execute("SELECT count(*) FROM "+table).fetchone()[0],expected)
        self.assertEqual(asset_parity._progress(self.db,"P"),dict(stage="",phase="",meeting="",meetingTitle=""))
        self.assertEqual(self.call("law")["tasks"], [])
        self.assertEqual(self.call("law")["events"], [])
        self.assertEqual(self.call("law")["currentPhase"], "")
        self.denied(404, lambda: case_nodes.dispatch(self.db,self.people["law"],"POST",
            dict(action="start",projectId="P",expectedActorId="law",taskId=task["id"],version=1)))
        self.denied(404, lambda: self.call("law",self.event(id=event["id"],revision=1)))
        with patch("managed_workflow.project_cloud", return_value=self.cloud):
            def get(**args):
                return project_journal.dispatch(self.db,self.people["law"],"journal","GET",
                        dict(projectId="P",expectedActorId="law",**args))
            self.assertFalse(get()["tasks"])
            self.assertFalse(get()["activity"])
            self.assertFalse(get(view="work")["tasks"])
            self.assertFalse(get(view="report",period="week",day="2026-01-01")["tasks"])
        # The same project can still accept an actual new assignment and real activity.
        body = dict(action="task",requestId="new",stage="filing",title=task["title"],assigneeId="law")
        new = self.call("law",body)["id"]
        self.assertEqual([t["id"] for t in self.call("law")["tasks"]],[new])
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_quarantine_preserves_real_user_edits_and_similarly_named_assignments(self):
        import asset_parity
        original = self.call("law")
        edited = next(t for t in original["tasks"] if t["stepId"]=="filing-request")
        owner = edited["assigneeId"]
        case_nodes.dispatch(self.db,self.people[owner],"POST",dict(action="start",projectId="P",
                            expectedActorId=owner,taskId=edited["id"],version=1))
        twin = self.call("law",dict(action="task",requestId="same",stage="filing",
                            title=edited["title"],note=edited["note"],assigneeId=owner,
                            phase="s3",milestone="claim-filing",stepId=edited["stepId"]))["id"]
        self.upgrade_legacy()
        active=self.call("law")
        self.assertEqual({t["id"] for t in active["tasks"]},{edited["id"],twin})
        self.assertIn(edited["eventId"],{e["id"] for e in active["events"]})
        self.assertEqual(self.db.execute("SELECT count(*) FROM case_import_templates").fetchone()[0],4)
        meeting = dict(action="task",requestId="new_meeting",stage="followup",assigneeId="law",
                       title="核对第二次会议时间",phase="s3",milestone="claim-meeting",stepId="meeting-check")
        meeting_id = self.call("law",meeting)["id"]
        status = asset_parity._progress(self.db,"P")
        self.assertEqual((status["meeting"],status["meetingTitle"]),(meeting_id,meeting["title"]))

    def test_handover_and_report_share_single_task_history_and_independent_gaps(self):
        import project_journal
        project_journal.init(self.db)
        self.db.commit()
        with patch("managed_workflow.project_cloud", return_value=self.cloud):
            self._verify_team_progress(project_journal)

    def _verify_team_progress(self, journal):
        def read(view="work", **options):
            return journal.dispatch(self.db, self.people["law"], "journal", "GET",
                dict(projectId="P", expectedActorId="law", view=view, **options))

        gap = next(t for t in self.call("law")["tasks"] if t["stepId"]=="filing-request")
        self.assertEqual(gap["gaps"], ["正式提交件待核", "收件回执待核", "办理期限待核"])
        self.assertEqual(next(t for t in read()["tasks"] if t["id"] == gap["id"])["gaps"], gap["gaps"])
        with patch.object(business, "_now", return_value="2026-01-05T06:00:00.000Z"):
            task = self.call("law", dict(action="task", requestId="handover", title="复核合同",
                stage="", assigneeId="law", reviewerId="law", note="核查第三条", dueDate="2026-01-08",
                dueBasis="项目分工", evidence=[dict(fileId="fileA", etag="v1", location="第3页")]))["id"]

        def step(person, when, action, version, **fields):
            with patch.object(business, "_now", return_value=when):
                case_nodes.dispatch(self.db, self.people[person], "POST", dict(projectId="P",
                    expectedActorId=person, taskId=task, action=action, version=version, **fields))

        step("law", "2026-01-06T01:00:00Z", "reassign", 1, assigneeId="colleague", note="请接手")
        step("colleague", "2026-01-06T03:00:00Z", "submit", 2, note="已提交")
        step("law", "2026-01-06T06:00:00Z", "return", 3, note="请补第二页")
        step("colleague", "2026-01-06T09:00:00Z", "submit", 4, note="已补齐")
        step("law", "2026-01-06T16:01:00Z", "confirm", 5, note="已核对")
        row = next(t for t in read()["tasks"] if t["id"] == task)
        self.assertEqual((row["assigneeName"], row["reviewerName"], row["state"]), ("colleague", "law", "done"))
        self.assertEqual(row["events"][3]["note"], "请补第二页")
        self.assertEqual(row["evidence"][0]["etag"], "v1")
        self.assertEqual(row["events"][-1]["day"], "2026-01-07")
        weekly = read("report", period="week", day="2026-01-07")
        self.assertEqual((weekly["summary"]["completed"], weekly["summary"]["overdue"]), (1, 0))
        ids = [e["id"] for e in weekly["events"] if e["task"] == task]
        projections = [e["id"] for e in self.call("law")["events"] if e["taskIds"] == [task]]
        self.assertEqual(len(ids), 6)
        self.assertEqual(set(projections), set(ids[:-1]))
        self.assertEqual(len({e["task"] for e in weekly["events"] if e["action"] == "reassign"}), 1)
        earlier = read("report", period="range", **{"from":"2026-01-05", "to":"2026-01-05"})
        old = next(t for t in earlier["tasks"] if t["id"] == task)
        self.assertEqual((old["state"], old["assigneeId"]), ("pending", "law"))
        self.assertEqual(earlier["summary"]["completed"], 0)
        self.assertNotIn("请补第二页", str(earlier))
        step("law", "2026-01-13T01:00:00Z", "reopen", 6, note="补充新证据")
        self.assertEqual(read("report", period="week", day="2026-01-07")["summary"]["completed"], 1)
        self.assertEqual(read("report", period="week", day="2026-01-14")["summary"]["overdue"], 1)

    def test_non_claim_activity_and_atomic_status(self):
        body=self.event(phase="s1",milestone="M11")|{"stage":""}
        event=self.call("law",body)["id"]
        self.assertEqual(next(e["stage"] for e in self.call("law")["events"] if e["id"]==event),"")
        task=dict(action="task",requestId="nonclaim",title="登记授权",assigneeId="law",stage="",
                  phase="s1",milestone="M11",eventId=event,transition="start")
        key=self.call("law",task)["id"]
        read=lambda:next(t for t in self.call("law")["tasks"] if t["id"]==key)
        self.assertEqual((read()["stage"],read()["displayState"],read()["editable"]),("","working",True))
        edit=task|dict(action="task-edit",requestId="save",version=read()["version"],id=key,transition="complete",outcome="完成")
        self.denied(403,lambda:self.call("colleague",edit))
        self.assertEqual(read()["version"],edit["version"])
        self.call("law",edit)
        self.assertEqual(read()["state"],"done")
        self.denied(400,lambda:self.call("law",body|dict(requestId="bad",stage="bogus")))

    def test_import_is_once_private_and_preserves_user_updates(self):
        a=self.call("law");self.assertEqual(a["currentStage"],"followup");self.assertEqual(len(a["tasks"]),5)
        self.assertTrue(all(t["dueDate"]=="" for t in a["tasks"]))
        c=self.call("client");self.assertEqual((c["currentStage"],c["events"],c["tasks"]),("",[],[]))
        ev=a["events"][0]
        body=self.event(id=ev["id"],revision=ev["revision"],currentStage="followup",disclosed=True)
        self.call("law",body)
        progress.enable(self.db,"P")
        self.assertEqual(len(self.call("law")["tasks"]),5)
        self.assertEqual(self.call("client")["currentStage"],"followup")
        self.denied(409,lambda:self.call("law",body|{"requestId":"conflicting"}))

    def test_source_authorization_and_persistent_followup(self):
        refs=[{"fileId":f,"etag":"v1","location":"第 3 页"} for f in ("fileA","fileB")]
        body=self.event(evidence=refs,scheduled="2026-01-10",currentStage="followup",disclosed=True)
        ev=self.call("law",body)["id"];self.assertEqual(ev,self.call("law",body)["id"])
        self.denied(409,lambda:self.call("law",body|{"note":"新说明"}))
        read=lambda uid:next(e for e in self.call(uid)["events"] if e["id"]==ev)
        self.assertEqual([i["fileId"] for i in read("client")["evidence"]],["fileB"])
        self.db.execute("UPDATE managed_file_access SET visibility='internal' WHERE file='fileB'")
        self.db.commit();self.assertFalse(read("client")["evidence"])
        new=dict(action="task",requestId="task",stage="filing",title="提交说明",eventId=ev,
                 assigneeId="colleague",evidence=refs,disclosed=False)
        t=self.call("law",new)["id"];self.assertEqual(read("law")["taskIds"],[t]);self.assertFalse(read("client")["taskIds"])
        nodes=lambda who,action,version:case_nodes.dispatch(self.db,self.people[who],"POST",{
            "projectId":"P","expectedActorId":who,"action":action,"version":version,"taskId":t,"note":"办理意见"})
        nodes("colleague","submit",1); nodes("law","confirm",2)
        snap=self.call("law");self.assertTrue(any(e["title"]=="办结 · 提交说明" and e["taskIds"]==[t] for e in snap["events"]))
        self.denied(403,lambda:self.call("client",body))
        self.denied(403,lambda:self.call("view",body))
        self.denied(404,lambda:self.call("out"))

    def test_dates_and_client_recipient(self):
        self.denied(400,lambda:self.call("law",self.event(scheduled="2026-01-02")))
        self.denied(400,lambda:self.call("law",self.event(currentStage="filing")))
        self.denied(409,lambda:self.call("law",self.event(evidence=[{"fileId":"fileA","etag":"v0"}])))
        body={"action":"task","requestId":"task","stage":"filing","title":"协助提交","assigneeId":"client"}
        self.denied(400,lambda:self.call("law",body))
        t=self.call("law",body|{"disclosed":True})["id"]
        self.assertTrue(any(x["id"]==t for x in self.call("client")["tasks"]))
        self.assertFalse(self.call("other")["tasks"])

    def test_reassignment_concurrency_reopen_and_role_changes(self):
        item=dict(action="task",requestId="job",stage="filing",title="核对版本",assigneeId="colleague",reviewerId="law")
        task=self.call("law",item)["id"]
        def change(uid,op,version,**fields):
            return case_nodes.dispatch(self.db,self.people[uid],"POST",dict(projectId="P",expectedActorId=uid,
                action=op,taskId=task,version=version,**fields))
        def read():
            return next(t for t in self.call("law")["tasks"] if t["id"]==task)
        self.denied(409,lambda:self.call("law",expectedActorId="colleague"))
        self.denied(403,lambda:change("law","start",1))
        change("colleague","start",1)
        self.assertEqual(read()["displayState"],"working")
        changed=item|dict(action="task-edit",requestId="edit",id=task,version=2,dueDate="2026-02-02",dueBasis="团队约定")
        self.call("law",changed)
        self.assertEqual(read()["displayState"],"working")
        self.denied(409,lambda:self.call("law",changed|{"requestId":"edit-repeated"}))
        self.denied(400,lambda:change("colleague","submit",3))
        change("colleague","submit",3,note="已核对原件第三页")
        self.denied(403,lambda:change("colleague","confirm",4))
        change("law","confirm",4);self.assertEqual(read()["state"],"done")
        self.denied(400,lambda:change("law","reopen",5))
        change("law","reopen",5,note="收到补充资料")
        self.assertEqual(read()["displayState"],"pending")
        self.assertTrue(any(e["note"]=="收到补充资料" and e["taskIds"]==[task] for e in self.call("law")["events"]))
        self.db.execute("UPDATE biz_members SET access='remove' WHERE projectId='P' AND userId='colleague'");self.db.commit()
        self.denied(404,lambda:self.call("colleague"))
        self.denied(404,lambda:change("colleague","submit",6,note="旧窗口"))

    def test_moved_files_and_replaced_versions_hidden_from_client(self):
        ref={"fileId":"fileB","etag":"v1","location":"第 2 页"}
        event=self.call("law",self.event(evidence=[ref],disclosed=True))["id"]
        read=lambda:next(e["evidence"] for e in self.call("client")["events"] if e["id"]==event)
        self.assertEqual(len(read()),1)
        self.cloud.find_files.side_effect=lambda ids:[{"id":"fileB","etag":"v2"}]
        self.assertEqual(read(),[])
        self.cloud.find_files.side_effect=lambda ids:[]
        self.assertEqual(read(),[])

    def test_public_result_has_its_own_disclosure(self):
        t=self.call("law",dict(action="task",requestId="share",stage="filing",title="核对已披露事项",
                              disclosed=True,assigneeId="colleague"))["id"]
        def update(uid,op,version,**fields):
            case_nodes.dispatch(self.db,self.people[uid],"POST",dict(projectId="P",expectedActorId=uid,
                taskId=t,action=op,version=version,**fields))
        self.assertFalse(self.call("client")["tasks"])
        update("colleague","submit",1,note="内部审核讨论")
        update("law","confirm",2,releasedText="已核原件")
        rows=[e for e in self.call("client")["events"] if t in e["taskIds"]]
        self.assertEqual([e["note"] for e in rows],["已核原件"])
        update("law","reopen",3,note="内部复议")
        rows=[e for e in self.call("client")["events"] if t in e["taskIds"]]
        self.assertEqual([e["note"] for e in rows],["已核原件"])

    def test_current_pack_scope_and_new_unscanned_upload(self):
        self.db.execute("INSERT INTO case_catalog_packs VALUES('P','{}','[]','[]','2026-01-01')")
        ai_drafts.init(self.db)
        def native(title):
            return case_nodes._create(self.db,{"id":"P"},self.actor,{"title":title,"tasks":[
                {"kind":"action","title":title,"assigneeId":"law"}]})["nodeId"]
        old=native("历史样本派工")
        business.append_audit(self.db,self.actor,"case.import.complete","P","")
        new=native("新派工")
        self.db.execute("INSERT INTO project_files(project,file,bound_etag) VALUES('P','upload','v1')")
        self.db.execute("INSERT INTO managed_file_access(project,file,visibility) VALUES('P','upload','internal')")
        business.append_audit(self.db,self.actor,"cloud.upload","P","upload","新材料.pdf · 版本 v1")
        self.db.commit()
        snap=self.call("law",includeFiles="1")
        self.assertIn(new,[t["node"] for t in snap["tasks"]])
        self.assertNotIn(old,[t["node"] for t in snap["tasks"]])
        self.assertIn(("upload","新材料.pdf"),[(f["id"],f["name"]) for f in snap["files"]])

    def test_project_plan_preserves_separate_filing_state_and_legacy_data(self):
        initial=self.call("law")
        self.assertEqual((len(initial["phases"]),len(initial["nodes"]),sum(len(n["steps"]) for n in initial["nodes"])),(4,13,48))
        self.assertEqual((initial["currentPhase"],initial["currentStage"]),("s3","followup"))
        self.assertEqual({t["stepId"] for t in initial["tasks"]},
                         {"filing-request","filing-reconcile","scope-compare","feedback-check","meeting-check"})
        self.assertEqual(self.call("client")["nodes"],[])
        self.denied(400,lambda:self.call("law",self.event(phase="s1",milestone="M22")))
        self.denied(400,lambda:self.call("law",self.event(phase="s1",milestone="M11",stepId="meeting-receive")))
        self.denied(400,lambda:self.call("law",self.event(phase="s2",currentPhase="s2")))
        # Reproduce an original-schema checkout and rerun the idempotent migration.
        self.db.execute("DROP INDEX claim_event_steps")
        for table,extra in (("claim_progress_events",["filedAmount","currentPhase"]),("claim_progress_tasks",["triggerDocs"])):
            for k in [*progress.POSITIONS,*extra]:
                self.db.execute(f"ALTER TABLE {table} DROP COLUMN {k}")
        progress.init(self.db);progress.init(self.db);self.db.commit()
        self.assertEqual(initial,self.call("law"))

    def test_filing_receipt_amount_evidence_and_revision_privacy(self):
        body=self.event(phase="s3",milestone="claim-filing",stepId="filing-proof",filedAmount="１，２３４.５")
        self.denied(400,lambda:self.call("law",body))
        ref={"fileId":"fileB","etag":"v1","location":"第 2 页"}
        body.update(evidence=[ref])
        for value in ("-12","1.234","1,00","1e9","9"*25):
            self.denied(400,lambda:self.call("law",body|{"filedAmount":value}))
        self.denied(400,lambda:self.call("law",body|{"stepId":"filing-request"}))
        key=self.call("law",body)["id"]
        item=lambda uid:next(e for e in self.call(uid)["events"] if e["id"]==key)
        self.assertEqual(item("law")["filedAmount"],"1234.50")
        self.call("law",body|dict(id=key,revision=1,requestId="edit",disclosed=True,filedAmount=("9" * 24 + ".01")))
        self.assertEqual(item("law")["revisions"][0]["filedAmount"],"1234.50")
        self.assertNotIn("revisions",item("client"))
        self.assertEqual(item("client")["filedAmount"],("9" * 24 + ".01"))
        self.assertEqual(self.call("client")["nodes"][0]["steps"],[])
        self.call("law",body|dict(id=key,revision=2,requestId="unpublish",disclosed=False))
        self.assertNotIn(key,{e["id"] for e in self.call("client")["events"]})

    def test_notice_idempotent_atomic_private_followups_and_attachments(self):
        ref={"fileId":"fileA","etag":"v1"}
        notice=self.event(phase="s3",milestone="claim-meeting",stepId="meeting-receive",
                          scheduled="2026-04-12",disclosed=True,evidence=[ref])
        with patch.object(progress,"_task",side_effect=business.BusinessError(400,"模拟派单失败")):
            self.denied(400,lambda:self.call("law",notice))
        self.assertEqual(len(self.call("law")["events"]),1)
        key=self.call("law",notice)["id"]
        self.assertEqual(key,self.call("law",notice|{"requestId":"retry"})["id"])
        self.denied(409,lambda:self.call("law",notice|dict(requestId="conflict",note="另一份通知")))
        def jobs():
            return [t for t in self.call("law")["tasks"] if t["eventId"]==key]
        self.assertEqual(len(jobs()),2)
        self.assertEqual({t["stepId"] for t in jobs()},{"meeting-authority","meeting-agenda"})
        self.assertTrue(all(t["assigneeId"]=="law" and not t["disclosed"] and not t["dueDate"] for t in jobs()))
        self.assertFalse(self.call("client")["tasks"])
        self.assertFalse(self.call("client")["events"][0]["taskIds"])
        self.assertEqual(self.call("client")["events"][0]["scheduled"],"2026-04-12")
        self.call("law",notice|dict(id=key,revision=1,requestId="add-ref",evidence=[ref,{"fileId":"fileB","etag":"v1"}]))
        self.assertEqual(len(jobs()),2)
        self.assertTrue(all(len(t["evidence"])==2 and t["version"]==2 for t in jobs()))

    def test_trigger_proof_reuse_and_closing_guards(self):
        task=dict(action="task",requestId="new",stage="filing",title="核对收件日",assigneeId="colleague",
                  phase="s3",milestone="claim-feedback",stepId="feedback-notice",reuseStepTask=True)
        self.denied(400,lambda:self.call("law",task))
        key=self.call("law",self.event(evidence=[{"fileId":"fileA","etag":"v1"}]))["id"]
        job=self.call("law",task|dict(eventId=key))["id"]
        self.assertEqual(job,self.call("law",task|dict(requestId="retry",eventId=key))["id"])
        item=next(t for t in self.call("law")["tasks"] if t["id"]==job)
        self.assertEqual(item["evidence"][0]["fileId"],"fileA")
        other=self.call("law",task|dict(phase="s1",milestone="M11",stepId="scope-mandate",requestId="mandate"))["id"]
        def update(user,op,version):
            case_nodes.dispatch(self.db,self.people[user],"POST",dict(action=op,projectId="P",expectedActorId=user,
                               taskId=other,version=version,note="已核对"))
        update("colleague","submit",1)
        self.denied(400,lambda:update("law","confirm",2))
        update("law","return",2)
        self.call("law",task|dict(action="task-edit",id=other,version=3,phase="s1",milestone="M11",stepId="scope-mandate",
                                   requestId="edit",evidence=[{"fileId":"fileB","etag":"v1"}]))
        update("colleague","submit",4)
        with patch("case_nodes.project_cloud",return_value=self.cloud):
            update("law","confirm",5)
        self.assertTrue(any(e["stepId"]=="scope-mandate" and e["title"].startswith("办结") for e in self.call("law")["events"]))

    def test_internal_task_may_not_be_reassigned_to_client(self):
        item=self.call("law")["tasks"][0]
        handoff=dict(projectId="P",expectedActorId="law",action="reassign",taskId=item["id"],
                     version=item["version"],assigneeId="client")
        self.denied(400,lambda:case_nodes.dispatch(self.db,self.people["law"],"POST",handoff))
        self.assertEqual(self.call("client")["tasks"],[])

    def test_legal_review_projects_as_a_single_read_only_task_for_the_assigned_lawyer(self):
        self.db.execute("INSERT INTO case_catalog_packs VALUES('P','{}','[]','[]','2026-01-01')")
        self.db.execute("INSERT INTO project_files(project,file,bound_etag) VALUES('P','fileB','v1')")
        ai_drafts.init(self.db)
        business.append_audit(self.db,self.actor,"case.import.complete","P","")
        self.db.commit()
        event=self.call("law",self.event(phase="s3",milestone="claim-feedback",stepId="feedback-notice",
                                        evidence=[{"fileId":"fileB","etag":"v1"}]))["id"]
        def entry(uid,**args):
            with business._transaction(self.db,True):
                return business._entries(self.db,business._user(self.db,uid),"POST",{"projectId":"P",**args})["entry"]
        opinion=entry("law",type="opinion",title="事项意见",status="研判中",source="文件依据",
                      legalDetails={"caseEvent":event,"caseEvidence":'[{"id":"fileB","etag":"v1"}]',"assessment":"送审快照内容"})
        review=entry("law",type="review",title="事项意见",status="待审查",source="文件依据",
                     dueDate="2026-02-16",assignee="colleague",
                     legalDetails={"opinionId":opinion["id"],"submittedVersion":"1","reviewerId":"colleague",
                                   "reviewNote":"核对引文"})
        other=self.call("colleague")
        self.assertEqual(len(other["tasks"]),5)
        self.assertEqual(len(other["reviews"]),1)
        job=other["reviews"][0]
        self.assertEqual((job["eventId"],job["milestone"],job["dueDate"]),(event,"claim-feedback","2026-02-16"))
        self.assertIn("送审快照内容",job["review"]["text"])
        self.assertTrue(job["canReview"])
        self.assertFalse(job["editable"] or job["canOpenBoard"])
        self.assertFalse(self.call("law")["reviews"][0]["canReview"])
        self.assertEqual(self.call("client")["reviews"],[])
        entry("colleague",id=review["id"],version=1,status="已复核",legalDetails=review["legalDetails"]|{"decision":"通过"})
        done=self.call("colleague")["reviews"][0]
        self.assertEqual((done["state"],done["review"]["decision"],done["canReview"]),("done","通过",False))
        self.db.execute("UPDATE biz_users SET role='manager' WHERE id='colleague'")
        self.db.commit()
        self.assertEqual(self.call("colleague")["reviews"],[])
