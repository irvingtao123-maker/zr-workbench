"""Selected contract and investigation projections. Synthetic data only."""
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from flask import Flask, g
from werkzeug.exceptions import BadRequest, Forbidden, RequestEntityTooLarge

import investigation
import trace_api
import trace_scope


class Rows(list):
    def fetchall(self):
        return list(self)

    def fetchone(self):
        return self[0] if self else None


class Research:
    info = SimpleNamespace(dbname='zr_workbench')

    def __init__(self):
        self.visible = ['样例1号', '样例11号']
        self.access = []

    def execute(self, query, args=()):
        self.access.append(query)
        if query == investigation.PRIMARY_ROWS:
            return Rows(dict(product=name, principal='11.11') for name in self.visible)
        if 'origin_claim_draft' in query:
            return Rows()
        if 'sum(principal)' in query:
            return Rows([dict(lines=2, principal='22.22')])
        if 'select section,payload' in query:
            return Rows(dict(section=kind, payload=dict(values=values)) for kind,values in (
                ('公开线索', ['样 例1号 · 期类', '', '西 部', '资 产', '']),
                ('公开线索', ['样例11号', '', '其他公司']),
                ('候选资产', ['西部资产']), ('候选资产', ['其他公司']),
                ('逐项补证', ['样例1号']), ('合同与投向', ['样例11号'])))
        if 'with ranked' in query:
            return Rows(dict(product=name, id='9', n=1, status='完成',
                             result={'first':[dict(sha='a'*64, via='b'*64)]})
                        for name in args[0])
        if 'from desk.research_source' in query:
            hashes=args[0] if args else [v*64 for v in 'abc']
            return Rows(dict(sha=value, title='/hidden/'+value[0]+'.pdf') for value in hashes)
        if 'as summary' in query:
            return Rows()
        if 'array_agg(distinct l.product)' in query:
            return Rows([dict(plan='计划', products=args[0])])
        if 'where id=%s and product=%s' in query:
            key='payload' if 'as payload' in query or ' payload,' in query else 'result'
            return Rows([{key:{'keys':{'sample':['c'*64,1]}}}])
        raise AssertionError(query)


