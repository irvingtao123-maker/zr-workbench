"""Synthetic follow-up regressions. No network, uploads or database fixtures."""
import copy
import datetime
import unittest
import uuid
from unittest.mock import patch,MagicMock

import desk_refresh as register
import minutes_ai as minutes
from meeting_flow import describe,retry,related_tasks,check_current,current_tasks
import origin_lifecycle
from project_build import milestone,reconcile

class Intake(unittest.TestCase):
    def setUp(self):
        self.pid=uuid.uuid4()
        self.tasks={}
        self.docs=[]
        self.db=MagicMock()
        def execute(query,params):
            if 'insert into zr.task' in query:
                key,title,_=params
                self.tasks[key]=dict(id=key,title=title,step='手工登记',rev=1,node='claim-filing',
                                     status='待办理',reason='由脱敏纪要提取，待核实')
            if 'select 1 from zr.task' in query:
                return MagicMock(fetchone=lambda:self.tasks.get(params[-1]))
        self.db.execute.side_effect=execute

    def upload(self,day,*events):
        data=[dict(topic='receipt',node='claim-filing',title=q,quote=q,state=state,action='') for q,state in events]
        facts=minutes.validate({'events':data},'。'.join(x['quote'] for x in data))
        minutes.link(self.db,self.pid,'operator1',facts)
        self.docs.append(dict(day=day,file=uuid.uuid4(),title='纪要',edition=1,facts=facts))
        return facts

    def state(self):
        tasks=copy.deepcopy(list(self.tasks.values()))
        self.node=dict(id='claim-filing',tasks=[],updates=[],sources=[])
        with patch.object(minutes,'records',return_value=copy.deepcopy(self.docs)):
            minutes.apply(None,tasks,[self.node])
        return {t['title'].split(' · ')[0]:t['status'] for t in tasks}

    def test_reverse_older_and_current(self):
        close=self.upload('2025-12-20',('甲产品已取得正式申报回执','办结'))
        self.assertFalse(self.tasks)
        self.upload('2025-12-10',('甲产品尚待正式申报回执','等待'),('乙产品尚待正式申报回执','等待'))
        self.assertEqual(self.state(),{'甲产品':'已完成','乙产品':'办理中'})
        close[0].pop('task')  # A pre-migration closure had no task UUID.
        self.assertEqual(self.state(),{'甲产品':'已完成','乙产品':'办理中'})
        self.docs.reverse()
        self.assertEqual(self.state(),{'甲产品':'已完成','乙产品':'办理中'})
        self.docs.pop()   # A superseded document no longer contributes its closing evidence.
        self.assertEqual(self.state(),{'甲产品':'办理中','乙产品':'办理中'})

    def test_duplicate_round_and_manual(self):
        start=('甲产品第一轮等待正式申报回执','等待')
        self.upload('2025-12-01',start,start,('甲产品第二轮等待正式申报回执','等待'))
        self.upload('2025-12-02',start)
        self.assertEqual(len(self.tasks),2)
        self.upload('2025-12-03',('甲产品第二轮已取得正式申报回执','办结'))
        self.state()
        self.assertEqual(sorted(t['status'] for t in self.node['tasks']),['办理中','已完成'])
        for t in self.tasks.values():t.update(rev=2,status='待办理')
        self.state()
        self.assertTrue(all(t['status']=='待办理' for t in self.node['tasks']))

    def test_normalized_product_scoping_and_independent_sources(self):
        waiting=('律师反馈融睿01号尚待正式申报回执','等待')
        self.upload('2025-12-01',waiting)
        self.upload('2025-12-01',waiting)
        self.upload('2025-12-02',('已取得融睿1号正式申报回执','办结'))
        self.assertEqual(self.state(),{'融睿1号':'已完成'})
        self.assertEqual(len(self.node['updates']),2)
        self.assertEqual(len(self.node['updates'][-1]['files']),2)

    def test_quotes_and_same_day_conflict(self):
        self.upload('2025-12-03',('融睿1号已取得正式申报回执','办结'),('融睿1号尚待正式申报回执','等待'),
                    ('融睿11号尚待正式申报回执','等待'))
        self.assertEqual(self.state(),{'融睿1号':'办理中','融睿11号':'办理中'})
        self.assertEqual(len(self.node['updates']),3)

    def test_local_and_isolated_protocol(self):
        # Use the same packaged prompt slice in memory, without invoking deployment code.
        from pathlib import Path
        src=Path(minutes.__file__).read_text()
        helper='import re,json\n'+'\n'.join(l for l in src.splitlines() if l.startswith(('DATE=','BLOCK=','KIND=')))+'\n'+src[src.index('def prompt'):src.index('def relevant')]
        scope={}
        exec(helper,scope)
        body='甲产品尚待正式申报回执。乙产品收到电话通知'
        self.assertEqual(scope['prompt'](body),minutes.prompt(body))
        for events in (minutes.request_events,scope['request_events']):
            output=events(lambda question:dict(events=[dict(quote='1')]),body,True)
            self.assertEqual(output['events'][0]['quote'],'乙产品收到电话通知')
        self.assertIn('return request_events(deepseek_local.answer,body,retry)',src)
        self.assertTrue(scope['BLOCK'].search('银行卡号已隐藏'))

    def test_replacement_date(self):
        body='已收到正式申报通知，请联系律师核实递交结果及相关凭证。'
        for day in (1,15):
            self.assertEqual(minutes.inspect_text(f'律师反馈2025-06-{day}.txt',body),
                             ('ready',datetime.date(2025,6,day)))
        self.assertEqual(minutes.inspect_text('律师反馈2025-06-15.txt','2025年6月1日'+body)[0],'date')
        self.assertEqual(minutes.inspect_text('律师反馈2025-06-15.txt',body+'联系电话：13800138000')[0],'blocked')
        self.assertEqual(minutes.inspect_text('普通合同2025-06-15.txt',body)[0],'other')

    def test_explicit_omissions_even_when_model_returns_empty(self):
        body='团队已经申报。还要跟踪申报期限、债权人会议等程序事项。\n建议页面显示是否已收到申报回执。'
        added=minutes.checked_events([],body)
        self.assertEqual({x['topic'] for x in added if x['action']},{'notice','refile'})
        self.assertTrue(all(x['quote'] in body and x['method']=='check' for x in added))
        self.assertEqual(minutes.checked_events(added,body),added)
        self.assertEqual(minutes.inspect_text('法律意见 2025-03-05','九民会议纪要'+body)[0],'other')
        self.assertEqual(minutes.inspect_text('办结反馈 2025-03-05',body)[0],'ready')

    def test_quoted_display_instruction_is_not_case_progress(self):
        text='申报数与最终获确认金额应分列。'
        fact=dict(node='claim-feedback',topic='review',title='等审核结论',quote=text,action='跟进审核',state='等待')
        self.assertFalse(minutes.relevant(fact))
        with patch.object(minutes,'records',return_value=[dict(day='2025-01-05',file=uuid.uuid4(),title='会议记录',edition=1,facts=[fact])]):
            node=dict(id='claim-feedback',updates=[],sources=[])
            minutes.apply(None,[],[node])
            self.assertEqual(node['updates'],[])
        q='已取得债权审核结果，请按申请人分列。'
        self.assertTrue(minutes.relevant(dict(fact,quote=q)))
        self.assertEqual(len(minutes.validate(dict(events=[None,dict(fact,quote=q,state='进展',action=None)]),q)),1)

    def test_do_not_mix_deadline_and_record_date(self):
        text='会议记录 2025年 6月 8日\n经办人员目前仍需核实补正要求，补正截止日期为2025年6月12日。'
        self.assertEqual(minutes.inspect_text('会议记录-20250608.txt',text),('ready',datetime.date(2025,6,8)))
        self.assertEqual(minutes.inspect_text('会议记录-20250609.txt',text)[0],'date')
        self.assertEqual(minutes.inspect_text('会议记录',text.split('\n')[1])[0],'date')

    def test_later_older_and_duplicate_records_have_original_order(self):
        self.upload('2025-04-20',('甲产品尚待正式申报回执','等待'))
        self.upload('2025-03-18',('甲产品已取得正式申报回执','办结'))
        self.upload('2025-04-20',('甲产品尚待正式申报回执','等待'))
        tasks=list(self.tasks.values())
        n=dict(id='claim-filing',updates=[],sources=[])
        with patch.object(minutes,'records',return_value=self.docs):
            minutes.apply(None,tasks,[n])
        self.assertEqual(tasks[0]['feedbackState'],'等待')
        self.assertEqual([x['day'] for x in tasks[0]['feedbackTrail']],['2025-04-20','2025-03-18'])
        self.assertEqual(len(tasks[0]['feedbackFiles']),3)

    def test_linked_seed_recovers_after_removal_and_preserves_manual(self):
        k=uuid.uuid4()
        seed=dict(step='filing-request',id=k,title='取回正式收件回执',status='预置待核',node='claim-filing',
                  template=True,rev=1,assignee=None,reason=None)
        for date,q in [('2025-04-02','经办律师已取得正式申报回执'),('2025-04-01','经办律师尚待正式申报回执')]:
            facts=minutes.local_events(q)
            minutes.link(self.db,self.pid,'handler',facts,seeds={seed['step']:seed})
            self.assertEqual(facts[0]['task'],str(k))
            self.docs.append(dict(day=date,file=uuid.uuid4(),title='沟通',edition=1,handler='handler',facts=facts))
        self.db.execute.assert_not_called()
        def state(docs,**overrides):
            items=[dict(seed,**overrides)]
            n=dict(id='claim-filing',updates=[],sources=[])
            with patch.object(minutes,'records',return_value=copy.deepcopy(docs)):minutes.apply(None,items,[n])
            self.assertEqual(items[0]['status'],n['tasks'][0]['status'])
            return items[0]
        final=state(self.docs)
        self.assertEqual(final['status'],'已完成')
        self.assertEqual(len(final['feedbackFiles']),2)
        self.assertEqual(state(self.docs,rev=2,status='待办理')['status'],'待办理')
        self.assertEqual(state(self.docs[1:])['status'],'办理中')
        self.assertEqual(state([])['status'],'预置待核')
        self.assertIsNone(state([])['assignee'])
        self.assertEqual(state(self.docs[1:])['assignee'],'handler')
        safe=[dict(day=x['day'],facts=minutes.public_status(x['facts'])) for x in self.docs]
        reader=[dict(seed)]
        minutes.apply_reader(lambda *_:[dict(auto=[],docs=safe)],reader,[])
        self.assertEqual(reader[0]['status'],'已完成')
        self.assertNotIn('feedbackFiles',reader[0])

    def test_keep_product_contract_and_meeting_rounds_separate(self):
        seed={'meeting-check':dict(id='first',title='核实第一次债权人会议通知'),
              'filing-request':dict(id='receipt',title='补取申报回执')}
        for text,key in [('等待一债会正式会议通知','first'),('第一次债权人会议时间未确定','first'),
                         ('等待第二次债权人会议通知',None),('甲产品尚待正式申报回执',None),
                         ('合同编号AB99尚待正式申报回执',None),('经办律师尚待正式申报回执','receipt')]:
            self.assertEqual(minutes.matching_task(minutes.local_events(text)[0],seed),key,text)
        self.assertFalse(minutes.matching_task(dict(topic='scope',quote='合并程序中的处理口径'),seed))
        self.assertEqual(minutes.scope(dict(topic='review',quote='管理人拟于第一次债权人会议宣布结果',subject='管理人',round='第一次')),('',''))

    def test_false_completion_is_not_applied_to_a_different_obligation(self):
        for quote in ['已收到对方询问收件回执的邮件','已收到律师电话答复并已确认','已取得收件回执但已撤回',
                      '经办律师已经提交了申报材料','是否已经取得正式收件回执','已收到收件回执复印件']:
            event=dict(node='claim-filing',quote=quote,topic='receipt',title='跟进',state='办结',action='')
            self.assertFalse(any(x['state']=='办结' for x in minutes.validate({'events':[event]},quote)))

    def test_closed_and_conflicting_statuses_same_day(self):
        self.upload('2025-04-25',('甲产品尚待正式申报回执','等待'))
        self.upload('2025-04-25',('甲产品已取得正式申报回执','办结'))
        self.upload('2025-04-25',('甲产品尚待正式申报回执','等待'))
        self.assertEqual(self.state(),{'甲产品':'办理中'})
        self.assertEqual(self.node['tasks'][0]['feedbackState'],'冲突')
        self.assertTrue(all(x['conflict'] for x in self.node['updates']))
        self.upload('2025-04-26',('甲产品已取得正式申报回执','办结'))
        self.assertEqual(self.state(),{'甲产品':'已完成'})
        self.assertEqual([x['conflict'] for x in self.node['updates']],[False,True,True])

    def test_only_a_receipt_does_not_close_a_request_for_both_documents(self):
        seed=dict(id=uuid.uuid4(),title='取回正式提交件及回执')
        facts=minutes.local_events('律师团队已取得正式申报回执。')
        minutes.link(self.db,self.pid,'operator',facts,seeds={'filing-request':seed})
        self.assertEqual(facts[0]['task'],str(seed['id']))
        self.assertEqual(facts[0]['state'],'行动')
        self.assertIn('继续补取正式提交件',facts[0]['action'])
        facts=minutes.local_events('律师团队已取得正式提交件及申报回执。')
        minutes.link(self.db,self.pid,'operator',facts,seeds={'filing-request':seed})
        self.assertEqual(facts[0]['state'],'办结')
        self.assertFalse(minutes.local_events('经办人已收到银行转账回执。'))
        self.db.execute.assert_not_called()

    def test_plain_deadline_does_not_assert_that_registration_has_reopened(self):
        e=next(f for f in minutes.local_events('下一步请跟踪申报期限及公告。') if f['topic']=='refile')
        self.assertNotIn('重新',e['action'])
        self.assertIn('申报期限',e['action'])

    def test_one_sentence_followup_is_checked_locally_without_external_model(self):
        for text,expected in [('丙产品已取得正式申报回执。','办结'),('丙产品尚未取得正式申报回执。','等待')]:
            data=dict(title='律师反馈 2025-03-08.txt',fragments=[['text',text]],actor='handler',project_id=self.pid,
                      channel='direct',policy='queued')
            db=MagicMock()
            with patch.object(minutes,'source',return_value=data),patch.object(minutes,'extract_events') as ext:
                self.assertEqual(minutes.process(db,uuid.uuid4()),'private_done')
                ext.assert_not_called()
                values=next(c.args[1] for c in db.execute.call_args_list if 'insert into desk.minutes_ai' in c.args[0])
                self.assertEqual(values[-1],minutes.LOCAL_GENERATION)
                self.assertEqual(values[5].obj[0]['state'],expected)
                self.assertEqual(minutes.inspect_text('律师反馈2025-02-02','联系电话：13800138000')[0],'blocked')

    def test_repeated_excerpt_is_one_action_not_a_second_update(self):
        body='经办人员已准备材料。下一步要取回正式提交材料和凭证。'
        task=str(uuid.uuid4())
        event=dict(topic='receipt',title='准备材料，需继续补取凭证',node='claim-filing',
                   state='进展',action='',task=task,quote=body)
        detail=dict(event,title='补凭证',quote='下一步要取回正式提交材料和凭证',state='行动',action='补交',method='check')
        for sequence in [[event,detail],[detail,event]]:
            result=minutes.distinct_facts(sequence)
            self.assertEqual(len(result),1)
            self.assertEqual(result[0]['task'],task)
            self.assertEqual(result[0]['state'],'行动')
            self.assertEqual(result[0]['quote'],body)
            self.assertEqual(len(minutes.public_status(sequence)),1)
        self.assertEqual(len(minutes.distinct_facts([event,dict(detail,topic='notice')])),2)
        self.assertEqual(len(minutes.distinct_facts([detail,dict(event,state='办结')])),2)

    def test_model_cannot_close_on_partial_quotes_or_another_subject(self):
        q='已经取得了正式申报回执'
        f=dict(topic='receipt',state='办结',node='claim-filing',title='回执已到',quote=q,action='')
        for text in ['需要核实是否'+q+'。','律师称'+q+'？','此前'+q+'，但后来回执作废。',
                     '已收到的消息为'+q+'复印件。','甲产品'+q+'。','第一轮'+q+'。','若'+q+'请告知。']:
            facts=minutes.validate(dict(events=[dict(f)]),text)
            self.assertFalse(any(a['state']=='办结' or a['title']=='回执已到' for a in facts),text)
        self.assertEqual(minutes.validate(dict(events=[dict(f)]),'律师反馈：'+q+'。')[0]['state'],'办结')

    def test_file_links_only_point_to_effective_follow_tasks(self):
        k=uuid.uuid4()
        row=dict(id='kept',title='办理',status='办理中',feedbackState='等待',feedbackFiles=[dict(file=k)])
        closed=dict(row,id='closed',status='已完成',feedbackFiles=[])
        other=dict(row,id='other',feedbackFiles=[dict(file=uuid.uuid4())])
        result=related_tasks([row,closed,other],k,[dict(id='intake'),dict(id='closed',cited=True)])
        self.assertEqual([r['id'] for r in result],['kept','closed'])
        self.assertEqual(result[0]['feedbackState'],'等待')
        self.assertTrue(result[1]['cited'])

    def test_feedback_version_prevents_stale_edits_and_respects_effective_handler(self):
        from flask import Flask,g
        from werkzeug.exceptions import Forbidden,Conflict
        self.upload('2025-02-01',('甲产品尚待正式申报回执','等待'))
        key=next(iter(self.tasks))
        self.tasks[key]['assignee']='handler'
        def projected():
            with patch.object(minutes,'records',return_value=copy.deepcopy(self.docs)):
                return current_tasks(lambda _:copy.deepcopy(list(self.tasks.values())),'mock')
        with Flask('test').test_request_context():
            g.name='handler';g.user=dict(level='operator')
            g.body=dict(feedbackRevision=projected()[0]['feedbackRevision'])
            self.assertEqual(check_current(projected(),key)['status'],'办理中')
            g.name='operator2'
            with self.assertRaises(Forbidden):check_current(projected(),key)
            g.user=dict(level='admin')
            self.assertEqual(check_current(projected(),key)['status'],'办理中')
            self.docs[0]['revision']=2
            with self.assertRaises(Conflict):check_current(projected(),key)
            self.docs=[]
            with self.assertRaises(Conflict):check_current(projected(),key)

    def test_same_document_fresh_feedback_keeps_other_subjects_independent(self):
        self.upload('2025-04-01',('甲产品尚待正式申报回执','等待'),('乙产品尚待正式申报回执','等待'))
        self.upload('2025-04-03',('甲产品已取得正式申报回执','办结'))
        self.assertEqual(self.state(),{'甲产品':'已完成','乙产品':'办理中'})
        self.docs.pop()
        self.assertEqual(self.state(),{'甲产品':'办理中','乙产品':'办理中'})

    def test_follow_archive_requires_live_feedback_and_unmatched_filing(self):
        import meeting_flow
        from flask import Flask,g
        row=dict(file='a',title='会议总结.txt',status='done',actionable=True,reason=None,follow_filing=True)
        decision=meeting_flow.follow_archive(row)
        self.assertEqual(decision['code'],'0503')
        for change in (dict(title='九民会议纪要.pdf'),dict(title='银行回单.txt'),
                       dict(follow_filing=False),dict(status='date'),dict(status='empty')):
            self.assertIsNone(meeting_flow.follow_archive(dict(row,**change)))
        with Flask('unit').test_request_context(),patch.object(meeting_flow,'outcomes',return_value=[row]):
            g.user={'level':'operator'}
            source=dict(file='a',state='未分类')
            entries=[source.copy(),dict(source,manual='0402'),dict(source,automatic='0101'),
                     dict(source,state='候选待核'),dict(source,packet=True),dict(source,file='b')]
            meeting_flow.annotate(None,entries)
            self.assertEqual(entries[0]['followCategory'],decision)
            self.assertTrue(all('followCategory' not in x for x in entries[1:]))
            g.p=self.pid
            self.assertEqual(meeting_flow.analysis_detail(lambda *_:[dict(row,revision=1)],'a')['archive'],decision)
            g.user={'level':'reader'}
            meeting_flow.annotate(None,[source])
            self.assertNotIn('followCategory',source)

    def test_task_area_is_the_requested_module_not_the_last_row(self):
        import service,desk_queue,meeting_flow
        from flask import g
        from werkzeug.exceptions import Forbidden,BadRequest
        tasks=[dict(id=1,step='filing-reconcile',title='申报异常'),
               dict(id=2,step='filing-reconcile',title='最终确认'),
               dict(id=3,step='intake-review',title='收款资料',file='a',due=None),
               dict(id=4,step='meeting-check',title='待通知')]
        with service.app.test_request_context(),patch.dict(service.app.config,UNIFIED_LOCAL=True), \
             patch.object(service.practice,'register',return_value={}), \
             patch.object(service,'one',return_value={'today':'2025-03-02'}), \
             patch.object(service,'rows',return_value=[]), \
             patch.object(service,'milestones',return_value=[]), \
             patch.object(service.project_progress,'current',return_value={}), \
             patch.object(service.follow_activity,'history',return_value=[]), \
             patch.object(service,'supplemental',return_value=([dict(file='a',kind='付款')],{})), \
             patch.object(desk_queue,'compact',side_effect=lambda db,pid,items,*_:items), \
             patch.object(meeting_flow,'project'):
            g.user={'level':'operator'}
            g.p=self.pid
            g.c=self.db
            for order in (tasks,tasks[::-1],tasks[:1]):
                for area,wanted in [('checks',1),('review',2),('trace',3),(None,4)]:
                    result=service.home(order,area=area)
                    self.assertEqual([t['id'] for t in result['items']],[wanted] if len(order)>1 or wanted==1 else [])
                    self.assertEqual('milestones' in result,area is None)
            with self.assertRaises(BadRequest):service.home(tasks,area='other')
            g.user={'level':'reader'}
            with self.assertRaises(Forbidden):service.home(tasks,area='review')

    def test_status_and_local_only(self):
        data=dict(title='律师反馈',status='queued',tries=0,actionable=False,reason=None)
        labels={describe(dict(data,status=s)) for s in ['queued','failed','date','empty','blocked','done']}
        self.assertEqual(len(labels),6)
        with patch.dict('os.environ',ZR_LOCAL_FOLLOW_ONLY='1'),patch.object(minutes,'source',return_value=dict(
            title='律师反馈 2025-12-10',fragments=[['正文','已收到正式申报通知，请联系律师核实递交结果及相关凭证。']])),patch.object(minutes.deepseek_local,'answer') as send:
            self.assertEqual(minutes.process(None,None),'local')
            send.assert_not_called()

