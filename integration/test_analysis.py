import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest import mock
from urllib.error import HTTPError
from zipfile import ZIP_DEFLATED, ZipFile

import analysis as a


def office(files):
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as archive:
        for path, data in files.items():
            archive.writestr(path, data)
    return buf.getvalue()


def docx(text):
    return office({"word/document.xml": f'<w:document xmlns:w="urn:w"><w:body>{text}</w:body></w:document>'})


class AnalysisTests(unittest.TestCase):
    @mock.patch.object(a, "KEY_FILE")
    def test_service_configuration_returns_presence_only(self, key_file):
        key_file.read_text.return_value = "test-service-credential"
        info = a.service_configuration()
        self.assertEqual(set(info), {"keyConfigured", "model", "provider"})
        self.assertTrue(info["keyConfigured"])
        self.assertNotIn("test-service-credential", json.dumps(info))
        key_file.read_text.side_effect = FileNotFoundError()
        self.assertFalse(a.service_configuration()["keyConfigured"])

    def test_deadline_wordings_are_tasks(self):
        for obligation in ("须于", "应于", "需在", "应在", "须在"):
            line = f"经办律师{obligation}11月30日前补交付款凭证。"
            with self.subTest(obligation=obligation):
                result = a.analyze_document("待办.txt", line.encode())
                self.assertEqual(result["tasks"][0]["text"], line)
                self.assertEqual(result["findings"], [])
        line = "经办律师须提交付款凭证。"
        self.assertEqual(a.analyze_document("待办.txt", line.encode())["tasks"][0]["quote"], line)

    def test_text_formats_and_encodings(self):
        for suffix, encoding in (("txt", "utf-8-sig"), ("md", "gb18030"), ("csv", "utf-16")):
            with self.subTest(suffix=suffix), mock.patch.object(a, "_model", side_effect=AssertionError):
                raw = "项目金额 100 元\r\n\r\n请于次日补交合同。".encode(encoding)
                out = a.analyze_document("模拟." + suffix, raw)
                self.assertEqual(out["method"], "local")
                self.assertEqual(out["findings"][0]["location"], "第 1 行")
                self.assertEqual(out["tasks"][0]["quote"], "请于次日补交合同。")
                self.assertEqual(out["tasks"][0]["location"], "第 3 行")

    def test_docx_paragraph_and_table(self):
        raw = docx('<w:p><w:r><w:t>合同</w:t></w:r><w:r><w:t>金额 80 元。</w:t></w:r></w:p>'
                   '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>待补发票。</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
        result = a.analyze_document("模拟.docx", raw)
        self.assertEqual(result["findings"][0]["quote"], "合同金额 80 元。")
        self.assertEqual(result["tasks"][0]["location"], "第 2 段")

    def test_xlsx_real_sheet_and_row_numbers(self):
        raw = office({
            "xl/workbook.xml": '<workbook xmlns:r="urn:r"><sheets><sheet name="内部样表" r:id="a"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="a" Target="/xl/worksheets/sheet3.xml"/></Relationships>',
            "xl/sharedStrings.xml": '<sst><si><t>合同</t></si></sst>',
            "xl/worksheets/sheet3.xml": '<worksheet><sheetData><row r="3"><c t="s"><v>0</v></c><c><v>123</v></c></row>'
                                         '<row r="9"><c t="inlineStr"><is><t>请核对合同。</t></is></c></row></sheetData></worksheet>',
        })
        result = a.analyze_document("模拟.xlsx", raw)
        self.assertEqual(result["findings"][0]["quote"], "合同 | 123")
        self.assertEqual(result["tasks"][0]["location"], "内部样表 · 第 9 行")

    def test_document_limits_and_missing_text(self):
        inputs = [
            ("a.gif", b"data", 415), ("a.png", b"data", 422), ("a.txt", b"", 422), ("a.docx", b"bad", 422),
            ("a.txt", b"x" * (a.MAX_FILE_BYTES + 1), 413), ("a.txt", b"x" * a.MAX_CHARS, 413),
            ("a.txt", b"no\0text", 422), ("a.docx", docx("<w:p/>"), 422),
            ("a.docx", office({"padding": b"a" * (a.MAX_FILE_BYTES + 1)}), 413),
            ("a.docx", office({"word/document.xml": '<!DOCTYPE q [<!ENTITY e "bad">]><q/>'.encode("utf-16")}), 422),
        ]
        for name, body, status in inputs:
            with self.subTest(name=name, status=status), self.assertRaises(a.AnalysisError) as cm:
                a.analyze_document(name, body)
            self.assertEqual(cm.exception.status, status)

    def test_pdf_page_locations_and_unreadable_scan(self):
        def pdf_writer(content):
            def run(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(content)
                return subprocess.CompletedProcess(cmd, 0)
            return run

        with mock.patch.object(a.shutil, "which", return_value="/usr/bin/pdftotext"):
            with mock.patch.object(a.subprocess, "run", side_effect=pdf_writer("标题\f\n合同金额 50 元。".encode())):
                res = a.analyze_document("sample.pdf", b"%PDF-synthetic")
                self.assertEqual(res["findings"][0]["location"], "第 2 页 · 第 2 行")
                self.assertIn("文字层", res["summary"])
            with mock.patch.object(a.subprocess, "run", side_effect=pdf_writer(b"\f\f")):
                with self.assertRaisesRegex(a.AnalysisError, "OCR"):
                    a.analyze_document("scan.pdf", b"%PDF-synthetic")
        with mock.patch.object(a.shutil, "which", return_value=None):
            with self.assertRaisesRegex(a.AnalysisError, "未安装"):
                a.analyze_document("no-tool.pdf", b"%PDF-synthetic")

    def test_bool_required(self):
        with mock.patch.object(a, "_model", side_effect=AssertionError):
            with self.assertRaisesRegex(a.AnalysisError, "布尔"):
                a.analyze_document("a.txt", b"test", "false")

    def test_model_validates_quotes_locations_and_preserves_negation(self):
        doc = "尚不能确认款项已支付。".encode()
        item = {"location": "第 1 行", "quote": "已支付", "text": "虚构结论"}
        with mock.patch.object(a, "_model", return_value={"findings": [item], "tasks": []}):
            out = a.analyze_document("example.txt", doc, True)
            self.assertEqual(out["findings"][0]["text"], doc.decode())
            self.assertNotIn("虚构结论", out["summary"])
            self.assertTrue(out["method"].startswith("openai:"))
        for bad in (dict(item, quote="已清偿"), dict(item, location="第 2 行"), dict(item, quote="")):
            with mock.patch.object(a, "_model", return_value={"findings": [bad], "tasks": []}):
                with self.assertRaisesRegex(a.AnalysisError, "无法在指定位置"):
                    a.analyze_document("example.txt", doc, True)

    @mock.patch.object(a, "KEY_FILE")
    @mock.patch.object(a.request, "build_opener")
    def test_model_protocol_and_error_reporting(self, factory, key):
        key.read_text.return_value = "synthetic-placeholder"
        structured = {"findings": [], "tasks": [{"quote": "待补合同。", "location": "第 1 行"}]}
        response = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(structured)}]}]}
        opener = factory.return_value
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
        out = a.analyze_document("demo.md", "待补合同。".encode(), True)
        self.assertEqual(out["tasks"][0]["quote"], "待补合同。")
        req = opener.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.openai.com/v1/responses")
        body = json.loads(req.data)
        self.assertFalse(body["store"])
        self.assertNotIn("tools", body)
        self.assertNotIn("synthetic-placeholder", str(body))
        self.assertTrue(body["text"]["format"]["strict"])
        opener.open.return_value.__enter__.return_value.read.return_value = b'{"status":"incomplete"}'
        with self.assertRaisesRegex(a.AnalysisError, "完整"):
            a.analyze_document("demo.md", b"sample", True)
        opener.open.side_effect = HTTPError(req.full_url, 401, "sensitive body", {}, None)
        with self.assertRaisesRegex(a.AnalysisError, "HTTP 401") as cm:
            a.analyze_document("demo.md", b"sample", True)
        self.assertNotIn("sensitive", str(cm.exception))
        self.assertEqual(cm.exception.status, 502)
        key.read_text.side_effect = FileNotFoundError
        with self.assertRaisesRegex(a.AnalysisError, "密钥") as cm:
            a.analyze_document("demo.md", b"sample", True)
        self.assertEqual(cm.exception.status, 503)


