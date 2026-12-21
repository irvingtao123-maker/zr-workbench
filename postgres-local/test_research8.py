import unittest
from unittest.mock import patch
import probe8
class TestInvestigation(unittest.TestCase):
 def test_bridge(self):
    docs=[('a','a.pdf',['中融-示例1号投资于中融-示例2号']),('b','b.pdf',['中融-示例2号抵押贷款'])]
    with patch.object(probe8,'docs',return_value=docs):
        primary,edges=probe8.discover(['示例1号'])
        self.assertIn('示例2号',edges['示例1号'])
        more=probe8.follow({'示例2号':['示例1号']},edges,primary)
        self.assertEqual(more['示例1号'][0]['via'],'a')
        self.assertEqual(more['示例1号'][0]['sha'],'b')
 def test_external_names(self):
    from public_cn import _document
    self.assertIsNone(_document(dict(adjunctUrl='https://example.com/test.pdf')))
 def test_navigation(self):
    with patch.object(probe8,'docs',return_value=[('a','a.pdf',['中融-示例1号认购与其他公司-同名9号'])]):
        _,edges=probe8.discover(['示例1号'])
        self.assertNotIn('同名9号',edges['示例1号'])
if __name__=='__main__':unittest.main()
