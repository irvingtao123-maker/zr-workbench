import struct
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import analysis
import ocr


class OcrTests(unittest.TestCase):
    def png_header(self, x, y):
        return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", x, y) + b"\0"*9

    def test_dimensions_before_decoder_and_realistic_jpeg_sof(self):
        jpeg = b"\xff\xd8\xff\xe0\x00\x05abc\xff\xc2\x00\x0b\x08\x02\x00\x03\x00\x01\x01\x11\x00"
        self.assertEqual(ocr._dimensions(jpeg, ".jpeg"), (768,512))
        with patch.object(ocr,"_run",side_effect=AssertionError):
            for raw,suffix,status in [(jpeg[:9],".jpeg",422),(self.png_header(10_001,5),".png",413),
                                      (self.png_header(5000,5000),".png",413),(jpeg,".png",422)]:
                with self.subTest(suffix=suffix), self.assertRaises(analysis.AnalysisError) as exc:
                    analysis.analyze_document("input"+suffix,raw)
                self.assertEqual(exc.exception.status,status)

    def test_local_image_ocr_and_missing_language(self):
        def write_text(tool,args,seconds):
            self.assertEqual(tool,"tesseract")
            self.assertIn("chi_sim+eng",args)
            self.assertLessEqual(seconds,30)
            Path(args[1]+".txt").write_text("合 同 金 额 240 元。\n\n请补交原件。",encoding="utf-8")
        with patch.object(ocr,"_run",side_effect=write_text):
            result=analysis.analyze_document("test.png",self.png_header(400,180))
            self.assertEqual(result["findings"][0]["location"],"图片 · OCR 第 1 行")
            self.assertEqual(result["tasks"][0]["location"],"图片 · OCR 第 3 行")
            self.assertIn("OCR",result["warnings"][0])
        with patch.object(ocr.shutil,"which",return_value=None):
            with self.assertRaisesRegex(analysis.AnalysisError,"未安装") as exc:
                analysis.analyze_document("test.png",self.png_header(400,180))
            self.assertEqual(exc.exception.status,503)

    def test_sparse_screenshot_uses_fallback_inside_same_deadline(self):
        modes=[]
        def write_text(tool,args,seconds):
            modes.append(args[-1])
            Path(args[1]+".txt").write_text("◇" if args[-1]=="3" else "应在月底补交发票。",encoding="utf-8")
        with patch.object(ocr,"_run",side_effect=write_text):
            result=analysis.analyze_document("test.png",self.png_header(400,180))
            self.assertEqual(modes,["3","11"])
            self.assertEqual(result["tasks"][0]["quote"],"应在月底补交发票。")

    def test_scanned_pdf_ocr_only_on_pages_without_text_and_warns_for_blank_page(self):
        def write_text(cmd,**kwargs):
            Path(cmd[-1]).write_text("原有文字\f\f\f",encoding="utf-8")
            return subprocess.CompletedProcess(cmd,0)
        with patch.object(analysis.shutil,"which",return_value="/usr/bin/pdftotext"), \
             patch.object(analysis.subprocess,"run",side_effect=write_text), \
             patch.object(analysis,"extract_scan_page",side_effect=[[("第 2 页 · OCR 第 1 行","合同金额 300 元。")],[]]) as read:
            result=analysis.analyze_document("mix.pdf",b"%PDF-example")
            self.assertEqual([c.args[1] for c in read.call_args_list],[2,3])
            self.assertEqual(result["findings"][0]["location"],"第 2 页 · OCR 第 1 行")
            self.assertTrue(any("未能识别文字：3" in w for w in result["warnings"]))
            warnings = []
            with patch.object(analysis, "extract_scan_page", side_effect=AssertionError("预览只读取文字层")):
                segments = analysis._segments("mix.pdf", b"%PDF-example", warnings, allow_ocr=False)
            self.assertEqual(segments, {"第 1 页 · 第 1 行":"原有文字"})
            self.assertTrue(any("没有文字层" in warning for warning in warnings))

    def test_scan_page_limit_precedes_rasterization(self):
        def write_text(cmd,**kwargs):
            Path(cmd[-1]).write_bytes(b"\f"*(ocr.MAX_SCAN_PAGES+1))
            return subprocess.CompletedProcess(cmd,0)
        with patch.object(analysis.shutil,"which",return_value="/usr/bin/pdftotext"), \
             patch.object(analysis.subprocess,"run",side_effect=write_text), \
             patch.object(analysis,"extract_scan_page",side_effect=AssertionError):
            with self.assertRaisesRegex(analysis.AnalysisError,"上限") as exc:
                analysis.analyze_document("large.pdf",b"%PDF-example")
            self.assertEqual(exc.exception.status,413)

    def test_unreadable_image_and_scan_have_explicit_result(self):
        with patch.object(analysis,"extract_image",return_value=[]):
            with self.assertRaisesRegex(analysis.AnalysisError,"OCR"):
                analysis.analyze_document("image.jpg",b"example")