class Register(unittest.TestCase):
    def test_unit_variants(self):
        title='资产评估报告\n评估日期：2025年6月12日\n前序编号：P-100\n评估金额：'
        for text in ('1000000.00 元','1,000,000.00 元','人民币100 万元','0.01亿元','１，０００，０００．００元'):
            self.assertEqual(register.read(title+text)[-1],'1000000.00')
        for text in ('1,00,000元','100 000元','1000000','0.001元','-100万元','20元/股','100万元 评估金额：200万元'):
            self.assertIsNone(register.read(title+text))
        self.assertEqual(register.read('资产处置协议 签订日期 2025年7月3日 成交价款 1,000.25万元')[-1],'10002500.00')

    def test_owner(self):
        self.assertEqual(register.handler({'u1','u2'},'u2'),'u2')
        self.assertEqual(register.handler({'u1'},'admin'),'u1')
        self.assertIsNone(register.handler({'u1','u2'},'admin'))

    def test_stage_basis(self):
        r=dict(principal='10.00',shares='10',file='a',proof='b')
        self.assertEqual(milestone(['a','b'],dict(rows=[r]),[],[])[0],'s3')
        self.assertEqual(milestone(['a'],dict(rows=[r]),[],[])[0],'s2')
        self.assertEqual(milestone(['a','b'],dict(rows=[r,dict(r,shares='9')]),[],[])[0],'s2')
        tx=dict(r,source='转让')
        self.assertEqual(milestone(['a','b'],dict(rows=[tx]),[],[])[0],'s2')
        tx.update(shares='20',price='8',fullTransfer=True,interest='0',owner='B',priorHolder='A',acquired='2025-03-01')
        self.assertEqual(milestone(['a','b'],dict(rows=[tx]),[],[])[0],'s3')
        self.assertEqual(milestone([],dict(rows=[]),[],[])[0],'s1')
        self.assertEqual(milestone(['a'],dict(rows=[]),['a'],[])[1],'preparation')
        self.assertEqual(milestone(['a'],dict(rows=[]),[],['a'])[1],'followup')

    def test_approval_retry_and_assignment(self):
        report=uuid.uuid4()
        subject=uuid.uuid4()
        fragments=[['第1页','资产评估报告 评估日期：2025-04-12 前序编号：P-123'],['第3页','评估金额：100万元']]
        queries=[]
        approved=False
        assigned=False
        db=MagicMock()
        def execute(q,params):
            nonlocal assigned
            queries.append((q,params))
            if 'select login from desk.account' in q:return [('operator1',),('operator2',)]
            if 'join desk.extraction' in q:return [] if assigned else [(report,'评估文件',fragments,'operator2')]
            if 'select a.id' in q:return MagicMock(fetchall=lambda:[(subject,)] if approved else [])
            if 'insert into desk.case_action' in q:
                assigned=True
                return MagicMock(fetchone=lambda:(subject,))
        db.execute.side_effect=execute
        pid=uuid.uuid4()
        register.sync(db,pid,[report])
        hold=next(p for q,p in queries if 'insert into desk.register_hold' in q)
        self.assertIn('自动重试',hold[2])
        self.assertEqual(hold[-1],'第3页')
        approved=True
        register.sync(db,pid,[report])
        register.sync(db,pid,[report])
        added=[p for q,p in queries if 'insert into desk.case_action' in q]
        self.assertEqual(len(added),1)
        self.assertEqual(added[0][7:10],(subject,'1000000.00','operator2'))

    def test_removal_protects_all_signed_sources(self):
        keys=[str(uuid.uuid4()) for _ in range(4)]
        row=dict(file=keys[0],proof=keys[1],proofChoices=[keys[1],keys[2]],
                 paymentCandidates=[dict(file=keys[3])],copies=[keys[0]])
        self.assertEqual(origin_lifecycle.references(row),sorted(keys))
        with self.assertRaises(ValueError):origin_lifecycle.references(dict(file='injected'))

    def test_retry_permissions(self):
        from flask import Flask,g
        from werkzeug.exceptions import Forbidden,Conflict,BadRequest
        with Flask(__name__).test_request_context('/api/minutes/retry',method='POST'):
            g.c=MagicMock()
            g.user={'level':'lawyer'}
            g.body={'file':'invalid'}
            with self.assertRaises(Forbidden):retry()
            g.user={'level':'operator'}
            with self.assertRaises(BadRequest):retry()
            self.assertEqual(g.c.execute.call_count,0)
            g.body={'file':str(uuid.uuid4())}
            g.c.execute.return_value.fetchone.return_value={'ok':False}
            with self.assertRaises(Conflict):retry()
            g.c.execute.return_value.fetchone.return_value={'ok':True}
            g.name='operator';g.p=uuid.uuid4()
            self.assertTrue(retry()['ok'])
            self.assertIn('insert into desk.log',g.c.execute.call_args.args[0])

    def test_guidance(self):
        from meeting_flow import stage_advice
        project=dict(phase='s2',stage='preparation',registered=True)
        tasks=[dict(step=k,status='已完成') for k in ('intake-check','product-position','index-versions')]
        node=dict(id='M21',phase='s2',tasks=tasks)
        self.assertEqual(stage_advice(project,[node])['phase'],'s3')
        tasks.append(dict(step='index-versions',status='待办理'))
        self.assertIsNone(stage_advice(project,[node]))
        u=dict(actor='system_auto',day='2026-12-17',task='t',conflict=True)
        feedback=dict(id='claim-meeting',updates=[u])
        self.assertFalse(stage_advice(project,[feedback])['change'])
        feedback['updates'].append(dict(u,day='2026-12-18',conflict=False))
        a=stage_advice(project,[feedback])
        self.assertEqual((a['phase'],a['stage']),('s3','preparation'))
        self.assertEqual(project['phase'],'s2')
        node['records']=[dict(state='通过',kind='实际递交')]
        self.assertEqual(stage_advice(project,[node])['stage'],'followup')
        node['records'][0]['state']='需重核'
        self.assertFalse(stage_advice(project,[node])['change'])
        self.assertEqual(milestone(['f'],dict(rows=[]),[],[],['f'])[:2],('s3','preparation'))

    def test_retraction_preserves_manual(self):
        db=MagicMock()
        db.execute.return_value.fetchone.return_value=(1,'s4','distribution','operator')
        reconcile(db,uuid.uuid4(),[],dict(rows=[]))
        self.assertEqual(db.execute.call_count,1)
        db=MagicMock()
        db.execute.return_value.fetchone.side_effect=[(1,'s3','preparation','system_auto','旧依据',None,None),([uuid.uuid4()],),(2,)]
        reconcile(db,uuid.uuid4(),[],dict(rows=[]))
        call=next(call for call in db.execute.call_args_list if 'insert into desk.project_progress' in call.args[0])
        self.assertEqual(call.args[1][2],'s3')
        self.assertIn('需重核',call.args[1][4])

if __name__=='__main__':unittest.main()
