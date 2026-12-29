const casePages={
 log:['办理记录',null,'按原件核对已登记的项目事项、分工和期限。'],
 filing:['递交与回执',['实际递交','收件回执','审查反馈','补正通知','补件办理','确认总额','确认明细','分配方案','到账核销','冲正'],'实际递交、收件确认和到账分别登记。未确定日期的回执单独保留。'],
 disposal:['资产处置',['调查记录','权属登记','权利负担','处置成交','处置回款'],'从调查记录核实权属和负担，成交后单独登记回款。'],
 valuation:['资产估值',['评估'],'选择已核实的权属记录，按评估报告登记日期、估值与依据。'],
 procedure:['法律行动',['委托授权','沟通','会议通知','改期通知','会议结果','通报定稿','送达登记','内部移交'],'按原件记录委托、会议、送达与交接。期限以最新通知为准。'],
 opinion:['初步法律判断',['律师意见'],'从已复核的反馈、会议结果或调查材料出发，记录判断依据，交由另一位项目成员独立复核。']
};
function displayTerm(value){
 if(value==null)return value;
 if(typeof user!=='undefined' && user?.roster && Object.hasOwn(user.roster,value))return user.roster[value];
 if(value==='system_auto')return '系统自动登记';
 return String(value)
   .replace(/Vision 与 PP-OCRv6 局部复读同值/g,'两种方式识别的数字一致')
   .replace(/仅 Vision 读数或两次读数冲突/g,'只有一次识别结果或两次读数不一致')
   .replace(/局部复读与整页结果不一致/g,'局部与整页的识别结果不一致')
   .replace(/^oc_[a-z0-9_]+$/i,id=>id===user?.login?(roles[user.level]||'项目成员'):id)
   .replace(/opencloud/gi,'云盘')
   .replace(/postgresql/gi,'工作台')
   .replace(/deepseek(?:[- ]?v?\d+(?:\.\d+)*)?(?:[- ]?(?:pro|chat|reasoner))?/gi,'自动分析')
   .replace(/(?:PP[- ]?)?OCR(?:v?\d+(?:\.\d+)*)?/gi,'文字识别')
   .replace(/Vision/g,'补充识别').replace(/复读补充/g,'补充识别')
   .replace(/模型判读|模型分析/g,'自动分析').replace(/模型建议/g,'核查建议')
   .replace(/模型/g,'系统').replace(/判读/g,'分析').replace(/复读/g,'再次识别')
   .replace(/SHA-?256/gi,'文件校验值');
}
function projectTitle(key){
 const root=sectionOf(key);
 return projectGroups.flatMap(g=>g[1]).find(v=>v[0]===root)?.[1]||views[key]?.[0]||'';
}
function pageHead(key,actions=''){
 const group=sectionOf(key),tabs=(sections[group]||[]).filter(([id])=>canVisit(id));
 if(group==='trace'){
   const drill=key==='trace'?'':'<span class="fileCrumb">'+esc(tabs.find(([id])=>id===key)?.[1])+'</span>';
   const back=key==='trace'?'':button('‹ 返回投向追踪','traceBack','link');
   return '<div class="pageHead traceHead"><div class="fileTitle"><h1>产品投向追踪</h1>'+drill+'</div><div class="tools">'+back+actions+'</div></div>';
 }
 if(group==='files'&&user.level!=='guest'){
   const back=key==='files'?'':'<button type="button" class="fileBack link" id="backFiles" data-action="nav" data-id="files">‹ 返回目录</button>';
   const heading=key==='files'?'':'<span class="fileCrumb">'+esc(tabs.find(([id])=>id===key)?.[1])+'</span>';
   return '<div class="pageHead fileHeading"><div class="fileTitle"><h1>项目资料</h1>'+heading+'</div><div class="tools">'+back+actions+'</div></div>';
 }
 const links=tabs.filter(([id])=>id!==key).map(([id,name])=>
    id==='board'||id==='log' ? iconButton(id==='log'?'history':'file-output',name,'nav','link quietAction',id)
                 : button(id===group?'‹ 返回'+name:name,'nav','link',id)).join('');
 const sub=key!==group?tabs.find(([id])=>id===key)?.[1]:'';
 return '<div class="pageHead"><div class="fileTitle"><h1>'+projectTitle(key)+'</h1>'+
   (sub?'<span class="fileCrumb">'+esc(sub)+'</span>':'')+'</div><div class="tools">'+
   (links?'<nav class="subnav" aria-label="'+projectTitle(key)+'相关操作">'+links+'</nav>':'')+actions+'</div></div>';
}
function shell(){
  document.title=[catalog?.items.find(x=>x.id===selectedProject)?.title,'项目工作台'].filter(Boolean).join(' · ');
  const entries=user.level==='guest'?[['',[['shares','脱敏共享','files']]]]:projectGroups;
  const menu=entries.map(([name,group])=>{
    const links=group.filter(([key])=>canVisit(key)).map(([key,title,icon])=>
     iconButton(icon,title,'nav','',key));
    return links.length?(name?'<small>'+name+'</small>':'')+links.join(''):'';
  }).join('');
  const chooser=catalog?'<select id="projectSelect" aria-label="切换项目">'+catalog.items.filter(x=>!x.trial||revealTrials||x.id===selectedProject).map(x=>'<option value="'+esc(x.id)+'"'+(x.trial&&x.id!==selectedProject?' data-trial="1"':'')+(x.id===selectedProject?' selected':'')+'>'+esc(x.title)+'</option>').join('')+(catalog.create?'<option value="new">＋ 新建项目</option>':'')+(catalog.items.some(x=>x.trial)?'<option value="trials">'+(revealTrials?'收起验收项目':'查看验收项目')+'</option>':'')+'</select>':'';
  const brand='<svg aria-hidden="true" width="26" height="26" viewBox="0 0 30 30">'+
    '<path fill="#9ce7d8" d="M2 7L15 1l13 6-13 6z"/><path fill="#45c8b6" d="M2 11.3l13 6 13-6v5.3l-13 6-13-6z"/>'+
    '<path fill="#f5fffe" d="M2 19.9l13 6 13-6v3.25L15 29 2 23z"/></svg>';
  app.innerHTML='<header class="deskHeader"><strong>'+brand+'项目工作台</strong>'+chooser+'<div id="personMenu"></div></header>'+
    '<div id="navProgress" role="status" aria-live="polite"></div>'+
    '<div id="work"><aside aria-label="项目导航">'+menu+'</aside><main></main></div>';
  mountPerson();
  if(catalog)$('#projectSelect').onchange=e=>{
    const id=e.target.value;e.target.value=selectedProject;
    if(id==='trials'){
      revealTrials=!revealTrials;
      const picker=e.target;
      picker.querySelectorAll('[data-trial]').forEach(x=>x.remove());
      if(revealTrials)for(const x of catalog.items.filter(x=>x.trial&&x.id!==selectedProject)){
        const opt=new Option(x.title,x.id);opt.dataset.trial='1';picker.add(opt,picker.options.length-1)
      }
      picker.lastElementChild.textContent=revealTrials?'收起验收项目':'查看验收项目';picker.focus();return;
    }
    if(id==='new')modal('新建项目','createProject',input('title','项目名称','text','required maxlength="80" autocomplete="off"'),'','创建并打开');
    else switchProject(id).catch(e=>say(e.message))
  };
}
function table(spec,items,actions){
  if(!items.length)return '<p class="muted">暂无记录</p>';
  const cols=spec.split('|').map(v=>v.split(' '));
  return '<div class="scroll"><table><thead><tr>'+cols.map(([,title])=>'<th>'+title+'</th>').join('')+(actions?'<th class="actionCell">操作</th>':'')+'</tr></thead><tbody>'+items.map(r=>'<tr>'+cols.map(([k])=>{
    let x=r[k],cls=['title','path','note','outcome','terms','reason','expected','observed','target'].includes(k)?'wrap':'';
    if(x!=null&&['amount','principal','interest','price','rounded','portion','line_delta','opening','change','closing','fee_raw','delta'].includes(k)&&/^-?[0-9.]+$/.test(x)){
      x=String(x).replace(/(\.\d\d)0+$/,'$1').replace(/\B(?=(\d{3})+(?!\d))/g,',');cls='money';
    }
    if(k==='rate'&&x!=null)x=(Number(x)*100).toFixed(2)+'%';
    if(k==='line_delta'&&Number(r[k])||x==='conflict')cls+=' warn';
    if(['provider','status'].includes(k))x=labels[x]??x;
    if(['actor','owner','assignee','author','recipient','login','action','target','method','policy','mode','supplement','judgement','risk','verification','association','locating','hint','provider','flags','locator','stageLabel'].includes(k))x=displayTerm(x);
    if(current==='govern'&&['risk','verification','flags','sourceUse'].includes(k))cls='wrap';
    if(k==='subject')x=({line:'申报行',lot:'取得批次',task:'任务',clause:'合同条款',position:'份额',payment:'付款',disclosure:'披露',tranche:'期类',holding:'持仓'})[x]||x;
    if(current==='center'&&k==='raw'&&Number.isInteger(r.index))
      return '<td>'+button(x,'centerAlert','link',r.index)+'</td>';
    if(current==='center'&&k==='amount'&&r.id)return '<td>'+button(x??r.raw,'bizOpen','link',r.id)+'</td>';
    if(k==='amount'&&r.source&&r.key&&['govern','board'].includes(current))return '<td>'+button(x??'核对原文','bizOpen','link',r.source)+'</td>';
    if(current==='govern'&&k==='amount'&&r.bank)return '<td>'+button(x,'bizBank','link',r.bank)+'</td>';
    if(current==='govern'&&k==='raw'&&r.id)return '<td>'+button(x,'bizOpen','link',r.id)+'</td>';
    return '<td class="'+cls+'">'+esc(x)+'</td>';
  }).join('')+(actions?'<td class="actionCell">'+actions(r)+'</td>':'')+'</tr>').join('')+'</tbody></table></div>';
}
const money=x=>String(x??'—').replace(/\B(?=(\d{3})+(?!\d))/g,',');
const formatDifference=x=>/^-?\d+\.\d+$/.test(x)?money(x):x;
// A phase is a project decision. Inspecting a phase, a task or a filing must never set it.
const projectPhases={s1:'立项与授权',s2:'资料建档',s3:'资产核查与处置',s4:'复核与交付'};
const filingStages={preparation:'案卷与申报准备',filing:'债权申报',followup:'申报后跟进',distribution:'分配与受偿'};
const nodeDestinations={
  M11:[['procedure','查看委托授权'],['claims','项目台账']], M12:[['procedure','法律行动'],['files','项目资料']],
  M13:[], M21:[['files','项目资料']],M22:[['trace','产品投向追踪'],['claims','项目台账']],
  M23:[['evidence','证据索引'],['files','项目资料']],
  'claim-filing':[['filing','递交与回执'],['checks','逐笔核对']],
  'claim-feedback':[['filing','查看反馈与补正'],['checks','逐笔核对']],
  'claim-meeting':[['procedure','查看会议记录']],
  'property-evidence':[['disposal','资产处置'],['valuation','资产估值'],['trace','产品投向追踪']],
  M41:[['review','审查与复核'],['opinion','初步法律判断'],['filing','分配与到账']],
  M42:[['procedure','通报与送达'],['board','交付材料']], M43:[['procedure','内部移交'],['board','交付材料']]
};
function nodeSummary(n){
  const tasks=n.tasks,records=n.records||[],links=[];
  const active=tasks.filter(activeTask).length,verify=tasks.filter(t=>t.status==='预置待核').length;
  const waiting=records.filter(r=>r.state==='待律师复核').length;
  const redo=records.filter(r=>['退回','需重核'].includes(r.state)).length;
  if(n.supplements?.length)links.push(n.supplements.length+' 份补件待核');
  if(redo)links.push(redo+' 项退回或需重核');
  if(waiting)links.push(waiting+' 项待复核');
  if(active+verify)links.push((active+verify)+' 项未结'+(verify?'（'+verify+' 项待核实）':''));
  if(n.updates?.length)links.push(n.updates.length+' 条进展');
  if(links.length)return links.join(' · ');
  if(records.length)return records.length+' 条办理记录';
  if(tasks.length)return tasks.length+' 项任务已完成';
  return '';
}

let unmountPerson;
function mountPerson(){
 unmountPerson?.();
 const links=[];
 if(user.team||user.level==='admin'||user.cloud&&user.level==='operator')links.push(['个人资料','teamSettings']);
 if(user.team)links.push(['修改密码','teamPassword']);
 else if(!user.cloud)links.push(['修改密码','password']);
 else links.push(['账号与安全','ownerInfo']);
 if(selectedProject&&catalog?.create&&catalog.items.find(x=>x.id===selectedProject)?.canGrant!==false)links.push(['复核授权','reviewers']);
 if(user.level==='admin'||user.teamOwner)links.push(['团队管理','nav','accounts']);
 links.push(['退出登录','logout']);
 unmountPerson=DeskArchive.profile($('#personMenu'),user.display||displayTerm(user.login),user.teamOwner?'项目管理员':user.teamWork?'项目成员':user.level==='reader'?'全卷只读':roles[user.level],links,
 (a,id)=>action({dataset:{action:a,id}}).catch(e=>say(e.message)));
}
