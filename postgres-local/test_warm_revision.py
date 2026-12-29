"""The optional home prefetch stamp is scoped to an authenticated request."""
import unittest
from types import SimpleNamespace
from uuid import uuid4

from flask import Flask, g
from werkzeug.exceptions import BadRequest, Forbidden

import desk_refresh


class WarmRevision(unittest.TestCase):
    def setUp(self):
        self.app=Flask(__name__)
        self.app.add_url_rule('/api/revision','revision',desk_refresh.tick)
        self.app.add_url_rule('/api/home','home',desk_refresh.tick)
        self.project=uuid4()
        self.queries=[]
        self.n=8
        self.counts=[3,5]
        self.versions=['(0,1)7']

    def execute(self,sql,args=None):
        self.queries.append((sql,args))
        row={'n':self.n}
        if args:
            row.update(counts=self.counts,versions=self.versions if args['research'] else None)
        return SimpleNamespace(fetchone=lambda:row)

    def query(self,url='/api/revision?view=warm',*,method='GET',login='person',
              level='lawyer',project=None,db='zr_workbench',**options):
        with self.app.test_request_context(url,method=method):
            g.c=SimpleNamespace(info=SimpleNamespace(dbname=db),execute=self.execute)
            g.p=project or self.project
            g.user=dict(login=login,level=level,project_id=g.p)
            g.name=login
            g.digest='a'*64
            g.cloud=True
            g.team_work=True
            g.team_owner=False
            for key,value in options.items():
                setattr(g,key,value)
            return desk_refresh.tick()

    def test_existing_poll_and_internal_home_keep_the_simple_counter(self):
        for path in ['/api/revision','/api/home?view=warm','/api/home?view=filing-progress']:
            self.assertEqual(self.query(path,level='reader'),{'rev':'8'})
            sql,args=self.queries[-1]
            self.assertIn('desk.refresh_event',sql)
            self.assertIsNone(args)
            self.assertNotIn('research_run',sql)
        self.assertEqual(self.query('/api/revision',shadow='test',db='child'),{'rev':'8'})

    def test_warm_requires_one_canonical_get_and_a_live_primary_identity(self):
        for path in ['?view=warm&view=warm','?view=warm&project=other','?view=other']:
            with self.assertRaises(BadRequest):self.query('/api/revision'+path)
        with self.assertRaises(BadRequest):self.query(method='HEAD')
        for kwargs in [dict(level='reader'),dict(level='guest'),dict(shadow='test'),
                       dict(db='child'),dict(name='other'),dict(p=uuid4()),
                       dict(digest=None),dict(digest='invalid')]:
            with self.assertRaises(Forbidden):self.query(**kwargs)
        self.assertFalse(self.queries)

    def test_stable_opaque_stamp_follows_authority_and_never_contains_data(self):
        reply=self.query()
        self.assertEqual(set(reply),{'rev','stamp'})
        self.assertRegex(reply['stamp'],'^[0-9a-f]{64}$')
        self.assertEqual(self.query(),reply)
        self.assertNotIn('a'*64,repr(reply))
        for kwargs in [dict(login='other'),dict(project=uuid4()),dict(level='operator'),
                       dict(level='admin'),dict(digest='b'*64),dict(cloud=False),
                       dict(team_owner=True),dict(team_work=False)]:
            self.assertNotEqual(self.query(**kwargs)['stamp'],reply['stamp'])
        self.assertFalse(self.queries[-1][1]['research'])

    def test_signal_and_uncovered_business_writes_invalidate_the_same_page(self):
        first=self.query()
        self.assertEqual(len(self.queries),1)
        sql,args=self.queries[0]
        self.assertEqual(args,{'p':self.project,'research':True})
        for table in ('refresh_event','fact_event','amount_review','model_review',
                      'statement','claim_step','research_run','intake_status'):
            self.assertIn('desk.'+table,sql)
        for table in ('cross_link','pp_page'):
            self.assertNotIn('desk.'+table,sql)
        self.assertNotIn('payload',sql)
        self.assertNotIn('result',sql)
        self.assertNotIn('desk.content',sql)
        self.assertNotIn('desk.session',sql)
        self.assertNotRegex(sql.lower(),r'\b(insert|update|delete|alter|create|drop)\b')
        self.counts[0]+=1
        second=self.query()
        self.versions[0]='(0,2)8'
        third=self.query()
        self.n+=1
        fourth=self.query()
        self.assertEqual([r['rev'] for r in (first,second,third,fourth)],['8','8','8','9'])
        self.assertEqual(len({r['stamp'] for r in (first,second,third,fourth)}),4)
