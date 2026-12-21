// 案卷工作概览、跟进和日历共用演示版原模板。每个挂载点独立持有已授权快照，
// 不使用演示版的本地存储、角色切换、文档路径或全局路由。
export function mountReference(hostElement,ctx,home) {
  const phases=Object.entries(ctx.data.phases).map(([id,name])=>({id,name}));
  const caseNodes=ctx.data.nodes,stageNames=ctx.data.stages;
  const statuses=['待办理','办理中','待复核','已完成'],eventKinds=['办理','外部','沟通'];
  const stepsFor=id=>caseNodes.find(n=>n.id===id)?.steps||[];
  const caseTasks=d=>d.tasks,caseEvents=d=>d.events,currentStage=d=>d.currentStage,currentPhase=d=>d.currentPhase;
  const today=()=>ctx.data.day, catalogue=c=>c.data.localCase, isClient=c=>c.data.client, claimMoney=ctx.claimMoney;
  const actorOptions=ctx.data.people.map(p=>[p.id,p.name]);
  const clientOwner=id=>ctx.data.people.some(p=>p.id===id&&p.role==='client');
  const canChange=row=>row?.editable||row?.canChangeState;
function bindEvidence(ctx,editor,selected) {
  const docs=(ctx.data.docs||ctx.data.localCase.docs||[]),docById=new Map(docs.map(d=>[d.id,d])), {esc}=ctx;
  const query=editor.querySelector('[data-cp-query]'), available=editor.querySelector('[data-cp-choices]'),chosen=editor.querySelector('[data-cp-chosen]');
  function render() {
    const q=query.value.trim().toLowerCase();
    const matches=docs.filter(d=>!selected.has(d.id) && (!q||(d.title+' '+(d.sourcePath||'')).toLowerCase().includes(q)));
    available.innerHTML=matches.slice(0,8).map(d=>'<button type="button" class="cp-picker-link" data-cp-add-doc="'+esc(d.id)+'" title="'+esc(d.sourcePath||d.title)+'">'+esc(d.title)+'</button>').join('')||
      '<small>没有匹配的原件</small>';
    chosen.innerHTML=[...selected].filter(id=>docById.has(id)).map(id=>
      '<button type="button" class="cp-picked" data-cp-remove-doc="'+esc(id)+'" aria-label="移除 '+esc(docById.get(id).title)+'">'+esc(docById.get(id).title)+' ×</button>').join('');
  }
  query.oninput=render;
  editor.querySelector('.cp-picker').onclick=e=>{
    const b=e.target.closest('button');if(!b)return;
    if(b.dataset.cpAddDoc)selected.add(b.dataset.cpAddDoc);
    if(b.dataset.cpRemoveDoc)selected.delete(b.dataset.cpRemoveDoc);
    render();
  };
  render();
}

const collator = new Intl.Collator('zh-CN', {numeric:true});
const dateLabel = value => value.replaceAll('-', '.');

function scheduledTitle(event) {
  if(event.stepId!=='meeting-receive')return event.title;
  const named=event.title.replace(/^收到/,'').match(/^(.*会议)通知$/);
  return (named?(named[1]==='会议'?'债权人会议':named[1]):'债权人会议 · '+event.title)+'（通知所列会期）';
}

function renderPersonalInbox(ctx, tasks, actor, day, contextFor) {
  const client = ctx.data.audience === 'client';
  const mine = tasks.filter(t => t.mine && t.status !== '已完成')
    .sort((a,b) => (a.due || '9999').localeCompare(b.due || '9999') ||
      Number(b.status === '待复核') - Number(a.status === '待复核') || collator.compare(a.title,b.title));
  const overdue = mine.filter(t => t.due && t.due < day).length;
  const dueToday = mine.filter(t => t.due === day).length;
  const dueSummary = [overdue ? '逾期 '+overdue+' 项' : '', dueToday ? '今天到期 '+dueToday+' 项' : ''].filter(Boolean);
  function row(task) {
    const due = task.due === day ? '今天到期' : task.due && task.due < day ? dateLabel(task.due)+' 已逾期' : task.due ? dateLabel(task.due)+' 到期' : '';
    const meta = [task.status, contextFor(task)].filter(Boolean).map(ctx.esc).join(' · ');
    return '<li><a href="#/progress?task='+encodeURIComponent(task.id)+'"><span><strong>'+ctx.esc(task.title)+
      '</strong><small>'+meta+'</small></span>'+(due?'<time datetime="'+ctx.esc(task.due)+'" class="'+(task.due<=day?'due':'')+'">'+ctx.esc(due)+'</time>':'')+
      (ctx.icon?.('chevron-right',14)||'')+'</a></li>';
  }
  return '<section class="card zr-card home-card dh-inbox" aria-labelledby="dh-personal"><header class="boxhead"><h2 id="dh-personal">'+
    (client?'需要我配合':'我的待办')+'</h2><a class="text-link" href="#/progress?tab=tasks&amp;scope=mine">查看全部'+
    (ctx.icon?.('arrow-right',14)||'')+'</a></header><div class="dh-personal-body"><div class="dh-total"><small>'+
    ctx.esc(actor)+'</small><div><strong>'+mine.length+'</strong><span>项</span></div>'+
    (dueSummary.length?'<small class="dh-due-count">'+dueSummary.join(' · ')+'</small>':'')+'</div>'+
    (mine.length?'<ul class="dh-tasks">'+mine.slice(0,3).map(row).join('')+'</ul>':'<p class="dh-empty">'+
      (client?'目前没有需要您配合的事项。':'目前没有分给你的待办。')+'</p>')+'</div></section>';
}

// Only expressly scheduled project events appear here. Personal task deadlines remain in the task list and full calendar.
function renderUpcoming(ctx, day, events) {
  const rows = events.filter(e=>e.scheduled && e.scheduled >= day)
    .sort((a,b)=>a.scheduled.localeCompare(b.scheduled)||collator.compare(a.title,b.title)).slice(0,3);
  const entry=e=>e.doc && !ctx.data.localCase ? '<button type="button" data-doc="'+ctx.esc(e.doc)+'">'+ctx.esc(e.title)+'</button>' :
    '<a href="#/progress?event='+encodeURIComponent(e.id)+'">'+ctx.esc(scheduledTitle(e))+'</a>';
  return '<div class="dh-upcoming"><header><h3>近期安排</h3><a href="#/progress?tab=dates" class="text-link">完整日历'+
    (ctx.icon?.('arrow-right',13)||'')+'</a></header>'+
    (rows.length?'<ul>'+rows.map(e=>'<li><time datetime="'+ctx.esc(e.scheduled)+'">'+ctx.esc(dateLabel(e.scheduled))+
      '</time>'+entry(e)+'</li>').join('')+'</ul>':
      '<p class="dh-empty">'+(ctx.data.audience==='client'?'暂无已共享的日程。':'暂无已确定日期的安排。')+'</p>')+'</div>';
}

function claimData(ctx) {
  const c = catalogue(ctx);
  const claim = c.facts?.claim;
  return !isClient(ctx) && claim && (ctx.data.docs || c.docs || []).some(d => d.id === claim.doc) ? claim : null;
}

function claimOverview(ctx) {
  const claim = claimData(ctx);
  if (!claim || claimMoney(claim.amount) === '待核') return '';
  return '<section class="card zr-card home-card cash-card cp-claim"><header class="boxhead"><h2>债权申报</h2>' +
    '<a class="cash-link" href="#/ledger?book=claims">查看台账</a></header><div class="card-body">' +
    '<span>说明书列示的申报总额</span><p><strong>' + ctx.esc(claimMoney(claim.amount)) + '</strong> 元</p></div>' +
    '<button class="card-footer cash-bottom" type="button" data-cp-doc="' + ctx.esc(claim.doc) + '">' +
    '<span>查看金额说明书</span>' + (ctx.icon?.('chevron-right',15) || '') + '</button></section>';
}

const tabs={events:'进展记录',tasks:'待办事项',dates:'项目日历'};
const compactDate=value=>value?value.replaceAll('-','.'):'日期待核';
function docsFor(data){return data.docs||data.localCase.docs;}
function chip(ctx,label,tone=''){return '<span class="cp-chip '+tone+'">'+ctx.esc(label)+'</span>';}
function button(ctx,label,attr,style='text-link'){
  if(!ctx.data.canManage&&(attr.startsWith('data-cp-create')||attr.startsWith('data-cp-edit')))return '';
  return '<button type="button" class="'+style+'" '+attr+'>'+ctx.esc(label)+'</button>';}
function jump(ctx,row,key,label,style='cp-title'){
  return button(ctx,label||row.title,'data-cp-'+key+'="'+ctx.esc(row.id)+'"',style);
}
function timeline(ctx,rows,limit) {
  if(!rows.length)return '<p class="cp-empty">'+(ctx.data.audience==='client'?'团队尚未共享进展。':'暂无进展记录。')+'</p>';
  return '<ol class="cp-feed">'+rows.slice(0,limit).map(r=>
    '<li><time>'+compactDate(r.date)+'</time><span class="cp-pin" aria-hidden="true"></span><div>'+jump(ctx,r,'event')+
    '<small>'+ctx.esc([r.kind,r.source].filter(Boolean).join(' · '))+'</small></div></li>').join('')+'</ol>';
}
function dueTag(ctx,t) {
  if(t.status==='已完成')return chip(ctx,t.status);
  if(!t.due)return '<small>期限未定</small>';
  const overdue=t.due<today();
  return chip(ctx,(overdue?'逾期 · ':'')+compactDate(t.due),overdue?'due':'');
}
function taskRows(ctx,rows) {
  return rows.length?'<ul class="cp-list">'+rows.map(r=>'<li><div>'+jump(ctx,r,'task')+
    '<small>'+ctx.esc([r.owner,r.status].join(' · '))+'</small></div>'+dueTag(ctx,r)+'</li>').join('')+'</ul>':
    '<p class="cp-empty">当前条件下没有待办。</p>';
}
function phaseTrack(ctx,selected,home,tasks) {
  const active=currentPhase(ctx.data), registered=caseEvents(ctx.data).some(e=>e.setPhase);
  return '<div class="'+(home?'stagepath':'wk-stages')+'" role="group" aria-label="项目阶段">'+phases.map((p,i)=>{
    const current=p.id===active, open=tasks.filter(t=>t.phase===p.id&&t.status!=='已完成').length;
    const state=current?(registered?'当前阶段':'当前办理所在阶段'):open?open+' 项待办':'';
    return '<button type="button" data-cp-phase="'+p.id+'" class="'+(home?'stage '+(current?'current':'later'):'wk-stage'+(current?' wk-current':''))+
      '" aria-pressed="'+(p.id===selected)+'" '+(current?'aria-current="step"':'')+'><span class="'+(home?'stage-track':'wk-stage-top')+'"><i>'+(i+1)+'</i></span>'+
      '<strong>'+ctx.esc(p.name)+'</strong><small>'+state+'</small></button>';
  }).join('')+'</div>';
}
function stageCard(ctx, tasks, events) {
  const {data,esc}=ctx, phase=currentPhase(data), stage=currentStage(data);
  const client=data.audience==='client', latest=events[0];
  const checkpoints=caseNodes.filter(n=>n.phase===phase).map(n=>{
    const members=tasks.filter(t=>t.milestone===n.id), updates=events.filter(e=>e.milestone===n.id);
    if (client && !members.length && !updates.length) return '';
    const open=members.filter(t=>t.status!=='已完成');
    const notice=updates.find(e=>e.stepId==='meeting-receive');
    const next=(notice && open.find(t=>t.eventId===notice.id)) || open[0];
    const detail=next?.title || updates[0]?.title || (members.length?'查看办理结果':'查看核查步骤');
    return '<button type="button" class="ms-node" data-cp-phase="'+n.phase+'" data-cp-node="'+n.id+'"><span><strong>'+esc(n.name)+
      '</strong><small>'+esc(detail)+'</small></span>'+(ctx.icon?.('chevron-right',15)||'')+'</button>';
  }).join('');
  const stageLabel=stageNames[stage];
  const stageLine=stageLabel?'<strong class="ms-current">当前办理 · '+esc(stageLabel)+'</strong>':'';
  const latestCard='<div class="ms-update"><header><h3>'+(client?'已共享进展':'最近进展')+'</h3>'+
    '<a class="text-link" href="#/progress?tab=events&amp;phase=all">全部进展'+(ctx.icon?.('arrow-right',13)||'')+'</a></header>'+
    (latest?'<div class="ms-dateline"><time datetime="'+esc(latest.date)+'">'+esc(compactDate(latest.date))+'</time><span>'+
      esc(latest.kind==='沟通'?'沟通记录':latest.kind||'办理记录')+'</span></div>'+jump(ctx,latest,'event',latest.title,'ms-update-title')+
      (latest.note?'<p>'+esc(latest.note)+'</p>':''):'<p>'+(client?'团队尚未共享进展。':'暂无办理记录。')+'</p>')+'</div>';
  return '<section class="card zr-card home-card dh-phase ms-overview"><header class="boxhead"><div><h2>项目里程碑</h2>'+stageLine+'</div>'+
    '<a class="text-link" href="#/progress">项目跟进'+(ctx.icon?.('arrow-right',14)||'')+'</a></header>'+
    phaseTrack(ctx,phase,true,tasks)+(!phase?'<p class="dh-empty">'+(client?'尚无已披露的项目阶段。':'尚未登记当前项目阶段。')+'</p>':'')+
    '<div class="ms-brief">'+latestCard+(checkpoints?'<div class="ms-work"><h3>本阶段办理</h3><div class="ms-nodes">'+checkpoints+'</div></div>':'')+'</div></section>';
}
function homeSources(ctx, tasks, events) {
  const {data,esc}=ctx, visible=docsFor(data), client=data.audience==='client';
  const refs=new Map(), docsById=new Map(visible.map(d=>[d.id,d]));
  function add(id,reason) {
    if(docsById.has(id) && !refs.has(id)) refs.set(id,reason);
  }
  if (client) {
    for(const doc of visible.slice(0,3)) add(doc.id, doc.kind || '已共享');
  } else {
    for (const task of tasks.filter(t=>t.mine && t.status!=='已完成')) {
      for (const id of task.docs || []) add(id,task.title);
    }
    for (const event of events.slice(0,3)) for (const id of event.docs || []) add(id,event.title);
    const facts=data.localCase.facts || {};
    add(facts.engagementDocs?.find(id=>docsById.has(id)),'核对委托范围');
    add(facts.pleadingDocs?.find(id=>docsById.has(id)),'核对既有诉讼请求');
  }
  const rows=[...refs].slice(0,3).map(([id,reason])=>{
    const doc=docsById.get(id);
    return '<li><button type="button" data-cp-doc="'+esc(id)+'"><i>'+esc(doc.ext || '文件')+'</i><span><strong>'+
      esc(doc.filename || doc.title)+'</strong><small>'+esc(reason)+'</small></span>'+(ctx.icon?.('chevron-right',14)||'')+'</button></li>';
  }).join('');
  return '<section class="card zr-card home-card dh-files"><header class="boxhead"><h2>'+(client?'已共享资料':'办理依据')+
    '</h2><a class="text-link" href="#/files">项目资料'+(ctx.icon?.('arrow-right',14)||'')+'</a></header>'+
    (rows?'<ul>'+rows+'</ul>':'<p class="dh-empty">'+(client?'尚未收到共享原件。':'当前事项尚未关联原件。')+'</p>')+'</section>';
}
function renderCaseHome(ctx) {
  const {data}=ctx, tasks=caseTasks(data), events=caseEvents(data), day=today();
  const inbox=renderPersonalInbox(ctx,tasks,data.actor,day,t=>caseNodes.find(n=>n.id===t.milestone)?.name);
  const updates='<section class="card zr-card home-card dh-activity ms-agenda">'+renderUpcoming(ctx,day,events)+'</section>';
  const claim=claimOverview(ctx);
  if(!data.client){
    return '<div class="cp-shell po-resources">'+updates+homeSources(ctx,tasks,events)+claim+'</div>';
  }
  return '<div class="cp-shell daily-home'+(claim?' dh-with-claim':'')+'">'+stageCard(ctx,tasks,events)+inbox+
    updates+homeSources(ctx,tasks,events)+claim+'</div>';
}
function scheduleItems(tasks,events) {
  return [...tasks.filter(t=>t.due&&t.status!=='已完成').map(t=>({...t,day:t.due,link:'task',type:'待办期限'})),
    ...events.filter(e=>e.scheduled).map(e=>({...e,title:scheduledTitle(e),day:e.scheduled,link:e.doc?'doc':'event',id:e.doc||e.id,type:'已定安排'}))]
    .sort((a,b)=>a.day.localeCompare(b.day)||a.title.localeCompare(b.title,'zh-CN'));
}
function scheduleList(ctx,items,empty){
  return items.length?'<ul class="cp-list">'+items.map(r=>'<li><div>'+jump(ctx,r,r.link)+
    '<small>'+ctx.esc([r.type,r.owner].filter(Boolean).join(' · '))+'</small></div><time>'+compactDate(r.day)+'</time></li>').join('')+'</ul>':'<p class="cp-empty">'+empty+'</p>';
}
function renderProgressCalendar(ctx,tasks,events) {
  const items=scheduleItems(tasks,events);
  const now=ctx.data.day||today(), defaultMonth=now.slice(0,7);
  const pattern=/^(?:19|20|21)\d{2}-(?:0[1-9]|1[0-2])$/;
  const month=pattern.test(ctx.params.month||'')?ctx.params.month:defaultMonth;
  const [y,m]=month.split('-').map(Number);
  const monthAt=offset=>new Date(Date.UTC(y,m-1+offset,1)).toISOString().slice(0,7);
  const days=new Date(Date.UTC(y,m,0)).getUTCDate(),first=(new Date(Date.UTC(y,m-1,1)).getUTCDay()+6)%7;
  const selected=ctx.params.day?.startsWith(month+'-')?ctx.params.day:'';
  const inMonth=items.filter(i=>i.day.startsWith(month+'-')), counts=new Map();
  for(const row of inMonth)counts.set(row.day,(counts.get(row.day)||0)+1);
  const buttons=Array.from({length:days},(_,i)=>{
    const day=month+'-'+String(i+1).padStart(2,'0'),n=counts.get(day)||0;
    return '<button type="button" data-cp-day="'+day+'" aria-label="'+day+'，'+n+' 项" aria-pressed="'+(selected===day)+'" '+
      (now===day?'aria-current="date"':'')+'><b>'+(i+1)+'</b>'+(n?'<span>'+n+' 项</span>':'')+'</button>';
  }).join('');
  return '<div class="cp-calendar"><div><header><strong>'+y+' 年 '+m+' 月</strong><div>'+
    button(ctx,'上月','data-cp-month="'+monthAt(-1)+'"')+button(ctx,'本月','data-cp-month="'+defaultMonth+'"')+button(ctx,'下月','data-cp-month="'+monthAt(1)+'"')+
    '</div></header><div class="cp-month">'+[...'一二三四五六日'].map(d=>'<small>周'+d+'</small>').join('')+
    Array.from({length:first},()=>'<i aria-hidden="true"></i>').join('')+buttons+'</div></div>'+
    '<aside><header><strong>'+(selected?compactDate(selected):'本月安排')+'</strong>'+(selected?button(ctx,'全月','data-cp-month="'+month+'"'):'')+
    '</header>'+scheduleList(ctx,selected?inMonth.filter(r=>r.day===selected):inMonth,'该时段没有已登记的安排。')+'</aside></div>';
}
function stageNavigation(ctx,phase,node,tasks,events) {
  const chosen=phases.find(p=>p.id===phase);
  const stages='<section class="card zr-card wk-panel"><header class="wk-head"><h2>项目里程碑</h2>'+
    button(ctx,'全部阶段','data-cp-phase="all"','wk-text')+'</header>'+phaseTrack(ctx,phase,false,tasks)+'</section>';
  if(!chosen || node)return stages;
  const internal=ctx.data.audience==='team';
  const cards=caseNodes.filter(n=>n.phase===phase).map(n=>{
    const rows=tasks.filter(t=>t.milestone===n.id),done=rows.filter(t=>t.status==='已完成').length;
    const updates=events.filter(e=>e.milestone===n.id);
    if(!internal&&!rows.length&&!updates.length)return '';
    const description=rows.length>done?rows.length-done+' 项待办':updates.length?updates.length+' 条进展':done?done+' 项已办结':'办理指引';
    return '<button type="button" class="wk-delivery" data-cp-phase="'+phase+'" data-cp-node="'+n.id+
      '"><span class="wk-node-top">'+ctx.esc(description)+'</span><strong>'+ctx.esc(n.name)+
      '</strong><span class="wk-criterion">'+ctx.esc(updates[0]?.title||rows.find(t=>t.status!=='已完成')?.title||(internal?n.criterion:''))+
      '</span><span class="wk-card-cta">'+(internal?stepsFor(n.id).length+' 个办理步骤':'查看共享记录')+' ›</span></button>';
  }).join('');
  return stages+'<section class="card zr-card wk-panel"><header class="wk-head"><div><p class="wk-breadcrumb">'+ctx.esc(chosen.name)+
    '</p><h2>交付节点</h2></div></header>'+(cards?'<div class="wk-node-grid">'+cards+'</div>':'<p class="cp-empty">这个阶段尚无已共享的办理事项。</p>')+'</section>';
}
function nodeEvidence(ctx,node,rows) {
  if(!node)return '';
  const data=ctx.data,catalog=data.localCase,internal=data.audience==='team';
  const directory=internal&&(node.id==='M21'||node.id==='M23');
  const mode=node.id==='M21'?'?mode=original':'';
  const index=directory?'<a class="wk-source" href="#/files'+mode+'">'+(mode?'查看接收原目录':'查看归档目录')+'</a>':'';
  const references=!internal?[]:node.id==='M11'||node.id==='M12'?catalog.facts?.engagementDocs||[]:
    node.id==='M22'?(catalog.products||[]).flatMap(p=>p.docs||[]):[];
  const ids=[...new Set([...rows.flatMap(row=>row.docs||[]),...references])];
  const docs=availableDocs(ctx,ids,6);
  return index||docs?'<div class="cp-node-evidence">'+index+docs+'</div>':'';
}
function availableDocs(ctx,ids,limit=Infinity) {
  const docs=docsFor(ctx.data),map=new Map(docs.map(d=>[d.id,d]));
  const found=ids.map(id=>map.get(id)).filter(Boolean);
  if(!found.length)return '';
  const links=items=>items.map(d=>button(ctx,d.title,'data-cp-doc="'+ctx.esc(d.id)+'"','wk-source')).join('');
  return '<div class="cp-docs">'+links(found.slice(0,limit))+(found.length>limit?
    '<details><summary>其余 '+(found.length-limit)+' 份原件</summary>'+links(found.slice(limit))+'</details>':'')+'</div>';
}
function stepList(ctx,node,tasks,events) {
  return '<ol class="cp-steps">'+stepsFor(node.id).map(step=>{
    const related=tasks.filter(t=>t.stepId===step.id), open=related.filter(t=>t.status!=='已完成');
    const history=events.filter(e=>e.stepId===step.id);
    const label=open.length?'待办 '+open.length:history.length?'已登记':step.trigger?'有条件办理':'办理指引';
    const attrs=' data-cp-step="'+ctx.esc(step.id)+'"';
    const tasksHtml=related.map(t=>jump(ctx,t,'task',t.title+' · '+t.status,'wk-text')).join('');
    const eventsHtml=history.slice(0,3).map(e=>jump(ctx,e,'event',compactDate(e.date)+'　'+e.title,'wk-text')).join('');
    return '<li><details class="cp-step"'+(step.id===ctx.params.step?' open':'')+'><summary><strong>'+ctx.esc(step.title)+'</strong><small>'+ctx.esc(label)+'</small></summary>'+
      '<div class="cp-step-body">'+(step.trigger?'<p class="cp-step-trigger"><b>办理条件</b>'+ctx.esc(step.trigger)+'</p>':'')+
      '<p>'+ctx.esc(step.action)+'</p><p class="cp-step-evidence"><b>留存依据</b>'+ctx.esc(step.evidence)+'</p>'+
      (tasksHtml||eventsHtml?'<div class="cp-step-links">'+tasksHtml+eventsHtml+'</div>':'')+
      '<div class="cp-step-controls">'+(!open.length?button(ctx,'建待办','data-cp-create="task"'+attrs,'soft-btn'):'')+
      button(ctx,step.id==='meeting-receive'?'登记收到通知':'登记进展','data-cp-create="event"'+attrs,'wk-text')+
      '</div></div></details></li>';
  }).join('')+'</ol>';
}
function nodeOverview(ctx,node,tasks,events) {
  const teamView=ctx.data.audience==='team',open=tasks.filter(t=>t.status!=='已完成'),latest=events[0];
  const back=button(ctx,'返回本阶段','data-cp-phase="'+ctx.esc(node.phase)+'"','wk-text');
  const sources=nodeEvidence(ctx,node,[...events,...tasks]);
  return '<section class="card zr-card wk-panel cp-node" id="cp-stage-records" data-cp-node-focus tabindex="-1"><header class="wk-head"><div>'+
    '<p class="wk-breadcrumb">'+ctx.esc(phases.find(p=>p.id===node.phase).name)+'</p><h2>'+ctx.esc(node.name)+'</h2></div>'+back+'</header>'+
    '<div class="cp-node-digest"><div><h3>最近进展</h3>'+(latest?jump(ctx,latest,'event')+
      '<p>'+ctx.esc([compactDate(latest.date),latest.source].filter(Boolean).join(' · '))+'</p>'+
      (latest.note?'<p>'+ctx.esc(latest.note)+'</p>':''):'<p>'+(teamView?'尚无节点进展。':'尚无共享进展。')+'</p>')+'</div>'+
    '<div><h3>'+(teamView?'待办理':'需我配合')+'</h3>'+(open.length?taskRows(ctx,open):'<p>暂无'+(teamView?'在办事项':'需配合事项')+'。</p>')+'</div></div>'+
    (sources?'<div class="cp-node-material"><h3>相关原件</h3>'+sources+'</div>':'')+
    (teamView?'<header class="cp-step-head"><h3>办理步骤</h3><small>'+stepsFor(node.id).length+' 项</small></header>'+stepList(ctx,node,tasks,events):'')+
    '<footer class="cp-node-nav">'+Object.entries(tabs).map(([id,label])=>button(ctx,label,'data-cp-tab="'+id+'"','wk-text')).join('')+'</footer></section>';
}
function detailPane(ctx,row,isTask) {
  const {data,esc}=ctx, teamView=data.audience==='team',history=!isTask&&row.taskId;
  const relation=isTask?caseEvents(data).find(e=>e.id===row.eventId):null;
  const next=!isTask?caseTasks(data).filter(t=>t.eventId===row.id):[];
  const notice=!isTask&&row.stepId==='meeting-receive';
  const dateLabel=notice?'通知收件日':row.stepId==='filing-proof'?'凭据所载递交日':row.kind==='沟通'?'沟通日':'发生日期';
  const fields=isTask?[['经办人',row.owner],['办理期限',row.due||'未定'],['办理状态',row.status]]:
    [[dateLabel,row.date],['进展类型',row.kind],['来源',row.source],[notice?'通知载明的会议日期':'已定安排',row.scheduled]];
  if(!isTask&&row.stepId==='filing-proof'&&row.filedAmount)fields.push(['本次提交金额（元）',row.filedAmount]);
  if(teamView)fields.push(['可见范围',!row.public?'团队内部':isTask&&!row.needsClient?'仅向委托人共享办结和重开记录':'委托人可见']);
  const opinionUrl=teamView&&row.opinionOf?'#/opinion?'+esc(new URLSearchParams(row.opinionOf).toString()):'';
  const edit=opinionUrl?'<a class="soft-btn" href="'+opinionUrl+'">查看事项意见</a>':
    teamView&&canChange(row)&&!history&&!row.findingId?button(ctx,isTask?'更新办理':'编辑进展','data-cp-edit="'+(isTask?'task':'event')+'" data-id="'+esc(row.id)+'"','soft-btn'):'';
  const step=stepsFor(row.milestone).find(s=>s.id===row.stepId);
  return '<article class="cp-detail" tabindex="-1" data-cp-focus><header><div><small>'+esc([phases.find(p=>p.id===row.phase)?.name,caseNodes.find(n=>n.id===row.milestone)?.name,teamView?step?.title:'',stageNames[row.stage]].filter(Boolean).join(' / '))+'</small><h3>'+esc(row.title)+'</h3></div>'+
    button(ctx,'收起','data-cp-tab="'+(isTask?'tasks':'events')+'"','wk-text')+'</header><dl>'+
    fields.filter(([,v])=>v).map(([k,v])=>'<div><dt>'+k+'</dt><dd>'+esc(v)+'</dd></div>').join('')+'</dl>'+
    (row.note?'<p class="cp-prose">'+esc(row.note)+'</p>':'')+availableDocs(ctx,row.docs)+
    (isTask&&teamView&&row.canOpenBoard?'<a class="soft-btn" href="#jw-handoff">查看交接、办理与复核</a>':'')+
    (teamView&&row.reviewSubject?'<details class="cp-review-snapshot"><summary>送审意见 · 第 '+esc(row.reviewVersion)+' 版</summary><h4>'+
      esc(row.reviewSubject.title)+'</h4><p class="cp-prose">'+esc(row.reviewSubject.note)+'</p>'+
      (row.reviewSubject.gap?'<p>待补依据　'+esc(row.reviewSubject.gap)+'</p>':'')+
      availableDocs(ctx,row.reviewSubject.docs||[])+'</details>':'')+
    (relation?'<p>关联进展　'+jump(ctx,relation,'event')+'</p>':'')+
    (history&&caseTasks(data).some(t=>t.id===row.taskId)?'<p>'+jump(ctx,{id:row.taskId},'task','查看对应待办','text-link')+'</p>':'')+
    (next.length?'<h4>关联待办</h4>'+taskRows(ctx,next):'')+
    (isTask&&row.history?.length?'<h4>状态记录</h4>'+timeline(ctx,caseEvents(data).filter(e=>e.taskId===row.id)): '')+
    (row.findingId&&teamView?'<div class="cp-research">'+button(ctx,'查看调查依据','data-cp-research="'+esc(row.findingId)+'"','text-link')+
      '<label>办理状态 <select data-cp-research-status="'+esc(row.id)+'">'+options(ctx,pairs(['未开始','进行中','待复核','已完成']),row.status)+'</select></label><span role="alert" data-research-error></span></div>':'')+
    '<footer>'+edit+(isTask&&row.review?'<a class="soft-btn" href="#/review?caseDesk=work&amp;entry='+encodeURIComponent(row.review.id)+'">'+(row.canReview?'办理复核':'查看复核记录')+'</a>':'')+(!isTask&&row.revision&&teamView?button(ctx,'从此进展建待办','data-cp-create="task" data-event-id="'+esc(row.id)+'"','soft-btn'):'')+
    (!isTask&&data.canAdvise&&row.revision&&!history&&!row.opinionOf?'<a class="soft-btn" href="#/opinion?matter='+encodeURIComponent(row.id)+'">本事项法律意见</a>':'')+'</footer></article>';
}
function options(ctx,pairs,value) {
  return pairs.map(([k,v])=>'<option value="'+ctx.esc(k)+'" '+(k===value?'selected':'')+'>'+ctx.esc(v)+'</option>').join('');
}
function listSelect(ctx,label,name,list,value) {
  return '<label>'+label+'<select name="'+name+'">'+options(ctx,list,value)+'</select></label>';
}
const pairs=values=>values.map(v=>[v,v]);
function stepFormTitle(step,isTask) {
  if(!step)return '';
  return !isTask&&step.id==='meeting-receive'?'收到债权人会议通知':step.title;
}
function scopePicker({data,esc},row) {
  const items=(data.progressScope?.items||[]).filter(i=>i.status!=='withdrawn');
  if(!items.length||data.client||row&&!row.editable)return '';
  const tracks={product:'产品核对',claim:'债权申报',asset:'财产核查',delivery:'复核交付'};
  const ids=new Set(row?.scopeItemIds||[]);
  return '<fieldset class="wk-wide cp-picker cp-scope-picker"><legend>关联核查对象（选填，可多选）</legend>'+
    '<input type="search" data-scope-query aria-label="查找核查对象" placeholder="搜索批次、产品期次或对象编号">'+
    '<div class="cp-scope-options">'+items.map(i=>'<label class="wk-box"><input type="checkbox" name="scopeItemIds" value="'+esc(i.id)+'"'+(ids.has(i.id)?' checked':'')+'>'+
      '<span>'+esc([i.batch,tracks[i.track],i.code,i.title].join(' · '))+'</span></label>').join('')+
    '</div><small data-scope-count aria-live="polite"></small></fieldset>';
}
function form(ctx,type,row,stage) {
  const isTask=type==='task', {data,params,esc}=ctx, trigger=caseEvents(data).find(e=>e.id===params.from);
  const node=row?.milestone??trigger?.milestone??params.milestone??'';
  const phase=row?.phase??trigger?.phase??phases.find(p=>p.id===(params.phase||params.stage))?.id??caseNodes.find(n=>n.id===node)?.phase??'';
  const steps=stepsFor(node),step=steps.find(s=>s.id===(row?row.stepId:params.step));
  const owner=row?.assigneeId||data.actorId;
  // A removed assignee must not silently turn into the first member in the list.
  const owners=actorOptions.some(([id])=>id===owner)?actorOptions:[['','请选择经办人'],...actorOptions];
  const reviewers=data.people.filter(p=>p.canReview).map(p=>[p.id,p.name]);
  if(row?.reviewerId&&!reviewers.some(([id])=>id===row.reviewerId))reviewers.unshift([row.reviewerId,'原复核人已失效，请重新选择']);
  const notice=!isTask&&step?.id==='meeting-receive';
  const stageDefault={'claim-filing':'filing','claim-meeting':'followup','claim-feedback':'followup'}[node]||'';
  return '<form class="wk-form cp-form" data-cp-form="'+type+'" data-id="'+esc(row?.id||'')+'" data-rev="'+(row?.rev||0)+'">'+
    '<div class="wk-form-head"><h3>'+(row?'编辑':isTask?'新建':'登记')+(isTask?'待办':'进展')+'</h3>'+button(ctx,'取消','data-cp-tab="'+(isTask?'tasks':'events')+'"','wk-text')+'</div>'+
    (trigger?'<p class="wk-wide">关联进展　'+esc(trigger.title)+'</p>':'')+
    '<label class="wk-wide"><span data-cp-title-label>'+(notice?'通知名称或文号':'事项名称')+'</span><input name="title" required maxlength="160" value="'+esc(row?.title||stepFormTitle(step,isTask))+'"></label>'+
    listSelect(ctx,'项目阶段','phase',[['','待归入阶段'],...phases.map(p=>[p.id,p.name])],phase)+
    listSelect(ctx,'交付节点','milestone',[['','阶段内独立事项'],...caseNodes.filter(n=>n.phase===phase).map(n=>[n.id,n.name])],node)+
    listSelect(ctx,'办理步骤','stepId',[['','独立记录'],...steps.map(s=>[s.id,s.title])],step?.id||'')+
    listSelect(ctx,'申报办理环节','stage',[['','不涉及申报'],...Object.entries(stageNames)],row?.stage??trigger?.stage??(stage||stageDefault))+
    (isTask?listSelect(ctx,'经办人','owner',owners,owner)+
      listSelect(ctx,'指定复核人','reviewerId',[['','不指定'],...reviewers],row?.reviewerId||'')+
      '<label>办理期限<input type="date" name="due" value="'+esc(row?.due||'')+'"></label>'+
      listSelect(ctx,'办理状态','status',pairs(statuses),row?.status||statuses[0]):
      listSelect(ctx,'类型','kind',pairs(eventKinds),row?.kind||(notice?'外部':'办理'))+
      '<label><span data-cp-date-label>'+(notice?'通知收件日':'实际发生日')+'</span><input required type="date" name="date" max="'+today()+'" value="'+esc(row?.date||(step?.requiresEvidence?'':today()))+'"></label>'+
      '<label><span data-cp-scheduled-label>'+(notice?'通知载明的会议日期':'已定会议或安排日期')+'</span><input type="date" name="scheduled" value="'+esc(row?.scheduled||'')+'"></label>'+
      '<label class="wk-wide">消息或文件来源<input name="source" required maxlength="180" value="'+esc(row?.source||'')+'"></label>'+
      '<label class="wk-wide" data-cp-filing-amount'+(step?.id==='filing-proof'?'':' hidden')+'>本次正式提交金额（人民币元）'+
      '<input name="filedAmount" inputmode="decimal" maxlength="34" placeholder="按提交件填写，待核可留空" value="'+esc(row?.filedAmount||'')+'"></label>')+
    '<label class="wk-wide">办理说明<textarea name="note" rows="2" maxlength="1500"'+(notice?' placeholder="通知载明的参会方式、议题或待确认安排"':'')+'>'+esc(row?.note||'')+'</textarea></label>'+
    (isTask?scopePicker(ctx,row)+'<label class="wk-wide" data-cp-outcome hidden>办理结果或重新开启的原因<textarea name="outcome" rows="2" maxlength="1500"></textarea></label>':'')+
    '<fieldset class="wk-wide cp-picker"><legend>关联原件</legend><p class="cp-step-field-note" data-cp-step-note hidden></p><input type="search" data-cp-query aria-label="搜索关联原件" placeholder="输入文件名，支持关联多份">'+
    '<div data-cp-chosen></div><div data-cp-choices></div></fieldset>'+
    '<label class="wk-box"><input name="public" type="checkbox" '+(row?.public?'checked':'')+'><span data-share-label>'+
    (isTask&&!row?.needsClient?'向委托人共享办结和重开记录':'委托人可见')+'</span></label>'+
    (!isTask?'<label class="wk-box"><input name="setCurrent" type="checkbox" '+(row?.setCurrent?'checked':'')+'>以此更新申报办理环节</label>'+
      '<label class="wk-box"><input name="setPhase" type="checkbox" '+(row?.setPhase?'checked':'')+'>以此登记当前项目阶段</label>':'')+
    '<footer class="wk-wide"><button type="submit" class="main-btn">保存'+(isTask?'待办':'进展')+'</button><span data-cp-error role="alert"></span></footer></form>';
}
function taskListFilters(ctx,rows,scope){
  const teamView=ctx.data.audience==='team';
  const filters=teamView?[['mine','我的待办'],['open','团队待办'],['done','已办结'],['all','全部记录']]:
    [['mine','需我配合'],['done','已办结']];
  const selected=rows.filter(t=>scope==='all'||(scope==='done'?t.status==='已完成':t.status!=='已完成'&&(scope!=='mine'||t.mine)));
  return '<div class="cp-filters" role="group" aria-label="待办范围">'+filters.map(([k,v])=>'<button data-cp-scope="'+k+'" aria-pressed="'+(scope===k)+'">'+v+'</button>').join('')+'</div>'+taskRows(ctx,selected);
}
function renderCaseProgress(ctx) {
  const {data,params}=ctx,teamView=data.audience==='team',tasks=caseTasks(data),events=caseEvents(data);
  const task=tasks.find(t=>t.id===params.task), event=events.find(e=>e.id===params.event);
  const tab=task||params.create==='task'?'tasks':event||params.create==='event'?'events':Object.hasOwn(tabs,params.tab)?params.tab:'events';
  const legacy=Object.hasOwn(stageNames,params.stage)?params.stage:'';
  const request=params.phase||params.stage, requested=phases.find(p=>p.id===request);
  const requestedNode=caseNodes.find(n=>n.id===params.milestone&&(!requested||requested.id===n.phase));
  const node=requestedNode&&(teamView||[...tasks,...events].some(r=>r.milestone===requestedNode.id))?requestedNode:null;
  const teamContext=Boolean(request||node||(task&&!task.mine));
  const defaultScope=teamView&&teamContext?'open':'mine';
  const scopes=teamView?['mine','open','done','all']:['mine','done'];
  const scope=scopes.includes(params.scope)?params.scope:defaultScope;
  const explicitAll=request==='all'||Boolean(legacy)||tab==='tasks'&&!task;
  const shownPhase=requested?.id||node?.phase||(!explicitAll&&(task?.phase||event?.phase||currentPhase(data)))||'';
  const forStage=rows=>rows.filter(r=>(!legacy||r.stage===legacy)&&(!requested||r.phase===requested.id)&&(!node||r.milestone===node.id));
  const mutating=data.canManage&&teamView && ['task','event'].includes(params.create) && (!params.id || canChange((params.create==='task'?tasks:events).find(r=>r.id===params.id)));
  const editRow=params.id?(params.create==='task'?tasks:events).find(r=>r.id===params.id):null;
  const navigation=stageNavigation(ctx,shownPhase,node,tasks,events);
  const wrapper=html=>'<div class="cp-shell cp-progress wk-root">'+html+'</div>';
  if(node&&!params.tab&&!task&&!event&&!mutating)return wrapper(navigation+nodeOverview(ctx,node,forStage(tasks),forStage(events)));
  if(requestedNode&&!node)return wrapper(navigation+'<p class="cp-empty">当前节点尚无已共享的办理记录。</p>');
  const back=node?button(ctx,'返回'+node.name,'data-cp-phase="'+node.phase+'" data-cp-node="'+node.id+'"','wk-text cp-node-back'):'';
  const header='<header class="cp-record-head"><div class="cp-tabs" aria-label="跟进视图">'+Object.entries(tabs).map(([k,v])=>
    '<button type="button" data-cp-tab="'+k+'" aria-pressed="'+(tab===k)+'">'+v+'</button>').join('')+'</div>'+
    (teamView&&!mutating&&tab!=='dates'?button(ctx,tab==='tasks'?'新建待办':'登记进展','data-cp-create="'+(tab==='tasks'?'task':'event')+'"','main-btn'):'')+'</header>';
  const records=tab==='tasks'?taskListFilters(ctx,forStage(tasks),scope):tab==='dates'?renderProgressCalendar(ctx,forStage(tasks),forStage(events)):timeline(ctx,forStage(events));
  const panel='<section class="card zr-card wk-panel" id="cp-stage-records">'+back+header+
    (mutating?form(ctx,params.create,editRow,legacy):task||event?detailPane(ctx,task||event,Boolean(task)):'')+
    ('<p class="cp-scope">'+ctx.esc([requested?.name,node?.name,stageNames[legacy]].filter(Boolean).join(' / ')||'全部阶段')+'</p>')+
    nodeEvidence(ctx,node,[...forStage(tasks),...forStage(events)])+records+'</section>';
  const showListFirst=(tab==='tasks'||tab==='dates')&&!requested&&!node&&!legacy;
  return wrapper(showListFirst?panel+navigation:navigation+panel);
}
function bindForm(ctx,editor) {
  const {data,params}=ctx, type=editor.dataset.cpForm, isTask=type==='task';
  const rows=isTask?caseTasks(data):caseEvents(data), row=rows.find(r=>r.id===editor.dataset.id);
  const trigger=caseEvents(data).find(e=>e.id===params.from);
  const known=new Set(docsFor(data).map(d=>d.id));
  const selected=new Set((row?.docs||[...(trigger?.docs||[]),params.doc]).filter(id=>known.has(id)));
  bindEvidence(ctx,editor,selected);
  const fields=editor.elements;
  const scopeQuery=editor.querySelector('[data-scope-query]');
  if(scopeQuery){
    const options=Array.from(editor.querySelectorAll('.cp-scope-options label'));
    const filterScope=()=>{
      const term=scopeQuery.value.trim().toLocaleLowerCase();
      let selected=0,shown=0;
      for(const option of options){
        if(option.querySelector('input').checked)selected++;
        option.hidden=!option.textContent.toLocaleLowerCase().includes(term);
        if(!option.hidden)shown++;
      }
      editor.querySelector('[data-scope-count]').textContent='已选 '+selected+' 个 · '+(shown?'显示 '+shown+' 个':'未找到匹配对象');
    };
    scopeQuery.oninput=filterScope;
    editor.querySelector('.cp-scope-options').onchange=filterScope;
    filterScope();
  }
  // 已送审、已办结的任务只允许有权限的办理人更新状态。
  if(isTask){
    if(row&&!row.editable){
      for(const el of fields)if(!['status','outcome'].includes(el.name)&&el.type!=='submit'&&el.type!=='button')el.disabled=true;
      editor.querySelector('.cp-picker').inert=true;
    }
    const allowed=row?.allowedStatuses||statuses;
    fields.status.innerHTML=options(ctx,pairs(allowed),row?.status||statuses[0]);
  }
  const selectedStep=()=>stepsFor(fields.milestone.value).find(s=>s.id===fields.stepId.value);
  let suggested=stepFormTitle(selectedStep(),isTask);
  function reflectStep(changed){
    const step=selectedStep(), title=stepFormTitle(step,isTask);
    if(changed&&!row&&(!fields.title.value||fields.title.value===suggested))fields.title.value=title;
    suggested=title;
    const notice=!isTask&&step?.id==='meeting-receive';
    const hint=editor.querySelector('[data-cp-step-note]');
    hint.hidden=!step;
    hint.textContent=step?('本步骤依据 · '+step.evidence):'';
    if(!isTask){
      const filing=step?.id==='filing-proof';
      editor.querySelector('[data-cp-filing-amount]').hidden=!filing;
      fields.filedAmount.disabled=!filing;
      editor.querySelector('[data-cp-title-label]').textContent=notice?'通知名称或文号':'事项名称';
      editor.querySelector('[data-cp-date-label]').textContent=notice?'通知收件日':filing?'凭据所载递交日':'实际发生日';
      editor.querySelector('[data-cp-scheduled-label]').textContent=notice?'通知载明的会议日期':'已定会议或安排日期';
      fields.note.placeholder=notice?'通知载明的参会方式、议题或待确认安排':'';
      if(notice&&changed&&!row){fields.kind.value='外部';if(fields.date.value===today())fields.date.value='';}
      if(filing&&changed&&!row&&fields.date.value===today())fields.date.value='';
    }
  }
  function changeNode(){
    const steps=stepsFor(fields.milestone.value);
    fields.stepId.innerHTML=options(ctx,[['','独立记录'],...steps.map(s=>[s.id,s.title])],fields.stepId.value);
    reflectStep(true);
  }
  fields.stepId.onchange=()=>reflectStep(true);
  fields.milestone.onchange=changeNode;
  fields.phase.onchange=()=>{
    const nodes=caseNodes.filter(n=>n.phase===fields.phase.value);
    fields.milestone.innerHTML=options(ctx,[['','阶段内独立事项'],...nodes.map(n=>[n.id,n.name])],fields.milestone.value);
    changeNode();
  };
  reflectStep(false);
  function toggleOutcome(){
    if(!isTask)return;
    const changed=fields.status.value!==row?.status&&(fields.status.value==='已完成'||row?.status==='已完成');
    fields.outcome.required=changed;
    editor.querySelector('[data-cp-outcome]').hidden=!changed;
  }
  toggleOutcome();
  if(isTask){
    fields.status.onchange=toggleOutcome;
    function updateSharing(){
      const assignedToClient=clientOwner(fields.owner.value);
      fields.public.required=assignedToClient;
      editor.querySelector('[data-share-label]').textContent=row?.reviewOf?'向委托人共享办理结果（保留内部送审意见）':
        assignedToClient?'向委托人共享这项待办':'向委托人共享办结和重开记录';
    }
    fields.owner.required=true;
    fields.owner.onchange=updateSharing;
    updateSharing();
  }
  editor.onsubmit=async e=>{
    e.preventDefault();
    const submit=editor.querySelector('[type=submit]');
    if(submit?.disabled)return;
    if(submit)submit.disabled=true;
    const form=new FormData(editor), values=Object.fromEntries(form);
    try{
      const clean=values;
      if(!editor.isConnected)return;
      const id=await ctx.save(type,{...clean,id:row?.id,rev:Number(editor.dataset.rev),public:form.has('public'),
        scopeItemIds:scopeQuery&&(row||form.has('scopeItemIds'))?form.getAll('scopeItemIds'):undefined,
        docs:[...selected],eventId:trigger?.id||row?.eventId,reuseStepTask:isTask&&!row&&Boolean(clean.stepId),
        setCurrent:form.has('setCurrent'),setPhase:form.has('setPhase')});
      ctx.go('progress',params.milestone&&clean.milestone?{phase:clean.phase,milestone:clean.milestone,[type]:id}:{[type]:id});
    }catch(err){editor.querySelector('[data-cp-error]').textContent=err.message;}
    finally{if(submit)submit.disabled=false;}
  };
  requestAnimationFrame(()=>{if(editor.isConnected)fields.title.focus();});
}
function bindCaseProgress(ctx) {
  const host=hostElement.querySelector('.cp-shell');if(!host)return;
  const {params,data}=ctx;
  const go=p=>ctx.go('progress',p);
  function preserveStage(extra){
    return Object.fromEntries(Object.entries({stage:params.stage,phase:params.phase,milestone:params.milestone,...extra}).filter(([,v])=>v));
  }
  function openRecord(type,id){
    const next={[type]:id,scope:type==='task'?params.scope:''};
    if(params.milestone){
      const row=(type==='task'?caseTasks(data):caseEvents(data)).find(r=>r.id===id);
      if(row&&row.milestone!==params.milestone)Object.assign(next,{stage:'',phase:row.phase,milestone:row.milestone});
    }
    go(preserveStage(next));
  }
  host.onclick=e=>{
    const b=e.target.closest('button');if(!b||!host.contains(b))return;
    const x=b.dataset;
    if(x.date)ctx.go('overview',{day:x.date});
    else if(x.cpDoc)ctx.openDoc(x.cpDoc);
    else if(x.cpTask)openRecord('task',x.cpTask);
    else if(x.cpEvent)openRecord('event',x.cpEvent);
    else if(x.cpTab)go(preserveStage({tab:x.cpTab,scope:x.cpTab==='tasks'?params.scope:''}));
    else if(x.cpMonth)go(preserveStage({tab:'dates',month:x.cpMonth}));
    else if(x.cpDay)go(preserveStage({tab:'dates',month:x.cpDay.slice(0,7),day:x.cpDay}));
    else if('cpMine' in x)go({tab:'tasks',scope:'mine'});
    else if(x.cpScope)go(preserveStage({tab:'tasks',scope:x.cpScope}));
    else if(x.cpPhase)go(x.cpNode?{phase:x.cpPhase,milestone:x.cpNode}:{phase:x.cpPhase,tab:params.tab||'events'});
    else if('cpStage' in x)go({stage:x.cpStage,tab:x.targetTab||params.tab||'events'});
    else if(x.cpCreate)go(preserveStage({create:x.cpCreate,step:x.cpStep,from:x.eventId||''}));
    else if(x.cpEdit)go(preserveStage({create:x.cpEdit,id:x.id}));
    else if(x.cpResearch)ctx.openResearch({product:data.research.findings.find(f=>f.id===x.cpResearch)?.products?.[0],findingId:x.cpResearch});
  };
  const research=host.querySelector('[data-cp-research-status]');
  if(research)research.onchange=async()=>{
    const id=research.dataset.cpResearchStatus;research.disabled=true;
    try{ctx.setResearch(await ctx.changeResearchTask(id,research.value));ctx.refresh();}
    catch(err){research.value=caseTasks(data).find(t=>t.id===id)?.status;host.querySelector('[data-research-error]').textContent=err.message;}
    finally{research.disabled=false;}
  };
  const editor=host.querySelector('[data-cp-form]');
  if(editor)bindForm(ctx,editor);
  else if(params.task||params.event)requestAnimationFrame(()=>host.querySelector('[data-cp-focus]')?.focus());
  else if(params.milestone&&!params.tab)requestAnimationFrame(()=>host.querySelector('[data-cp-node-focus]')?.focus({preventScroll:true}));
}
  hostElement.innerHTML=home?renderCaseHome(ctx):renderCaseProgress(ctx);
  for(const a of hostElement.querySelectorAll('a[href^="#/"]')){
    const [name,search]=a.getAttribute('href').slice(2).split('?');
    a.href=ctx.href(name,Object.fromEntries(new URLSearchParams(search)));
  }
  bindCaseProgress(ctx);
}
