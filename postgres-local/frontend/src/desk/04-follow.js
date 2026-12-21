function taskOwner(t){
 return t.assignee?displayTerm(t.assignee)+(t.available?'':'（需改派）'):'未分派';
}
const activeTask=t=>!['已完成','预置待核'].includes(t.status);
const mayHandle=t=>canEdit()&&(!t.assignee||t.assignee===user.login||user.level==='admin');
function taskRow(t,today,n){
 const work=activeTask(t), late=work&&t.due&&t.due<today, now=work&&t.due===today;
 const source=canReadFile()?(t.seq?button('第 '+t.seq+' 笔','openClaim','link',t.seq):'')+
   (t.originals||[]).filter(f=>f.file!==t.file).map(f=>button('原始引证 · 第 '+f.edition+' 版'+(f.superseded?' · 已换版':''),'history','link',f.file)).join('')+
   (t.file?button(t.superseded?'依据已换版':'依据 · 第 '+t.edition+' 版','history',t.superseded?'link warn':'link',t.file):'')+
   (t.origin?button('回查来源','bizOrigin','link',t.id):''):'';
 const handler=canReadFile()?'<span>'+esc(taskOwner(t))+'</span>':'';
 const due=t.due?'<span class="'+(late?'warn':now?'dueToday':'')+'">'+esc(t.due)+(late?' · 已过期':now?' · 今天到期':'')+'</span>':'';
 const status='<span>'+esc(t.status)+'</span>'+(t.minutes!=null?'<span class="muted"> · '+esc(t.minutes)+' 分钟</span>':'');
 const action=mayHandle(t)?button(t.status==='预置待核'?'核实并办理':'办理','edit','link',t.id):'';
 return '<tr><td>'+esc(t.title)+(t.outcome?'<small>'+esc(t.outcome)+'</small>':'')+
   (n&&filters.get('tasks')?.node!==n.id?'<div class="taskSources">'+button(n.name,'followNode','link',n.id)+'</div>':'')+
   (source?'<div class="taskSources">'+source+'</div>':'')+'</td>'+
   '<td>'+(handler+due||'—')+'</td><td>'+status+'</td>'+
   (canReadFile()?'<td>'+action+button('办理历史','bizChanges','link',t.id)+'</td>':'')+'</tr>';
}
// One selection for all three views. The registered phase only changes on explicit submission.
function followFiles(files){
 return (files||[]).map(f=>'<div class="taskSources">'+button(f.title+' · 第 '+f.edition+' 版'+(f.superseded?' · 已换版':''),'history',f.superseded?'link warn':'link',f.file)+'</div>').join('');
}
function followSummary(n){
 return (n.updates||[]).filter(e=>!e.step).slice(0,3).map(e=>'<div class="msRecord">'+button(e.title,'followEntry','link',e.id)+
   '<small>'+esc(e.day)+' · '+esc(e.kind)+'记录</small></div>').join('');
}
function milestoneOptions(nodes,phase=''){
 return '<option value="">请选择里程碑</option>'+Object.entries(projectPhases).filter(([id])=>!phase||phase===id).map(([id,label])=>
   '<optgroup label="'+label+'">'+nodes.filter(n=>n.phase===id).map(n=>'<option value="'+esc(n.id)+'">'+esc(n.name)+'</option>').join('')+'</optgroup>').join('');
}
async function logFollow(h,scope){
 const ticket=generation, config=await api('tasks/options');
 if(ticket!==generation)return;
 modal('登记进展','logFollow',
   '<div class="taskPair"><label>里程碑<select required name="node">'+milestoneOptions(h.milestones,scope.phase)+'</select></label>'+
   '<label>办理步骤（选填）<select name="step"></select></label></div>'+
   '<div class="taskPair">'+input('day','发生日期','date','required max="'+h.today+'" value="'+h.today+'"')+
   '<label>类型<select name="kind"><option>沟通</option><option>办理</option><option>外部</option></select></label></div>'+
   input('title','进展','text','required maxlength="180" placeholder="简要说明办了什么、结果如何"')+
   input('source','消息来源（选填）','text','maxlength="180" placeholder="如经办人来电、会议纪要或通知文号"')+
   '<label>补充说明<textarea rows="2" name="note" maxlength="2000" placeholder="可填写对方、凭证位置和下一步安排"></textarea></label>'+
   '<details class="taskRefs"><summary>关联原件（选填）</summary><input type="search" id="logSearch" aria-label="查找原件" placeholder="按文件名查找">'+
   '<div id="logPicked"></div><div id="logOptions"></div></details>'+
   '<p class="muted">记录会显示在里程碑和项目日历中。正式递交、回执等仍需在对应事项登记。</p>');
 const form=dialog.querySelector('form'),{node,step}=form.elements,picked=new Map();
 node.value=scope.node||'';
 node.onchange=()=>{
   const n=h.milestones.find(x=>x.id===node.value);
   step.innerHTML=options((n?.steps||[]).map(s=>[s.id,s.title])).replace('请选择','不指定');
   step.disabled=!n;
   step.onchange=()=>{
     const required=n?.steps.find(s=>s.id===step.value)?.requiresEvidence;
     const refs=form.querySelector('.taskRefs');
     refs.querySelector('summary').textContent=required?'关联原件（此步骤必填）':'关联原件（选填）';
     if(required)refs.open=true;
   };
   step.onchange();
 };
 node.onchange();
 const search=$('#logSearch');
 function draw(){
   const key=search.value.trim().toLowerCase();
   const available=config.files.filter(f=>!picked.has(f.id)&&f.title.toLowerCase().includes(key));
   const row=(f,t)=>'<div><button type="button" class="link" data-pick="'+esc(f.id)+'">'+t+'</button> '+esc(f.title)+' · 第 '+esc(f.edition)+' 版</div>';
   $('#logPicked').innerHTML=[...picked.values()].map(f=>'<input type="hidden" name="files" value="'+esc(f.id)+'">'+row(f,'移除')).join('');
   $('#logOptions').innerHTML=available.slice(0,10).map(f=>row(f,'选取')).join('')+(available.length>10?'<small>仅列前 10 份，输入关键词缩小范围。</small>':available.length?'':'<small>无匹配原件</small>');
   form.querySelectorAll('[data-pick]').forEach(b=>b.onclick=()=>{
     const k=b.dataset.pick;
     if(!picked.delete(k))picked.set(k,config.files.find(f=>f.id===k));
     draw();
   });
 }
 search.oninput=draw;
 search.onkeydown=e=>{if(e.key==='Enter')e.preventDefault()};
 draw();
}
function followRows(h){
 const records=[],tasks=new Map(h.items.map(t=>[t.id,t]));
 const add=(date,node,label,content,extra={})=>records.push({date:date||'',node,label,content,...extra});
 const jump=t=>button(t.title,'bizTask','link',t.id)+' · '+esc(t.status);
 for(const e of h.events){
   add(e.reported||e.day,e.node,e.kind+'记录',esc(e.title)+'<small>'+esc([e.day&&'事项日 '+e.day,e.note,e.source].filter(Boolean).join(' · '))+'</small>'+
      (e.tasks||[]).map(t=>'<div>关联任务　'+jump(t)+'</div>').join(''));
 }
 for(const n of h.milestones){
   for(const e of n.updates){
     const sub=n.steps.find(s=>s.id===e.step);
     add(e.day,n.id,e.kind+'记录','<b>'+esc(e.title)+'</b><small>'+esc([sub?.title,e.source,displayTerm(e.actor)].filter(Boolean).join(' · '))+'</small>'+
       (e.note?'<div class="msNote">'+esc(e.note)+'</div>':'')+followFiles(e.files),{entry:e.id,logged:e.logged});
   }
   for(const r of n.records||[]){
     add(r.day,n.id,r.kind,button(r.title,'openSchedule','link',r.id)+' · '+esc(r.state)+(r.unconfirmed_day?' · 递交日期待核':''));
     const due=h.schedule.find(x=>x.id===r.id);
     if(due)add(due.due,n.id,r.kind==='补正通知'?'补正期限':'会议日期',button(r.title,'openSchedule','link',r.id),{planned:true});
   }
 }
 for(const x of h.changes){
   const t=tasks.get(x.task);
   if(t)add(x.at.slice(0,10),t.node,'任务'+x.status,button(t.title,'bizChanges','link',t.id)+
     '<small>'+esc(x.at.slice(11)+' · '+displayTerm(x.actor))+'</small>'+esc(x.outcome||''));
 }
 for(const p of h.registrations)add(p.at.slice(0,10),'','进度登记','<b>'+esc(filingStages[p.stage])+'</b> · '+esc(displayTerm(p.actor))+'<div>'+esc(p.note)+'</div>',{phase:p.phase});
 for(const t of h.items)if(t.due&&t.status!=='预置待核')add(t.due,t.node,t.status==='已完成'?'原任务期限':'任务期限',jump(t),{planned:true,done:t.status==='已完成'});
 return records;
}
function followCalendar(all,state,today){
 const month=state.month||today.slice(0,7);
 const [year,m]=month.split('-').map(Number);
 const days=new Date(year,m,0).getDate(),pad=(new Date(year,m-1,1).getDay()+6)%7;
 const shift=offset=>new Date(Date.UTC(year,m-1+offset,1)).toISOString().slice(0,7);
 const times=all.filter(r=>r.date.startsWith(month));
 const controls='<div class="followMonth"><button type="button" aria-label="上月" data-month="'+shift(-1)+'">‹</button><strong>'+year+' 年 '+m+' 月</strong><button type="button" aria-label="下月" data-month="'+shift(1)+'">›</button>'+
    '<button type="button" class="link" data-date="'+today+'">今天</button><button type="button" class="link" data-month="'+month+'">整月</button></div>';
 const cells=Array.from({length:days},(_,i)=>{
   const date=month+'-'+String(i+1).padStart(2,'0'),matches=times.filter(r=>r.date===date);
   const due=matches.filter(r=>r.planned&&!r.done).length;
   return '<button type="button" data-date="'+date+'" aria-label="'+date+' 共 '+matches.length+' 条，待办或会议 '+due+' 条" aria-pressed="'+(date===state.day)+'"'+(date===today?' aria-current="date"':'')+'>'+
    (i+1)+(matches.length?'<span class="'+(due?'hasDue':'')+'">'+matches.length+'</span>':'')+'</button>';
 }).join('');
 return '<div>'+controls+'<div class="followGrid">'+'一二三四五六日'.split('').map(day=>'<small>'+day+'</small>').join('')+'<i></i>'.repeat(pad)+cells+'</div>'+
    '<small class="muted">数字为当日条数，橙色含未结期限或会议。点日期筛选。</small></div>';
}
function followPanel(h,state,matched){
 const selected=h.milestones.find(n=>n.id===state.node);
 const tab=state.tab||'tasks',phase=selected?.phase||state.phase||'';
 const root=$('#followBar');
 const choice=(attr,id,label,on,extra='')=>'<button type="button" data-'+attr+'="'+esc(id)+'" aria-pressed="'+on+'" '+extra+'>'+esc(label)+'</button>';
 root.innerHTML='<div class="followTabs" role="group" aria-label="跟进视图">'+
   [['tasks','待办事项'],['log','进展记录'],['calendar','项目日历']].map(([k,v])=>choice('ftab',k,v,tab===k)).join('')+
   (canEdit()?'<button type="button" class="link" id="changePhase">调整阶段</button>':'')+'</div>'+
   '<div class="followScope" role="group" aria-label="项目阶段">'+choice('fphase','','全部阶段',!phase)+
   Object.entries(projectPhases).map(([k,name])=>choice('fphase',k,name,phase===k,h.project.phase===k?'aria-current="step"':'')).join('')+'</div>'+
   (phase?'<div class="followScope sub" role="group" aria-label="里程碑">'+choice('fnode','','全部节点',!selected)+
      h.milestones.filter(n=>n.phase===phase).map(n=>choice('fnode',n.id,n.name,n===selected)).join('')+
      (selected?'<button class="link" type="button" id="followSteps">核查步骤</button>':'')+'</div>':'');
 const change=patch=>{
   filters.set('tasks',{...filters.get('tasks'),task:'',entry:'',page:0,...patch});
   renderTasks(h);
 };
 root.querySelectorAll('[data-ftab]').forEach(b=>b.onclick=()=>change({tab:b.dataset.ftab}));
 root.querySelectorAll('[data-fphase]').forEach(b=>b.onclick=()=>change({phase:b.dataset.fphase,node:'',q:'',range:''}));
 root.querySelectorAll('[data-fnode]').forEach(b=>b.onclick=()=>change({phase,node:b.dataset.fnode,q:'',range:''}));
 if($('#changePhase'))$('#changePhase').onclick=()=>progressForm(h.project);
 if($('#followSteps'))$('#followSteps').onclick=()=>showMilestone(selected,h);
 if($('#logFollow'))$('#logFollow').onclick=e=>busy(e.currentTarget,()=>logFollow(h,{node:selected?.id,phase}));
 if(tab==='tasks')return;
 const calendar=tab==='calendar',scope=$('#results');
 $('.taskList .listTools').remove();
 const all=followRows(h).filter(r=>matched(r.node,r.phase));
 const month=state.month||h.today.slice(0,7);
 const entries=all.filter(r=>calendar?(state.day?r.date===state.day:r.date.startsWith(month)):!r.planned&&(!state.entry||r.entry===state.entry))
   .sort((a,b)=>calendar?a.date.localeCompare(b.date):b.date.localeCompare(a.date)||(b.logged||'').localeCompare(a.logged||''));
 const rows=entries.map(r=>{
   const node=h.milestones.find(n=>n.id===r.node);
   const title=node?(selected?esc(node.name):button(node.name,'followNode','link',node.id)):esc(projectPhases[r.phase]||'');
   return '<article class="followItem"><div><time>'+esc(r.date||'日期待核')+'</time><small>'+esc(r.label)+'</small></div><div>'+title+'<div>'+r.content+'</div></div></article>';
 }).join('');
 scope.innerHTML=(calendar?followCalendar(all,state,h.today):'')+'<div class="followFeed">'+
   (state.entry?'<button type="button" class="link" id="allLogs">‹ 查看本节点全部进展</button>':'')+
   (rows||'<p class="empty">'+(calendar?'所选日期暂无安排或记录。':'暂无进展记录。')+'</p>')+'</div>';
 if($('#allLogs'))$('#allLogs').onclick=()=>change({});
 if(calendar){
    scope.className='followCalendar';
    scope.querySelectorAll('[data-month]').forEach(b=>b.onclick=()=>change({month:b.dataset.month,day:''}));
    scope.querySelectorAll('[data-date]').forEach(b=>b.onclick=()=>change({month:b.dataset.date.slice(0,7),day:b.dataset.date===state.day?'':b.dataset.date}));
 }
}
function renderTasks(h){
 const scopes=['全部未结',...(canReadFile()?['我的待办','待分派']:[]),'已过期','近期到期',...(canReadFile()?['依据已换版']:[])];
 const states=['待办理','办理中','已完成','预置待核'];
 const last={...filters.get('tasks')};
 if(last.entry)last.node=h.milestones.find(n=>n.updates.some(e=>e.id===last.entry))?.id||'';
 if(last.node)last.phase=h.milestones.find(n=>n.id===last.node)?.phase||'';
 filters.set('tasks',last);
 const byNode=new Map(h.milestones.map(n=>[n.id,n]));
 const matches=(id,phase)=>last.node?id===last.node:!last.phase||(phase||byNode.get(id)?.phase)===last.phase;
 const actions=canEdit()?'<button type="button" id="logFollow" class="'+(last.tab==='log'?'primary':'')+'">登记进展</button>'+
   button('新增任务','new',last.tab==='log'?'':'primary'):'';
 $('main').innerHTML=pageHead('tasks',actions)+'<section class="card taskList"><div id="followBar"></div><div class="row listTools">'+
    '<input type="search" id="search" placeholder="搜索事项、结果'+(canReadFile()?'、经办人或 #笔次':'')+'" aria-label="搜索任务">'+
    '<select id="taskRange" aria-label="任务范围或状态"><option value="">全部任务</option>'+
    scopes.map(x=>'<option value="'+x+'">'+(x==='近期到期'?'7 天内到期':x)+'</option>').join('')+
    '<optgroup label="按状态">'+states.map(x=>'<option>'+x+'</option>').join('')+'</optgroup></select>'+
    '<button class="link" id="clearTasks" type="button">清除筛选</button></div><div id="results"></div></section>';
 followPanel(h,last,matches);
 if(last.tab&&last.tab!=='tasks')return;
 const q=$('#search'),scopeEl=$('#taskRange');
 q.value=last.q||'';scopeEl.value=last.range||'';
 let offset=last.page||0,onlyTask=last.task||'';
 // 未结任务先按期限排列，无期限的随后。已完成和预置事项保留登记顺序。
 const priority=t=>activeTask(t)?0:t.status==='已完成'?1:2;
 const ordered=h.items.slice().sort((a,b)=>priority(a)-priority(b)||
   (activeTask(a)?(a.due||'9999-12-31').localeCompare(b.due||'9999-12-31'):0));
 function draw(){
   const search=q.value.trim().normalize('NFKC').toLowerCase(),range=scopeEl.value;
   const result=ordered.filter(t=>{
     if(onlyTask)return t.id===onlyTask;
     if(!matches(t.node))return false;
     if(states.includes(range)&&t.status!==range)return false;
     if(scopes.includes(range)&&range!=='依据已换版'&&!activeTask(t))return false;
     if(range==='我的待办'&&t.assignee!==user.login||range==='待分派'&&t.assignee&&t.available||
       range==='已过期'&&!(t.due&&t.due<h.today)||range==='近期到期'&&!(t.due&&t.due>=h.today&&Date.parse(t.due)-Date.parse(h.today)<7*86400000)||
       range==='依据已换版'&&!t.superseded)return false;
     const seq=/^(?:#0*(\d+)|第\s*0*(\d+)\s*笔)$/.exec(search);
     if(seq)return canReadFile()&&String(t.seq)===(seq[1]||seq[2]);
     const refs=canReadFile()?[t.assignee,taskOwner(t),t.reason,t.original_reason,t.document,t.product,t.kind]:[];
     return [t.title,t.outcome,t.due,byNode.get(t.node)?.name,...refs].join(' ').normalize('NFKC').toLowerCase().includes(search);
   });
   offset=Math.max(0,Math.min(offset,Math.ceil(result.length/30)-1));
   filters.set('tasks',{...last,q:q.value,range,page:offset,task:onlyTask});
   $('#clearTasks').hidden=!(q.value||range||onlyTask);
   const work=result.filter(activeTask),recorded=result.filter(t=>t.minutes!=null);
   const pending=result.filter(t=>t.status==='预置待核').length;
   $('#results').innerHTML='<p class="taskCounts" aria-live="polite">'+(onlyTask?'已定位任务　':'')+result.length+' 项　未结 '+work.length+' 项'+
      (pending?'　预置待核 '+pending+' 项':'')+(recorded.length?'　已登记工时 '+recorded.reduce((sum,t)=>sum+t.minutes,0)+' 分钟':'')+'</p>'+
      (result.length?'<table class="taskRows"><thead><tr><th>事项与结果</th><th>'+(canReadFile()?'经办人及期限':'期限')+'</th><th>进度</th>'+
       (canReadFile()?'<th>操作</th>':'')+'</tr></thead><tbody>'+
       result.slice(offset*30,offset*30+30).map(t=>taskRow(t,h.today,byNode.get(t.node))).join('')+'</tbody></table>':
       '<p class="empty">'+(q.value||range?'没有符合条件的任务。':'尚未登记任务。')+'</p>')+
      (result.length>30?'<div class="pager">'+(offset?'<button id="taskPrev">上一页</button>':'')+((offset+1)*30<result.length?'<button id="taskNext">下一页</button>':'')+'</div>':'');
   if($('#taskPrev'))$('#taskPrev').onclick=()=>{offset--;draw()};
   if($('#taskNext'))$('#taskNext').onclick=()=>{offset++;draw()};
 }
 q.oninput=scopeEl.onchange=()=>{onlyTask='';offset=0;draw()};
 $('#clearTasks').onclick=()=>{q.value=scopeEl.value='';q.oninput()};
 draw();
}
async function editWork(t,file,claimSeq,step=null){
 if(!canEdit()||(t&&!mayHandle(t)))throw Error('仅指定经办人或管理员可办理。');
 const ticket=generation, linked=!!t?.origin;
 const config=linked&&user.level!=='admin'?null:await api('tasks/options');
 if(ticket!==generation)return;
 const selected=file||t?.file||'';
 const spec=step||config?.milestones.flatMap(n=>n.steps).find(s=>s.id===t?.step);
 const people=(config?.people||[]).map(x=>[x.login,displayTerm(x.login)+(x.login===user.login?'（我）':'')]);
 if(config&&t?.assignee&&!people.some(([name])=>name===t.assignee))people.unshift([t.assignee,displayTerm(t.assignee)+'（需改派）']);
 let details='';
 if(linked){
   details='<article>来源　'+esc(t.kind)+'　经办人　'+esc(taskOwner(t))+'　原期限　'+esc(t.due||'未注明')+
    '<br>补证依据　'+esc(t.original_reason||t.reason)+
    (t.reason!==t.original_reason&&t.original_reason?'<br>改派依据　'+esc(t.reason):'')+'</article>';
   if(config)details+='<label>经办人（改派时选择）<select name="assignee" required>'+options(people)+'</select></label>'+
    input('reason','本次改派依据','text','disabled maxlength="500"');
 }else{
   const claims=config.claims.map(x=>[x.seq,'#'+x.seq+' · '+x.label]);
   if(claimSeq&&config.claims.filter(c=>c.seq===claimSeq).length!==1)throw Error('申报笔次已变化，请重新核对。');
   const missing=selected&&!config.files.some(f=>f.id===selected);
   if(missing&&selected!==t?.file)throw Error('案卷已换版，请重新核对。');
   if(missing)config.files.unshift({id:t.file,title:'已换版 · '+t.document,edition:t.edition});
   details='<div class="taskPair"><label>经办人<select name="assignee">'+options(people)+'</select></label>'+
     input('due','期限','date','value="'+esc(t?.due||'')+'"')+'</div>'+
     input('reason','分工或期限依据','text','maxlength="500" value="'+esc(t?.reason||'')+'"')+
     '<details class="taskRefs"'+(selected||t?.seq?' open':'')+'><summary>关联申报和案卷</summary>'+
     '<label>申报笔次<select name="seq">'+options(claims)+'</select></label>'+
     '<label>查找文件<input type="search" id="taskFileQuery" placeholder="输入文件名关键词"></label>'+
     '<label>依据版本<select name="file"></select></label></details>';
   if(step?.trigger)details='<small>适用条件　'+esc(step.trigger)+'　'+esc(step.evidence)+'</small>'+details;
   if(missing||t?.superseded)details+='<p class="note">依据已换版。当前仍关联原版，核对后可改选新版。办理历史保留原版。</p>';
 }
 const basics=t?'<p><b>'+esc(t.title)+'</b></p>'+
   (t.status==='预置待核'?'<p class="muted">请先核实此事项。保存后按所选状态登记。</p>':'')+
   '<label>状态<select name="status" required>'+(t.status==='预置待核'?'<option value="">核实后请选择状态</option>':'')+['待办理','办理中','已完成'].map(s=>'<option '+(s===t.status?'selected':'')+'>'+s+'</option>').join('')+'</select></label>'+
   '<label>办理结果<textarea rows="3" name="outcome" maxlength="2000">'+esc(t.outcome||'')+'</textarea></label>'+
   input('minutes','累计工时（分钟）','number','min="0" max="1000000" value="'+esc(t.minutes??'')+'"'):
   input('title','事项','text','required maxlength="180"');
 if(!linked&&!step&&(!t||t.step==='手工登记'&&!t.node)){
   details='<label>里程碑'+(t?'（选填，关联后保留）':'（选填）')+'<select name="node">'+milestoneOptions(config.milestones)+'</select></label>'+details;
 }
 modal(t?'办理任务':'新增任务',t?'edit':'new',basics+details,t?.id||'');
 const form=dialog.querySelector('form');
 if(!t&&form.elements.node&&current==='tasks')form.elements.node.value=filters.get('tasks')?.node||'';
 if(!t&&step){
   form.elements.title.value=step.title;
   form.dataset.node=step.node;
   const ref=document.createElement('input');
   ref.type='hidden';ref.name='step';ref.value=step.id;form.append(ref);
 }
 const checkFile=()=>{
   if(!spec?.requiresEvidence||!form.elements.file)return;
   const needsFile=!!spec.trigger||form.elements.status?.value==='已完成';
   form.elements.file.required=needsFile;
   form.querySelector('summary').textContent=needsFile?'关联申报和案卷（原件必填）':'关联申报和案卷';
   if(needsFile)form.querySelector('.taskRefs').open=true;
 };
 if(t){
   form.dataset.rev=t.rev;
   form.elements.status.onchange=()=>{form.elements.outcome.required=form.elements.status.value==='已完成';checkFile()};
   form.elements.status.onchange();
 }else checkFile();
 if(!config)return;
 const fields=form.elements;
 fields.assignee.value=t?(t.assignee||''):user.login;
 if(linked){
   fields.assignee.onchange=()=>{
     const changing=fields.assignee.value!==t.assignee;
     fields.reason.closest('label').hidden=fields.reason.disabled=!changing;
     fields.reason.required=changing;
   };
   fields.assignee.onchange();
   return;
 }
 fields.seq.value=t?.seq||claimSeq||'';
 let adjusted=false;
 fields.due.oninput=fields.assignee.onchange=()=>{
   const changing=!!t&&((!!t.assignee&&fields.assignee.value!==t.assignee)||fields.due.value!==(t.due||''));
   if(changing&&!adjusted&&t.reason&&fields.reason.value===t.reason)fields.reason.value='';
   if(!changing&&adjusted&&!fields.reason.value)fields.reason.value=t.reason||'';
   adjusted=changing;
   fields.reason.placeholder=changing?'请说明本次改派或期限调整依据':fields.due.value?'设有期限，请填写依据':'无明确期限可留空';
   fields.assignee.required=!!fields.due.value||!!t?.assignee;
   fields.reason.required=!!fields.due.value||changing;
 };
 fields.due.oninput();
 const files=fields.file, query=$('#taskFileQuery');
 const loadFiles=chosen=>{
   const needle=query.value.trim().toLowerCase();
   const shown=config.files.filter(x=>x.id===chosen||x.title.toLowerCase().includes(needle));
   files.innerHTML=options(shown.map(x=>[x.id,x.title+' · 第 '+x.edition+' 版']));
   files.value=chosen;
 };
 loadFiles(selected);
 query.oninput=()=>loadFiles(files.value);
}
