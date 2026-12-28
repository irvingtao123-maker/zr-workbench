"""No HTTP, SQL, live project, environment, username or authorization token."""
from copy import deepcopy
from unittest import TestCase
from cloud7.smoke import Inconsistent, validate, verify_database


def sample():
    task = dict(id='t',status='办理中')
    milestones = [dict(id='x',tasks=[task])]
    row = dict(number='a',review=dict(state='待经办'),principal='100.00',rate='5',
               start='2025-01-01',until='2026-01-01',days=365,interest='5',subtotal='105')
    return {
        'home':dict(project='阶段',milestones=milestones,drafts=dict(n=1,principal='100'),
                    stats=dict(docs=1,lines=0,pending=1,total=None)),
        'list/tasks':dict(project='阶段',items=[task],milestones=deepcopy(milestones)),
        'list/files':dict(items=[dict(doc='a')]),
        'list/claims':dict(items=[]),
        'origins':dict(rows=[row],total='100',confirmed=0,confirmedTotal=0),
        'checks':dict(lines=[],totals={}),
        'trace':dict(legs=[],nodes=[],scopeOnly=True),
        'incoming':dict(items=[]),
        'revision_before':dict(rev='100'),
        'revision':dict(rev='100'),
    }


class SmokeTests(TestCase):
    def test_pending_imported_tasks_count_once(self):
        data=sample()
        for task in [data['list/tasks']['items'][0],data['home']['milestones'][0]['tasks'][0],data['list/tasks']['milestones'][0]['tasks'][0]]:
            task['status']='预置待核'
        validate(data)
        data['home']['stats']['pending']=0
        with self.assertRaisesRegex(Inconsistent,'pending_count'):validate(data)

    def test_metrics(self):
        data=sample()
        self.assertEqual(validate(data,dict(lines=0,drafts=1,docs=1))['principal'],100)
        with self.assertRaisesRegex(Inconsistent,'unexpected_metric'):
            validate(data,dict(principal='100.01'))

    def test_explicit_basis(self):
        data=sample()
        row=data['origins']['rows'][0]
        row.update(basis=360,interest='5.07',subtotal='105.07')
        self.assertEqual(validate(data)['principal'],100)
        row.update(basisConflict=True)
        with self.assertRaisesRegex(Inconsistent,'invalid_basis'):validate(data)

    def test_approved(self):
        data=sample()
        row=data['origins']['rows'][0]
        row.update(review=dict(state='通过',fields=dict(amount='106',fee='1',principal='100',interest='5',payment='q')),
                   paymentCandidates=[dict(id='q',eligible=True,value='100')])
        data['origins'].update(confirmed=1,confirmedTotal='106')
        data['list/claims']['items'].append(dict(origin='原件复核',amount='106',fee='1',interest='5',principal='100'))
        data['home']['stats'].update(lines=1,total='106')
        self.assertEqual(validate(data)['confirmed'],1)
        row['paymentCandidates'][0]['eligible']=False
        with self.assertRaisesRegex(Inconsistent,'payment_association'):
            validate(data)

    def test_legacy(self):
        data=sample()
        record=dict(seq=1,label='示例',origin='申报',amount='101',principal=100,fee=None,interest=1)
        data['list/claims']['items'].append(record)
        data['home']['stats'].update(lines=1,total='101')
        data['checks'].update(lines=[dict(record)],totals=dict(record,fee=0,gap=1,declared=102))
        leg=dict(record,seq=1,paid='100',change='1')
        data['trace']=dict(legs=[leg],plan=dict(sequences=[1]),totals=dict(leg,fee=0))
        self.assertEqual(validate(data)['amount'],101)
        data['trace']['totals']['paid']='101'
        with self.assertRaisesRegex(Inconsistent,'trace_paid'):
            validate(data)

    def test_read_only_and_fail_closed(self):
        from unittest.mock import Mock
        responses = [[('id',)], (1,), [(100,)], (1,1,1), (1,0), (1,), (0,0)]
        def execute(sql,args=()):
            self.assertTrue(sql.lstrip().startswith('select '))
            row=responses.pop(0)
            return Mock(fetchone=lambda:row,fetchall=lambda:row)
        connection=Mock()
        connection.execute.side_effect=lambda q,*a: None if q=='set transaction isolation level repeatable read read only' else execute(q,*a)
        self.assertEqual(verify_database(connection),dict(docs=1,drafts=1,confirmed=0))
        self.assertEqual(connection.execute.call_args_list[0].args[0],'set transaction isolation level repeatable read read only')
        self.assertFalse(responses)
        responses.extend([[('id',)], (1,), [(100,)], (1,1,1), (1,0), (2,)])
        with self.assertRaisesRegex(Inconsistent,'missing_draft'):
            verify_database(connection)

    def test_swapped_rows_same_total(self):
        data=sample()
        first=dict(seq=1,label='示例1',origin='申报',amount=11,principal=10,interest=1,fee=None)
        second=dict(seq=2,label='示例2',origin='申报',amount=22,principal=20,interest=2,fee=None)
        data['list/claims']['items']=[first,second]
        data['home']['stats'].update(lines=2,total='33')
        data['checks'].update(lines=[dict(first,principal=20),dict(second,principal=10)],
                              totals=dict(amount=33,principal=30,interest=3,fee=0,gap=0,declared=33))
        with self.assertRaisesRegex(Inconsistent,'check_rows'):
            validate(data)

    def test_failed_updates(self):
        data=sample()
        for where,key,value,code in [
            (data['home']['stats'],'pending',0,'pending_count'),
            (data['home']['stats'],'docs',2,'document_count'),
            (data['home']['milestones'][0],'tasks',[],'milestone_links'),
            (data['origins']['rows'][0],'interest','4.99','interest_and_subtotal'),
            (data['origins'],'total',0,'draft_principal'),
            (data['revision'],'rev','101','changed_revision'),
        ]:
            before=where[key]
            where[key]=value
            with self.assertRaisesRegex(Inconsistent,code):
                validate(data)
            where[key]=before
