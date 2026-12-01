import io
import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import business as biz
import reconciliation as rec
import managed_space
import space_sync

class Files:
    def __init__(self):
        self.files={i:{"id":i,"name":name,"etag":"v1"} for i,name in
                    (("a","回单.pdf"),("b","明细.csv"),("c","办理说明.docx"))}
        self.csv=("日期,付款账户,收款账户,金额,流水号,收付口径\n"
                  "2026-11-01,A,B,8000000,P1,实付\n2026-11-02,B,A,600000,R1,实收\n2026-11-02,B,A,600000,R2,实收").encode()

    def list_files(self): return list(self.files.values())
    def check_read(self,fid): return self.files[fid]
    @contextmanager
    def download(self,fid,tag):
        assert self.files[fid]["etag"]==tag
        yield io.BytesIO(self.csv)

class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch.dict(os.environ,WORKBENCH_MANAGED_PROJECT="P").start()
        self.db=sqlite3.connect(Path(self.tmp.name)/"unit.db");self.db.row_factory=sqlite3.Row;self.addCleanup(self.db.close)
        biz.init(self.db);space_sync.init(self.db);managed_space.init(self.db)
        self.db.execute("PRAGMA foreign_keys=ON")
        rec.init(self.db);rec.init(self.db)
        self.db.execute("INSERT INTO biz_projects(id,name,description) VALUES('P','隔离',''),('Q','另一项目','')")
        for uid,role,perm in (("law","lawyer","editor"),("peer","lawyer","editor"),("cl","client","submitter"),("vw","lawyer","viewer")):
            self.db.execute("INSERT INTO biz_users(id,name,username,role,status) VALUES(?,?,?,?,'active')",(uid,uid,uid,role))
            self.db.execute("INSERT INTO biz_members(projectId,userId,access) VALUES('P',?,?)",(uid,perm))
        self.db.commit()
        self.cloud=Files()
        patch.object(rec,"project_cloud",return_value=self.cloud).start()
    def api(self,uid="law",action="",**fields):
        data={"projectId":"P","expectedActorId":uid,**fields}
        if action:
            data.update(action=action);data.setdefault("requestId",str(uuid4()))
        return rec.dispatch(self.db,{"id":uid,"username":uid,"name":uid},"POST" if action else "GET",data)
    def manual(self,file="a",location="第 2 页",**f):
        vals=dict(fileId=file,etag="v1",quote="银行凭证",location=location,observer="产品甲",date="2026-11-02",payer="B",payee="A",
                  currency="CNY",amount="600000",direction="income",reference="R1")
        return self.api(action="manual",**(vals|f))["id"]
    def decision(self,ids,versions,act="independent",**kw):
        return self.api(action=act,ids=ids,versions=dict(zip(ids,versions)),reason="律师核对同版回单",**kw)
    def test_import_dedup_reconcile_topic_report_reversal_and_stale_membership(self):
        p=dict(fileId="b",etag="v1",observer="产品甲",currency="CNY")
        sample=self.api(action="sample",**p)
        self.assertEqual(sample["count"],3)
        imp=p|dict(mapping=dict(date=0,payer=1,payee=2,amount=3,reference=4,direction=5),headers=sample["headers"])
        self.api(action="import",**imp);self.api(action="import",**imp)
        self.assertEqual(self.api()["candidateCount"],3)
        a=self.manual()
        bank={r["reference"]:r["id"] for r in self.api()["candidates"] if r["fileId"]=="b"}
        self.assertEqual(self.api(compareId=a)["candidateCount"],2)
        key=str(uuid4())
        tx1=self.decision([bank["R1"],a],[1,1],"match",requestId=key)["id"]
        self.assertEqual(self.decision([bank["R1"],a],[1,1],"match",requestId=key)["id"],tx1)
        with self.assertRaises(biz.BusinessError): self.decision([a],[1])
        tx2=self.decision([bank["R2"]],[1])["id"];self.decision([bank["P1"]],[1])
        claim=self.manual("c","第 1 段",amount="400000",direction="claim")
        self.decision([claim],[1])
        snap=self.api()
        self.assertEqual((snap["totals"][0]["income"],snap["totals"][0]["expense"],snap["totals"][0]["claim"]),
                         ("1200000.00","8000000.00","400000.00"))
        self.assertEqual(len(next(t for t in snap["transactions"] if t["id"]==tx1)["evidence"]),2)
        topic=self.api(action="topic",ids=[tx1,tx2],name="回款")["id"]
        t=self.api(topicId=topic)
        self.assertEqual(t["count"],2)
        user={"id":"law","username":"law","name":"law"}
        report=rec.report_sources(self.db,user,"P",topic)
        self.assertEqual(report["totals"],t["totals"])
        self.assertEqual(len(report["findings"]),2)
        self.assertEqual(self.api(topicId=topic,payer="B",payee="A")["count"],2)
        self.decision([a],[2],"undo")
        self.assertEqual(self.api()["totals"][0]["income"],"600000.00")
        self.assertEqual(self.api()["topics"],[])
        with self.assertRaises(biz.BusinessError): rec.report_sources(self.db,user,"P",topic)
    def test_cloud_acl_current_versions_and_transaction_rollback(self):
        a=self.manual()
        self.cloud.files["a"]["etag"]="v2"
        with self.assertRaises(biz.BusinessError): self.decision([a],[1])
        self.assertTrue(self.api()["candidates"][0]["stale"])
        del self.cloud.files["a"]
        self.assertEqual(self.api()["candidateCount"],0)
        for req in ({"uid":"cl"},{"uid":"vw","action":"manual"},{"expectedActorId":"peer"},{"projectId":"Q"}):
            with self.assertRaises(biz.BusinessError): self.api(**req)
        rid=self.manual(file="b")
        self.decision([rid],[1])
        self.db.execute("DELETE FROM biz_members WHERE userId='law'");self.db.commit()
        with self.assertRaises(biz.BusinessError): self.api()

    def test_repeated_receipt_cannot_be_counted_as_second_independent_transaction(self):
        bank=self.manual("b","明细!A2")
        receipt=self.manual("a","回单页")
        self.decision([bank],[1])
        with self.assertRaisesRegex(biz.BusinessError,"已登记"):
            self.decision([receipt],[1])
        self.decision([receipt,bank],[1,2],"match")
        self.assertEqual(self.api()["count"],1)
        self.assertEqual(len(self.api()["transactions"][0]["evidence"]),2)

    def test_competing_reviews_and_corrected_receipt(self):
        first=self.manual("a","回单 01")
        wrong=self.manual("b","明细!A2",reference="R2")
        right=self.manual("b","明细!A3",reference="R1")
        wait=Barrier(2)
        def reviewer(uid):
            conn=sqlite3.connect(Path(self.tmp.name)/"unit.db",timeout=10)
            conn.row_factory=sqlite3.Row
            try:
                wait.wait(timeout=5)
                return rec.dispatch(conn,{"id":uid,"name":uid,"username":uid},"POST",dict(
                    projectId="P",expectedActorId=uid,requestId=str(uuid4()),action="match",
                    ids=[first,wrong],versions={first:1,wrong:1},reason="首次比对"))["id"]
            except biz.BusinessError as error:
                return error.status
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(reviewer,("law","peer")))
        self.assertEqual(results.count(409),1)
        self.assertEqual(self.api()["count"],1)
        self.decision([first],[2],"undo")
        self.assertEqual(self.api()["count"],0)
        self.decision([first,right],[3,1],"match")
        self.decision([wrong],[3])
        current=self.api()
        self.assertEqual((current["count"],current["totals"][0]["income"]),(2,"1200000.00"))
    def test_period_missing_balances_internal_and_multicurrency(self):
        for num,payer,payee,amt,k,cur in ((1,"B","A","600000","income","CNY"),(2,"A","C","200000","internal","CNY"),
                                         (3,"B","A","600000","income","JPY")):
            i=self.manual(location=str(num),payer=payer,payee=payee,amount=amt,direction=k,currency=cur);self.decision([i],[1])
        data=dict(observer="产品甲",account="A",currency="CNY",start="2026-11-01",end="2026-11-30",fileId="b",etag="v1",location="首页",
                  opening="1000000",closing="1350000")
        self.api(action="period",**data)
        snap=self.api();p=snap["periods"][0]
        self.assertEqual((p["expected"],p["delta"],p["status"]),("1400000.00","50000.00","有差额"))
        self.assertEqual(snap["totals"][0]["internal"],"200000.00")
        self.assertEqual(snap["totals"][0]["expense"],"0.00")
        self.assertEqual(len(snap["totals"]),2)
        self.api(action="period",**(data|{"opening":"","version":1}))
        self.assertEqual(self.api()["periods"][0]["status"],"资料不全")
        with self.assertRaises(biz.BusinessError):
            self.api(action="period",**(data|{"version":1}))
    def test_xlsx_sparse_columns_and_repeated_header_conflict(self):
        buf=io.BytesIO()
        with ZipFile(buf,"w") as z:
            z.writestr("xl/workbook.xml",'<workbook xmlns:r="urn:test"><sheets><sheet name="流水" r:id="r1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels",'<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr("xl/worksheets/sheet1.xml",'<worksheet><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>日期</t></is></c><c r="C1" t="inlineStr"><is><t>金额</t></is></c></row><row r="3"><c r="A3" t="inlineStr"><is><t>2026-11-02</t></is></c><c r="C3"><v>200</v></c></row></sheetData></worksheet>')
        sh,h,b=rec._table("表.xlsx",buf.getvalue(),None)
        self.assertEqual((sh,h,b),(["流水"],["日期","","金额"],[("流水!A3",["2026-11-02","","200"])]))
        with self.assertRaises(biz.BusinessError):
            self.api(action="import",fileId="b",etag="v1",headers=["已修改"],mapping={})
        self.assertEqual(self.api()["candidateCount"],0)

    def test_internal_transfer_two_accounts_external_payment_and_return(self):
        internal=dict(payer="托管户甲",payee="托管户乙",amount="200000",direction="internal",reference="INT1")
        debit=self.manual("a","第 1 页",**internal)
        credit=self.manual("b","明细!A2",**internal)
        self.decision([debit,credit],[1,1],"match")
        outgoing=self.manual("b","明细!A3",payer="托管户乙",payee="外部方",direction="expense",amount="60000",reference="PAY")
        refund=self.manual("b","明细!A4",payer="外部方",payee="托管户乙",direction="income",amount="10000",reference="REFUND")
        for record in (outgoing,refund):
            self.decision([record],[1])
        self.api(action="period",account="托管户甲",observer="产品甲",fileId="b",etag="v1",location="对账甲",currency="CNY",
                 start="2026-11-01",end="2026-11-30",opening="300000",closing="100000")
        self.api(action="period",account="托管户乙",observer="产品甲",fileId="b",etag="v1",location="对账乙",currency="CNY",
                 start="2026-11-01",end="2026-11-30",opening="0",closing="150000")
        book=self.api()
        self.assertTrue(all(p["status"]=="已对平" for p in book["periods"]))
        totals=book["totals"][0]
        self.assertEqual((totals["internal"],totals["expense"],totals["income"]),("200000.00","60000.00","10000.00"))
        self.assertEqual(len(book["transactions"]),3)
        self.assertNotIn(("托管户甲","外部方"),{(e["payer"],e["payee"]) for e in book["edges"]})
