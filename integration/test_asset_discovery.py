import io
import os
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path
import unittest
from unittest.mock import patch

import asset_discovery as discovery
import business


FIXTURES=Path(__file__).resolve().parents[1]/"openspec/changes/add-evidence-investigation-desk/演练材料"


class Cloud:
    def __init__(self):
        self.meta={}
        self.bodies={}
        self.reads=0

    def put(self, fid, text, name, version="v1"):
        self.bodies[fid]=text.encode() if isinstance(text,str) else text
        self.meta[fid]=dict(id=fid,name=name,etag=version,size=len(self.bodies[fid]))

    def list_files(self):
        return list(self.meta.values())

    @contextmanager
    def download(self, fid, tag):
        assert self.meta[fid]["etag"]==tag
        self.reads+=1
        yield io.BytesIO(self.bodies[fid])


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        discovery.init(self.db)
        self.cloud=Cloud()

    def sync(self):
        return discovery.sync(self.db,"P",self.cloud)

    def snapshot(self, files=None, **kwargs):
        return discovery.snapshot(self.db,"P",self.cloud.meta if files is None else files,**kwargs)

    def decide(self,fact,decision):
        return discovery.review(self.db,"P",self.cloud.meta,fact["id"],decision,"lawyer")

    @unittest.skipUnless(shutil.which("pdftotext") and FIXTURES.exists(),"样本 PDF 或 Poppler 不可用")
    def test_real_four_file_flow_and_versioned_access(self):
        for p in sorted(FIXTURES.iterdir()):
            if p.is_file():
                self.cloud.put(p.name[:2],p.read_bytes(),p.name)
        self.assertEqual(self.sync(),4)
        self.assertEqual(self.sync(),0)
        result=self.snapshot()
        self.assertEqual([p["name"] for p in result["products"]],["砚池一号"])
        product=result["products"][0]
        facts=result["facts"]
        self.assertTrue(all(f["productId"]==product["id"] for f in facts))
        by_ref={f["reference"]:f for f in facts if f["reference"]}
        self.assertEqual(len(by_ref),3)
        row=by_ref["ZR-REC-601"]
        self.assertEqual(row["status"],"candidate")
        self.assertEqual({s["fileId"] for s in row["sources"]},{"02","03"})
        self.assertEqual({f["amount"] for f in facts if f["kind"]=="contract"},{"10000000.00"})
        self.assertEqual({f["date"] for f in facts if f["kind"]=="due"},{"2026-11-30"})
        gaps=[f for f in facts if f["kind"]=="gap"]
        self.assertEqual([(f["label"],f["date"]) for f in gaps if f["date"]],[("补交票据","2026-11-30")])
        self.assertFalse(any(f["date"] for f in gaps if "受托支付明细" in f["sources"][0]["quote"]))
        total=lambda k:sum(discovery.Decimal(f["amount"]) for f in facts if f["kind"]==k)
        self.assertEqual((total("expense"),total("income"),total("claim")),(8000000,1200000,400000))
        self.decide(row,"confirmed")
        self.assertEqual(next(f for f in self.snapshot()["facts"] if f["id"]==row["id"])["status"],"confirmed")
        # Rights and metadata are re-supplied from the live cloud at query time.
        hidden=self.snapshot({fid:f for fid,f in self.cloud.meta.items() if fid!="01"})
        self.assertFalse(hidden["products"])
        self.assertFalse(any(f["productId"] for f in hidden["facts"]))
        self.cloud.meta["03"]["etag"]="v2"
        self.assertEqual(self.sync(),1)
        fresh=next(f for f in self.snapshot()["facts"] if f["reference"]=="ZR-REC-601")
        self.assertEqual(fresh["status"],"candidate")
        with self.assertRaises(business.BusinessError):
            self.decide(row,"confirmed")

    def test_product_code_does_not_join_conflicting_names_and_unrelated_cash(self):
        for i in range(2):
            self.cloud.put(str(i),f"产品名称：瑞一期。产品代码：T-{i}。","说明.txt")
        self.cloud.put("2","日期,付款账户,收款账户,金额,流水号,收付口径,币种\n2026-11-28,A1,B2,800,X,实付,CNY","银行流水.csv")
        self.sync()
        result=self.snapshot()
        self.assertEqual(len(result["products"]),2)
        self.assertEqual({p["code"] for p in result["products"]},{"T-0","T-1"})
        row=result["facts"][0]
        self.assertEqual(row["productId"],"")
        with self.assertRaises(business.BusinessError):
            self.decide(row,"confirmed")

    def test_contract_ceiling_stays_distinct_from_target_and_from_other_amounts(self):
        self.cloud.put("draft","产品名称：瑞一期。\n合同约定投资上限为人民币 13,500,000 元。授权金额以分笔申请为准。\n"
                       "投资标的：仓储项目贷款债权。\n合同约定投资 100 万元。合同约定投资不超过 300 万元。","合同摘录.txt")
        self.sync()
        contracts={f["amount"]:f for f in self.snapshot()["facts"] if f["kind"]=="contract"}
        self.assertEqual({amount:f["amountBasis"] for amount,f in contracts.items()},
                         {"13500000.00":"ceiling","1000000.00":"unknown","3000000.00":"ceiling"})
        cap=contracts["13500000.00"]
        self.assertFalse(cap["target"])
        self.decide(cap,"confirmed")
        approved=next(f for f in self.snapshot()["facts"] if f["id"]==cap["id"])
        self.assertEqual((approved["amountBasis"],approved["status"]),("ceiling","confirmed"))
        target=next(f for f in self.snapshot()["facts"] if f["label"]=="约定投向")
        self.assertEqual((target["amount"],target["target"]),("","仓储项目贷款债权"))
        fx={"amount":"1000000.00","currency":"USD","sources":[{"quote":"约定投资以人民币 100 万元为上限。"}]}
        self.assertEqual(discovery._contract_basis(fx),"unknown")
        self.assertEqual(discovery._contract_basis({**fx,"currency":"CNY"}),"ceiling")

    def test_contradictory_receipts_can_be_disambiguated_without_double_count(self):
        self.cloud.put("0","产品名称：瑞一期。项目账户：A1。","合同.txt")
        header="日期,付款账户,收款账户,金额,流水号,收付口径,币种"
        self.cloud.put("1",header+"\n2026-11-28,A1,B2,100,R-1,实付,CNY\n2026-11-28,A1,B2,90,R-1,实付,CNY","银行流水.csv")
        self.sync()
        facts=self.snapshot()["facts"]
        self.assertEqual([f["status"] for f in facts],["conflict","conflict"])
        with self.assertRaises(business.BusinessError):
            self.decide(facts[0],"confirmed")
        self.decide(facts[1],"rejected")
        self.decide(facts[0],"confirmed")
        self.assertEqual([f["status"] for f in self.snapshot()["facts"]],["confirmed","rejected"])

    def test_receiving_bank_receipt_is_an_expense_from_products_paying_account(self):
        self.cloud.put("c","产品名称：砚池一号。项目账户：YT-A。","合同.txt")
        self.cloud.put("r","交易日期：2026-11-03。流水号：PAY-1。\n付款账户：YT-A。收款账户：JL-B。\n实际到账：人民币 100 万元。","对方收款回单.txt")
        self.sync()
        row=next(f for f in self.snapshot()["facts"] if f["reference"]=="PAY-1")
        self.assertEqual((row["kind"],row["subject"],row["target"]),("expense","YT-A","JL-B"))

    def test_manual_assignment_rejoins_matching_reference_and_expires_with_version(self):
        self.cloud.put("p","产品名称：翠雁一号。","合同.txt")
        header="日期,付款账户,收款账户,金额,流水号,收付口径,币种,产品名称"
        line="2026-11-28,B2,A1,100,REC-1,实收,CNY,"
        self.cloud.put("1",header+"\n"+line+"翠雁一号","登记明细.csv")
        self.cloud.put("2",header+"\n"+line,"银行明细.csv")
        self.sync()
        snap=self.snapshot()
        pid=snap["products"][0]["id"]
        self.assertEqual(len(snap["facts"]),2)
        unmatched=next(x for x in snap["facts"] if not x["productId"])
        discovery.assign_product(self.db,"P",self.cloud.meta,unmatched["id"],pid,"经办人核对补交回执","lawyer")
        joined=self.snapshot()["facts"]
        self.assertEqual(len(joined),1)
        self.assertEqual((joined[0]["productId"],len(joined[0]["sources"])),(pid,2))
        self.assertEqual(joined[0]["attributionNotes"][0]["actor"],"lawyer")
        self.decide(joined[0],"confirmed")
        self.cloud.meta["2"]["etag"]="v2"
        self.sync()
        changed=self.snapshot()
        self.assertEqual(changed["unassigned"],1)
        self.assertFalse(any(f["status"]=="confirmed" for f in changed["facts"]))

    def test_public_document_full_contract_name_and_anchored_supplemental_file(self):
        self.cloud.put("0","《中融-鑫瑞1号结构化集合资金信托计划之优先级资金信托合同》\n未附受托支付明细，下游用途待核。","产品合同.txt")
        self.sync()
        before=next(f for f in self.snapshot()["facts"] if f["kind"]=="gap")["id"]
        self.cloud.put("1","中融-鑫瑞1号结构化集合资金信托计划受托支付明细\n实际到账：人民币 900 元。","受托支付明细.txt")
        self.cloud.put("2","其他计划受托支付明细\n实际到账：人民币 10 元。","不相关补件.txt")
        self.cloud.put("3","产品名称：中融-鑫瑞1号结构化集合资金信托计划。\n请提供受托支付明细\n拟投人民币 10 万元。","催补清单.txt")
        self.sync()
        snapshot=self.snapshot()
        self.assertEqual(snapshot["products"][0]["name"],"中融-鑫瑞1号结构化集合资金信托计划")
        gap=next(f for f in snapshot["facts"] if f["kind"]=="gap")
        self.assertEqual([s["fileId"] for s in gap["supplementSources"]],["1"])
        self.assertEqual(gap["id"],before)

    def test_model_supplement_requires_live_matching_grant_and_version(self):
        self.cloud.put("0","拟投金额以最终签署版为准。","说明.txt")
        self.sync()
        anchored=dict(name="拟投金额",issuer="",code="",term="",location="第 1 行",quote="拟投金额以最终签署版为准。")
        discovery.set_enrichment(self.db,"P","0","v1","model",{ "products":[anchored] })
        self.assertFalse(self.snapshot()["products"])
        self.assertEqual(self.snapshot(allowed_models={("0","v1","model")})["products"][0]["name"],"拟投金额")
        self.cloud.meta["0"]["etag"]="v2"
        self.assertFalse(self.snapshot(allowed_models={("0","v1","model")})["products"])

    def test_company_asset_does_not_become_a_trust_holding(self):
        self.cloud.put("1","资产名称：大厦。资产类别：公司固有资产。\n评估价值：人民币 800 万元。\n起拍价：人民币 650 万元。\n尚未确认成交价。","资产评估报告.txt")
        self.sync()
        facts=self.snapshot()["facts"]
        self.assertEqual({f["label"] for f in facts},{"评估值","起拍价"})
        self.assertTrue(all(f["ownership"]=="公司固有" and not f["productId"] for f in facts))
        self.decide(facts[0],"confirmed")

    def test_parser_revision_rescans_existing_etags_and_keeps_supported_confirmation(self):
        self.cloud.put("0","产品名称：砚池一号。\n合同约定拟投资人民币 1000 万元。","合同.txt")
        with patch.object(discovery,"FORMAT",1):
            self.sync()
            f=next(f for f in self.snapshot()["facts"] if f["kind"]=="contract")
            self.decide(f,"confirmed")
        self.assertFalse(self.snapshot()["facts"])
        self.assertEqual(self.sync(),1)
        item=next(x for x in self.snapshot()["facts"] if x["kind"]=="contract")
        self.assertEqual((item["id"],item["status"]),(f["id"],"confirmed"))
        self.assertEqual(self.sync(),0)

    def test_dated_appraisal_is_not_a_sale_and_pending_ownership_is_not_confirmed(self):
        self.cloud.put("0","资产名称：厂房。\n是否属于公司固有资产尚待核实。\n评估基准日：二〇二六年十一月三十日。\n评估值 800 万元，起拍价 600 万元。\n已发布本次拍卖公告。\n预计 12 月成交，尚未确认成交价。","资产公告.txt")
        self.cloud.put("1","产品名称：华平码头集合资金信托计划。\n受托机构名称：远川信托有限责任公司。\n合同约定拟投资人民币 500 万元。","信托合同.txt")
        self.sync()
        result=self.snapshot()
        p=result["products"][0]
        self.assertEqual(p["issuer"],"远川信托有限责任公司")
        self.assertTrue(any(f["label"]=="受托管理" and f["target"]==p["issuer"] for f in result["facts"]))
        assets=[f for f in result["facts"] if f["kind"] in ("valuation","disposal")]
        self.assertTrue(all(not f["ownership"] and not f["productId"] for f in assets))
        self.assertEqual({f["label"] for f in assets},{"评估值","起拍价","公告拍卖"})
        valuation=next(f for f in assets if f["kind"]=="valuation")
        self.assertEqual(valuation["date"],"2026-11-30")
        self.assertTrue(any("基准日" in s["quote"] for s in valuation["attributionSources"]))
        with self.assertRaises(business.BusinessError):
            self.decide(valuation,"confirmed")


if __name__=="__main__":
    unittest.main()
