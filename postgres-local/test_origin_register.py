"""Synthetic review and retirement regressions. No database, filesystem or network access."""
from decimal import Decimal
from io import BytesIO
import re
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID

from flask import Flask, g
from openpyxl import Workbook, load_workbook
from werkzeug.exceptions import BadRequest, Conflict, Forbidden

import origins
import origin_register as register
import project_access


PROJECT = UUID(int=1)
DEBTOR = UUID(int=2)


def key(n):
    return str(UUID(int=n))


def documents(number='A1', owner='客户A', first=10):
    common = dict(product='测试信托1号', number=number, owner=owner)
    return [
        dict(common, kind='合同', file=key(first), principal='100000.00', page=21, rate='6',trustee='示例信托有限公司'),
        dict(common, kind='份额', file=key(first+1), start='2024-01-01', end='2024-12-31',
             shares='100000', rate='6'),
        dict(kind='付款', file=key(first+2), days=['2024-01-01'], value='100000.00',
             purpose=common['product'], payer='客户A', recipient=True, locator='第3页'),
    ]


def with_award(docs, owner='客户A', first=10):
    c=docs[0]
    c['trustee']='示例信托有限公司'
    if not docs[-1].get('payee'):docs[-1]['recipientName']=c['trustee']
    return docs+[dict(kind='费用承担依据', file=key(first+3), number=c['number'],
                      owner=owner, trustee=c['trustee'], page=2, value='9.01')]

def proposal(row):
    award=row.get('feeAward') or {}
    return dict(owner='客户A', payment=row['paymentId'], fee=award.get('value','0.00'),
                feeFile=award.get('file'),displayUntil=row.get('until'),displayInterest=row.get('interest'),
                interest='1.00', principal='2.00', amount='3.00')


def approved(row):
    return dict(state='通过', rev=2, fingerprint=register.fingerprint(row),
                fields=register.proposal(row, proposal(row)))


def projected(rows, reviews, previous=()):
    """Capture typed insert parameters by table, without executing SQL."""
    records = {}
    connection = MagicMock()

    def execute(statement, values=()):
        sql = statement if isinstance(statement, str) else statement.as_string()
        if sql.startswith('select id from zr.object'):
            return [(i,) for i in previous]
        if 'select t.number from zr.contract' in sql:
            return []
        if sql.startswith('select debtor'):
            return MagicMock(fetchone=lambda: (DEBTOR,))
        if sql.startswith('select sha256'):
            return MagicMock(fetchone=lambda: ('1'*64,))
        if sql.startswith('select rev'):
            return MagicMock(fetchone=lambda: (1,))
        m = re.match(r'insert into zr\."(\w+)" as t\(id,project_id,(.*?)\) values', sql)
        if m:
            columns = ['id','project_id',*re.findall(r'"(\w+)"', m[2])]
            records.setdefault(m[1], []).append(dict(zip(columns, values, strict=True)))
        return MagicMock()

    connection.execute.side_effect = execute
    with patch.object(register, 'reviews', return_value=reviews):
        register.sync(connection, PROJECT, dict(rows=rows))
    return records, connection.execute.call_args_list


