"""Synthetic court material only. Exercise the normal upload parser, no database."""
import unittest
from fee_evidence import ORDER, TICKET, attach_evidence, is_excerpt, parse_evidence


CASE = "ABCDEF1234567890"
PLEA = ("民事起诉状（摘录）原告：客户A01。暂合计15,123.45元。"
        "《中融-示例11号集合资金信托计划之信托合同》合同编号：〔已遮蔽〕-E-12345678。"
        "合同约定原告出资人民币15,000元认购。")
NOTICE = "诉讼费预缴通知单（摘录）案号代号：" + CASE + "。"
RECEIPT = ("非税电子票据（摘录）交款人：客户A01。开票日期：2024-08-13。案号代号：" + CASE +
           "。交费日期：20240811。标的金额：15,123.45元。诉讼费（金额小写）123.45元。")
RULING = "民事裁定书（摘录）案号代号：" + CASE + "。"
PREPAID = "案件申请费50元，客户A01已预交。"


class CourtEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(owner="客户A01", number="示例11号-E-12345678", principal="15000",
                        product="示例11号", fee="1.00", subtotal="17000.00", conflicts=[])
        self.plea = dict(parse_evidence({1:[PLEA]}), file="complaint")
        pages = {5:[NOTICE], 6:["中融信托 / 脱敏文字副本 第 6/6 页", RECEIPT[:12], RECEIPT[12:]]}
        self.ticket = dict(parse_evidence(pages), file="receipt")
        self.order = dict(parse_evidence({1:[RULING], 3:[PREPAID]}), file="court")

    def test_preserves_source_pages_and_does_not_post(self):
        row = self.row.copy()
        attach_evidence(row, [self.order, self.plea, self.ticket])
        sources = row.pop("feeSources")
        self.assertEqual(row, self.row)
        self.assertEqual(len(sources), 2)
        by_kind = {d["kind"]: d for d in sources}
        self.assertEqual(by_kind[ORDER], dict(kind=ORDER, value="50.00", page=3, file="court",
                         caseCode=CASE, bridgeFile="complaint", bridgePage=1,
                         ticketFile="receipt", ticketPage=6))
        self.assertEqual(by_kind[TICKET]["value"], "123.45")
        self.assertEqual(by_kind[TICKET]["page"], 6)

    def test_removed_bridge_file_retracts_candidates(self):
        row = self.row.copy()
        attach_evidence(row, [self.order, self.plea, self.ticket])
        self.assertIn("feeSources", row)
        attach_evidence(row, [self.order, self.ticket])
        self.assertEqual(row, self.row)

    def test_full_contract_tag_cannot_be_overridden_by_tail_or_amount(self):
        tagged = PLEA + "合同核验码：KABCDEFABCDEF0123"
        tagged_row = dict(self.row, contractTag="KABCDEFABCDEF0123")
        tagged_plea = dict(parse_evidence({1:[tagged]}), file="covered")
        for row, plea in [(tagged_row, self.plea), (self.row, tagged_plea),
                          (dict(tagged_row, contractTag="K0000000000000000"), tagged_plea)]:
            attach_evidence(row, [plea, self.ticket])
            self.assertNotIn("feeSources", row)
        attach_evidence(tagged_row, [tagged_plea, self.ticket])
        self.assertEqual(len(tagged_row["feeSources"]), 1)
        for broken in [tagged+"Z", tagged+"合同核验码：K0000000000000000", tagged[:-1]]:
            self.assertFalse(parse_evidence({1:[broken]}))

    def test_document_cannot_be_accepted_on_amount_alone(self):
        for updates in [dict(owner=None, ownerCandidate="客户A01"), dict(owner="客户B"),
                        dict(product="示例1号"), dict(number="示例11号-E-12345679"),
                        dict(principal="15000.01"), dict(conflicts=["客户冲突"])]:
            row = dict(self.row, **updates)
            attach_evidence(row, [self.plea, self.ticket, self.order])
            self.assertNotIn("feeSources", row)
        for docs in [[self.plea, self.order], [self.ticket, self.order],
                     [self.plea, dict(self.ticket, target="15123.46")],
                     [self.plea, dict(self.ticket, owner="客户B")]]:
            attach_evidence(self.row, docs)
            self.assertNotIn("feeSources", self.row)

    def test_ambiguous_joins_and_inconsistent_values(self):
        for conflict in [dict(self.plea, number="示例11号-E-10000000"),
                         dict(self.ticket, caseCode="0123456789ABCDEF"),
                         dict(self.ticket, value="123.46"), dict(self.order, owner="客户B")]:
            attach_evidence(self.row, [self.plea, self.ticket, self.order, dict(conflict, file="other")])
            self.assertNotIn("feeSources", self.row)

    def test_duplicate_notice_and_documents_never_inflate_amount(self):
        rows = [self.plea, self.ticket, self.order]
        for docs in [rows, list(reversed(rows))]:
            attach_evidence(self.row, docs + [dict(d, file="z"+d["file"]) for d in docs])
            self.assertEqual({d["file"] for d in self.row["feeSources"]}, {"receipt","court"})
            self.assertEqual(len(self.row["feeSources"]), 2)
        self.assertFalse(parse_evidence({1:[NOTICE]}))

    def test_wrong_case_and_nonpayment_do_not_attach(self):
        other = "0123456789ABCDEF"
        attach_evidence(self.row, [self.ticket, self.plea, dict(self.order, caseCode=other)])
        self.assertEqual([d["kind"] for d in self.row["feeSources"]], [TICKET])
        self.assertFalse(parse_evidence({1:[NOTICE.replace(CASE, other)], 2:[RECEIPT]}))
        for suffix in ("尚未预交", "应预交", "拟预交", "已预交后退费"):
            self.assertFalse(parse_evidence({1:[RULING], 2:[PREPAID.replace("已预交", suffix)]}))

    def test_unusable_or_countermanded_excerpt(self):
        for text in (PLEA.replace("客户A01","张某"), PLEA+"合同编号：〔已遮蔽〕-E-09876543。",
                     RECEIPT.replace("123.45元。","123.456元。"),
                     RECEIPT.replace("20240811","20240911"),
                     RECEIPT.replace("20240811","20240230"),
                     RECEIPT+"已退费", RECEIPT+"作废", RECEIPT.replace("交款人","收款人"),
                     RECEIPT.replace(CASE,"ABC"), RECEIPT + PLEA):
            self.assertTrue(is_excerpt({1:[text]}))
            self.assertFalse(parse_evidence({1:[text]}))

    def test_page_boundaries_preserved(self):
        self.assertTrue(is_excerpt({1:["第1页 非费用内容已省略"], 2:["非税电","子票据（摘录）"]}))
        self.assertFalse(is_excerpt({1:["民事起诉状"]}))
        self.assertFalse(parse_evidence({1:[RECEIPT[:25]],2:[RECEIPT[25:]]}))
        self.assertFalse(parse_evidence({1:[PREPAID], 2:[RULING]}))

    def test_normal_parser_does_not_count_pleading_as_a_second_contract(self):
        from origins import parse, ledger
        tag = "KABCDEFABCDEF0123"
        contract = dict(self.row, kind="合同", contractTag=tag, file="contract")
        case_files = [
            [("第1页", PLEA + "合同核验码：" + tag)],
            [("第5页", NOTICE), ("第6页", RECEIPT)],
            [("第1页", RULING), ("第3页", PREPAID)],
        ]
        docs = [dict(parse(f), file=str(i)) for i, f in enumerate(case_files)]
        self.assertFalse(parse([("第1页", PLEA + "作废")]))
        self.assertEqual(ledger(docs)["rows"], [])
        rows = ledger([contract, *docs])["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]["feeSources"]), 2)
        self.assertEqual(rows[0]["principal"], "15000")
        self.assertEqual(rows[0]["fee"], "1.00")


if __name__ == "__main__":
    unittest.main()
