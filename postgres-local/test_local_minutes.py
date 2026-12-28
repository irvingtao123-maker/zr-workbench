"""Synthetic only. No project connection, uploads or model calls."""
import datetime
import unittest
import uuid
from unittest.mock import MagicMock,patch

import minutes_ai as m
from meeting_flow import describe


class LocalMinutes(unittest.TestCase):
    def test_prior_notice_keys_and_manual_work(self):
        tasks=[dict(id=i,node='claim-meeting',title='通知',step='手工登记',rev=1,status='待办理',
                    reason='由脱敏纪要提取，待核实') for i in ['p','q','r']]
        tasks[1].update(rev=2,status='办理中')
        def replay(second):
            docs=[]
            for i,q in zip('pqr',['一债会时间暂未确定','等待第一次债权人会议的通知',second]):
                fact=m.local_events(q)[0]
                docs.append(dict(day='2025-01-01',title='测试',edition=1,file=uuid.uuid4(),facts=[dict(fact,task=i)]))
            visible=[dict(t) for t in tasks]
            with patch.object(m,'records',return_value=docs):m.apply(None,visible,[])
            return [t['id'] for t in visible]
        self.assertEqual(replay('还要跟踪债权人会议通知'),['q'])
        self.assertEqual(replay('等待第二次债权人会议的通知'),['q','r'])
        self.assertFalse(m.local_events('未确定能查到哪些底层资产'))
        self.assertEqual(m.local_events('会重新开启债权人申报')[0]['state'],'等待')

    def test_only_direct_actions_and_literal_evidence(self):
        body=('第一轮甲产品尚未收到正式申报回执。请继续核实债权审核结果。'
              '演示如何跟踪申报期限。建议取得正式申报回执。若已收到正式申报回执则登记。'
              '申报材料是否已收到？本次会议需讨论页面展示。'
              '经办律师已经申报。项目组还要跟踪申报期限、债权人会议。')
        facts=m.local_events(body)
        self.assertEqual([(i['topic'],i['state']) for i in facts],
            [('receipt','等待'),('review','行动'),('receipt','进展'),('refile','行动'),('notice','行动')])
        for item in facts:
            self.assertIn(item['quote'],body)
            self.assertEqual(bool(item['action']),item['state'] in ('行动','等待'))
        self.assertEqual(m.scope(facts[0]),('甲产品','第一轮'))

    def test_no_completion_by_implication(self):
        for q in ['甲产品尚未收到申报回执','甲产品已经提交了申报材料','乙产品已收到律师电话回复',
                  '甲产品和乙产品已取得正式申报回执','是否已取得正式申报回执',
                  '提议跟踪甲产品申报期限','已收到对方询问申报回执的邮件',
                  '甲产品已收到申报回执复印件但尚需查明真伪','甲产品已收到申报回执但又撤回']:
            self.assertFalse([f for f in m.local_events(q) if f['state']=='办结'],q)

    def test_mixed_predicates_keep_their_own_topics(self):
        facts=m.local_events('管理人确认三方合并重整、债权人会议日期尚未确定。')
        self.assertEqual([(i['topic'],i['state']) for i in facts],[('scope','进展'),('notice','等待')])
        self.assertTrue(all('重整' not in f['quote'] for f in facts if f['action']))

    def test_reverse_order_repeat_and_scope(self):
        pid=uuid.uuid4()
        docs=[]
        tasks={}
        db=MagicMock()
        def execute(query,args):
            if 'insert into zr.task' in query:
                key,title,_=args
                tasks[key]=dict(id=key,title=title,step='手工登记',rev=1,node='claim-filing',
                                status='待办理',reason='由脱敏纪要提取，待核实')
            if 'select 1 from zr.task' in query:return MagicMock(fetchone=lambda:tasks.get(args[-1]))
        db.execute.side_effect=execute
        for day,text in [('2025-02-02','甲产品已收到正式申报回执。'),
                          ('2025-02-01','甲产品尚未收到正式申报回执。乙产品尚未收到正式申报回执。'),
                          ('2025-02-01','甲产品尚未收到正式申报回执。')]:
            facts=m.local_events(text)
            m.link(db,pid,'u',facts)
            docs.append(dict(day=day,file=uuid.uuid4(),title='反馈',edition=1,facts=facts,generation=m.LOCAL_GENERATION))
        node=dict(id='claim-filing',tasks=[],updates=[],sources=[])
        with patch.object(m,'records',return_value=docs):
            m.apply(None,list(tasks.values()),[node])
        self.assertEqual({x['title'][:3]:x['status'] for x in tasks.values()},{'甲产品':'已完成','乙产品':'办理中'})
        self.assertEqual(len(node['updates']),3)
        self.assertEqual(node['updates'][0]['source'],'本机原文提取')

    def test_policy_never_uses_remote_or_cached_events(self):
        data=dict(title='律师反馈2025-02-01',actor='u',project_id=uuid.uuid4(),
                  fragments=[['页','经办团队对项目的事实情况进行核对。甲产品尚未收到正式申报回执。']])
        for state in ['private_pending','private_inactive']:
            with patch.object(m,'source',return_value=dict(data,policy=state)),patch.object(m,'extract_events') as ext:
                db=MagicMock()
                self.assertEqual(m.process(db,uuid.uuid4()),'private_done')
                ext.assert_not_called()
                self.assertFalse(any('select facts' in call.args[0] for call in db.execute.call_args_list))
                values=next(call.args[1] for call in db.execute.call_args_list
                            if 'insert into desk.minutes_ai' in call.args[0])
                self.assertIn('recheck=false',db.execute.call_args.args[0])
                self.assertEqual(db.execute.call_args.args[1][0],'private_done')
                self.assertEqual(values[4],datetime.date(2025,2,1))
                self.assertEqual(values[-1],m.LOCAL_GENERATION)
        with patch.object(m,'source',return_value=dict(data,policy='private')),patch.object(m,'extract_events') as ext:
            self.assertEqual(m.process(None,uuid.uuid4()),'private')
            ext.assert_not_called()

    def test_failed_job_retry_and_inactive_stay_local(self):
        file=uuid.uuid4()
        for result,expected in [(RuntimeError(),('private_failed','private_pending',file)),
                                ('inactive',('private_inactive',file))]:
            with patch.object(m.psycopg,'connect') as connect,patch.object(m,'process',side_effect=[result]),patch.object(m.logging,'warning'):
                db=connect.return_value.__enter__.return_value
                db.execute.return_value.fetchall.side_effect=[[],[dict(file=file,status='private_pending')]]
                m.tick('synthetic')
                self.assertEqual(db.execute.call_args.args[1],expected)
        self.assertIn('本机',describe(dict(title='会议纪要',status='private_failed',reason=None)))
        self.assertIsNone(describe(dict(title='普通合同',status='private_pending',reason=None,tries=0)))
