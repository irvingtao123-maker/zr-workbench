"""Run with python3 -B -m unittest support.test_support in postgres-local."""
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import quote
from zipfile import ZipFile

from .archive_classification import classify_document
from .case_evidence import CLAUSE
from .local_case import WORD, docx_xml, word_text
from .privacy_names import ALIAS, PrivacyRulesUnavailable, mask_text
from .redacted_copy import _ocr
from .research_sources import document_fragments


class TestLocalHelpers(unittest.TestCase):
    def test_classification(self):
        content = "银行回单\n交易金额\n收款户名".encode()
        result = classify_document("文档.txt", content)
        self.assertEqual(result["code"], "0302")
        self.assertTrue(CLAUSE.match("信托资金主要投资于"))
        self.assertEqual(_ocr(None, [], None), {})

    def test_parsing(self):
        buf = BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr("word/document.xml",
                f'<w:document xmlns:w="{WORD[1:-1]}"><w:body><w:p><w:r>'
                '<w:t>信托合同</w:t></w:r></w:p></w:body></w:document>')
        self.assertEqual(word_text(docx_xml(buf)), "信托合同")
        parts = list(document_fragments("文档.docx", buf.getvalue(), []))
        self.assertEqual(parts, [("第 1 段", "信托合同")])

    def test_missing_and_invalid_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(PrivacyRulesUnavailable):
                mask_text("示例甲")
        for data in [None, {}, {"names": []}, {"names": [""]}, {"names": "示例甲"}]:
            with patch("support.privacy_names._read", return_value=data):
                with self.assertRaises(PrivacyRulesUnavailable):
                    mask_text("示例甲")

    def test_out_of_tree_private_file(self):
        with TemporaryDirectory() as temp:
            rules = Path(temp) / "rules.json"
            rules.write_text('{"names":["示例甲"]}', encoding="utf-8")
            with patch("support.privacy_names._ROOT", rules.parent.resolve() / "checkout"), \
                 patch.dict(os.environ, {"ZR_PRIVACY_RULES": str(rules)}):
                rules.chmod(0o600)
                self.assertEqual(mask_text("示例甲"), ALIAS)
                with patch("support.privacy_names._ROOT", rules.parent.resolve()):
                    with self.assertRaises(PrivacyRulesUnavailable):
                        mask_text("示例甲")
                rules.chmod(0o640)
                with self.assertRaises(PrivacyRulesUnavailable):
                    mask_text("示例甲")
                rules.chmod(0o600)
                link = rules.with_suffix(".link")
                link.symlink_to(rules)
                with patch.dict(os.environ, {"ZR_PRIVACY_RULES": str(link)}):
                    with self.assertRaises(PrivacyRulesUnavailable):
                        mask_text("示例甲")
                rules.write_text('{"bad":', encoding="utf-8")
                with self.assertRaises(PrivacyRulesUnavailable):
                    mask_text("示例甲")

    def test_aliases(self):
        with patch("support.privacy_names._read", return_value={"names": ["示例甲", "示例甲乙", "foo bar"]}):
            encoded = quote("示例甲")
            for value in ("示例甲乙", "示·例 甲", "示\u200b例甲", "Ｆoo BĀR", r"示例\u7532", "示例&#x7532;"):
                self.assertEqual(mask_text("前"+value+"后"), "前"+ALIAS+"后")
            self.assertEqual(mask_text(encoded), quote(ALIAS))
            self.assertEqual(mask_text("未匹配文本"), "未匹配文本")
