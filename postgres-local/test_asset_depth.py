import unittest
from asset_depth import walk,state
class Chain(unittest.TestCase):
 def test_next(self):
    docs=[('a','a.pdf',['甲方1号信托贷款合同，案号（2024）京01执123号。']),
          ('b','b.pdf',['依据（2024）京01执123号执行裁定，进入（2025）京01执恢77号。']),
          ('c','c.pdf',['（2025）京01执恢77号司法拍卖成交，尚未收回全部本金。']),
          ('d','d.pdf',['（2025）京01执恢78号已收到回购款一百万元。'])]
    d=walk(['甲方1号'],lambda:docs)['甲方1号']
    self.assertIn('c',[x['sha'] for x in d['steps']['处置']])
    self.assertNotIn('d',[x['sha'] for x in d['steps']['回款']])
    self.assertIn('否定',d['steps']['回款'][0]['state'])
 def test_boundaries(self):
    self.assertIn('终本',state('执行','裁定终结本次执行'))
    self.assertIn('部分',state('回款','借款人偿还本金500万元，利息尚未收到'))
    self.assertIn('未证实',state('处置','有权申请司法拍卖'))
    self.assertIn('另核',state('执行','收到执行证书'))
    self.assertIn('待核',state('回款','将于次月偿还本金500万元'))
 def test_announcement(self):
    d=walk(['甲方1号'],lambda:[('a','a.pdf',['甲方1号信托贷款合同，公告编号：2024-121。'])])['甲方1号']
    self.assertFalse(d['keys'])
if __name__=='__main__':unittest.main()
