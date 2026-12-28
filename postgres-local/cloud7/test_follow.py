import minutes_ai as m,uuid
pid=uuid.uuid4()
def check(events,rev=1):
 docs=[dict(day=str(20-i),file=uuid.uuid4(),title='反馈',edition=1,facts=[dict(task=str(pid),title='办理',quote='已取得完整申报凭证',state=v,node='claim-filing',action='核实' if v!='办结' else '')]) for i,v in enumerate(events)]

 tasks=[dict(id=pid,status='待办理',node='claim-filing',rev=rev,reason='由脱敏纪要提取，待核实',step='手工登记',title='核实')]
 nodes=[dict(id='claim-filing',tasks=[],updates=[],sources=[])]
 from unittest.mock import patch
 with patch.object(m,"records",return_value=docs):m.apply(None,tasks,nodes)
 return tasks[0]['status'] if tasks else None
assert check(['等待','等待'])=='办理中'
assert check(['办结','等待'])=='已完成'
assert check(['办结'],2)=='待办理'
assert check([])==None
assert check(['行动','办结'])=='待办理'
def event(q,state='等待'):
 return dict(node='claim-feedback',topic='review',title='审核结果',state=state,action='',quote=q)
q='债权金额没有最终确认，最终确认的结果会在一债会上进行公布'
events=m.validate({'events':[event(q),event(q)]},q)
assert len(events)==1 and events[0]['action']
q='提议对现有资产开展专项调查'
assert not m.validate({'events':[event(q)]},q)
q='尚未确定是否已收到反馈'
assert m.validate({'events':[event(q,'办结')]},q)[0]['state']!='办结'
q='经办律师已取得该信托计划的正式申报回执。'
assert m.validate({'events':[event(q,'办结')]},q)[0]['state']=='办结'
q='管理人要求债权人应当在周五前提交银行流水。'
assert m.validate({'events':[event(q,'行动')]},q)[0]['state']=='行动'
print('follow PASS')
