"""The read-only filing card may see only its existing home fields."""
import unittest
from flask import g
from werkzeug.exceptions import Forbidden
import service


class FilingSummaryTests(unittest.TestCase):
    def test_projection(self):
        task = dict(id=8, step='filing-request', title='提交', status='待办理', private='omitted')
        rec = dict(id=1, kind='收件回执', parent=2, day='2026-01-01', state='通过', unconfirmed_day=False)
        entry = dict(id=3, day='2026-02-01', title='反馈', kind='办理', logged='2026-02-01T10:00')
        nodes = [dict(id='claim-filing', tasks=[task], records=[rec], updates=[]),
                 dict(id='claim-feedback', tasks=[], records=[], updates=[entry]),
                 dict(id='M41', tasks=[task], records=[rec], updates=[entry])]
        result = service.filing_summary(dict(stage='followup',pendingStage=False,title='hidden'),
            nodes,[dict(node='claim-filing',title='沟通',source='原件',tasks=[task])])
        self.assertEqual(result['project'],dict(stage='followup',pendingStage=False))
        self.assertEqual(result['milestones'][0]['records'],[rec])
        self.assertEqual(result['milestones'][0]['tasks'],[{k:v for k,v in task.items() if k!='private'}])
        self.assertEqual(result['milestones'][1]['updates'],[entry])
        self.assertEqual(result['milestones'][2],dict(id='M41',records=[rec]))
        self.assertEqual(result['events'],[dict(node='claim-filing',title='沟通',source='原件')])
        self.assertIn('private', task)

    def test_non_editors_never_get_private_filing_notes(self):
        with service.app.test_request_context('/api/home?view=filing-progress'):
            for level in ('reader','guest'):
                g.user={'level':level}
                with self.assertRaises(Forbidden):
                    service.home()
