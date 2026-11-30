import json
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

import business
import case_nodes
import investigation
import managed_space
import server
import space_sync


class InvestigationTest(unittest.TestCase):
    def setUp(self):
        self.patched(patch.dict("os.environ",WORKBENCH_MANAGED_PROJECT="P"))
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        business.init(self.db)
        space_sync.init(self.db)
        managed_space.init(self.db)
        case_nodes.init(self.db)
        investigation.init(self.db)
        investigation.init(self.db)
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES ('P','演练',''),('Q','另案','')")
        self.users={}
        for uid,role,access in [("a","lawyer","editor"),("b","lawyer","editor"),("observer","lawyer","viewer"),("c","client","submitter")]:
            self.users[uid]={"id":uid,"name":uid,"username":uid}
            business.session(self.db,self.users[uid])
            self.db.execute("UPDATE biz_users SET status='active',role=? WHERE id=?",(role,uid))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES('P',?,?)",(uid,access))
        self.files={"f1":{"id":"f1","etag":"1","name":"合同.pdf"},"f2":{"id":"f2","etag":"1","name":"回单.pdf"}}
        self.cloud=self.patched(patch.object(investigation,"project_cloud")).return_value
        def read(file):
            if file not in self.files:
                raise server.ApiError(404,"无原件")
            return self.files[file]
        self.cloud.check_read.side_effect=read
        for n,f in [("n1","f1"),("n2","f2")]:
            self.db.execute("INSERT INTO case_file_notes(id,project,file,etag,location,note,actorId,actorName,at,requestId) "
                            "VALUES(?, 'P',?, '1','第 7 页','阅卷意见','a','a','2026-11-30',?)",(n,f,n))
        self.db.commit()

    def patched(self,obj):
        self.addCleanup(obj.stop)
        return obj.start()

    def call(self,op=None,user="a",**kw):
        data=dict(projectId="P",expectedActorId=user)
        if op:
            data.update(action=op,requestId=str(uuid4()))
        return investigation.dispatch(self.db,self.users[user],"POST" if op else "GET",data|kw)

    def entity(self,name,kind="主体",note="n1",ident=""):
        return self.call("entity",kind=kind,name=name,noteId=note,ident=ident)["id"]

    def edge(self,a,b,**kw):
        return self.call("edge",**(dict(leftId=a,rightId=b,kind="合同拟投",state="待核",support=["n1"],
                                       summary="约定投资",gap="取得用途明细")|kw))["id"]

    def test_investigation_handoff_version_and_conflicting_evidence(self):
        a=self.entity("某一号","产品")
        b=self.entity("乙资金池")
        e=self.edge(a,b,kind="实际付款",state="已核",support=["n2"],counter=["n1"],start="2026-11-01")
        self.assertEqual(self.call(root=a,asOf="2026-10-31")["edges"],[])
        view=self.call("save-view",title="款项查至何处",root=a,selected=e,selection=[e],state="已核")["id"]
        bview=self.call(user="b",viewId=view)
        self.assertEqual(bview["viewEdges"][0]["id"],e)
        self.assertEqual([r["counter"] for r in bview["viewEdges"][0]["refs"]],[False,True])
        actor=self.users["b"]
        report=investigation.report_sources(self.db,actor,"P",view)
        self.assertEqual(report["findings"][0]["status"],"已核")
        task=self.call("task",id=e,version=1,assigneeId="b",dueDate="2026-12-10")
        self.assertEqual(self.call("task",user="b",id=e,version=1,assigneeId="b",dueDate="2026-12-10")["taskId"],task["taskId"])
        self.assertEqual(self.db.execute("select count(*) from case_actions").fetchone()[0],1)
        self.assertEqual(self.db.execute("select note from case_note_tasks").fetchone()[0],"n2")
        self.files["f2"]["etag"]="2"
        changed=investigation.report_sources(self.db,actor,"P",view)
        self.assertEqual(changed["findings"][0]["status"],"需重核")
        self.assertNotEqual(changed["revision"],report["revision"])
        del self.files["f2"]
        self.assertEqual(self.call(user="b",root=a)["edges"],[])
        self.assertEqual(self.call(user="b")["views"],[])
        with self.assertRaises(server.ApiError):
            investigation.report_sources(self.db,actor,"P",view)
        with self.assertRaises(server.ApiError):
            self.call(user="c",root=a)

    def test_identity_does_not_rewrite_originals_and_can_be_reversed(self):
        a=self.entity("甲","主体",ident="101");b=self.entity("甲","主体",ident="102")
        c=self.entity("甲曾用名","主体",ident="101");d=self.entity("项目账户","账户")
        e=self.edge(c,d)
        def decide(x,y,state,version):
            return self.call("match",leftId=x,rightId=y,decision=state,version=version,reason="核对登记标识")
        decide(a,b,"暂缓",0)
        with self.assertRaises(server.ApiError): decide(a,b,"确认",1)
        decide(a,b,"驳回",1)
        self.assertEqual(self.call(root=a)["edges"],[])
        decide(a,c,"确认",0)
        self.assertEqual(self.call(root=a)["edges"][0]["id"],e)
        self.assertEqual(self.call(root=a)["edges"][0]["leftId"],c)
        # A blank alias cannot bridge two distinct registration numbers.
        alias=self.entity("历史别名")
        decide(c,alias,"确认",0)
        with self.assertRaises(server.ApiError): decide(alias,b,"确认",0)
        decide(a,c,"撤销",1)
        self.assertEqual(self.call(root=a)["edges"],[])

    def test_date_filters_paging_scope_and_replays(self):
        a=self.entity("产品一","产品");b=self.entity("项目资产","资产")
        e=self.edge(a,b,kind="权属",state="已核",ownership="信托项下")
        self.edge(a,b,kind="评估",start="2026-11-30",amount="100",currency="CNY")
        for i in range(20): self.edge(a,b,summary=str(i))
        self.assertEqual(self.call(root=a)["total"],22)
        self.assertEqual(len(self.call(root=a,page="1")["edges"]),2)
        self.assertEqual(self.call(root=a,kind="权属")["edges"][0]["ownership"],"信托项下")
        self.assertEqual(self.call(root=a,kind="成交")["edges"],[])
        self.assertEqual(self.call(root=a,kind="回款")["edges"],[])
        with self.assertRaises(server.ApiError): self.edge(a,b,ownership="公司固有")
        request=str(uuid4())
        change=dict(id=e,leftId=a,rightId=b,kind="权属",state="有争议",gap="取管理人披露",summary="尚待核实",support=["n1"],version=1,requestId=request)
        self.assertEqual(self.call("revise",**change),self.call("revise",**change))
        with self.assertRaises(business.BusinessError): self.call("revise",**(change|{"requestId":str(uuid4())}))
        self.assertEqual(len(self.call(edgeId=e)["history"]),2)
        with self.assertRaises(business.BusinessError): self.call("entity",user="observer")
        with self.assertRaises(business.BusinessError): self.call(projectId="Q")

    def test_access_rechecked_after_cloud_and_view_hidden_without_source(self):
        a=self.entity("甲"); b=self.entity("乙",note="n2"); e=self.edge(a,b)
        self.call("save-view",title="私有路径标题",root=a,selection=[e])
        with patch.object(investigation.managed_space,"can_reference",side_effect=lambda db,actor,p,f:f!="f2"):
            result=self.call(user="b",root=a)
            self.assertEqual(result["views"],[])
            self.assertNotIn("私有路径标题",json.dumps(result,ensure_ascii=False))
            self.assertEqual(result["total"],0)
            self.assertNotIn(b,[n["id"] for n in result["entities"]])
        def revoke(file):
            self.db.execute("UPDATE biz_users SET status='disabled' WHERE id='b'")
            self.db.commit()
            return self.files[file]
        self.cloud.check_read.side_effect=revoke
        with self.assertRaises(business.BusinessError): self.call(user="b")

    def test_asset_register_distinguishes_scope_and_independent_amounts(self):
        company=self.entity("公司"); trust=self.entity("某产品","产品")
        site=self.entity("厂房","资产"); estate=self.entity("物业","资产"); plan=self.entity("待核资产","资产")
        def assets(group,day=""):
            return self.call(includeAssets="1",assetGroup=group,asOf=day)["assets"]["items"]
        self.assertEqual(len(assets("归属待核")),3)
        self.edge(company,site,kind="权属",state="已核",ownership="公司固有",start="2026-05-01")
        self.edge(trust,estate,kind="权属",state="已核",ownership="信托项下")
        self.edge(company,plan,kind="关联",state="已核")
        self.edge(company,site,kind="起拍",state="已核",start="2026-11-01",amount="800",currency="CNY")
        self.edge(company,site,kind="评估",state="已核",start="2026-10-01",amount="1100",currency="CNY")
        self.assertEqual([r["id"] for r in assets("归属待核")],[plan])
        self.assertEqual([r["id"] for r in assets("信托项下")],[estate])
        rows=assets("公司固有")
        self.assertEqual(rows[0]["holdings"][0]["owner"],"公司")
        self.assertEqual(set(rows[0]["latest"]),{"评估","起拍"})
        self.assertEqual(rows[0]["latest"]["评估"]["amount"],"1100.00")
        self.assertEqual(assets("公司固有","2026-04-01"),[])
        self.assertEqual(assets("公司固有","2026-10-15")[0]["latest"].keys(),{"评估"})

if __name__=="__main__":
    unittest.main()