class InvestigationDemand(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.db = Research()
        self.project = uuid4()

    def request(self, query='', role='operator', method='GET'):
        with self.app.test_request_context('/api/investigation'+query, method=method):
            g.user={'level':role}
            g.p=self.project
            g.c=self.db
            g.team_work=role=='lawyer'
            return investigation.api()

    def test_projection_and_full_compatibility(self):
        header=self.request('?view=summary','lawyer')
        self.assertEqual(set(header), {'rows','catalog','ledger','runs'})
        self.assertEqual(len(self.db.access), 3)
        self.assertEqual(header['ledger']['principal'], '22.22')
        key=header['catalog']['样例1号']
        detail=self.request('?view=product&key='+key)
        self.assertEqual(detail['key'], key)
        self.assertEqual([x['product'] for x in detail['runs']], ['样例1号'])
        self.assertEqual(detail['depth'][0]['products'], ['样例1号'])
        self.assertEqual(detail['book']['候选资产'], [dict(values=['西部资产'])])
        self.assertEqual(detail['book']['合同与投向'], [])
        self.assertEqual(set(detail['book']), {'公开线索','合同与投向','逐项补证','候选资产'})
        self.assertEqual(detail['sources'], {'a'*64:'a.pdf','b'*64:'b.pdf'})
        full=self.request()
        self.assertEqual(full['rows'],header['rows'])
        self.assertEqual(full['ledger'],header['ledger'])
        self.assertEqual(detail['results']['样例1号'],full['results']['样例1号'])
        self.assertEqual(len(full['results']), 2)
        self.assertEqual(len(full['sources']), 3)
        self.assertNotIn('key',full)

    def test_rechecks_role_product_and_parameter_shape(self):
        with self.assertRaises(Forbidden):
            self.request('?view=summary','reader')
        self.assertEqual(self.db.access,[])
        key=self.request('?view=summary')['catalog']['样例1号']
        self.db.visible.remove('样例1号')
        with self.assertRaises(Forbidden):
            self.request('?view=product&key='+key)
        with self.assertRaises(Forbidden):
            self.request('?view=product&key='+hashlib.sha256(b'unknown').hexdigest())
        for bad in ('?view=product','?view=product&key=x','?view=summary&sha=abc',
                    '?view=summary&view=summary','?view=product&key='+key+'&key='+key):
            with self.assertRaises(BadRequest):
                self.request(bad)
        with self.assertRaises(BadRequest):
            self.request('?view=summary',method='POST')

    def test_source_labels_on_history_and_depth(self):
        for query in ('?history=3&product=样例1号','?depth=计划&product=样例1号&run=3'):
            old=self.request(query)
            labeled=self.request(query+'&labels=1')
            self.assertEqual(labeled.pop('sources'),{'c'*64:'c.pdf'})
            self.assertEqual(old,labeled)

    def test_idle_batch_is_per_product_and_reuses_the_same_queries(self):
        batch=self.request('?view=products','lawyer')
        self.assertEqual(len(self.db.access),7)
        self.assertTrue(all('insert' not in q.lower() for q in self.db.access))
        header=self.request('?view=summary')
        self.assertEqual(batch['catalog'],header['catalog'])
        self.assertEqual(batch['rows'],header['rows'])
        self.assertEqual(set(batch['products']),set(header['catalog'].values()))
        for key in header['catalog'].values():
            self.assertEqual(batch['products'][key],self.request('?view=product&key='+key))
        self.db.visible.remove('样例1号')
        after=self.request('?view=products')
        self.assertNotIn(header['catalog']['样例1号'],after['products'])
        self.assertNotIn('样例1号',after['catalog'])

    def test_idle_batch_is_bounded_and_has_no_mutating_or_free_text_variant(self):
        with self.assertRaises(Forbidden):
            self.request('?view=products','reader')
        self.assertEqual(self.db.access,[])
        with self.assertRaises(BadRequest):
            self.request('?view=products',method='POST')
        for suffix in ('&key=x','&view=products','&history=3','&depth=x','&sha=x'):
            with self.assertRaises(BadRequest):
                self.request('?view=products'+suffix)
        self.db.visible=['样例'+str(i) for i in range(17)]
        with self.assertRaises(RequestEntityTooLarge):
            self.request('?view=products')
        self.assertFalse(any('research_run' in q for q in self.db.access))

    def test_idle_batch_cannot_mix_sources_or_inherit_pending_results(self):
        catalog={'A':'a','B':'b'}
        runs,results,previous=investigation.split_runs([
            dict(product='A',n=1,status='排队中',result=None),
            dict(product='A',n=2,status='完成',result=None),
            dict(product='B',n=1,status='完成',result={'first':[{'sha':'b'*64}]})])
        batch=investigation.product_batch(catalog,dict(book={},runs=runs,results=results,
            previous=previous,depth=[],entity='',sources={'b'*64:'B.pdf'}))
        self.assertEqual(batch['a']['sources'],{})
        self.assertEqual(batch['a']['results'],{})
        self.assertEqual(batch['a']['previous'],previous)
        self.assertEqual(batch['b']['previous'],[])
        self.assertEqual(batch['b']['sources'],{'b'*64:'B.pdf'})


class ScopeDemand(unittest.TestCase):
    def test_scope_validates_only_selected_and_all_on_request(self):
        a,b,c=uuid4(),uuid4(),uuid4()
        sources=[dict(id=k, plan='产品', raw_label=str(k), seqs=[i], rev=2,
                      target_rev=2, file=uuid4(), newer=False) for i,k in enumerate((a,b),1)]
        def rows(query,args):
            if query==trace_scope.SOURCES:return sources
            return [dict(file=c,plan='原件',contract_number='E-0001')]
        with patch.object(trace_scope,'read_clause',return_value=({'quote':'核查'},'')) as verified,\
             patch.object(trace_scope,'draft_clause',return_value=({'quote':'原件'},'')) as draft:
            def get(pick):
                return trace_scope.scope_products(rows,None,'fixture',pick=pick)
            subset=get(str(a))
            self.assertEqual([p['key'] for p in subset],[str(c),str(a),str(b)])
            self.assertTrue(subset[0]['deferred'] and subset[2]['deferred'])
            self.assertIsNone(subset[2]['clause'])
            verified.assert_called_once_with(sources[0],None)
            draft.assert_not_called()
            self.assertEqual(get('first')[0]['clause']['quote'],'原件')
            self.assertEqual(draft.call_count,1)
            self.assertEqual(verified.call_count,1)
            all_products=get('all')
            self.assertEqual(all_products,get(None))
            self.assertEqual(all_products[1],subset[1])
            self.assertEqual(verified.call_count,5)
            self.assertEqual(draft.call_count,3)

    def test_scope_has_unchanged_role_guard_and_lock(self):
        app=Flask(__name__)
        calls=[]
        def guard(*levels):
            calls.append(levels)
            if g.user['level'] not in levels:raise Forbidden()
        @app.before_request
        def actor():
            g.user={'level':level}
            g.p=uuid4()
        trace_api.install_trace(app,lambda *a:[],lambda q,a:calls.append(q),guard,None,None,None)
        client=app.test_client()
        level='reader'
        self.assertEqual(client.get('/api/trace/scope?pick=first').status_code,403)
        self.assertEqual(len(calls),1)
        level='lawyer'
        self.assertEqual(client.get('/api/trace/scope?pick=not-a-uuid').status_code,400)
        self.assertIn('pg_advisory_xact_lock_shared',calls[-1])
        self.assertEqual(client.get('/api/trace/scope?pick=first&pick=all').status_code,400)
        self.assertEqual(client.get('/api/trace/scope?pick=all').json,{'products':[]})
        primary=uuid4()
        with patch('trace_data.mapped_series',return_value=[{'id':primary}]), \
             patch('trace_data.trace_index',return_value={}), \
             patch('trace_scope.scope_products',return_value=[]) as get:
            self.assertEqual(client.get('/api/trace/scope?pick=primary').status_code,200)
            self.assertEqual(get.call_args.kwargs['pick'],str(primary))
            level='reader'
            self.assertEqual(client.get('/api/trace/scope?pick=primary').status_code,403)
            self.assertEqual(get.call_count,1)