class DeepSeekExtractionTests(unittest.TestCase):
    def setUp(self):
        self.enter_patch(mock.patch.dict(os.environ, WORKBENCH_MODEL_PROVIDER="deepseek", DEEPSEEK_MODEL="deepseek-flash"))
        self.openai_key = self.enter_patch(mock.patch.object(a, "KEY_FILE"))
        self.key = self.enter_patch(mock.patch.object(a, "DEEPSEEK_KEY_FILE"))
        self.key.read_text.return_value = "synthetic-deepseek-service-key"
        self.transport = self.enter_patch(mock.patch.object(a.request, "build_opener"))
        self.open = self.transport.return_value.open

    def enter_patch(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def response(self, content, finish="stop"):
        message = {"role": "assistant", "content": content}
        envelope = {"choices": [{"message": message, "finish_reason": finish}]}
        self.open.return_value.__enter__.return_value.read.return_value = json.dumps(envelope).encode()

    def analyze(self):
        return a.analyze_document("测试.txt", "请补交回执。".encode(), True)

    def test_direct_connection_with_separate_key_and_cited_json(self):
        result = {"tasks": [{"location": "第 1 行", "quote": "请补交回执。"}], "findings": []}
        self.response(json.dumps(result))
        self.assertEqual(a.service_configuration(), {"provider": "DeepSeek", "model": "deepseek-flash", "keyConfigured": True})
        extracted = self.analyze()
        self.assertEqual(extracted["method"], "deepseek:deepseek-flash")
        self.assertEqual(extracted["tasks"][0]["text"], "请补交回执。")
        self.openai_key.read_text.assert_not_called()
        req = self.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.deepseek.com/chat/completions")
        body = json.loads(req.data)
        self.assertEqual(req.get_header("Authorization"), "Bearer synthetic-deepseek-service-key")
        self.assertNotIn("synthetic-deepseek-service-key", str(body))
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertIn("JSON Schema", body["messages"][0]["content"])
        self.assertEqual(json.loads(body["messages"][1]["content"]), {"第 1 行": "请补交回执。"})
        self.assertIsInstance(self.transport.call_args.args[0], a.request.ProxyHandler)
        self.assertEqual(self.transport.call_args.args[0].proxies, {})
        self.assertIsInstance(self.transport.call_args.args[1], a._NoRedirect)

    def test_filtered_truncated_empty_or_invalid_schema_fails_closed(self):
        for body, finish in [('{"findings":[],"tasks":[]}', "length"), ("", "stop"),
                             ('{"findings":[]}', "stop"), ('{"findings":[],"tasks":[],"extra":1}', "stop"),
                             ('{"findings":[{"location":"第 1 行","quote":false}],"tasks":[]}', "stop")]:
            with self.subTest(body=body, finish=finish):
                self.response(body, finish)
                with self.assertRaisesRegex(a.AnalysisError, "DeepSeek 未返回完整"):
                    self.analyze()
        self.response('{"findings":[],"tasks":[{"location":"第 1 行","quote":"伪造引文"}]}')
        with self.assertRaisesRegex(a.AnalysisError, "无法在指定位置"):
            self.analyze()

    def test_ledger_prompt_preserves_empty_fields_and_exact_csv_quote(self):
        import ledger_extract as ledger
        source = '需复核附件,  “送审稿”；等待回复。'
        record = {"type": "review", "location": "第 2 行", "quote": source, "title": "需复核附件", "fields": []}
        self.response(json.dumps({"records": [record], "overflow": False}))
        body = ("事项\n" + source).encode()
        drafts = ledger.extract_ledger_drafts("核对.csv", body)["drafts"]
        self.assertEqual([(row["location"], row["quote"]) for row in drafts], [("第 2 行", source)])
        req = self.open.call_args.args[0]
        prompt = json.loads(req.data)["messages"][0]["content"]
        example = next(json.loads(line) for line in prompt.splitlines() if line.startswith('{"records":['))
        self.assertTrue(a._valid_extraction_json(example, ledger.SCHEMA))
        self.assertIn('"fields":[]', prompt)
        self.assertIn("表格或 CSV 保留列间原样的分隔符", prompt)
        record["quote"] = source.replace(",  ", "，")
        self.response(json.dumps({"records": [record], "overflow": False}))
        with self.assertRaisesRegex(a.AnalysisError, "原文核验"):
            ledger.extract_ledger_drafts("核对.csv", body)

    def test_missing_key_does_not_send_or_fall_back_and_errors_are_redacted(self):
        self.key.read_text.side_effect = FileNotFoundError()
        with self.assertRaisesRegex(a.AnalysisError, "密钥"):
            self.analyze()
        self.open.assert_not_called()
        self.openai_key.read_text.assert_not_called()
        self.key.read_text.side_effect = None
        self.open.side_effect = HTTPError("https://api.deepseek.com/chat/completions", 401, "private error", {}, None)
        with self.assertRaisesRegex(a.AnalysisError, "DeepSeek 请求失败（HTTP 401）") as caught:
            self.analyze()
        self.assertNotIn("private error", str(caught.exception))
        self.open.reset_mock()
        with mock.patch.dict(os.environ, WORKBENCH_MODEL_PROVIDER="typo"), self.assertRaisesRegex(a.AnalysisError, "配置"):
            self.analyze()
        self.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
