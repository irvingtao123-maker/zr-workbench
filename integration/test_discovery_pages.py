"""分段只在本机执行，测试样本不需要外部模型或真实文件。"""
import io
import shutil
import sqlite3
import unittest
from unittest.mock import patch

import analysis
import asset_discovery as discovery
import discovery_pages
import server
from ocr import OcrError
from test_asset_discovery import Cloud


class PageTests(unittest.TestCase):
    def test_long_text_last_line_and_original_external_limit(self):
        text=("合同附件\n"*3100+"产品名称：样例末段产品。").encode()
        self.assertEqual(discovery.extract("合同.txt",text)["products"][0]["location"],"第 3101 行")
        with self.assertRaises(analysis.AnalysisError):
            analysis._segments("合同.txt",text)

    def test_restricted_and_bad_format(self):
        result=discovery.extract("身份证正面.png",b"fake")
        self.assertTrue(result["coverage"]["restricted"])
        self.assertFalse(result["products"])
        with self.assertRaises(analysis.AnalysisError):
            discovery.extract("附件.pdf",b"")

    def test_word_fallback_is_local_bounded_and_requires_review(self):
        body=b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"+"WordDocument".encode("utf-16-le")
        with patch.object(discovery_pages.case_redact,"_records",side_effect=server.ApiError(422,"转换失败")), \
                patch.object(discovery_pages.case_redact,"_legacy",return_value=[("第 2 行","产品名称：旧版专项。")]) as legacy:
            data=discovery.extract("合同.doc",body)
            self.assertEqual(data["products"][0]["location"],"第 2 行")
            self.assertTrue(any("备用转换器" in msg for msg in data["warnings"]))
            for invalid in (b"unknown",body+"EncryptedPackage".encode("utf-16-le")):
                with self.assertRaises(analysis.AnalysisError):
                    discovery.extract("合同.doc",invalid)
            legacy.assert_called_once_with(".doc",body,alternate_word=True)

    def test_old_sheet_skips_whole_damaged_row_without_shifting_proof(self):
        text=("日期,付款方,收款方,金额,币种,产品名称\n"
              "2026-04-01,甲,乙,4000,CNY,演练甲号\n"
              "2026-04-01,甲,丙,50\ufffd00,CNY,禁用行\n"
              "2026-04-01,甲,丙,9000,CNY,禁用\x1d行\n"
              "2026-04-01,甲,丁,6000,CNY,演练乙号\n")
        with patch.object(discovery_pages.case_redact,"_legacy_output",return_value=text.encode()):
            data=discovery.extract("历史表.xls",b"sample")
        self.assertEqual(data["coverage"],dict(unit="row",read=3,total=5,failed=[3,4],pending=[],blank=[],restricted=False))
        self.assertEqual([x["location"] for x in data["facts"]],["转换表1!D2","转换表1!D5"])
        self.assertNotIn("禁用",str(data))
        with patch.object(discovery_pages.case_redact,"_legacy_output",return_value=b'"broken'):
            with self.assertRaises(analysis.AnalysisError):
                discovery.extract("历史表.xls",b"sample")

    def test_queue_fairness_and_current_leases(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        discovery.init(db)
        cloud=Cloud()
        for i in range(5):
            cloud.put(str(i),"产品名称：演练产品。","材料.txt")
        self.assertEqual(discovery.sync(db,"P",cloud),5)
        with db:
            db.execute("UPDATE discovery_versions SET state='retry',retryAt=10-CAST(fileId AS INTEGER)")
            db.execute("UPDATE discovery_versions SET state='processing',retryAt=9999999999 WHERE fileId='4'")
        for i in range(5,10):
            cloud.put(str(i),"补充材料。","新材料.txt")
        self.assertEqual(discovery.sync(db,"P",cloud,limit=4),4)
        self.assertEqual({r[0] for r in db.execute("SELECT fileId FROM discovery_versions WHERE state='ready'")},{"3","5","6","7"})
        self.assertEqual(discovery.sync(db,"P",cloud),5)
        self.assertEqual(discovery.sync(db,"P",cloud),0)
        self.assertEqual(db.execute("SELECT state FROM discovery_versions WHERE fileId='4'").fetchone()[0],"processing")

    def test_incomplete_page_only_and_revocation(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        discovery.init(db)
        class Service(Cloud):
            denied=False
            def check_listed(self,meta):
                if self.denied:
                    raise server.ApiError(403,"撤权")
                return meta
        cloud=Service()
        cloud.put("doc",b"fake","卷宗.pdf")
        def batch(path,target,start,end):
            for page in range(start,end+1):
                yield page, "产品名称：测试产品。" if page==1 else ""
        with patch.object(discovery_pages,"_run",return_value="Pages: 3"), \
                patch.object(discovery_pages,"_range",side_effect=batch) as current, \
                patch.object(discovery_pages,"extract_scan_page",side_effect=[[],OcrError("不可读"),[("第 3 页 · OCR 第 1 行","评估值 500 万元。")]]):
            discovery.sync(db,"P",cloud)
            snap=discovery.snapshot(db,"P",cloud.meta)
            self.assertEqual(snap["files"][0]["coverage"],dict(total=3,read=1,blank=[2],failed=[3],pending=[],restricted=False))
            db.execute("UPDATE discovery_versions SET state='retry'")
            db.commit()
            discovery.sync(db,"P",cloud)
            self.assertEqual(current.call_args.args[2:],(3,3))
            snap=discovery.snapshot(db,"P",cloud.meta)
            self.assertEqual(snap["facts"][0]["amount"],"5000000.00")
            self.assertEqual(snap["facts"][0]["productId"],snap["products"][0]["id"])
            self.assertEqual(snap["files"][0]["coverage"]["read"],2)
            cloud.put("doc","产品名称：不应出现。","附件.txt","v2")
            cloud.denied=True
            discovery.sync(db,"P",cloud)
            self.assertFalse(discovery.snapshot(db,"P",cloud.meta)["products"])
            self.assertEqual(db.execute("SELECT payload FROM discovery_versions WHERE etag='v2'").fetchone()[0],"{}")

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdfinfo"),"需要 Poppler")
    def test_actual_long_pdf(self):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from pathlib import Path
        buffer=io.BytesIO()
        font=next((p for p in ["/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc","/System/Library/Fonts/STHeiti Light.ttc"] if Path(p).is_file()),None)
        if not font:
            self.skipTest("需要嵌入中文字体")
        pdfmetrics.registerFont(TTFont("Sample",font))
        pdf=Canvas(buffer)
        for page in range(120):
            pdf.setFont("Sample",10)
            for i in range(28):
                pdf.drawString(12,700-i*20,"阅读样例内容未限定任何产品与业务归属")
            if page==119:
                pdf.drawString(12,90,"产品名称：末页专项计划。")
            pdf.showPage()
        pdf.save()
        result=discovery.extract("案卷.pdf",buffer.getvalue())
        self.assertEqual(result["coverage"]["read"],120)
        self.assertEqual(result["products"][0]["name"],"末页专项计划")
        self.assertIn("120",result["products"][0]["location"])
