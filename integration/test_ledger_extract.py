import unittest
from unittest.mock import patch

import ledger_extract as ledger
from analysis import AnalysisError


def candidate(kind, loc, quote, fields=None, title=None):
    return {"type":kind, "location":loc, "quote":quote, "title":title or quote,
            "fields":[{"field":k,"raw":v} for k,v in (fields or {}).items()]}


class LedgerTests(unittest.TestCase):
    def run_sample(self, rows, lines=None, overflow=False):
        body = "\n".join(lines or [r["quote"] for r in rows])
        with patch.object(ledger,"structured_response",return_value={"records":rows,"overflow":overflow}):
            return ledger.extract_ledger_drafts("合成记录.txt",body.encode())

    def test_bank_aliases_recover_distinct_receipts_despite_identical_amounts(self):
        headers=["交易日期","付款账户","收款账户","交易金额","交易流水号","收付方向","币种","产品名称","摘要"]
        body=[["2026-09-25","TENANT","TRUST","96850","BR-0925-01","实收","CNY","甲信托计划","九月租金"],
              ["2026-10-26","TENANT","TRUST","96850","BR-1026-01","实收","CNY","甲信托计划","十月租金"],
              ["2026-11-26","TENANT","TRUST","96850","BR-1126-01","实收","CNY","甲信托计划","尚未到账"]]
        segments={f"明细 · 第 {i} 行":" | ".join(values) for i,values in enumerate([headers]+body,1)}
        table=[(f"明细!A{i}",row) for i,row in enumerate(body,2)]
        rows=[]
        with patch("reconciliation._table",return_value=(["明细"],headers,table)):
            ledger._fill_bank_columns(rows,segments,"交易明细.xlsx",b"")
        self.assertEqual([(r["entry"]["transferRef"],r["entry"]["amount"],r["entry"]["cashDirection"]) for r in rows],
                         [("BR-0925-01","96850.00","income"),("BR-1026-01","96850.00","income")])
        self.assertEqual(rows[1]["fieldEvidence"]["amount"]["location"],"明细 · 第 3 行")

    def test_nine_categories_and_field_citations(self):
        samples = [
            ("asset", "合成设备的账面金额为1.25万元。", {"amount":"1.25万元"}),
            ("valuation", "机器评估价值为2亿元，本次起拍价50万元。", {"amount":"2亿元","auctionAmount":"50万元"}),
            ("flow", "2026年1月3日，甲工厂向乙工厂转账1,234.56元。", {"fromParty":"甲工厂","toParty":"乙工厂","date":"2026年1月3日","amount":"1,234.56元"}),
            ("action", "承办律师须于2026年12月3日前提交合成保全申请。", {"dueDate":"2026年12月3日"}),
            ("event","管理人于2026-12-04发布合成会议公告。",{"date":"2026-12-04"}),
            ("claim","债权人：甲工厂，债务人：乙工厂，申报金额42万元。",{"fromParty":"甲工厂","toParty":"乙工厂","amount":"42万元"}),
            ("opinion","律师意见：权利性质尚需核对原件。",{}),
            ("review","复核差异涉及人民币125元。",{"amount":"人民币125元"}),
            ("followup","经办人：测试张，须于2026年12月1日前补交合成资料。",{"assignee":"测试张","dueDate":"2026年12月1日"}),
        ]
        res=self.run_sample([candidate(k,f"第 {i} 行",q,f) for i,(k,q,f) in enumerate(samples,1)])
        self.assertEqual(len(res["drafts"]),9)
        self.assertEqual(len(res["tasks"]),2)
        self.assertEqual(len(res["findings"]),7)
        self.assertFalse(res["warnings"])
        for i,(row, (kind,q,fields)) in enumerate(zip(res["drafts"],samples),1):
            self.assertEqual(row["entry"]["type"],kind)
            self.assertFalse(row["entry"]["clientVisible"])
            self.assertEqual(row["entry"]["status"],"AI待核")
            for f in fields:
                self.assertIn(fields[f],row["fieldEvidence"][f]["quote"])
                self.assertEqual(row["fieldEvidence"][f]["location"],f"第 {i} 行")
        self.assertEqual(res["drafts"][0]["entry"]["amount"],"12500.00")
        self.assertEqual(res["drafts"][1]["entry"]["auctionAmount"],"500000.00")
        self.assertEqual(res["drafts"][2]["entry"]["amount"],"1234.56")
        self.assertEqual(res["drafts"][3]["entry"]["dueDate"],"2026-12-03")

    def test_extra_model_rows_keep_verified_records_and_mark_partial_coverage(self):
        records = [candidate("event",f"第 {i} 行",f"第{i}次会议已召开。") for i in range(1,19)]
        result = self.run_sample(records)
        self.assertEqual(len(result["drafts"]), ledger.LIMIT)
        self.assertTrue(any("上限" in w for w in result["warnings"]))

    def test_recurring_payment_clause_is_a_followup_and_not_a_transfer(self):
        text = "定期提供费用明细，依约支付无争议款项。"
        result = self.run_sample([candidate("flow","第 1 行",text)])
        self.assertEqual(result["drafts"][0]["entry"]["type"], "followup")
        self.assertEqual(result["tasks"][0]["quote"], text)
        self.assertFalse(ledger.periodic_payment_obligation("flow", "甲公司已按约支付款项。"))

    def test_clipped_negation_and_hallucinated_title(self):
        original="尚不能确认甲工厂已支付人民币120元。"
        r=candidate("flow","第1行","甲工厂已支付人民币120元。",{"date":"2026-01-01","amount":"人民币120元"},title="已实际回款")
        res=self.run_sample([r],[original])
        entry=res["drafts"][0]["entry"]
        self.assertEqual(entry["title"],original)
        self.assertEqual(entry["notes"],original)
        self.assertEqual(entry["date"],"")
        self.assertEqual(entry["status"],"AI待核")
        self.assertTrue(res["warnings"])

    def test_unsupported_currency_amount_context_partial_tokens(self):
        values=[
            ("flow","甲向乙支付12美元。","12美元"),

            ("flow","甲向乙支付约12万元。","12万元"),
            ("flow","甲向乙支付金额每平方米120元。","120元"),
            ("flow","拟付款的合同金额为120元。","120元"),
            ("asset","处置价格在10万元至50万元之间。","50万元"),
            ("valuation","本次起拍价50万元。","50万元"),
        ]
        for kind,quote,raw in values:
            with self.subTest(quote=quote):
                row=self.run_sample([candidate(kind,"第 1 行",quote,{"amount":raw})])["drafts"][0]
                self.assertEqual(row["entry"]["amount"],"")
                self.assertNotIn("amount",row["fieldEvidence"])

    def test_invalid_model_substring_recovers_only_full_unambiguous_source_value(self):
        q = "甲向乙支付311元。"
        self.assertEqual(ledger._money("11元",q,"flow","amount"),"")
        row = self.run_sample([candidate("flow","第 1 行",q,{"amount":"11元"})])["drafts"][0]
        self.assertEqual(row["entry"]["amount"],"311.00")

    def test_wrong_dates_and_parties_do_not_populate(self):
        quote="甲公司向乙公司付款，须于2026年2月30日前完成核对。"
        row=self.run_sample([candidate("flow","第 1 行",quote,{
            "date":"2026年2月30日","dueDate":"2026年2月30日","assignee":"乙公司","fromParty":"乙公司","toParty":"甲公司"})])["drafts"][0]
        self.assertTrue(all(row["entry"][f]=="" for f in ("date","dueDate","fromParty","toParty","assignee")))

    def test_partial_party_name_and_duplicate_numeric_token_left_empty(self):
        line="付款方：测试甲公司向测试乙公司支付100元，已另支付100元。"
        requested={"fromParty":"测试甲","toParty":"测试乙","amount":"100元"}
        res=self.run_sample([candidate("flow","第 1 行",line,requested)])
        self.assertTrue(all(not res["drafts"][0]["entry"][k] for k in requested))

    def test_wrong_type_or_missing_evidence_rejected(self):
        for bad in [candidate("opinion","第 1 行","今日晴。"),candidate("flow","第 2 行","已经付款。"),
                    candidate("flow","第 1 行","已支付十万元。")]:
            with self.subTest(bad=bad),self.assertRaises(AnalysisError):
                self.run_sample([bad],["今日晴。"])

    def test_empty_document_does_not_call_model(self):
        with patch.object(ledger,"structured_response",side_effect=AssertionError):
            for name,body,status in [("sample.gif",b"sample",415),("sample.png",b"bad",422),("sample.txt",b" "*10,422),
                                     ("sample.txt",b"x"*61000,413)]:
                with self.subTest(name=name),self.assertRaises(AnalysisError) as err:
                    ledger.extract_ledger_drafts(name,body)
                self.assertEqual(err.exception.status,status)
            with patch("analysis._pdf",return_value=iter([("第 1 页","")])):
                with self.assertRaisesRegex(AnalysisError,"OCR"):
                    ledger.extract_ledger_drafts("scan.pdf",b"%PDF-demo")

    def test_function_examples_do_not_become_ledger_records(self):
        excerpt="示例：点击按钮，页面展示本次评估价值100万元。"
        record=candidate("valuation","第 1 行",excerpt,{"amount":"100万元"})
        out=self.run_sample([record])
        self.assertEqual(out["drafts"],[])
        self.assertTrue(any("示例" in w for w in out["warnings"]))

    def test_secrets_in_any_chunk_block_all_model_calls_and_demo_disclaimer(self):
        with patch.object(ledger,"structured_response",side_effect=AssertionError):
            for secret in ("api_key: fake-test-value", "-----BEGIN PRIVATE KEY-----", "password = a-made-up-secret", "这是sk-proj-" + "X"*32):
                with self.subTest(secret=secret), self.assertRaisesRegex(AnalysisError,"凭据") as caught:
                    ledger.extract_ledger_drafts("项目.md",(("日程信息。"*4000)+"\n"+secret).encode())
                self.assertNotIn(secret,str(caught.exception))
            doc="本文件中所列数据均为虚构案例。\n管理人于2026年5月1日发布会议公告。"
            res=ledger.extract_ledger_drafts("研究.md",doc.encode())
            self.assertEqual(res["drafts"],[])
            self.assertEqual(res["method"],"local:source-check")

    def complete(self, text, entity="星澜供应", name="演练.docx", training=True, model_rows=()):
        with patch.object(ledger,"structured_response",return_value={"records":list(model_rows),"overflow":False}):
            return ledger.extract_ledger_drafts(name.replace(".docx",".txt"),text.encode(),
                                                training=training,accounting_entity=entity)["drafts"]

    def test_missing_field_recovered_and_balance_attached_with_its_own_evidence(self):
        lines = ["虚构演练资料｜仅供平台测试","负责人林禾须于2026年11月30日前补交购买发票。",
                 "债权人星澜供应已申报货款本金480,000元。",
                 "按原申报本金480,000元扣减该笔回款，得出待核余额400,000元。"]
        text = "\n".join(lines)
        rows = self.complete(text,model_rows=[candidate("followup","第 2 行",lines[1])])
        self.assertEqual(len(rows),2)
        task,claim = rows
        self.assertEqual((task["entry"]["dueDate"],task["entry"]["assignee"]),("2026-11-30","林禾"))
        self.assertEqual((claim["entry"]["amount"],claim["entry"]["outstandingAmount"]),("480000.00","400000.00"))
        self.assertEqual(claim["fieldEvidence"]["outstandingAmount"], {"location":"第 4 行","quote":lines[3]})
        self.assertFalse(self.complete(text,training=False))

    def test_true_flows_only_and_separate_receipt_line_and_entity(self):
        lines = ["2026年11月23日，星澜工贸向星澜供应支付80000元货款。",
                 "收款方已核对该笔款项到账，收款记录编号为 TX-RC-1123。"]
        row = self.complete("\n".join(lines),name="回款到账核对单.txt")[0]
        self.assertEqual((row["entry"]["cashDirection"],row["entry"]["transferRef"]),("income","TX-RC-1123"))
        self.assertEqual(row["fieldEvidence"]["settlement"]["location"],"第 2 行")
        for text,entity,name in [(lines[0],"星澜供应","合同.txt"),
                                 ("计划于2026年11月23日，星澜工贸向星澜供应支付80000元货款。","星澜供应","合同.txt"),
                                 ("星澜工贸向星澜供应实付80000元。","其他项目","账单.txt"),
                                 ("星澜工贸向星澜供应实付80000元。","澜工贸","账单.txt")]:
            with self.subTest(text=text,entity=entity):
                rows=self.complete(text,entity,name,model_rows=[candidate("flow","第 1 行",text,{"amount":"80000元"})])
                self.assertTrue(all(not r["entry"]["cashDirection"] for r in rows))

    def test_same_amount_distinct_vouchers_cited_copy_and_ref_guard(self):
        text = ("付款凭证号 TAX-FK-11-A，2026年11月24日，星澜供应向星澜仓储实付3,200元。\n"
                "付款凭证号 TAX-FK-11-B，2026年11月24日，星澜供应向星澜仓储实付3,200元。\n"
                "收款凭证号 TAX-RC-11-C，2026年11月25日，星澜供应收到青宁公司保证金12,000元。")
        rows = self.complete(text)
        self.assertEqual([(r["entry"]["cashDirection"],r["entry"]["amount"],r["entry"]["transferRef"]) for r in rows],[
            ("expense","3200.00","TAX-FK-11-A"),("expense","3200.00","TAX-FK-11-B"),("income","12000.00","TAX-RC-11-C")])
        self.assertEqual([r["entry"]["toParty"] for r in rows],["星澜仓储","星澜仓储","星澜供应"])
        cited = self.complete("收款记录 TAX-RC-11-C 记载的12,000元对应2026年11月25日到账款项。")[0]
        self.assertEqual((cited["entry"]["amount"],cited["entry"]["transferRef"],cited["entry"]["cashDirection"]),
                         ("12000.00","TAX-RC-11-C",""))
        self.assertFalse(ledger._references("合同编号 TAX-11-A。收款记录 2026年11月。付款记录 2026-11-25。"))

    def test_same_principal_for_separate_claims_does_not_merge_balances(self):
        rows=self.complete("甲债权人申报本金1万元。\n乙债权人申报本金1万元。\n按原申报本金1万元扣减回款，得出待核余额8000元。")
        self.assertEqual([r["entry"]["outstandingAmount"] for r in rows if r["entry"]["amount"]],["",""])
        self.assertEqual([r["entry"]["outstandingAmount"] for r in rows if not r["entry"]["amount"]],["8000.00"])

    def test_single_asset_valuation_combines_two_independently_located_prices(self):
        lines = ["估值对象：折弯机 ST-07","2026年11月18日，折弯机 ST-07 的评估参考价为300000元。",
                 "就同一台设备，建议本次起拍价为240000元。"]
        for bid in (lines[2],"建议本次起拍价为240000元。","折弯机 ST-07 的起拍价为240000元。"):
            with self.subTest(bid=bid):
                rows=self.complete("\n".join([*lines[:2],bid]))
                values=[r for r in rows if r["entry"]["type"]=="valuation"]
                self.assertEqual(len(values),1)
                r=values[0]
                self.assertEqual((r["entry"]["amount"],r["entry"]["auctionAmount"],r["entry"]["date"]),
                                 ("300000.00","240000.00","2026-11-18"))
                self.assertEqual(r["fieldEvidence"]["amount"]["location"],"第 2 行")
                self.assertEqual(r["fieldEvidence"]["auctionAmount"],{"quote":bid,"location":"第 3 行"})

    def test_valuation_does_not_combine_other_assets_dates_or_bases(self):
        cases = [
            ["设备甲评估价300000元。","设备乙起拍价240000元。"],
            ["设备甲评估价300000元，设备乙起拍价240000元。"],
            ["评估对象：设备甲、设备乙","设备甲的评估价300000元。","就同一台设备，建议本次起拍价240000元。"],
            ["2026年1月1日，设备甲的评估价300000元。","2026年5月1日，同一台设备起拍价240000元。"],
            ["设备甲的不含税评估价300000元。","就同一台设备，含税起拍价240000元。"],
            ["评估对象：设备甲","设备甲评估价300000元。","设备乙的起拍价240000元。"],
            ["设备甲评估价300000元。","设备乙评估价400000元。","就同一台设备，起拍价240000元。"],
        ]
        for lines in cases:
            with self.subTest(lines=lines):
                rows=self.complete("\n".join(lines))
                self.assertGreaterEqual(len(rows),2)
                self.assertFalse(any(r["entry"]["amount"] and r["entry"]["auctionAmount"] for r in rows))

    def test_numeric_fullwidth_masked_and_document_reference_boundaries(self):
        self.assertEqual(ledger._references("电子银行回单编号：２０２６１１２３８８０００３５６。"),{"2026112388000356"})
        self.assertEqual(ledger._references("网上银行交易流水号：ｘｔ－１１４４８。"),{"XT-11448"})
        for token in ("合同编号：2026112388000356", "回单号：20261123", "银行流水号：1234567890****99",
                      "流水号：1234567890XXXX321", "凭证册编号：AX-1101","银行流水号：" + "9"*150):
            self.assertFalse(ledger._references(token),token)

    def test_long_text_full_coverage_tail_and_overflow(self):
        lines=["背景材料。"*65 for _ in range(95)]+["经办人：合成乙，待补交附件。"]
        calls=[]
        def parse(batch,*args):
            calls.extend(batch.values())
            rows=[candidate("followup",loc,q) for loc,q in batch.items() if "待补" in q]
            return {"records":rows,"overflow":bool(rows)}
        with patch.object(ledger,"structured_response",side_effect=parse):
            res=ledger.extract_ledger_drafts("合成长文.md","\n".join(lines).encode())
        self.assertCountEqual(calls,lines)
        self.assertEqual(res["drafts"][0]["location"],"第 96 行")
        self.assertTrue(any("上限" in w for w in res["warnings"]))

    def test_no_business_material_or_incomplete_model(self):
        res=self.run_sample([],["无业务内容。"])
        self.assertEqual(res["drafts"],[])
        self.assertEqual(res["tasks"],[])
        with patch.object(ledger,"structured_response",return_value={"records":[]}):
            with self.assertRaisesRegex(AnalysisError,"格式"):
                ledger.extract_ledger_drafts("示例.txt",b"test")


if __name__=="__main__":
    unittest.main()
