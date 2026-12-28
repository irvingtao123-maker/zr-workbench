function taskOwner(t){
 return t.assignee?(displayTerm(t.assignee)+(t.assignee===user?.login?'（我）':''))+(t.available?'':'（需改派）'):'未分派';
}
const activeTask=t=>!['已完成','预置待核'].includes(t.status);
const openFollow=t=>t.status!=='已完成';
function followStatus(t){
 if(t.status==='已完成')return '已完成';
 if(t.status==='预置待核')return '待核实';
 return ({等待:'等待反馈',冲突:'反馈冲突，需核实',行动:'待办理'})[t.feedbackState]||t.status;
}
function followEvidence(t){
 if(!canReadFile()||!t.feedback?.length)return '';
 const refs=[...new Map((t.feedbackFiles||[]).map(f=>[f.file,f])).values()];
 return '<div class="msNote">'+esc(t.feedback.join(' · '))+'</div>'+
   (refs.length?'<div class="taskSources">'+button('最新依据','history','link',refs[0].file)+
   (refs.length>1?'<details class="followRefs"><summary>其他依据 · '+(refs.length-1)+' 份</summary>'+followFiles(refs.slice(1))+'</details>':'')+'</div>':'');
}
const mayHandle=t=>canEdit()&&(!t.assignee||t.assignee===user.login||user.teamWork===true||user.level==='admin');
function taskRow(t,today,n){
 const work=activeTask(t), late=work&&t.due&&t.due<today, now=work&&t.due===today;
 const source=canReadFile()?(t.merged||[]).map(x=>button(x.title,'history','link',x.file)).join('')+(t.seq?button('第 '+t.seq+' 笔','openClaim','link',t.seq):'')+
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
   '<p class="muted">记录会显示在里程碑和跟进记录中。正式递交、回执等仍需在对应事项登记。</p>');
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
 const jump=t=>button(t.title,'bizTask','link',t.id)+' · '+esc(followStatus(t));
 for(const e of h.events){
   add(e.reported||e.day,e.node,e.kind+'记录',esc(e.title)+'<small>'+esc([e.day&&'事项日 '+e.day,e.note,e.source].filter(Boolean).join(' · '))+'</small>'+
      (e.tasks||[]).map(t=>'<div>关联任务　'+jump(t)+'</div>').join(''));
 }
 for(const n of h.milestones){
   for(const e of n.updates){
     const sub=n.steps.find(s=>s.id===e.step);
     const then=e.conflict?'当日反馈冲突':({行动:'当时待办理',等待:'当时等待反馈',办结:'材料记载已办结',冲突:'当日反馈冲突'})[e.disposition];
     add(e.day,n.id,e.material||e.kind+'记录','<b>'+esc(e.title)+'</b><small>'+esc([sub?.title,then,e.source,displayTerm(e.actor)].filter(Boolean).join(' · '))+'</small>'+
       (e.note?'<div class="msNote">'+esc(e.note)+'</div>':'')+followFiles(e.files)+
       (tasks.has(e.task)?'<div>关联任务（当前）　'+jump(tasks.get(e.task))+'</div>':''),{entry:e.id,logged:e.logged});
   }
   for(const r of n.records||[]){
     add(r.day,n.id,r.kind,button(r.title,'openSchedule','link',r.id)+' · '+esc(r.state)+(r.unconfirmed_day?' · 递交日期待核':''));
     const due=h.schedule.find(x=>x.id===r.id);
     if(due)add(due.due,n.id,r.kind==='补正通知'?'补正期限':'会议日期',button(r.title,'openSchedule','link',r.id),{planned:true});
   }
 }
 for(const x of h.changes){
   const t=tasks.get(x.task);
   if(t&&canReadFile())add(x.at.slice(0,10),t.node,'任务'+x.status,button(t.title,'bizChanges','link',t.id)+
     '<small>'+esc(x.at.slice(11)+' · '+displayTerm(x.actor))+'</small>'+esc(x.outcome||''));
 }
 for(const p of progressRegistrations(h.registrations))add(p.at.slice(0,10),'','进度登记','<b>'+esc(filingStages[p.stage])+'</b> · '+esc(displayTerm(p.actor))+'<div>'+esc(p.note)+'</div>',{phase:p.phase});
 for(const t of h.items)if(t.due&&t.status!=='预置待核')add(t.due,t.node,t.status==='已完成'?'原任务期限':'任务期限',jump(t),{planned:true,done:t.status==='已完成'});
 return records;
}
function renderTasks(h){
 const scope=filters.get('tasks')||{},node=h.milestones.find(n=>n.id===scope.node);
 const active=h.items.filter(openFollow).filter(t=>(!node||node.id===t.node)&&
   (scope.range==='我的待办'?t.assignee===user.login:scope.range==='待分派'?!t.assignee||!t.available:scope.range==='已过期'?t.due&&t.due<h.today:true));
 const log=followRows(h).filter(r=>!r.planned&&(!node||r.node===node.id)).sort((a,b)=>b.date.localeCompare(a.date));
 const names=new Map(h.milestones.map(n=>[n.id,n.name]));
 const section=(title,action,body,id)=>'<section class="card taskList" id="'+id+'"><div class="row">'+
   (id==='currentWork'?'<div class="workTabs" role="group" aria-label="待办筛选">'+title+'</div>':'<h2>'+title+'</h2>')+
   (action?'<div class="workActions">'+action+'</div>':'')+'</div>'+body+'</section>';
 const pending=active.sort((a,b)=>(a.due||'9999').localeCompare(b.due||'9999')||
   Number(b.feedbackState==='冲突')-Number(a.feedbackState==='冲突')||Number(activeTask(b))-Number(activeTask(a))).map(t=>
   '<article class="followItem" data-follow-task="'+esc(t.id)+'"><div><strong>'+esc(t.due||'未定期限')+'</strong>'+(canReadFile()?'<small>'+esc(taskOwner(t))+'</small>':'')+'</div><div><b>'+esc(t.title)+'</b><small>'+esc([names.get(t.node),followStatus(t)].filter(Boolean).join(' · '))+'</small>'+
   followEvidence(t)+
   (canReadFile()&&t.file?button('查看依据','history','link',t.file):'')+(mayHandle(t)?button(t.status==='预置待核'?'核实并办理':'办理','edit','link',t.id):'')+
   (canReadFile()?button('历史','bizChanges','link',t.id):'')+'</div></article>').join('');
 const dates=h.schedule.filter(x=>!node||node.records?.some(r=>r.id===x.id));
 const preset=active.filter(t=>t.status==='预置待核');
 const notices=dates.map(x=>'<article class="followItem"><time>'+esc(x.due)+'</time>'+button(x.title,'openSchedule','link',x.id)+'</article>').join('');
 const unverified=preset.map(t=>'<article class="followItem"><span>待核实</span>'+button(t.title,'bizTask','link',t.id)+'</article>').join('');
 const feeds=[['当前待办',active.length,pending,'暂无待办'],['项目期限',dates.length,notices,'暂无项目期限'],['其中待核实',preset.length,unverified,'暂无待核实事项']];
 const tabs=feeds.map(([name,count],i)=>'<button type="button" data-work-list="'+i+'" aria-pressed="'+(i===0)+'">'+name+' · '+count+'</button>').join('');
 const intake=h.milestones.flatMap(n=>n.intake||[]);
 const notes=!node&&intake.length?'<details class="taskRefs"><summary>资料处理情况 · '+intake.length+' 份</summary>'+
   intake.map(r=>'<article>'+button(r.title+' · 第 '+r.edition+' 版','history','link',r.file)+'<small>'+esc(r.reason)+'</small>'+
     (r.retry&&canEdit()?button('重试分析','retryMinutes','link',r.file):'')+'</article>').join('')+'</details>':'';
 const history=log.map(r=>'<article class="followItem"'+(r.entry?' data-follow-entry="'+esc(r.entry)+'"':'')+'><div><time>'+esc(r.date)+'</time><small>'+esc(r.label)+'</small></div><div>'+r.content+'</div></article>').join('');
 $('main').innerHTML=pageHead('tasks')+'<div class="card homeSheet followPath">'+projectPath(h,true)+'</div>'+
 section(tabs,(node||scope.range?button((node?.name||scope.range)+' × 显示全部','followNode','link',''):'')+(canEdit()?iconButton('plus','新增任务','new','deskAction'):''),
   '<div class="followFeed" aria-live="polite">'+(pending||'<p class="empty">暂无待办</p>')+'</div>'+notes,'currentWork')+
 section('跟进记录',canEdit()?'<button type="button" id="logFollow" class="deskAction">'+uiIcon('notebook-pen')+'登记进展</button>':'',
   '<div class="followFeed">'+(history||'<p class="empty">暂无记录</p>')+'</div>','followHistory');
 bindProjectPath(h);
 const switches=$('#currentWork').querySelectorAll('[data-work-list]');
 switches.forEach(b=>b.onclick=()=>{
   switches.forEach(x=>x.setAttribute('aria-pressed',String(x===b)));
   const [,,html,empty]=feeds[Number(b.dataset.workList)];
   $('#currentWork .followFeed').innerHTML=html||'<p class="empty">'+empty+'</p>';
 });
 if($('#logFollow'))$('#logFollow').onclick=e=>busy(e.currentTarget,()=>logFollow(h,{node:node?.id,phase:node?.phase}));
 if(scope.tab==='log'){
   const entry=scope.entry&&[...$('#followHistory').querySelectorAll('[data-follow-entry]')].find(el=>el.dataset.followEntry===scope.entry);
   if(entry){
     entry.setAttribute('tabindex','-1');entry.focus({preventScroll:true});
     entry.scrollIntoView({block:'center'});
   }else $('#followHistory').scrollIntoView();
 }
}
function routedTasks(h,key){
 const pending=h.items.filter(openFollow);
 if(!pending.length)return;
 const name={trace:'付款异常',checks:'申报异常',review:'待确认事项'}[key];
 const content=pending.map(t=>'<article><b>'+esc(t.title)+'</b> '+(t.merged||[]).map(f=>button(f.title,'history','link',f.file)).join('')+
 (t.file?button('依据','history','link',t.file):'')+(mayHandle(t)?button('办理','routeWork','link',t.id):'')+'</article>').join('');
 $('.pageHead')?.insertAdjacentHTML('afterend','<details class="taskRefs supplements" data-area="'+key+'"><summary>'+name+' · '+pending.length+' 项</summary>'+content+'</details>');
}
async function editWork(t,file,claimSeq,step=null){
 if(!canEdit()||(t&&!mayHandle(t)))throw Error('当前账号无权办理该事项。');
 const ticket=generation, linked=!!t?.origin;
 const config=linked&&user.level!=='admin'&&!user.teamWork?null:await api('tasks/options');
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
 const basics=t?'<p><b>'+esc(t.title)+'</b></p>'+followEvidence(t)+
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
   if(t.feedbackRevision){
     const version=document.createElement('input');
     version.type='hidden';version.name='feedbackRevision';version.value=t.feedbackRevision;
     form.append(version);
   }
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

