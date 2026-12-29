"""Offline statement projections with synthetic files, amounts and decisions."""
import sqlite3
import unittest
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from flask import Flask, abort, g, request

import govern
import practice
from test_govern_scope import signed_line


class BoardDemand(unittest.TestCase):
    def setUp(self):
        self.original=signed_line()
        self.source=dict(id=uuid4(),file=uuid4(),seq=None,kind='待核',unit='元',
                         amount=Decimal('106.10'),raw='106.10',checks=[],title='样例',
                         review_state=None,proposed=None,proposed_kind=None,
                         fingerprint='sample',pos=0,offset_start=1)
        self.events=[]
        self.snapshots=[]
        self.guards=[]
        self.quality_queries=[]
        self.authorized=True
        self.frozen=None
        self.reads=[]
        app=Flask(__name__)
        app.testing=True
        practice.install(app,self.one,self.rows,self.guard,lambda name:request.json[name],
                         lambda *args:None,None)
        self.client=app.test_client()

    def rows(self,sql,args=()):
        self.reads.append(sql)
        if "l.origin='原件复核'" in sql:return [self.original]
        if 'from desk.statement' in sql:return self.snapshots
        if 'from desk.fact_event' in sql:return self.events
        if 'from desk.current_amount a join files' in sql:
            # A standalone candidate does not match the statement subset.
            if args:return []
            return [self.source.copy()]
        return []

    def guard(self,*levels):
        self.guards.append(levels)
        if not self.authorized:abort(403)
        g.p=uuid4()
        g.name='reviewer'

    def one(self,sql,args=()):
        if 'pg_advisory_xact_lock' in sql:return {}
        if 'insert into desk.statement' in sql:
            self.frozen=args[2].obj
            return dict(id=uuid4())
        if 'select count(*) files' in sql:
            self.quality_queries.append(sql)
            return dict(files=7,limited=1,pages=9,groups=3)
        self.fail('unexpected lookup')

    def get(self,view=''):
        r=self.client.get('/api/board'+('?view='+view if view else ''))
        self.assertEqual(r.status_code,200)
        return r.json

    def compare_views(self):
        full=self.get()
        with patch.object(govern,'current_reviews',side_effect=AssertionError('model data requested')):
            summary=self.get('summary')
            calls=len(self.quality_queries)
            lines=self.get('lines')
            products=self.get('products')
            details=self.get('details')
        self.assertEqual(len(self.quality_queries),calls)
        self.assertEqual(summary['body'],{k:full['body'][k] for k in ('metrics','collections','version')})
        for k in ('snapshots','quality'):self.assertEqual(summary[k],full[k])
        self.assertEqual(products['body'],dict(products=full['body']['products']))
        self.assertEqual(lines['body'],dict(contributions=[
            {k:x[k] for k in ('key','label','source','amount','state','chosen','rev')}
            for x in full['body']['contributions']]))
        self.assertEqual(details['body'],{**products['body'],**lines['body']})
        for part in (summary,products,lines,details):
            self.assertEqual(part['digest'],full['digest'])
            self.assertEqual(part['digest'],govern.digest(full['body']))
        return full

    def test_quality_counts_match_visible_files_across_replacements(self):
        # Exercise both statements with synthetic visible rows. The original
        # PostgreSQL EXISTS syntax needs a select-list in SQLite.
        self.get()
        self.get('summary')
        before,after=self.quality_queries
        self.assertEqual(after.count('from zr.version'),1)
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""
            attach ':memory:' as zr;
            attach ':memory:' as desk;
            create table zr.version(project_id,id,sha256,prior);
            create table desk.extraction(project_id,file,sha,state);
            create table desk.pp_page(project_id,file,sha);
            create table desk.current_amount(project_id,id,file);
            create table desk.cross_link(project_id,source,version);
            insert into zr.version values(1,1,'old',null),(1,2,'new',1),(1,3,'dup',null);
            insert into desk.extraction values (1,1,'old','已解析'),(1,2,'new','已解析'),
              (1,3,'dup','待转换'),(1,2,'wrong','待转换');
            insert into desk.pp_page values(1,1,'old'),(1,2,'new'),(1,2,'new'),(1,3,'wrong');
            insert into desk.current_amount values(1,'old',1),(1,'new',2),(1,'other',3);
            insert into desk.cross_link values(1,'old','terms-2'),(1,'new','terms-2'),
              (1,'new','terms-2'),(1,'other','terms-1'),(1,'retired','terms-2');
        """)
        def counts():
            a=db.execute(before.replace('select from','select 1 from')).fetchone()
            b=db.execute(after).fetchone()
            self.assertEqual(a,b)
            return b
        self.assertEqual(counts(),(2,1,2,2))
        db.execute("insert into zr.version values(1,4,'later',2)")
        self.assertEqual(counts(),(1,1,0,0))
        db.execute("delete from zr.version")
        db.execute("delete from desk.current_amount")
        self.assertEqual(counts(),(0,0,0,0))

    def test_projection_and_frozen_versions(self):
        self.snapshots=[dict(id=str(uuid4()),author='sample',digest='sample',at='2026-01-01')]
        full=self.compare_views()
        self.assertEqual(full['body']['products'][0]['amount'],'505.00')
        self.assertEqual(full['body']['evidence'][0]['files'],self.original['fields']['versions'])
        self.assertEqual(self.guards,[('admin','operator','lawyer')]*5)

    def test_adopted_and_invalidated_candidates_keep_identical_digest(self):
        fact=govern.build(self.rows,'Csample')
        self.events=[dict(key='Csample',stamp=fact['stamp'],rev=2,state='通过',choice='独立留存')]
        full=self.compare_views()
        self.assertEqual(full['body']['adopted'][0]['key'],'Csample')
        self.assertEqual(full['body']['adopted'][0]['value'],'106.10')
        self.source['amount']=Decimal('105.10')
        stale=self.compare_views()
        self.assertNotEqual(full['digest'],stale['digest'])
        self.assertNotIn('Csample',[x['key'] for x in stale['body']['adopted']])

    def test_freeze_rebuilds_full_statement_and_rejects_stale_preview(self):
        # Empty statement lets us exercise the original freeze without real files.
        self.original['fields']['versions']=[]
        original=self.get()
        projection=self.get('summary')
        with patch.object(practice,'build',wraps=govern.build) as build:
            response=self.client.post('/api/board',json=dict(digest=projection['digest']))
            self.assertEqual(response.status_code,200)
            build.assert_called_once_with(self.rows)
        self.assertEqual(original['body'],self.frozen)
        self.assertEqual(self.guards[-1],('lawyer',))
        self.original=signed_line()
        stale=self.client.post('/api/board',json=dict(digest=projection['digest']))
        self.assertEqual(stale.status_code,409)
        self.assertEqual(original['body'],self.frozen)

    def test_combined_details_recheck_current_statement_and_grant(self):
        previous=self.get('summary')
        self.original['fields']['versions']=[]
        current=self.get('details')
        self.assertNotEqual(current['digest'],previous['digest'])
        self.assertEqual(current['body'],dict(products=[],contributions=[]))
        self.authorized=False
        self.assertEqual(self.client.get('/api/board?view=details').status_code,403)

    def test_each_projection_requires_the_original_grant_before_reads(self):
        self.authorized=False
        for view in ('summary','lines','products','details'):
            self.assertEqual(self.client.get('/api/board?view='+view).status_code,403)
        self.assertEqual(self.guards,[('admin','operator','lawyer')]*4)
        self.assertEqual(self.reads,[])
        self.assertEqual(len(self.quality_queries),0)
