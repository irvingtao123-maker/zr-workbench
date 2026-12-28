"""Synthetic intake, status and amount regressions. No business data or model calls."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import MagicMock,patch
from decimal import Decimal
from uuid import uuid4
import minutes_ai as m
import govern
import desk_refresh as desk


class ReviewWorkflow(TestCase):
    def test_09_shared_refresh_events(self):
        c=MagicMock()
        with patch('origin_lifecycle.prepare'),patch('origin_register.prepare'),patch('meeting_flow.prepare'):
            desk.prepare(c)
        sql=[call.args[0] for call in c.execute.call_args_list]
        for name in ['desk.category','desk.note']:
            self.assertTrue(any('after insert or update or delete on '+name in q and 'desk.signal_update()' in q for q in sql))

    def test_22_parent_case_fold_without_false_matches(self):
        body='资产评估报告 评估日期：2025-02-12 评估金额：21元 前序编号：aB-321 '
        self.assertEqual(desk.read(body+'前序编号：AB-321')[3],'AB-321')
        self.assertIsNone(desk.read(body+'前序编号：AB-322'))

    def test_13_same_snapshot_for_detail_and_approval(self):
        bill=dict(seq=1,id=uuid4(),label='合成',file=uuid4(),declared=Decimal(11),
                  principal=Decimal(10),amount=Decimal(11),interest=Decimal(1),fee=Decimal(0))
        def evidence(kind,amount,f=None,seq=1):
            return dict(id=uuid4(),seq=seq,file=f or bill['file'],amount=Decimal(amount),
                pos='1',offset_start=0,fingerprint=str(uuid4()),checks=[],kind=kind,
                title=kind,review_state=None,unit='元',sha256='sha')
        evidence_set=[evidence(k,v) for k,v in [('本金',10),('利息',1),('申报金额',11),('诉讼费',0)]]
        evidence_set.append(evidence('底稿利息',1,uuid4()))
        other=evidence('底稿利息',2,uuid4(),2)
        versions=[]
        def rows(query,args=()):
            if 'from calculation c' in query:return versions
            if 'from line l join sheet' in query:return [bill]
            if 'select distinct file from desk.fact_source' in query:
                return [dict(file=x['file']) for x in evidence_set if x['kind']=='底稿利息']
            return []
        with patch.object(govern,'all_sources',side_effect=lambda _:deepcopy(evidence_set)), \
             patch.object(govern,'reference_sources',side_effect=lambda _,s:deepcopy([x for x in evidence_set if x['seq']==s])), \
             patch.object(govern,'current_reviews',return_value=({},{})),patch.object(govern.trace_data,'mapped_series',return_value=[]):
            def check():
                shown=govern.build(rows,'L1')
                submit=govern.build(rows,'L1',claim_revision=True)
                self.assertEqual(shown['stamp'],submit['stamp'])
                return shown
            first=check()
            self.assertIn('底稿重算',first['choices'])
            evidence_set.append(other)
            incomplete=check()
            self.assertNotIn('底稿重算',incomplete['choices'])
            self.assertNotEqual(first['stamp'],incomplete['stamp'])
            evidence_set.append(evidence('底稿利息',1,other['file']))
            self.assertIn('底稿重算',check()['choices'])
            versions.append(dict(claim_line=bill['id'],file=uuid4(),workbook=uuid4(),newer=True))
            self.assertNotIn('底稿重算',check()['choices'])
            versions.append(dict(versions[0],file=other['file'],newer=False))
            self.assertIn('底稿重算',check()['choices'])
            versions.append(dict(versions[0],file=uuid4(),newer=False))
            self.assertNotIn('底稿重算',check()['choices'])
            versions[-1]['workbook']=None
            self.assertNotIn('底稿重算',check()['choices'])

    def test_13_legacy_statement_cannot_drop_a_superseded_workbook(self):
        import claims,datetime as dt
        date=dt.date(2024,1,1)
        line=dict(id=1,seq=1,row1=2,row2=2,origin='购入',sheet_id=1,label='合成',file='doc',
                  declared=110,amount=110,principal=100,interest=10,fee=None,fee_raw='—')
        word=dict(period='2024.1.1-2024.12.31',rate=Decimal('.1'),name='合成',
                  principal=100,amount=110,interest=10,costs=0,feeRaw='—')
        row=dict(id=3,workbook='A',claim_line=1,file='a',newer=False,title='甲',base=365,
                 rate=Decimal('.1'),days=365,source_seq=1,cell='A2:J2',rounded=10,start=date,
                 cutoff=dt.date(2024,12,31),maturity=dt.date(2024,12,31))
        refs=[row]
        def rows(query,args=()):
            if 'from line l join sheet' in query:return [line.copy()]
            if 'from calculation c' in query:return refs
            return []
        def read(_,__,books):
            import openpyxl
            s=openpyxl.Workbook().active
            s.append(['序号','产品','本金','年基数'])
            end=dt.datetime(2024,12,31)
            s.append([1,'合成',100,'365天',.1,dt.datetime(2024,1,1),end,end,365,10])
            return dict(amount=110),{1:word},{k:s for k in books}
        with patch.object(claims,'read_sources',side_effect=read):
            self.assertEqual(claims.evaluate(rows,None)['totals']['calculated'],110)
            import center_worker
            conn=MagicMock()
            conn.execute.side_effect=lambda sql:MagicMock(fetchall=lambda:rows(sql))
            mapping,totals=center_worker.checks(conn)
            self.assertEqual(totals['calculated'],110)
            self.assertEqual(mapping['a']['SU!J2']['amount'],10)
            refs.append(dict(row,workbook='B',file='b',newer=True))
            result=claims.evaluate(rows,None)
            self.assertIsNone(result['totals']['calculated'])
            self.assertIsNone(result['totals']['recalc'])
            self.assertIn('底稿不一致',result['lines'][0]['flags'])
            refs.append(dict(row,workbook='B',file='b2'))
            self.assertEqual(claims.evaluate(rows,None)['totals']['calculated'],110)

    def test_15_notice_titles_do_not_invent_a_round(self):
        keys=set()
        for name,label in [('第一次债权人会议','第一次'),('第2次债权人会议','第二次'),
                           ('三债会','第三次'),('债权人会议','')]:
            q='等待'+name+'的通知及参会安排'
            event=dict(topic='notice',node='claim-meeting',title='会议',quote=q,action='跟进',state='等待')
            for fact in (m.validate({'events':[event]},q)[0],m.local_events(q)[0]):
                self.assertEqual(fact['action'],'确认'+label+'债权人会议是否已有通知及参会安排')
                keys.add(m.identity(fact))
        self.assertEqual(len(keys),4)
        self.assertEqual(m.scope(dict(topic='notice',quote='二债会'))[1],'第二次')

    def test_23_same_projection_no_minutes_disclosed(self):
        tasks=[];docs=[]
        for i,day,name,state in [(1,'01','一债会','等待'),(2,'01','二债会','等待'),
                (1,'02','第一次债权人会议','办结'),(2,'03','二债会','办结'),(2,'03','二债会','行动')]:
            if day=='01':
                tasks.append(dict(id=str(i),node='claim-meeting',title='开会',step='手工登记',rev=1,
                    reason=m.AUTO_REASON,status='待办理'))
            q='绝密样本'+name+'通知'
            f=dict(task=str(i),quote=q,title=q,topic='notice',action='核对通知' if state!='办结' else '',
                state=state,node='claim-meeting')
            docs.append(dict(day='2025-01-'+day,file=uuid4(),title='私密文件',edition=1,facts=[f]))
        for active,expected in [(docs,['已完成','办理中']),(docs[:2],['办理中','办理中']),(docs[:1],['办理中'])]:
            full=deepcopy(tasks);public=[dict(t,reason=None) for t in tasks]
            with patch.object(m,'records',return_value=deepcopy(active)):m.apply(None,full,[])
            reduced=[dict(day=r['day'],facts=m.public_status(r['facts'])) for r in active]
            self.assertNotIn('绝密样本',str(reduced))
            m.apply_reader(lambda *_:[dict(auto=['1','2'],docs=reduced)],public,[])
            self.assertEqual([t['status'] for t in public],expected)
            self.assertEqual([t['status'] for t in full],expected)
            for word in ['绝密样本','私密文件',m.AUTO_REASON,'feedbackFiles']:self.assertNotIn(word,str(public))
