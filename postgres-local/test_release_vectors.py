"""Only anonymous table cells. The right-hand cell must not influence model evidence."""
import unittest
from unittest.mock import patch
import semantic_worker as sw
import semantic

class Projection(unittest.TestCase):
    def test_heading(self):
        amounts=[dict(file='f',engine='local-1',pos=1,offset_start=0,raw='100',amount=100,
           checks=['核对表头 · 本金（元）'],data=dict(status='产品及金额相符',plans=['甲'],same=['#1 本金']),
           sha256='digest',source='candidate',fingerprint='fingerprint')]
        p=[['A1','收款','单元格'],['B1','100','单元格'],['C1','应付利息','单元格']]
        def rows(query,_):
            if 'desk.cross_link' in query:return amounts
            return [dict(file='f',engine='local-1',sheet=False,sha='digest',fragments=p,upload=True)]
        with patch('semantic.profile',wraps=semantic.profile) as profile:
            via_worker=sw.project_groups(rows)
            via_display=sw.project_groups(rows,amounts,{})
            self.assertEqual(via_worker,via_display)
            for call in profile.call_args_list:
                self.assertEqual(call.args[1],[['表头','本金（元）','表格'],p[1]])
                self.assertEqual(call.args[2],1)