class SignoffTests(unittest.TestCase):
    def setUp(self):
        self.row = origins.ledger(with_award(documents()))['rows'][0]
        self.row['review'] = register.status(self.row, None)
        context = Flask(__name__).test_request_context('/api/origins', method='POST')
        context.push()
        self.addCleanup(context.pop)
        g.c = MagicMock()
        g.p = PROJECT

    def vote(self, decision='待律师复核', role='operator', login='staff1', **overrides):
        g.user = {'level':role}
        g.name = {'operator':'handler', 'lawyer':'reviewer'}.get(role, role)
        g.principal_login = login
        current = self.row['review']
        g.body = dict(proposal(self.row), decision=decision, reason='原件及付款人已核实',
                      rev=current['rev'], fingerprint=current['fingerprint'])
        g.body.update(overrides)
        self.assertEqual(register.decide(self.row)['state'], decision)
        params = g.c.execute.call_args.args[1]
        pid, number, rev, fingerprint, state, actor, original, reason, payload = params
        self.assertEqual((pid, number, rev, state, actor, original),
                         (PROJECT, self.row['number'], current['rev']+1, decision, g.name, login))
        self.row['review'] = register.status(self.row, dict(rev=rev, fingerprint=fingerprint, state=state,
                                             principal_login=original, reason=reason, fields=payload.obj))
        return payload.obj

    def test_server_calculation_and_locked_proposal(self):
        fields = self.vote()
        self.assertEqual(fields['basis'],365)
        self.assertEqual(fields['interest'], '6000.00')
        self.assertEqual(fields['amount'], '106009.01')
        self.assertEqual(set(fields['versions']), {key(i) for i in (10,11,12,13)})
        self.assertEqual(fields['feeFile'],key(13))
        # Changing the display period during legal review may not change the submitted amount.
        other = origins.ledger(with_award(documents()), '2024-02-01')['rows'][0]
        other['review'] = register.status(other, self.row['review'])
        self.row = other
        signed = self.vote('通过', 'lawyer', 'reviewer2', fee='999.99', owner='客户B')
        self.assertEqual(signed, fields)
        with self.assertRaises(Forbidden):
            self.vote('通过', 'lawyer', 'reviewer2')
        self.assertEqual(g.c.execute.call_count, 2)

    def test_signed_year_basis_replays_exactly(self):
        for basis, expected in [(360,'6083.33'),('365','6000.00'),(366,'5983.61')]:
            with self.subTest(basis=basis):
                row = dict(self.row,basis=basis,interest=expected)
                fields = register.proposal(row,dict(proposal(row),basis='300'))
                self.assertEqual(fields['basis'],int(basis))
                self.assertEqual(fields['interest'],expected)
                records,_ = projected([row], {'A1':approved(row)})
                calc = records['calculation'][0]
                self.assertEqual(calc['base'],int(basis))
                self.assertIn('÷ '+str(basis),calc['formula'])
                self.assertEqual(calc['raw'],Decimal(6000)*365/int(basis))
                self.assertEqual(calc['rounded'],expected)

    def test_invalid_or_disputed_year_basis_never_becomes_a_claim(self):
        for change in [dict(basis=b) for b in ('',0,364,360.5,'Actual/Actual',True)]+[dict(basisConflict=True)]:
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError,'年基数'):
                    register.proposal(dict(self.row,**change), proposal(self.row))
                old = approved(self.row)
                old['fields'].update(change)
                records,_ = projected([self.row], {'A1':old})
                self.assertNotIn('line',records)
        legacy = approved(self.row)
        del legacy['fields']['basis']
        records,_ = projected([self.row], {'A1':legacy})
        self.assertEqual(records['calculation'][0]['base'],365)

    def test_separation_of_duties_and_return(self):
        for role in ('reader','lawyer'):
            with self.assertRaises(Forbidden):
                self.vote(role=role)
        self.vote()
        for decision, role, login in [('通过','admin','admin'), ('退回','operator','staff2'),
                                      ('通过','lawyer','staff1'), ('待律师复核','operator','staff2')]:
            with self.assertRaises(Forbidden):
                self.vote(decision, role, login)
        self.vote('退回', 'lawyer', 'reviewer2')
        self.assertEqual(self.vote(fee='0')['amount'], '106000.00')
        self.assertEqual(g.c.execute.call_count, 3)

    def test_project_reviewer_access_is_rechecked_after_revocation(self):
        app = Flask(__name__)
        catalog = {'zr_project_000000000001':dict(owner='staff1', cloud=False)}
        project_access.install(app,lambda:catalog,lambda item:item['owner']==g.name)
        grant = app.view_functions['project_reviewers']
        name = next(iter(catalog))
        for actor, project, expected in [('staff1',name,True),('staff2',name,False),
                                          ('staff1','zr_project_000000000002',False)]:
            with app.test_request_context('/api/project-reviewers',method='POST',
                                          headers={'X-Desk-Project':project}):
                g.c, g.p, g.name = MagicMock(), PROJECT, actor
                g.user = dict(level='operator')
                g.c.execute.return_value.fetchall.return_value = [dict(login='lawyer1',granted=False)]
                g.body = dict(login='lawyer1',enabled=True)
                if expected:
                    self.assertEqual(grant(),dict(ok=True))
                    self.assertEqual(g.c.execute.call_args.args[1],(PROJECT,name,'lawyer1',actor,True))
                    g.body['login'] = 'not_a_reviewer'
                    with self.assertRaises(BadRequest):
                        grant()
                else:
                    with self.assertRaises(Forbidden):
                        grant()
                    g.c.execute.assert_not_called()
        g.user, g.name = dict(level='lawyer'), 'lawyer1'
        g.c.execute.return_value.fetchone.side_effect = [dict(enabled=True),dict(enabled=False),None]
        self.assertFalse(project_access.granted(name,dict(owner='lawyer1')))
        self.assertTrue(project_access.granted(name))
        self.assertEqual(g.c.execute.call_args.args[1],(name,PROJECT,'lawyer1'))
        self.assertFalse(project_access.granted(name))
        self.assertFalse(project_access.granted('zr_project_000000000002'))

    def test_stale_and_invalid_submission_never_writes(self):
        for changes, response in [({'rev':1}, Conflict), ({'fingerprint':'stale'}, Conflict),
                                  ({'displayUntil':'2024-01-01'},Conflict),({'displayInterest':'60'},Conflict),
                                  ({'fee':'9.00'},Conflict),({'feeFile':key(14)},Conflict),
                                  ({'reason':'短'}, BadRequest), ({'fee':'1e2'}, Conflict),
                                  ({'fee':'-1'}, Conflict), ({'fee':'0.001'}, Conflict),
                                  ({'owner':'客户B'}, Conflict), ({'payment':key(62)}, Conflict)]:
            with self.subTest(changes=changes), self.assertRaises(response):
                self.vote(**changes)
        g.c.execute.assert_not_called()

    def test_duplicate_upload_order_is_irrelevant_but_version_change_invalidates_vote(self):
        docs = documents()
        docs.append(dict(docs[2], file=key(15), value='30000.00'))
        self.row = origins.ledger(docs)['rows'][0]
        self.row['review'] = register.status(self.row, None)
        fields = self.vote()
        self.assertIn(key(15), fields['versions'])
        current = self.row['review']
        same = origins.ledger(list(reversed(docs)))['rows'][0]
        self.assertEqual(register.status(same,current)['state'], '待律师复核')
        for i in range(len(docs)):
            changed = docs[:]
            changed[i] = dict(changed[i], file=key(25+i))
            row = origins.ledger(changed)['rows'][0]
            state = register.status(row,current)
            self.assertEqual((state['state'],state['rev']), ('证据变化，需重核',1))
            self.assertNotIn('fields',state)

    def test_conflicts_missing_proofs_and_tampered_amounts(self):
        for changes in [dict(conflicts=['利率冲突']), dict(proof=None), dict(shares='90000'),
                        dict(rate=''), dict(interest='200.22'), dict(until='2023-12-31')]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                register.proposal(dict(self.row, **changes), proposal(self.row))

    def test_unidentified_holder_cannot_override_known_payer(self):
        row = origins.ledger(documents(owner=None))['rows'][0]
        with self.assertRaises(ValueError):
            register.proposal(row, dict(proposal(row), owner='客户B'))
        with self.assertRaises(ValueError):
            register.proposal(row, proposal(row))

    def test_alias_material_binds_only_exact_contract_and_current_version(self):
        docs = with_award(documents(owner=None))
        crosswalk = register.alias_document([['文本 · 行1','客户代号对照表'],
            ['文本 · 行2','合同编号：A1，客户代号：客户A']], '实名信息已移除.txt')
        self.row = origins.ledger(docs+[dict(crosswalk,file=key(49))])['rows'][0]
        self.assertIsNone(self.row['owner'])
        self.assertEqual(self.row['ownerCandidate'],'客户A')
        self.row['review'] = register.status(self.row,None)
        with self.assertRaises(Conflict):
            self.vote(owner='客户B')
        fields = self.vote()
        self.assertIn(key(49),fields['versions'])
        self.assertFalse(self.row['review']['canReview'])
        self.vote('通过','lawyer','second')
        old = self.row['review']
        records,_ = projected([self.row], {'A1':old})
        self.assertEqual(records['line'][0]['amount'],'106009.01')
        self.assertTrue(any(a['file']==key(49) and a['locator']=='文本 · 行2' for a in records['anchor']))
        for sources in ([], [dict(crosswalk,file=key(50))]):
            replacement = origins.ledger(docs+sources)['rows'][0]
            self.assertEqual(register.status(replacement,old)['state'],'证据变化，需重核')
        other = origins.ledger(documents('AA1',owner=None)+[dict(crosswalk,file=key(49))])['rows'][0]
        self.assertNotIn('ownerCandidate',other)

    def test_blank_contracts_do_not_merge_and_conflicting_aliases_block_review(self):
        rows = origins.ledger(documents('A1',None)[:2]+documents('A2',None,20)[:2])['rows']
        entries,_ = projected(rows,{})
        self.assertEqual(len({v['holder'] for v in entries['contract']}),2)
        cells = [['表!A1','客户代号对照表'],['表!A2','合同编号'],['表!B2','客户代号'],
                 ['表!A3','A1'],['表!B3','T-001'],['表!A4','A1'],['表!B4','客户A'],
                 ['表!A5','A2'],['表!B5','某某某'],['表!A6','A3'],['表!B6','123456789012345678']]
        data = register.alias_document(cells,'映射.xlsx')
        self.assertEqual(data['unresolvedCount'],2)
        self.assertEqual(data['entries'][0]['locator'],'表!B3')
        self.assertEqual(register.alias_document(cells,'计算底稿.xlsx'),{})
        conflict = origins.ledger(documents()+[dict(data,file=key(77))])['rows'][0]
        self.assertIn('客户代号冲突',conflict['conflicts'])
        with self.assertRaises(ValueError):
            register.proposal(conflict,proposal(conflict))

    def test_household_export(self):
        def line(i, owner):
            return dict(file=key(i), trustee='示例信托有限公司',review=dict(state='通过',fields=dict(owner=owner)))
        a,b,c = line(44,'客户A'), line(45,'客户B'), line(46,'客户A')
        self.assertEqual(origins.final_group([a,c], None), [a,c])
        self.assertEqual(origins.final_group([a,b,c], c['file']), [a,c])
        self.assertEqual(origins.final_group([a,b,c], b['file']), [b])
        for reference in (None, key(56)):
            with self.assertRaises(Conflict):
                origins.final_group([a,b,c], reference)
        b['review']['state'] = '待律师复核'
        with self.assertRaises(Conflict):
            origins.final_group([a,b,c], a['file'])

    def test_export_endpoint_uses_signed_values_for_one_household(self):
        b=documents(number='B1', owner='客户B', first=20)
        b[-1]['payer']='客户B'
        docs = with_award(documents()) + with_award(b,'客户B',20)
        reviews = {}
        for row in origins.ledger(docs)['rows']:
            fields = register.proposal(row, dict(proposal(row), owner=row['owner']))
            reviews[row['number']] = dict(state='通过', rev=2, fingerprint=register.fingerprint(row),
                                           fields=fields)
        records = [dict(id=d['file'], data=d, filename='示例.pdf', size_bytes=120) for d in docs]
        template = Workbook()
        template.active.append(['序号','客户代号','合同编号','产品','本金','利息','费用','申报金额'])
        source = BytesIO()
        template.save(source)
        source.seek(0)
        from form_export import looks_like_form
        fragments=[('Sheet!'+cell.coordinate,cell.value) for cell in template.active[1]]
        records.append(dict(id=key(57), filename='机构附件一.xlsx', size_bytes=source.getbuffer().nbytes,
                            sha256='3'*64, legacy_id=None, data={'formCandidate':looks_like_form(fragments)}))
        route = '/api/origins?template='+key(57)+'&confirmed=1&group='+key(20)+'&cutoff=2024-02-01'
        route+='&scope='+origins.export_scope(origins.ledger(docs)['rows'])
        with Flask(__name__).test_request_context(route), patch.object(register, 'reviews', return_value=reviews), \
                patch('case_store.fetch', return_value=source):
            g.user = dict(level='operator')
            g.p = PROJECT
            g.c = MagicMock()
            posted = [dict(file=key(i),seq=i,principal=Decimal('100000'),interest=Decimal('6000'),
                           fee=Decimal('9.01'),amount=Decimal('106009.01'),owner=name,start='2024-01-01',
                           until='2024-12-31',base=365,rate=Decimal('0.06'),
                           number=number,kind='份额',units=Decimal('100000'),price=Decimal('100000'),
                           seller=None,acquired='2024-01-01',
                           debits=[[reviews[number]['fields']['payment'],'100000','100000','2024-01-01',True]])
                      for i,name,number in [(10,'客户A','A1'),(20,'客户B','B1')]]
            g.c.execute.return_value.fetchall.side_effect = [records,posted]
            g.c.execute.return_value.fetchone.side_effect = [dict(n=0), None]
            response = origins.endpoint()
            response.direct_passthrough = False
            with response:
                rows = list(load_workbook(BytesIO(response.get_data())).active.values)
        self.assertEqual(rows[1:], [(1,'客户B','B1','测试信托1号',100000,6000,9.01,106009.01)])

    def test_pending_material_blocks_votes_and_signed_export(self):
        for method, path, role in [('POST','/api/origins','operator'), ('POST','/api/origins','lawyer'),
                                   ('GET','/api/origins?confirmed=1&template='+key(57),'operator')]:
            with self.subTest(method=method,role=role), Flask(__name__).test_request_context(path,method=method), \
                    patch.object(register, 'decide') as decide, patch('case_store.fetch') as fetch:
                g.user, g.p, g.c = dict(level=role), PROJECT, MagicMock()
                g.c.execute.return_value.fetchall.return_value = []
                g.c.execute.return_value.fetchone.return_value = dict(n=1)
                with self.assertRaisesRegex(Conflict,'未完成建档'):
                    origins.endpoint()
                decide.assert_not_called()
                fetch.assert_not_called()

    def test_only_approved_claims_and_correct_rate_page(self):
        records, _ = projected([self.row], {})
        self.assertIn('lot',records)
        self.assertNotIn('line',records)
        self.assertNotIn('claim',records)
        self.assertNotEqual(records['payment'][0]['payee'], DEBTOR)
        review = approved(self.row)
        records, _ = projected([self.row], {'A1':review})
        self.assertEqual(records['line'][0]['amount'], '106009.01')
        self.assertEqual(records['mapping'][0]['status'], '已确认')
        calc = records['calculation'][0]
        self.assertEqual((calc['file'], calc['cell'], calc['rate']), (key(11),'第1页',Decimal('0.06')))
        stale, _ = projected([dict(self.row,proof=key(15))], {'A1':review})
        self.assertNotIn('line',stale)

    def transfer(self):
        row = dict(self.row,source='转让',fullTransfer=True,priorHolder='客户B',originalOwner='客户B',
                   trustee='示例信托有限公司',price='94000.00',shares='76000.50',acquired='2023-12-30')
        row['paymentCandidates']=[dict(row['paymentCandidates'][0],payer='客户A',payee='客户B',
                                       day='2023-12-30',value=row['price'])]
        row['review']=register.status(row,None)
        return row

    def test_transfer_preserves_price_units_principal_and_distinct_counterparties(self):
        self.row=self.transfer()
        submitted=self.vote(price='1.00',priorHolder='客户C')
        self.assertEqual(submitted['price'],'94000.00')
        self.assertEqual(submitted['priorHolder'],'客户B')
        signed=self.vote('通过','lawyer','second')
        self.assertEqual(submitted,signed)
        result,_=projected([self.row],{'A1':self.row['review']})
        lot,position,tx,claim=[result[k][0] for k in ('lot','position','payment','claim')]
        self.assertEqual((lot['acquired'],position['day']),('2023-12-30','2023-12-30'))
        self.assertEqual(result['calculation'][0]['start'],'2024-01-01')
        self.assertEqual(tx['payee'],lot['prior_holder'])
        self.assertEqual(tx['payer'],position['holder'])
        self.assertEqual(tx['payer'],claim['owner'])
        self.assertNotEqual(tx['payee'],claim['against'])
        self.assertNotEqual(tx['payer'],tx['payee'])
        self.assertEqual(claim['against'],result['product'][0]['trustee'])
        self.assertEqual((tx['amount'],lot['price'],result['match_record'][0]['portion']),('94000.00',)*3)
        self.assertEqual((position['closing'],lot['units'],result['mapping'][0]['units']),('76000.50',)*3)
        self.assertEqual(result['mapping'][0]['portion'],'100000.00')
        self.assertEqual(result['line'][0]['amount'],'106009.01')
        self.assertIn('受让本金及起息依据',{r['purpose'] for r in result['citation']})
        wrong=approved(self.row)
        wrong['fields']['price']='100000.00'
        stale,_=projected([self.row],{'A1':wrong})
        self.assertNotIn('line',stale)
        self.assertNotEqual(stale['payment'][0]['payee'],lot['prior_holder'])

    def test_transfer_terms_from_synthetic_documents_through_to_signoff(self):
        contract,_,payment = documents(number='1234567890123456-E-12345678', owner='客户B')
        contract['product']='合成1号'
        words=('转让确认书 合同编号：1234567890123456-E-12345678 中融合成1号集合资金信托计划 '
               '转让方：客户B，受让方：客户A，转让方式：全额，转让对价：94000.00元，受让本金：100000.00元，'
               '受让份额：76000.50份，转让确认日：2023-12-30，受让起息日：2024-01-01。')
        confirmation=origins.parse([('第1页',words)])
        payment.update(purpose='受让合成1号',value='94000.00',payee='客户B',days=['2023-12-30'])
        docs=with_award([contract,dict(confirmation,file=key(11)),payment])
        row=origins.ledger(docs,'2024-12-31')['rows'][0]
        self.assertEqual((row['priorHolder'],row['owner']), ('客户B','客户A'))
        review=approved(row)
        current=origins.ledger(docs)['rows'][0]
        records,_=projected([current],{current['number']:review})
        self.assertEqual(records['line'][0]['amount'],'106009.01')
        self.assertEqual(records['payment'][0]['amount'],'94000.00')
        self.assertEqual(records['payment'][0]['payee'],records['lot'][0]['prior_holder'])

    def test_transfer_requires_one_complete_assignment_and_verified_payment(self):
        row=self.transfer()
        pay=row['paymentCandidates'][0]
        changes=[dict(fullTransfer=False),dict(fullTransfer=None),dict(priorHolder=None),dict(priorHolder='客户A'),
                 dict(originalOwner='客户C'),dict(acquired=None),dict(acquired='2024-01-32'),dict(price='0'),
                 dict(price=None),dict(shares='-100'),dict(owner=None,ownerCandidate='客户A'),
                 dict(proofChoices=[key(33),key(34)]),dict(paymentCandidates=[pay,dict(pay,id=key(55))])]
        changes.extend(dict(paymentCandidates=[dict(pay,**delta)]) for delta in [
            dict(value=row['principal']),dict(eligible=False),dict(day=None),dict(file=None),dict(payer=None),
            dict(payee=None),dict(payee=row['trustee']),dict(payer='客户C'),dict(payee='客户C')])
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                register.proposal(dict(row,**change),proposal(row))
        missing,_=projected([dict(row,acquired=None)],{})
        self.assertNotIn('position',missing)
        self.assertNotIn('claim',missing)

    def test_payment_owner_does_not_depend_on_contract_order(self):
        conflict = documents(number='A0', owner='客户B', first=20)[:2]
        failed, valid = origins.ledger(conflict + documents())['rows']
        self.assertFalse(failed['paymentCandidates'][0]['eligible'])
        review = approved(valid)
        for rows in ([failed,valid],[valid,failed]):
            records, _ = projected(rows, {'A1':review})
            self.assertEqual(len(records['payment']), 1)
            holder = next(c['holder'] for c in records['contract'] if c['number']=='A1')
            self.assertEqual(records['payment'][0]['payer'], holder)
            self.assertEqual(records['payment'][0]['payee'], records['claim'][0]['against'])
            self.assertNotEqual(records['payment'][0]['payee'], DEBTOR)

    def test_empty_current_versions_retires_only_generated_entries(self):
        archived = {UUID(int=i) for i in range(60,63)}
        records, calls = projected([], {}, archived)
        self.assertFalse(records)
        updates = [call.args[1] for call in calls if 'set archived_at=now()' in str(call.args[0])]
        self.assertEqual(len(updates), 1)
        self.assertEqual((updates[0][0],set(updates[0][1])), (PROJECT,archived))
        self.assertFalse(any('delete from' in str(c.args[0]).lower() for c in calls))

    def test_cancelled_payment_releases_allocation_before_reapproval(self):
        for active in (False, True):
            reviews = {'A1':approved(self.row)} if active else {}
            _, calls = projected([self.row], reviews)
            release = next(i for i,c in enumerate(calls) if 'update zr.match_record' in str(c.args[0]))
            stmt,args = calls[release].args
            self.assertIn("status='reversed'",stmt)
            self.assertIn("o.source_key like 'origin:",stmt)
            self.assertEqual(args,(PROJECT,['origin:A1:'+self.row['paymentId']] if active else []))
            for i,call in enumerate(calls):
                if 'insert into zr.object' in str(call.args[0]):
                    self.assertLess(release,i)


if __name__=='__main__':
    unittest.main()
