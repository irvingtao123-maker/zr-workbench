"""Local role and evidence regression cases for the workboard and its milestone objects."""
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import business
import case_nodes
import project_journal
import server


class MilestoneTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(server,"DATABASE",str(Path(tmp.name)/"isolated.sqlite")).start()
        patch.dict(os.environ,WORKBENCH_MANAGED_PROJECT="P").start()
        server.init_db()
        self.db=sqlite3.connect(server.DATABASE)
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES('P','样例','')")
        self.users={}
        for uid,role,access in (("leader","manager","manager"),("law","lawyer","editor"),("peer","lawyer","editor"),
                                ("a","client","submitter"),("b","client","submitter")):
            self.users[uid]={"id":uid,"name":uid,"username":uid}
            self.db.execute("INSERT INTO biz_users(id,name,username,role,status) VALUES(?,?,?,?,'active')",(uid,uid,uid,role))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES('P',?,?)",(uid,access))
        self.files={"receipt":{"id":"receipt","name":"样例送交单","etag":"v1"}}
        self.db.execute("INSERT INTO managed_file_access(project,file,visibility,submitterId) VALUES('P','receipt','submission','a')")
        self.db.commit()
        list_cloud=patch("managed_workflow.project_cloud").start().return_value
        list_cloud.list_files.side_effect=lambda:list(self.files.values())
        check_cloud=patch("case_nodes.project_cloud").start().return_value
        check_cloud.list_files.side_effect=lambda:list(self.files.values())
        check_cloud.check_read.side_effect=lambda f:self.files[f]
        self.ref={"fileId":"receipt","etag":"v1","location":"第 1 页"}

    def journal(self,uid,operation="overview",method="GET",**fields):
        return project_journal.dispatch(self.db,self.users[uid],operation,method,
                                      dict(projectId="P",expectedActorId=uid,**fields))

    def snapshot(self,uid):
        return self.journal(uid)["projects"][0]

    def write(self,uid,action,version=0,**fields):
        data=dict(requestId=str(uuid4()),action=action,version=version)|fields
        return self.journal(uid,method="POST",**data)

    def node(self,uid,op,**fields):
        return case_nodes.dispatch(self.db,self.users[uid],"POST",
                                   dict(projectId="P",expectedActorId=uid,action=op,**fields))

    def test_parallel_history_focus_and_concurrent_revision(self):
        self.journal("law",method="POST",stage="签约",status="办理中",day="",note="旧登记",published=False,version=0)
        server.init_db()
        server.init_db()
        old=self.snapshot("law")["stages"][0]
        self.assertEqual((old["stage"],old["note"],old["day"]),("签约","旧登记",""))
        for title in ("申报甲","申报乙","报告审签"):
            stage="合同交付" if title=="报告审签" else "债权申报"
            self.write("law","case-save",stage=stage,title=title,note="原团队反馈",completionRule="送交单已核")
        work=self.snapshot("law")["objects"]
        self.assertEqual([c["title"] for c in work],["申报甲","申报乙","报告审签"])
        obj=work[0]
        self.write("leader","case-focus",id=obj["id"])
        self.assertEqual(self.snapshot("law")["focusId"],obj["id"])
        self.assertEqual(self.snapshot("law")["objects"][0]["version"],1)
        payload=dict(id=obj["id"],day="2026-01-12",kind="送交",note="已补交，等回执",evidence=[self.ref],requestId="retry")
        first=self.write("law","case-event",1,**payload)
        self.assertEqual(self.write("law","case-event",1,**payload),first)
        with self.assertRaises(business.BusinessError):
            self.write("peer","case-event",1,**(payload|{"requestId":"other"}))
        with self.assertRaises(business.BusinessError):
            self.write("law","case-event",2,**(payload|{"requestId":"no-proof","kind":"确认","evidence":[]}))
        self.write("law","case-event",2,**(payload|{"kind":"回执","note":"回执已收","requestId":"receipt"}))
        self.write("leader","case-event",3,**(payload|{"kind":"确认","note":"送交凭证已核","requestId":"done"}))
        self.write("leader","case-event",4,**(payload|{"kind":"重开","note":"新通知要求补正","requestId":"reopen","evidence":[]}))
        visible=self.snapshot("peer")
        self.assertEqual([e["kind"] for e in visible["objects"][0]["history"]],["重开","确认","回执","送交","重点","登记"])
        self.assertEqual(visible["objects"][0]["status"],"办理中")
        self.files["receipt"]["etag"]="v2"
        retained=self.snapshot("law")["objects"][0]["history"][1]["evidence"][0]
        self.assertEqual((retained["etag"],retained["stale"]),("v1",True))
        self.assertTrue(any(e["caseId"]==obj["id"] and e["label"]=="回执" for e in visible["calendar"]))
        self.assertFalse(self.snapshot("a")["objects"])
        self.assertEqual(self.snapshot("law")["stages"][0],old)

    def test_two_lawyers_update_one_version(self):
        oid=self.write("law","case-save",stage="签约",title="合同双签")["id"]
        gate=Barrier(2)
        def amend(uid):
            db=sqlite3.connect(server.DATABASE, timeout=10)
            db.row_factory=sqlite3.Row
            try:
                gate.wait(timeout=5)
                data=dict(projectId="P",expectedActorId=uid,requestId=str(uuid4()),action="case-save",
                          id=oid,stage="签约",version=1,title="合同双签",note=uid)
                project_journal.dispatch(db,self.users[uid],"overview","POST",data)
                return uid
            except business.BusinessError as error:
                return error.status
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(amend,("law","peer")))
        self.assertEqual(outcomes.count(409),1)
        obj=self.snapshot("leader")["objects"][0]
        self.assertIn(obj["note"],outcomes)
        self.assertEqual((obj["version"],len(obj["history"])),(2,2))

    def test_targeted_disclosure_and_revocation(self):
        oid=self.write("law","case-save",stage="合同交付",title="律师内部标题",waitingFor="内部审签",
                       note="内部沟通",completionRule="定稿签收",evidence=[self.ref])["id"]
        args=dict(id=oid,recipientIds=["a"],summary="已收到补件",nextAction="等待回执",day="2026-01-12",evidence=[self.ref])
        with self.assertRaises(business.BusinessError):
            self.write("law","case-publish",1,**args)
        with self.assertRaises(business.BusinessError):
            self.write("leader","case-publish",1,**(args|{"recipientIds":["a","b"]}))
        self.write("leader","case-publish",1,**args)
        view=self.snapshot("a")["objects"][0]
        self.assertNotIn("内部",str(view))
        self.assertEqual(view["title"],"已收到补件")
        self.assertEqual(view["evidence"][0]["fileId"],"receipt")
        self.assertEqual(self.snapshot("b")["objects"],[])
        self.write("law","case-save",2,id=oid,stage="合同交付",title="律师内部标题",note="尚未对外发布的修订")
        self.assertEqual(self.snapshot("a")["objects"][0],view)
        self.db.execute("UPDATE managed_file_access SET visibility='internal' WHERE project='P'")
        self.db.commit()
        self.assertEqual(self.snapshot("a")["objects"][0]["evidence"],[])
        self.assertNotIn("receipt",str(self.snapshot("a")))
        self.write("leader","case-revoke",3,id=oid,recipientIds=["a"])
        self.assertEqual(self.snapshot("a")["objects"],[])
        self.assertEqual(self.snapshot("a")["calendar"],[])

    def test_queue_dedup_dates_case_handoff_and_time(self):
        tasks=[dict(title="核对"+str(i),assigneeId="law",kind="action",dueDate="2026-02-01" if i<6 else "",
                    dueBasis="内部约期" if i<6 else "") for i in range(7)]
        tasks.append(dict(title="仅团队可见的办理",assigneeId="peer",kind="action",dueDate="2025-01-01"))
        tasks.append(dict(title="提交账户页",assigneeId="a",reviewerId="law",kind="file",dueDate="2026-02-02"))
        self.node("leader","create",title="申报后续",tasks=tasks)
        snap=self.snapshot("law")
        self.assertEqual((snap["personal"]["total"],len(snap["personal"]["preview"])),(7,5))
        self.assertEqual(snap["personal"]["items"][-1]["dueDate"],"")
        self.assertEqual(len({t["id"] for t in snap["personal"]["items"]}),7)
        second=self.journal("law",personalOffset="5",personalLimit="5")["projects"][0]["personal"]
        self.assertEqual((second["total"],len(second["items"]),second["nextOffset"]),(7,2,None))
        self.assertEqual(second["preview"]+second["items"],snap["personal"]["items"])
        self.assertNotIn("仅团队可见的办理",str(snap["personal"]))
        own=self.snapshot("a")["personal"]["items"][0]
        oid=self.write("leader","case-save",stage="债权申报",title="A笔申报",taskIds=[own["id"]],
                       waitingFor="经办律师",nextAction="核对账户页")["id"]
        for _ in range(2):
            self.node("a","submit",taskId=own["id"],version=1,fileId="receipt",etag="v1",requestId="first-submit")
        self.assertEqual(self.db.execute("SELECT count(*) FROM case_history WHERE task=? AND action='submit'",(own["id"],)).fetchone()[0],1)
        self.assertEqual(self.snapshot("a")["personal"]["total"],0)
        self.assertEqual(self.snapshot("law")["personal"]["total"],8)
        self.assertNotIn(own["id"],str(self.snapshot("peer")["personal"]))
        with self.assertRaises(server.ApiError):
            self.node("peer","confirm",taskId=own["id"],version=2)
        self.node("law","return",taskId=own["id"],version=2,note="请补齐第2页")
        self.assertEqual(self.snapshot("a")["personal"]["items"][0]["state"],"returned")
        self.node("a","submit",taskId=own["id"],version=3,fileId="receipt",etag="v1")
        self.node("law","confirm",taskId=own["id"],version=4)
        self.assertEqual(self.snapshot("law")["objects"][0]["history"][0]["kind"],"登记")
        task=snap["personal"]["items"][0]["id"]
        self.node("leader","reassign",taskId=task,version=1,assigneeId="peer",note="调取开户页")
        new_task=next(t for t in self.snapshot("peer")["tasks"] if t["id"]==task)
        self.assertTrue(new_task["canSubmit"])
        self.write("leader","case-save",1,id=oid,stage="债权申报",title="A笔申报",
                   taskIds=[own["id"],task],evidence=[self.ref],nextAction="准备送交")
        time=self.journal("peer","journal","POST",requestId=str(uuid4()),day="2026-01-10",minutes=40,team="乙",description="核对开户页",task=task)
        self.journal("peer","journal","POST",id=time["id"],version=1,day="2026-01-10",minutes=45,team="乙",description="核对开户页",task=task)
        log=self.journal("leader","journal")["logs"][0]
        self.assertEqual((log["task"],log["minutes"],log["actor"]),(task,45,"peer"))
        self.assertEqual(log["outcomes"][0]["evidence"][0]["etag"],"v1")
        self.assertEqual(log["outcomes"][0]["id"],oid)
        self.assertEqual(self.snapshot("b")["tasks"],[])
        self.assertEqual(self.snapshot("a")["objects"],[])
        self.assertTrue(any(e["kind"]=="actual" and e["taskId"]==own["id"] for e in self.snapshot("a")["calendar"]))
        self.assertEqual(self.snapshot("law")["objects"][0]["id"],oid)
