import base64
from io import BytesIO
from shutil import which
from struct import unpack
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from analysis import _segments
from review_anchor import checked, pdf_page, verify, version_page
from server import ApiError


def packet(files):
    result = BytesIO()
    with ZipFile(result, "w") as archive:
        for name, xml in files.items():
            archive.writestr(name, xml)
    return result.getvalue()


def rotated_scan():
    # A tiny raster scan displayed on portrait and rotated landscape pages.
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 200] /CropBox [0 0 90 180] /Resources << /XObject << /Im 6 0 R >> >> /Contents 5 0 R /Rotate %d >>"
    content = b"q 50 0 0 100 1 1 cm /Im Do Q"
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
             page % 0, page % 90, b"<< /Length %d >>\nstream\n" % len(content)+content+b"\nendstream",
             b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >>\nstream\nX\nendstream"]
    raw = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for n, obj in enumerate(parts, 1):
        offsets.append(len(raw))
        raw.extend(b"%d 0 obj\n"%n + obj + b"\nendobj\n")
    xref = len(raw)
    raw.extend(b"xref\n0 7\n0000000000 65535 f \n")
    for i in offsets[1:]:
        raw.extend(b"%010d 00000 n \n"%i)
    raw.extend(b"trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"%xref)
    return bytes(raw)


class EvidencePositionTests(unittest.TestCase):
    def test_streamed_page_validates_size_and_removes_temp_file(self):
        cloud=Mock()
        doc=rotated_scan()
        cloud.download.side_effect=lambda *_:BytesIO(doc)
        meta=dict(id="f",etag="v1",name="扫描.pdf",size=len(doc))
        seen=[]
        def render_file(path,page,*,render):
            self.assertEqual(path.read_bytes(),doc)
            seen.append(path)
            return {"page":page}
        with patch("office_ingest.size_limit",return_value=10), patch("review_anchor.pdf_page",render_file):
            self.assertEqual(version_page(cloud,meta,2,render=True),{"page":2})
            self.assertFalse(seen[0].exists())
            with self.assertRaises(ApiError) as error:
                version_page(cloud,meta|{"size":len(doc)+1},2,render=True)
            self.assertEqual(error.exception.status,502)

    def test_docx_paragraph_and_exact_spreadsheet_coordinates(self):
        doc = packet({"word/document.xml":'<w:document xmlns:w="x"><w:body><w:p/><w:p><w:r><w:t>第二段约定</w:t></w:r></w:p></w:body></w:document>'})
        book = packet({"xl/workbook.xml":'<book xmlns:r="r"><sheet name="明细" r:id="S1"/></book>',
                       "xl/_rels/workbook.xml.rels":'<rels><Relationship Id="S1" Target="worksheets/data.xml"/></rels>',
                       "xl/worksheets/data.xml":'<doc><sheetData><row r="17"><c r="B17"><v>600000</v></c><c r="F17"><v>600000</v></c></row></sheetData></doc>'})
        self.assertEqual(_segments("测试.docx",doc,cell_locations=True),{"第 2 段":"第二段约定"})
        self.assertEqual(_segments("测试.xlsx",book,cell_locations=True),{"明细!B17":"600000","明细!F17":"600000"})
        self.assertEqual(_segments("测试.xlsx",book),{"明细 · 第 17 行":"600000 | 600000"})
        cloud = Mock()
        cloud.download.side_effect = lambda *_:BytesIO(book)
        anchor = checked(dict(kind="cell",quote="600000",start=0,purpose="资金凭证"),"明细!F17")
        verify(cloud,{"id":"f","etag":"v1"},"表.xlsx","明细!F17",anchor)
        with self.assertRaises(ApiError):
            verify(cloud,{"id":"f","etag":"v1"},"表.xlsx","明细!D17",anchor)

    @unittest.skipUnless(which("pdfinfo") and which("pdftoppm"), "需要 Poppler")
    def test_rotated_original_pages_and_normalized_box(self):
        doc = rotated_scan()
        dimensions = []
        for page in (1,2):
            result = pdf_page(doc,page,render=True)
            self.assertEqual((result["page"],result["pages"]),(page,2))
            jpeg = base64.b64decode(result["image"].split(",",1)[1])
            pos = jpeg.index(b"\xff\xc0") + 5
            dimensions.append(unpack(">HH",jpeg[pos:pos+4]))
        h,w=dimensions[0]
        self.assertGreater(h,w)
        self.assertEqual(dimensions[1],(w,h))
        anchor = dict(kind="page",page=2,rect=[.1,.1,.2,.3],quote="",purpose="资金凭证")
        self.assertEqual(checked(anchor,"第 2 页"),anchor)
        with self.assertRaises(ApiError):
            checked(anchor|{"quote":"未核验的手工转录"},"第 2 页")
        with self.assertRaises(ApiError):
            checked(anchor|{"rect":[.8,.8,.5,.5]},"第 2 页")
        with self.assertRaises(ApiError):
            pdf_page(doc,3,render=False)
