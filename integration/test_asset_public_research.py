import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import asset_public_research as public


PRODUCT = "中融-鑫瑞1号结构化集合资金信托计划"
SUBJECT = "华创国信集团有限公司"
ROW = {"adjunctUrl": "finalpage/2022-04-02/1212810638.PDF",
       "secName": "德展健康", "announcementTitle": "受益权<em>转让</em>"}
PAGE = "中融－鑫瑞１号结构化集合资金\n信托计划的受让方为华创国信集团有限公司。第三期尚未到账。"


class PublicResearchTests(unittest.TestCase):
    def test_original_and_bounded_next_hop(self):
        seen = []
        def fetch(url, limit):
            if url.startswith(public.SEARCH_URL):
                words = parse_qs(urlsplit(url).query)["searchkey"][0]
                seen.append(words)
                rows = [dict(ROW, adjunctUrl="https://third.example/1.PDF"), ROW]
                return json.dumps({"totalAnnouncement": 2, "announcements": rows}).encode()
            self.assertEqual(url, public.DOCUMENT_HOST + ROW["adjunctUrl"])
            return b"%PDF-test"
        with patch.object(public, "_fetch", fetch), patch.object(public, "_pages", return_value={3: PAGE}):
            result = public.research(PRODUCT, allowed_terms=[PRODUCT, SUBJECT])
        self.assertEqual(seen, [PRODUCT, PRODUCT + " " + SUBJECT])
        self.assertEqual(len(result["sources"]), 1)
        item = result["sources"][0]
        self.assertEqual((item["page"], item["publisher"], item["publishedAt"], item["title"]),
                         (3, "德展健康", "2022-04-02", "受益权转让"))
        self.assertIn("尚未到账", item["quote"])
        self.assertEqual((item["status"], len(item["sha256"])), ("待核", 64))
        self.assertEqual(result["nextTerms"][0]["sourceId"], item["id"])

    def test_revocation_before_fetch_and_after_read(self):
        with patch.object(public, "_fetch") as network:
            with self.assertRaises(ValueError):
                public.research(PRODUCT, allowed_terms=[SUBJECT])
            with self.assertRaises(PermissionError):
                public.research(PRODUCT, allowed_terms=[PRODUCT], authorize=lambda term: False)
            network.assert_not_called()
        with patch.object(public, "_metadata", return_value=([ROW], False)), \
                patch.object(public, "_fetch", return_value=b"%PDF-bytes"), \
                patch.object(public, "_pages", return_value={1: PAGE}):
            calls = iter([True, True, False])
            with self.assertRaises(PermissionError):
                public.research(PRODUCT, allowed_terms=[PRODUCT], authorize=lambda term: next(calls))

    def test_similar_result_title_is_insufficient(self):
        with patch.object(public, "_metadata", return_value=([ROW], True)), \
                patch.object(public, "_fetch", return_value=b"%PDF-bytes"), \
                patch.object(public, "_pages", return_value={1: PAGE.replace("１号", "２号")}):
            result = public.research(PRODUCT, allowed_terms=[PRODUCT])
        self.assertEqual(result["sources"], [])
        self.assertFalse(result["complete"])
        self.assertFalse(result["retryable"])

    def test_no_followup_without_public_approval(self):
        with patch.object(public, "_metadata", return_value=([ROW], False)) as search, \
                patch.object(public, "_fetch", return_value=b"%PDF-bytes"), \
                patch.object(public, "_pages", return_value={1: PAGE}):
            result = public.research(PRODUCT, allowed_terms=[PRODUCT])
        search.assert_called_once_with((PRODUCT,), None)
        self.assertEqual(result["nextTerms"][0]["name"], SUBJECT)

    def test_failure_is_not_no_results(self):
        with patch.object(public, "_fetch", return_value=b"<html>login</html>"):
            with self.assertRaises(public.ResearchUnavailable):
                public.research(PRODUCT, allowed_terms=[PRODUCT])
        with patch.object(public, "_metadata", return_value=([ROW], False)), \
                patch.object(public, "_fetch", return_value=b"blocked response"):
            result = public.research(PRODUCT, allowed_terms=[PRODUCT])
        self.assertTrue(result["retryable"])
        self.assertFalse(result["complete"])

    def test_recent_disclosures_use_dated_window_and_newest_first(self):
        with patch.object(public, "_fetch", return_value=b'{"totalAnnouncement":0,"announcements":[]}') as fetch:
            result = public.research(PRODUCT, allowed_terms=[PRODUCT], since="2025-04-02")
        self.assertEqual(result["sources"], [])
        params=parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual((params["sdate"],params["sortName"],params["sortType"]),(["2025-04-02"],["pubdate"],["desc"]))

    def test_corresponding_passage_precedes_title_only_as_evidence(self):
        pages = {1: PRODUCT+"公告", 2: PRODUCT+"之优先级资金信托合同。认购资金总额：人民币2000万元。"}
        facts=public._findings(pages,(PRODUCT,))
        self.assertEqual((facts[0]["kind"], facts[0]["page"]),("认购披露",2))
        self.assertIn("认购资金总额",facts[0]["quote"])


if __name__ == "__main__":
    unittest.main()
