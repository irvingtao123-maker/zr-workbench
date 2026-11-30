import io
import unittest
from zipfile import ZipFile, ZIP_DEFLATED
from unittest.mock import patch

from office_ingest import extract_office_records as extract, OfficeIngestError, MIB, size_limit


SLIDE = b'<p:sld xmlns:p="urn:p" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:sp><a:p><a:r><a:t>visible</a:t></a:r></a:p></p:sp><p:sp><p:nvSpPr><p:cNvPr hidden="1"/></p:nvSpPr><a:p><a:t>hidden</a:t></a:p></p:sp></p:sld>'


def presentation(media=0, alternate=None, target="slides/slide2.xml", extra=None):
    output = io.BytesIO()
    with ZipFile(output,"w") as z:
        z.writestr("ppt/presentation.xml", '<p:presentation xmlns:p="urn:p" xmlns:r="urn:r"><p:sldIdLst><p:sldId r:id="r2"/><p:sldId r:id="r1"/></p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels", '<Relationships><Rel Id="r2" Type="t/slide" Target="'+target+'"/><Rel Id="r1" Type="t/slide" Target="slides/slide1.xml"/></Relationships>')
        z.writestr("ppt/slides/slide1.xml", SLIDE.replace(b"visible",b"second"))
        z.writestr("ppt/slides/slide2.xml", alternate or SLIDE)
        if media:
            z.writestr("ppt/media/synthetic.bin", bytes(media))
        if extra:
            z.writestr(extra,"never read",ZIP_DEFLATED)
    return output.getvalue()


class OfficeIngestTest(unittest.TestCase):
    def test_html_extracts_static_paragraphs_and_omits_inert_content(self):
        html="""<html><head><title>头部</title></head><body><h2>项目 A</h2><p>起拍价 <strong>100</strong> 元</p>
        <script>token</script><style>.x { display: none; }</style><div class="x">隐藏类</div><div hidden>隐藏</div><div style="display: none!important">隐藏</div>
        <template>模板</template><span aria-hidden="true">标签</span><iframe src="https://invalid/">其他页面</iframe>
        <table><tr><td>客户</td><td>甲</td></tr></table></body></html>"""
        self.assertEqual([t for _,t in extract("abc.HTML",html.encode())],["项目 A","起拍价 100 元","客户 甲"])
        self.assertEqual(extract("x.htm","<p>中文</p>".encode("gb18030"))[0][1],"中文")
        with self.assertRaises(OfficeIngestError):
            extract("x.html",b"<script>render()</script>")

    def test_over_38_mib_pptx_only_opens_required_text_and_follows_slide_order(self):
        data=presentation(media=38*MIB)
        self.assertGreater(len(data),38*MIB)
        self.assertEqual(size_limit("A.PPTX"),48*MIB)
        original = ZipFile.open
        opened=[]
        def track(z,member,*a,**k):
            opened.append(member.filename if hasattr(member,"filename") else member)
            return original(z,member,*a,**k)
        with patch.object(ZipFile,"open",track):
            self.assertEqual(extract("test.pptx",data),[("幻灯片 1 · 第 1 段","visible"),("幻灯片 2 · 第 1 段","second")])
        self.assertFalse(any("/media/" in m for m in opened))

    def test_invalid_archives_traversal_dtd_and_text_budgets(self):
        for data in [b"not zip", presentation(target="../outside.xml"), presentation(extra="../bad"),
                     presentation(alternate=b'<!DOCTYPE xml [<!ENTITY e "val">]><p/>'),
                     presentation(alternate=SLIDE.replace(b"visible",b"A"*70000))]:
            with self.assertRaises(OfficeIngestError):
                extract("bad.pptx",data)
        with self.assertRaises(OfficeIngestError) as e:
            extract("x.html",b"a"*(8*MIB+1))
        self.assertEqual(e.exception.status,413)
        for name in ("source.js","key.pem","meta.json"):
            with self.assertRaises(OfficeIngestError) as e:
                extract(name,b"synthetic")
            self.assertEqual(e.exception.status,415)


if __name__=="__main__":
    unittest.main()
