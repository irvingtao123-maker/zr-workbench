function renderList(key,h){
 if(key==='home'){
   $('main').innerHTML=pageHead(key,canReadFile()?button('办理记录','nav','link','log'):'')+overview(h);
   bindProjectPath(h);
   return;
 }
 if(key==='claims')return renderLedger(h);
 if(key==='tasks')return renderTasks(h);
 if(key==='files')return renderFiles(h.groups);
 const actions=button('刷新','nav','',key);
 const content=key==='accounts'?admin(h):'<section class="card">'+
   pageControls(key)+'<div id="results"></div></section>';
 $('main').innerHTML=pageHead(key,actions)+'<p class="muted">'+views[key][1]+'</p>'+content;
 if(key==='evidence')archiveTools(key);
 const search=$('#search'), filter=$('#filter');
 if(search){
   const last=filters.get(key);
   search.value=last?.q||'';
   page=last?.page||0;
   if(filter){filter.value=last?.state||'';filter.onchange=()=>{page=0;list()}}
   search.oninput=()=>{page=0;list()};list();
 }
}
let navigationCount=0;
async function nav(key,fromReview=false){
 navigationCount++;
 try{return await renderNavigation(key,fromReview)}finally{navigationCount--}
}
async function renderNavigation(key,fromReview=false){
  if(user&&!canVisit(key))throw Error('当前账号无权查看');
  if(current==='center'&&key!=='center')filters.delete('centerScope');
  if(current==='review'){clearTimeout(cloudTimer);reviewRows=[];$('main').textContent='正在加载…'}
  if(current==='cloud' && key!=='cloud'){
    clearTimeout(cloudTimer);items=[];dialog.close();dialog.innerHTML='';$('main').textContent='正在加载…'
  }
  const version=++generation;
  if(key==='review'){
    $('main').dataset.view='loading';
    $('main').innerHTML='<p class="empty" role="status">正在汇总复核事项…</p>';
  }
  const section=Object.hasOwn(casePages,key);
  const endpoint=section?'procedure':['home','accounts','shares','checks','trace','cloud','center','govern','board'].includes(key)?key:'list/'+key;
  const h=key==='review'?await getReviews():await api(endpoint);
  if(version!==generation)return;
  if(!user){
    const valid=passwordEntry ? !h.user.cloud && (h.user.level==='admin')===adminEntry : h.user.cloud&&h.user.level==='operator';
    if(!valid)throw Error('当前账号与登录入口不匹配');
    if(h.unified){catalog=await api('projects');if(!selectedProject&&catalog.primary)selectedProject=catalog.primary}
    if(version!==generation)return;
    user=h.user;shell();
    if(user.level==='guest'){views.shares[2]='id 副本编号|expires 有效期至';return nav('shares')}
    views.shares[2]='title 来源|edition 版次|recipient 接收账号|expires 有效期至|status 状态'
  }
  if(selectedProject&&canReadFile()&&['home','claims','checks','trace','review'].includes(key)){
    h.origin=await api('origins');if(key==='trace')h.origin.research=await api('investigation');
    if(version!==generation)return;
  }
  const changed=key!==current;
  const viaReview=fromReview||(!changed&&!!$('.returnReview'));
  current=key;page=0;items=h.items||[];
  reviewRows=[];
  const main=$('main');
  main.dataset.view=key;
  document.querySelectorAll('aside button,header [data-action=nav]').forEach(b=>{
    const chosen=b.dataset.id===sectionOf(key);
    b.classList.toggle('active',chosen);
    if(chosen)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')
  });
  if(changed){
    window.scrollTo(0,0);
    const active=$('aside .active');
    if(active&&matchMedia('(max-width:760px)').matches)active.scrollIntoView({block:'nearest',inline:'nearest'});
  }
  if(section)renderPractice(h);
  else if(key==='review')renderReviews(h);
  else if(key==='cloud')cloudView(h);
  else if(key==='center')renderCenter(h);
  else if(key==='board')renderBoard(h);
  else if(key==='govern')renderGovern(h);
  else if(key==='trace')renderTrace(h);
  else if(key==='checks')renderChecks(h);
  else renderList(key,h);
  if(h.origin?.rows.length&&key!=='claims'){
    if(key==='checks'&&!h.lines.length)main.querySelector('p.empty')?.remove();
    main.querySelector('.pageHead')?.insertAdjacentHTML('afterend',originBlock(key,h.origin));
    bindOrigin()
    if(key==="trace"&&h.origin.research)bindResearch(h.origin)
  }
  if(catalog&&['trace','checks','disposal','valuation','procedure','opinion','review','contracts','payments'].includes(key)&&canReadFile()){
    const data=await api('incoming?view='+key);
    if(version===generation&&data.items.length)main.querySelector('.pageHead')?.insertAdjacentHTML('afterend',supplementList(data.items))
  }
  if(selectedProject&&canReadFile()&&['checks','review','trace'].includes(key)){
    const queue=await api('list/tasks?area='+key);
    if(version===generation)routedTasks(queue,key)
  }
  if(viaReview){
    const tools=main.querySelector('.pageHead .tools');
    if(tools)tools.insertAdjacentHTML('afterbegin',button('‹ 返回复核清单','nav','link returnReview','review'));
  }
}
async function inspectClaim(seq){
  await nav('checks');
  if(current!=='checks')return;
  const item=ledger.lines.find(r=>String(r.seq)===seq);
  if(item)inspect(item);else say('申报记录已变化，请刷新核对');
}
function pendingCloudRows(h){
  return h.items.map(r=>({group:'云盘资料',title:r.path+' · 第 '+r.rev+' 版 · '+r.decision+(r.seq?' · #'+r.seq:''),
    state:r.decision==='复核退回'?'复核退回':r.decision==='待补证'?'待补证':'待律师复核',go:'cloudOpinion',id:r.id+'/'+r.idx,seq:r.seq,canAct:r.can_act}));
}
function monitorReviewAccess(h){
  clearTimeout(cloudTimer);
  if(!h.rows.some(r=>r.go==='cloudOpinion'))return;
  const stamp=generation;
  if(user.independent)return;
  cloudTimer=setTimeout(async function checkAccess(){
    if(stamp!==generation||current!=='review')return;
    let rows;
    try{rows=pendingCloudRows(await api('cloud/pending'))}catch{}
    if(stamp!==generation||current!=='review')return;
    if(rows&&JSON.stringify(rows)===JSON.stringify(h.rows.filter(x=>x.go==='cloudOpinion'))){
      cloudTimer=setTimeout(checkAccess,30000);return;
    }
    renderReviews({rows:h.rows.filter(x=>x.go!=='cloudOpinion').concat(rows||[]),
      unavailable:rows?h.unavailable:h.unavailable.concat('云盘资料')});
  },30000);
}
async function getReviews(){
  const endpoints=['checks','procedure','trace','center','govern','cloud/pending'];
  if(user.independent)endpoints.pop();
  if(user.level==='admin'||user.level==='lawyer')endpoints.push('releases');
  const rows=[],unavailable=[];
  const other=author=>!!author&&author!==user.login;
  const push=(group,title,state,go,id,seq,eligible)=>{
    if(['待律师复核','待复核','送审','需重核','退回','复核退回','待发布','已签收','接收','通过','认可','保留意见','排除','已发布'].includes(state))
      rows.push({group,title,state,go,id,seq,canAct:user.level==='lawyer'&&eligible&&['待律师复核','待复核','送审'].includes(state)});
  };
  const results=await Promise.allSettled(endpoints.map(p=>api(['center','govern'].includes(p)?p+'?view=review':p)));
  for(const [i,result] of results.entries()){
    const key=endpoints[i];
    if(result.status!=='fulfilled'){unavailable.push(key==='cloud/pending'?'云盘资料':key==='releases'?'客户稿':key==='procedure'?'办理记录':views[key]?.[0]||'部分事项');continue}
    const h=result.value;
    if(key==='checks'){
      h.lines.forEach(r=>push('申报','第 '+r.seq+' 笔 · '+r.label,r.state,'inspect',r.id,r.seq,other(r.history?.[0]?.actor)));
      h.issues.forEach(r=>push('差异',r.kind,r.state,'inspect',r.id,null,other(r.history?.[0]?.actor)));
    }
    if(key==='procedure')h.items.forEach(r=>push(r.kind,r.title+(r.seq?' · #'+r.seq:''),r.state,'bizShow',r.id,r.seq,other(r.author)));
    if(key==='trace')h.nodes.forEach(r=>push('资金去向',r.label,r.stale?'需重核':r.state,'traceReview',r.id,null,other(r.author)));
    if(key==='govern')h.facts.forEach(r=>push('金额核对',r.label,r.state,'govDetail',r.key,/^L\d+$/.test(r.key)?r.key.slice(1):null,r.can_act!==false));
    if(key==='center'){
      const titles=new Map(h.docs.map(d=>[d.file,d.title]));
      for(const r of h.items){
        const title=titles.get(r.file)+' · '+r.raw;
        push('原件金额',title,r.state,'centerAmount',r.id,r.seq,r.can_act!==false);
        if(r.locating==='框选待复核')push('原件位置',title,'待复核','bizOpen',r.id,r.seq,r.can_mark_review!==false);
      }
    }
    if(key==='cloud/pending')rows.push(...pendingCloudRows(h));
    if(key==='releases')h.items.filter(r=>!r.stale&&!r.blocked).forEach(r=>push('客户稿',r.title,r.published?'已发布':r.decision==='通过'?'待发布':r.decision||'待律师复核','bizRelease',r.id,null,other(r.author)));
  }
  return {rows,unavailable};
}
function renderReviews(h){
  reviewRows=h.rows;
  monitorReviewAccess(h);
  const types=[...new Set(h.rows.map(x=>x.group))];
  const states={'待复核':['待律师复核','待复核','送审'],'退回与重核':['退回','复核退回','需重核','待补证'],'待发布':['待发布'],'已处理':['已签收','接收','通过','认可','保留意见','排除','已发布']};
  if(user.level==='operator')delete states.待发布;
  const filter=filters.get('review')||{};
  if(filter.state==='需重核')states.需重核=['需重核'];
  const groups=Object.keys(states);
  if(user.level==='lawyer')groups.unshift('我可复核');
  const matches=(row,mode)=>mode==='我可复核'?row.canAct===true:states[mode].includes(row.state);
  const fallback=groups.find(k=>h.rows.some(r=>matches(r,k)))||groups[0];
  const incomplete=h.unavailable.length>0;
  const active=!!(filter.q||filter.group||filter.source);
  if(filter.group&&filter.group!=='_procedure'&&!types.includes(filter.group))types.push(filter.group);
  const tools=button('查看云盘资料','nav','link','cloud')+button('刷新','nav','','review');
  $('main').innerHTML=pageHead('review',tools)+
    (incomplete?'<p role="alert" class="note">'+esc(h.unavailable.join('、'))+'未能载入，当前仅显示已加载的记录。请刷新重试。</p>':'')+
    '<section class="card reviewSheet"><div class="row listTools"'+(!h.rows.length&&!active?' hidden':'')+'>'+
    '<select aria-label="复核状态" id="reviewState">'+groups.map(k=>'<option value="'+k+'">'+k+'</option>').join('')+'</select>'+
    '<select id="reviewGroup" aria-label="事项类型"><option value="">全部类型</option><option value="_procedure">全部办理记录</option>'+
    types.map(k=>'<option>'+esc(k)+'</option>').join('')+'</select>'+
    '<input id="reviewSearch" type="search" aria-label="搜索复核事项" placeholder="事项、文件名或申报序号，如 #23">'+
    '<button class="link" type="button" id="reviewReset">清除筛选</button></div>'+
    '<div id="reviewList" aria-live="polite"></div></section>';
  const state=$('#reviewState'),search=$('#reviewSearch');
  const group=$('#reviewGroup');
  group.value=filter.source==='procedure'?'_procedure':types.includes(filter.group)?filter.group:'';
  state.value=groups.includes(filter.state)?filter.state:fallback;search.value=filter.q||'';
  let index=filter.page||0;
  const draw=()=>{
    const q=search.value.trim().normalize('NFKC').toLowerCase();
    const sequence=q.match(/^(?:#|＃|第)\s*0*(\d+)\s*笔?$/);
    const subset=h.rows.filter(x=>
      (group.value==='_procedure'?x.go==='bizShow':!group.value||x.group===group.value)&&
      (sequence?x.seq!=null&&String(x.seq)===sequence[1]:(x.title+' '+x.group).toLowerCase().includes(q)));
    for(const option of state.options){
      const count=subset.filter(r=>matches(r,option.value)).length;
      option.textContent=(user.level==='lawyer'&&option.value==='待复核'?'团队待复核':option.value)+'（'+count+'）';
    }
    const found=subset.filter(r=>matches(r,state.value));
    const scoped=!!(q||group.value);
    $('#reviewReset').hidden=!scoped&&state.value===fallback;
    index=Math.min(index,Math.max(0,Math.ceil(found.length/30)-1));
    filters.set('review',{q:search.value,state:state.value,group:group.value,source:group.value==='_procedure'?'procedure':'',page:index});
    $('#reviewList').innerHTML=found.length?table('group 类型|title 复核事项|state 状态',found.slice(index*30,index*30+30),
      r=>button('打开','openReview','link',h.rows.indexOf(r)))+
      '<div class="row pager"><small>共 '+found.length+' 条</small><div>'+(index?'<button id="rvPrev">上一页</button>':'')+((index+1)*30<found.length?'<button id="rvNext">下一页</button>':'')+'</div></div>':
      '<p class="empty">'+(incomplete?'已加载的记录中没有符合条件的事项。':
        scoped?'当前筛选下没有'+state.value+'的事项。':h.rows.length?'当前没有'+state.value+'的事项。':
        '暂无复核记录。申报、金额或办理记录送审后会出现在这里。')+'</p>'+
      (!found.length&&subset.length?'<div class="reviewSwitch">'+groups.filter(k=>subset.some(r=>matches(r,k)))
        .map(k=>'<button class="link" type="button" data-review-state="'+k+'">查看'+k+'</button>').join('')+'</div>':'');
    if($('#rvPrev'))$('#rvPrev').onclick=()=>{index--;draw()};
    if($('#rvNext'))$('#rvNext').onclick=()=>{index++;draw()};
  };
  group.onchange=state.onchange=search.oninput=()=>{index=0;draw()};
  $('#reviewReset').onclick=()=>{
    search.value='';group.value='';state.value=fallback;index=0;draw();search.focus();
  };
  $('#reviewList').onclick=e=>{
    const selected=e.target.closest('[data-review-state]');
    if(selected){state.value=selected.dataset.reviewState;index=0;draw();state.focus()}
  };
  draw();
}
async function openReview(i){
  const r=reviewRows[Number(i)];
  if(!r||current!=='review')return;
  if(r.go==='cloudOpinion'){
    const [job,n]=r.id.split('/');await nav('cloud',true);
    if(current==='cloud')return openCloudJob(job,40*Math.floor(Number(n)/40),Number(n));
    return;
  }
  const page={inspect:'checks',traceReview:'trace',bizShow:'log',centerAmount:'center',bizOpen:'center',govDetail:'govern',bizRelease:'board'}[r.go];
  if(r.go==='traceReview')filters.set('traceView',{mode:'bank',drawer:'nodes'});
  await nav(page,true);
  if(current!==page)return;
  await action({dataset:{action:r.go,id:String(r.id)}});
}
