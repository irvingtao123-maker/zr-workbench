function supplementList(items){
 if(!items?.length)return '';
 return '<details class="taskRefs supplements"><summary>补充材料待核 · '+items.length+' 份（未计入申报）</summary>'+
 items.map(x=>'<article>'+button(x.title,'history','link',x.file)+' · 第 '+x.edition+' 版　'+esc(x.kind)+' · '+esc(x.status)+
 (x.seq?button('第 '+x.seq+' 笔','openClaim','link',x.seq):'')+
 '<small>'+esc([x.product,x.summary,x.extra].filter(Boolean).join(' · '))+'</small></article>').join('')+'</details>';
}
const milestoneIcons={
  M11:'file-text', M12:'files', M13:'circle-user-round',
  M21:'files', M22:'combine', M23:'folder-tree',
  'claim-filing':'file-output','claim-feedback':'file-search','claim-meeting':'calendar-days',
  'property-evidence':'scan-search',M41:'file-check',M42:'bell',M43:'folder-closed'
};
function nodeList(h,phase,compact=false){
  return h.milestones.filter(n=>n.phase===phase).map(n=>{
    const info=nodeSummary(n);
    const title='<strong>'+esc(n.name)+'</strong>';
    const infoText='<small>'+esc(info||'查看核查步骤')+'</small>';
    const content=compact?uiIcon(milestoneIcons[n.id]||'list-checks',17)+
      '<span>'+title+(info?infoText:'')+'</span>'+uiIcon('chevron-right',14):title+infoText;
    return '<button type="button" data-node="'+esc(n.id)+'" title="查看核查步骤">'+content+'</button>';
  }).join('');
}
function filingEvidence(h){
  const rows=h.milestones.find(n=>n.id==='claim-filing')?.records;
  if(!rows)return '';
  const passed=rows.filter(r=>r.state==='通过');
  const filed=passed.filter(r=>r.kind==='实际递交'),receipts=passed.filter(r=>r.kind==='收件回执');
  const filedIds=new Set(filed.map(f=>f.id));
  const linked=new Set(receipts.filter(r=>!r.unconfirmed_day&&filedIds.has(r.parent)).map(r=>r.parent));
  const unmatched=receipts.some(r=>r.unconfirmed_day||!linked.has(r.parent));
  if(filed.length){
    const details=[];
    if(linked.size)details.push(linked.size+' 笔递交已核对回执');
    if(filed.length>linked.size)details.push((filed.length-linked.size)+' 笔递交待核回执');
    if(unmatched)details.push('另有回执的递交日期待核');
    return details.join('，')+'。';
  }
  if(unmatched)return '已有收件回执，正式提交件及递交日期待核。';
  if(rows.length||h.events.some(e=>e.node==='claim-filing'))return '正式提交件、递交日期及收件回执待核。';
  return '';
}
function newestFollow(a,b){return b.day.localeCompare(a.day)||(b.logged||'').localeCompare(a.logged||'')}
function progressRegistrations(rows){
  // Keep all audited revisions in storage. A new source supporting the same
  // automatic stage is not a second milestone. Never hide a human registration.
  return rows.filter((r,i)=>{
    const last=rows[i-1];
    return r.actor!=='system_auto'||last?.actor!=='system_auto'||
      r.phase!==last.phase||r.stage!==last.stage||r.note!==last.note;
  });
}
function progressBrief(h,compact){
  const p=h.project,latest=h.milestones.flatMap(n=>n.updates||[]).sort(newestFollow)[0];
  // An automatic upload timestamp is not the business date of the meeting.
  const derived=h.milestones.some(n=>n.progressBasis?.length);
  const recent=latest&&(derived||latest.day>(p.at?.slice(0,10)||h.events[0]?.reported||''));
  const event=recent?{...latest,reported:latest.day}:p.registered?null:h.events[0],hasNote=!!p.note&&!recent;
  const basis=hasNote?p.at?.slice(0,10):event?.reported;
  const source=hasNote?'进度登记':event?.material||(event?.kind||'')+'记录'+(recent&&event.source?' · '+event.source:'');
  const text=hasNote?p.note:event?.kind==='沟通'?'据反馈，'+event.title.replace(/^经办沟通[：:]/,''):event?.title;
  const auto=h.milestones.flatMap(n=>n.updates||[]).filter(x=>x.actor==='system_auto').sort(newestFollow);
  const sameDay=auto.filter(x=>x.day===auto[0].day);
  const statements=[...new Set(sameDay.map(x=>x.title.replace(/（待核）$/,'')))];
  const live=event?.actor==='system_auto';
  const conflict=sameDay.some(x=>x.conflict);
  const mark=conflict?'（反馈冲突，需核实）':'（待核）';
  const advice=p.advice&&canEdit()?p.advice:null;
  const target=advice?.change?[advice.phase!==p.phase?projectPhases[advice.phase]:'',
    advice.stage!==p.stage?filingStages[advice.stage]:''].filter(Boolean).join(' · '):'';
  const apply=target?'<div><button type="button" id="msSuggest" class="link">按建议调整至「'+esc(target)+'」</button></div>':'';
  const proof=[!live&&statements.length?'资料反馈'+mark+' '+auto[0].day+' · '+statements.join('；'):'',
    derived&&recent&&!advice?p.note:'',advice?.reason,filingEvidence(h)].filter(Boolean).join(' ');
  const summary=live?statements.join('；')+mark:text;
  const sources=[...new Map(sameDay.flatMap(x=>x.files||[]).map(f=>[f.file,f])).values()];
  const ref=!canReadFile()||!sources.length?'':sources.length===1?button('查看依据','history','link',sources[0].file):
    '<details class="taskRefs"><summary>查看依据 · '+sources.length+' 份</summary>'+followFiles(sources)+'</details>';
  if(!text&&!proof)return '';
  return '<div class="msBrief">'+(text?'<div><span>'+(compact?uiIcon('calendar-days'):'')+esc([basis,source].filter(Boolean).join(' · '))+
    '</span><b>'+esc(summary)+'</b>'+(live?ref:'')+'</div>':'')+(proof?'<div class="msProof">'+esc(proof)+(!live?ref:'')+apply+'</div>':'')+'</div>';
}
function projectPath(h,compact=false){
  const p=h.project,here=Object.hasOwn(projectPhases,p.phase)?p.phase:'';
  const stage=Object.hasOwn(filingStages,p.stage)?filingStages[p.stage]:'待登记';
  const track=Object.entries(projectPhases).map(([k,label],i)=>{
    const current=k===here;
    return '<button type="button" data-phase="'+k+'" aria-pressed="'+current+'"'+(current?' aria-current="step"':'')+'>'+
      '<span class="msDot">'+(i+1)+'</span><strong>'+label+'</strong>'+(current?'<em>当前</em>':'')+'</button>';
  }).join('');
  return '<section id="milestones" aria-label="项目里程碑"><div class="msHead"><h2>项目里程碑</h2>'+
    '<span class="msStage">申报环节 · '+stage+(p.pendingStage?'（待核实）':'')+'</span>'+
    (canReadFile()?'<div><button type="button" class="link" id="msHistory">阶段记录</button>'+
      button('全部进展','followLog','link')+
      (canEdit()?'<button type="button" class="'+(compact?'primary deskAction':'link')+'" id="msEdit">调整阶段</button>':'')+'</div>':'')+
    '</div><div class="msTrack" role="group" aria-label="项目阶段">'+track+'</div>'+
    (!here?'<p class="muted">当前阶段待登记，可点选阶段查看办理节点。</p>':'')+
    progressBrief(h,compact)+'<div class="msNodes" aria-live="polite" aria-label="'+esc(here?projectPhases[here]+'办理节点':'办理节点')+'">'+nodeList(h,here,compact)+'</div></section>';
}
function progressForm(project,advice=null){
  if(!canEdit())return;
  modal('调整项目阶段','updateProgress',
    '<div class="taskPair"><label>项目阶段<select required name="phase">'+options(Object.entries(projectPhases))+'</select></label>'+
    '<label>申报环节<select required name="stage">'+options(Object.entries(filingStages))+'</select></label></div>'+
    '<label>进展及依据<textarea rows="4" required name="note" maxlength="500" placeholder="写明进展、依据来源和下一步安排"></textarea></label>'+
    '<p class="muted">保存后同步更新工作概览和项目跟进，并保留历史。人工登记优先，后续资料只提供建议。递交、回执和到账仍需凭证。</p>');
  const f=dialog.querySelector('form');
  f.dataset.rev=project.rev;
  f.elements.phase.value=advice?.phase||project.phase;
  f.elements.stage.value=advice?.stage||project.stage;
  if(advice)f.elements.note.value=advice.reason;
}
async function progressHistory(h){
  const stamp=generation;
  const {items}=await api('project-progress');
  if(generation!==stamp||!['home','tasks'].includes(current))return;
  const entries=progressRegistrations(items).map(x=>'<article><b>'+esc(projectPhases[x.phase])+' · '+esc(filingStages[x.stage])+'</b><small>'+
    esc(x.at)+'　'+esc(displayTerm(x.actor))+'</small><div class="msNote">'+esc(x.note)+'</div></article>').join('');
  const past=h.events.map(e=>'<article><b>'+esc(e.title)+'</b><small>'+esc(e.kind)+'记录　'+esc(e.reported)+
    (e.day?'　发生日　'+esc(e.day):'')+'</small><div>'+esc(e.note||'')+'</div><small>'+esc(e.source)+'</small></article>').join('');
  const basis=h.milestones.flatMap(n=>n.progressBasis||[]);
  const refs=basis.length?'<details class="taskRefs"><summary>当前阶段依据 · '+basis.length+' 份</summary>'+followFiles(basis)+'</details>':'';
  const auto=h.milestones.flatMap(n=>(n.updates||[]).filter(x=>x.actor==='system_auto').map(x=>({...x,nodeName:n.name}))).sort(newestFollow);
  const evidence=auto.map(x=>'<article>'+button(x.title,'followEntry','link',x.id)+'<small>'+esc(x.day+' · '+x.nodeName)+'</small></article>').join('');
  modal('阶段记录','',refs+entries+evidence+past||'<p>暂无进度登记或沟通记录。</p>','','');
}
function showMilestone(n,h){
  const targets=(nodeDestinations[n.id]||[]).filter(([key])=>canVisit(key)).map(([key,label])=>
    '<button type="button" data-target="'+key+'">'+label+'</button>').join('');
  const records=(n.records||[]).map(r=>'<div class="msRecord">'+button(r.title,'openSchedule','link',r.id)+
    '<small>'+esc(r.kind)+' · '+esc(r.state)+(r.unconfirmed_day?' · 递交日期待核':'')+'</small></div>').join('');
  const events=h.events.filter(e=>e.node===n.id).map(e=>'<p class="msEvent">'+esc(e.reported)+' · '+esc(e.kind)+'　'+esc(e.title)+
    (e.note?'<small>'+esc(e.note)+'</small>':'')+'</p>').join('');
  const loose=n.tasks.filter(t=>!n.steps.some(s=>s.id===t.step)).map(t=>
    '<div class="msRecord">'+button(t.title,'bizTask','link',t.id)+'<small>'+esc(followStatus(t))+'</small></div>').join('');
  const steps=n.steps.map((s,i)=>{
    const related=n.tasks.filter(t=>t.step===s.id);
    const tasks=related.map(t=>'<div class="msRecord">'+button(t.title,'bizTask','link',t.id)+'<small>'+esc(followStatus(t))+'</small></div>').join('');
    const stepNotes=(n.updates||[]).filter(e=>e.step===s.id).map(e=>'<div class="msRecord">'+button(e.title,'followEntry','link',e.id)+'<small>'+esc(e.day)+' · '+esc(e.kind)+'</small></div>').join('');
   const add=canEdit()&&!related.some(t=>t.status!=='已完成')?
      '<button type="button" class="link" data-step="'+esc(s.id)+'">建立跟进</button>':'';
    return '<div class="msStep"><div class="row"><b>'+(i+1)+'　'+esc(s.title)+'</b>'+add+'</div>'+
      (s.trigger?'<small>适用条件　'+esc(s.trigger)+'</small>':'')+'<div>'+esc(s.action)+'</div><small>所需资料　'+esc(s.evidence)+'</small>'+tasks+stepNotes+'</div>';
  }).join('');
  modal(n.name,'','<p class="muted">'+esc(projectPhases[n.phase])+' · '+esc(n.criterion)+'</p>'+
    '<div class="msLinks">'+(current!=='tasks'?button('项目跟进','followNode','primary',n.id)+button('进展记录','followLog','link',n.id):'')+targets+'</div>'+
    supplementList(n.supplements)+followSummary(n)+events+records+loose+
    (n.sources?.length?'<details class="taskRefs"><summary>关联原件 · '+n.sources.length+' 份</summary>'+followFiles(n.sources)+'</details>':'')+
    (n.id==='claim-meeting'&&n.records?.some(r=>r.scheduled)?
     '<p class="msEvent">已登记有效会议通知。请核对参会授权和议程，按下方步骤建立跟进。</p>':'')+'<h3>核查步骤</h3>'+steps,'','');
  dialog.scrollTop=0;
  dialog.querySelectorAll('[data-target]').forEach(b=>b.onclick=()=>busy(b,async()=>{
    dialog.close();
    if(b.dataset.target==='checks'){filters.delete('checkIssues');checkFilter='全部';checkSearch=''}
    await nav(b.dataset.target);
  }));
  dialog.querySelectorAll('[data-step]').forEach(b=>b.onclick=()=>busy(b,async()=>{
    const step=n.steps.find(s=>s.id===b.dataset.step);
    dialog.close();
    const notices=(n.records||[]).filter(x=>x.scheduled);
    const proof=['meeting-agenda','meeting-authority'].includes(step.id)&&notices.length===1?
      notices[0].file:'';
    await editWork(null,proof||'',null,{...step,node:n.id});
  }));
}
function bindProjectPath(h){
  const path=$('#milestones'),nodes=path.querySelector('.msNodes');
  path.querySelectorAll('[data-phase]').forEach(b=>b.onclick=()=>{
    path.querySelectorAll('[data-phase]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));
    nodes.innerHTML=nodeList(h,b.dataset.phase,!!path.closest('.homeSheet'));
    nodes.setAttribute('aria-label',projectPhases[b.dataset.phase]+'办理节点');
  });
  nodes.onclick=e=>{
    const b=e.target.closest('[data-node]');
    if(b)showMilestone(h.milestones.find(n=>n.id===b.dataset.node),h);
  };
  if($('#msHistory'))$('#msHistory').onclick=e=>busy(e.currentTarget,()=>progressHistory(h));
  if($('#msSuggest'))$('#msSuggest').onclick=()=>progressForm(h.project,h.project.advice);
  if($('#msEdit'))$('#msEdit').onclick=()=>progressForm(h.project);
}

function overview(h){
  const s=h.stats;items=h.issues;
  const priv=canReadFile();
  const summary=[['申报明细合计（元）',money(s.total),'claims'],[s.principal!=null?'台账本金（元） · '+s.lines+' 笔':'申报记录',s.principal!=null?money(s.principal):s.lines,'checks',s.principal!=null?'':'笔'],
    ['项目资料',s.docs,'files','份'],['未结任务',s.pending,'tasks','项']];
  if(!s.lines && h.drafts?.n){
    summary[0]=['原件本金小计（元）',money(h.drafts.principal),'claims'];
    summary[1]=['申报草稿（待核）',h.drafts.n,'checks','笔'];
  }
  const totals=summary.map(([label,value,key,unit])=>{
    const task=key==='tasks';
    return '<button type="button" data-action="'+(task?'taskRange':'nav')+'" data-id="'+(task?'全部未结':key)+'"><small>'+label+uiIcon('chevron-right',14)+'</small><b>'+esc(value)+'</b>'+(unit?' <span>'+unit+'</span>':'')+'</button>';
  }).join('');
  const shortcuts=priv?[
    [h.assigned,'我的待办','taskRange','我的待办'],[h.overdue,'已过期','taskRange','已过期'],
    [h.unassigned,'待分派','taskRange','待分派'],[h.progress.pending,'办理记录待审','reviewRange','待复核'],
    [h.progress.stale,'办理记录需重核','reviewRange','需重核'],
    [h.progress.submitted,'已复核递交','nav','filing']
  ].filter(([n])=>n>0).map(([n,t,a,id])=>button(t+' '+n+' 项',a,'link',id)).join(''):'';
  const agenda=[...(h.mine||[]).map(x=>({...x,task:true})),...(h.schedule||[])]
    .sort((a,b)=>(a.due||'9999').localeCompare(b.due||'9999'));
  const next=agenda.length?'<div class="row"><h2>我的待办与项目期限</h2>'+
    (h.schedule_count>8?'<small>项目期限共 '+h.schedule_count+' 项</small>':'')+'</div>'+
    table('deadline 期限|title 事项|stage 进度或安排',agenda.map(x=>({...x,
      deadline:x.due?x.due+(x.due<h.today?' · 已过期':x.due===h.today?' · 今天':''):'待定',
      stage:x.task?followStatus(x):x.kind+(x.owner?' · '+displayTerm(x.owner):'')})),
      x=>x.task?button(mayHandle(x)?'去办理':'查看任务','bizTask','link',x.id):button('查看通知','openSchedule','link',x.id))+
    (h.assigned>10?'<small>仅列出前 10 项个人待办，可通过「我的待办」查看全部。</small>':''):'';
  const diffs=items.map(r=>({...r,observed:formatDifference(r.observed),expected:formatDifference(r.expected)}));
  const issues=diffs.length?'<div class="row"><h2>申报与案卷差异 <small>'+diffs.length+' 项</small></h2>'+
    button('逐笔核对','nav','link','checks')+'</div><div class="homeDiff">'+
    table('kind 事项|observed 原记录|expected 对照|delta 差额（元）',diffs,
      r=>button('核对差异','openIssue','link',r.id))+'</div>':'';
  const past=!priv&&h.events?.length?'<details class="homePast"><summary>程序记录 · '+h.events.length+' 项</summary>'+
    table('title 事项|reported 沟通日|day 发生日|note 说明',h.events)+'</details>':'';
  return '<section class="card homeSheet"><div class="homeTotals">'+totals+'</div>'+projectPath(h,true)+
    (shortcuts?'<div class="homeShortcuts">'+shortcuts+'</div>':'')+
    (next?'<div class="homeQueue">'+next+'</div>':'')+issues+past+'</section>';
}
function homeOrigin(data,pending,confirmed,unmatched,shares,payments){
  return '<section class="card homeOrigin" data-origin><div class="row"><h3>原件建档</h3>'+
    '<button type="button" class="link" data-action="nav" data-id="checks">逐笔核对'+uiIcon('arrow-right',15)+'</button></div>'+
    pending+'<p><span>合同 <b>'+data.rows.length+'</b> 笔</span><span>份额凭证 <b>'+shares+
    '</b> 笔</span><span>单笔付款候选 <b>'+payments+'</b> 笔</span><span>原件识别本金（与台账不叠加） <b>'+
    esc(money(data.total))+'</b> 元</span></p>'+
    (unmatched||confirmed?'<div class="originProgress">'+(unmatched+confirmed).replace(/^ · /,'')+'</div>':'')+'</section>';
}
let items=[],page=0;
const canDownloadOriginal=()=>canReadFile()||(user.team&&user.level==='reader');
const canReadFile=()=>['admin','operator','lawyer'].includes(user.level);
const canSubmitCase=()=>canEdit()||user?.contribute===true;
const canEdit=()=>['admin','operator'].includes(user.level)||user.teamWork===true;
function list(){
  const query=$('#search').value.trim().toLowerCase(), filter=$('#filter')?.value||'';
  if(current==='files')return fileList(query,filter);
  if(current==='evidence')return archiveList(query);
  const fields=views[current][2].split('|').map(x=>x.split(' ')[0]);
  const data=items.filter(r=>(!filter||r.state===filter)&&
     (!query||(query.startsWith('#')&&fields.includes('seq')?String(r.seq)===query.slice(1):
       fields.some(k=>includesValue(String(r[k]??''),query)||includesValue(String(displayTerm(r[k])??''),query)))));
  page=Math.min(page,Math.max(0,Math.ceil(data.length/40)-1));
  filters.set(current,{q:$('#search').value,state:filter,page});
  const action=r=>{
    if(current==='cloud')return button('版本记录','cloudHistory','link',r.fid)+(r.job?button('识别结果','ocOpen','link',r.job):'')+(r.linked?button('按文件名查找','ocLocalLookup','link',r.fid):'');
    if(current==='shares')return button('查看','readShare','link',r.id)+(r.status==='有效'?button('撤销','revoke','link',r.id):'');
    return (current==='calcs'&&r.seq?button('核对','openClaim','link',r.seq):'')+
      (['contracts','payments'].includes(current)&&r.traceable?button('追踪资金','traceJump','link',r.seq):'')+
      (r.file&&canReadFile()?button('原件','download','link',r.file):'');
  };
  const spec=views[current][2];
  const visible=data.slice(page*40,page*40+40);
  $('#results').innerHTML=table(spec,visible,visible.some(action)?action:null)+'<div class="row pager"><small>共 '+data.length+' 条　 第 '+(page+1)+' / '+Math.max(1,Math.ceil(data.length/40))+' 页</small><div>'+(page?button('上一页','prev'):'')+((page+1)*40<data.length?button('下一页','next'):'')+'</div></div>';
}
function admin(h){
 if(h.directory){
  const members=new Map(h.members.map(x=>[x.login,x]));
  const rows=h.accounts.map(a=>{
   const m=members.get(a.login);
   return {...a,managed:m?.managed,code:a.login===user.login&&user.teamOwner?'统一登录':a.login,label:m?.label||a.login,
    role:a.login===user.login&&user.teamOwner?'项目管理员':a.level==='admin'?'系统管理员':a.cloud?(a.level==='reader'?'全卷只读':'项目成员'):roles[a.level],
    state:m?.pending?'同步中':a.enabled?'已启用':'已停用'};
  });
  return '<section class="card"><div class="row"><h2>项目成员</h2>'+button('新增成员','teamCreate','primary')+button('本地账号','create','link')+'</div>'+
    table('label 姓名|code 登录账号|role 项目权限|state 状态',rows,a=>{
     if(a.level==='admin'||a.cloud&&!a.managed)return a.cloud?'项目负责人':'';
     if(!a.managed)return (a.level==='guest'?'':button('调整权限','role','link',a.login))+button(a.enabled?'停用':'启用',a.enabled?'disable':'enable','link',a.login)+button('重置密码','reset','link',a.login);
     return (a.enabled?button('调整权限','teamRole','link',a.login)+button('重置密码','teamReset','link',a.login):'')+
       (a.state==='同步中'?button('取消授权','teamDisable','link',a.login):button(a.enabled?'停用':'启用',a.enabled?'teamDisable':'teamEnable','link',a.login))
    })+'</section><section class="card"><h2>最近操作</h2>'+table('time 时间|actor 操作人|action 操作|target 对象',h.log)+'</section>';
 }

  return '<section class="card"><div class="row"><h2>项目账号</h2>'+button('新增账号','create','primary')+'</div>'+table('login 账号|role 权限|state 状态',h.accounts.map(a=>({...a,role:roles[a.level]+(a.cloud?' · 云盘账号':''),state:a.enabled?'启用':'停用'})),a=>a.level==='admin'?'':(a.cloud||a.level==='guest'?'':button('调整权限','role','link',a.login))+button(a.enabled?'停用':'启用',a.enabled?'disable':'enable','link',a.login)+(a.cloud?'':button('重置密码','reset','link',a.login)))+'</section><section class="card"><h2>最近操作 · 最多 100 条</h2>'+table('time 时间|actor 账号|action 操作|target 对象',h.log)+'</section>';
}
const filters=new Map(),claimDrafts=new Map();
let checkFilter='全部',checkSearch='',reviewRows=[];
function pageControls(key){
 const props={
  files:'搜索文件名或目录',claims:'搜索产品或申报序号',evidence:'搜索原件、用途或位置',calcs:'搜索申报序号或底稿位置',contracts:'搜索合同号或期类'
 };
 return '<div class="row listTools"><input id="search" type="search" placeholder="'+(props[key]||'搜索当前列表')+'" aria-label="搜索当前列表"></div>';
}
// Source amounts are decimal strings. Keep the arithmetic exact down to the cent.
function ledgerCents(value){
  const match=/^(-?)(\d+)(?:\.(\d{1,2})0*)?$/.exec(String(value));
  if(!match)throw Error('金额格式有变，请先核对原件。');
  return (match[1]?-1n:1n)*(BigInt(match[2])*100n+BigInt((match[3]||'').padEnd(2,'0')));
}
function ledgerFixed(cents){
  const n=cents<0n?-cents:cents;
  return (cents<0n?'-':'')+String(n/100n)+'.'+String(n%100n).padStart(2,'0');
}
const ledgerTotal=(rows,field)=>rows.reduce((sum,r)=>sum+ledgerCents(r[field]),0n);
const ledgerAmount=(rows,field)=>money(ledgerFixed(ledgerTotal(rows,field)));
function ledgerMatches(r,query){
  const normalize=s=>String(s).normalize('NFKC').replace(/\s+/g,'').replace(/(^|\D)0+(\d+)号/g,'$1$2号').toLowerCase();
  const q=normalize(query);
  if(!q)return true;
  const seq=/^(?:#0*(\d+)|第0*(\d+)笔|(\d{1,3}))$/.exec(q);
  if(seq)return String(r.seq)===(seq[1]||seq[2]||seq[3]);
  if(q.startsWith('#'))return false;
  return [r.label,r.product,r.origin,r.principal,r.amount,r.interest,r.fee_raw,r.period,r.recalc,r.delta,r.line_gap].some(s=>s!=null&&includesValue(normalize(s),q));
}
function ledgerHeader(rows){
  const total=ledgerTotal(rows,'amount'), declared=rows[0].declared, delta=ledgerTotal(rows,'line_delta');
  const body=declared==null?null:ledgerCents(declared);
  const compare=amount=>body==null?'待核对':amount===body?'一致':(amount<body?'少 ':'多 ')+ledgerFixed(amount<body?body-amount:amount-body)+' 元';
  const gaps=rows.filter(r=>ledgerCents(r.line_delta)!==0n);
  const memo=body==null?'正文金额待核对':total===body?'与正文一致':'比正文'+compare(total);
  return '<div class="ledgerHead"><div class="row"><div>表一合计 <b>'+ledgerAmount(rows,'amount')+'</b> 元'+
    '　<span class="'+(total===body?'muted':'warn')+'">'+esc(memo)+'</span></div><div>'+
    (gaps.length?'<button type="button" class="link" id="ledgerGaps">查看行差 · '+gaps.length+' 笔</button>':'')+
    (canReadFile()&&rows[0].file?button('下载说明书','download','link',rows[0].file):'')+'</div></div>'+
    '<details><summary>核对说明书总额</summary>'+
    table('name 原文位置|amount 金额（元）|comparison 与正文相比',[
      {name:'说明书正文',amount:body==null?'待核对':ledgerFixed(body),comparison:'基准'},
      {name:'表一 · 申报明细',amount:ledgerFixed(total),comparison:compare(total)},
      {name:'表二 · 本金、利息及列示费用',amount:ledgerFixed(total-delta),comparison:compare(total-delta)}
    ])+'<small>行差为表一减表二，各笔行差合计 '+esc(ledgerFixed(delta))+' 元。上述差额不能相加。递交与确认金额另按凭证核实。</small></details></div>';
}
