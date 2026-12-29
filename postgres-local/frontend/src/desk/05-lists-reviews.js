function renderList(key,h){
 if(key==='home'){
   $('main').innerHTML=pageHead(key,canReadFile()?iconButton('history','办理记录','nav','quietAction','log'):'')+overview(h);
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
let navigationCount=0,navigationRequest=null;
function showNavigationProgress(key,signal){
  const status=$('#navProgress'),main=$('main');
  if(!status||!main)return;
  const group=sectionOf(key);
  const target=Array.from(document.querySelectorAll('aside button')).find(b=>b.dataset.id===group);
  const label=key===group?projectTitle(key):sections[group]?.find(([id])=>id===key)?.[1]||projectTitle(key);
  status.textContent='正在加载'+label+'…';
  main.setAttribute('aria-busy','true');
  target?.setAttribute('data-loading','');
  const clear=()=>{
    status.textContent='';
    main.removeAttribute('aria-busy');
    target?.removeAttribute('data-loading');
  };
  signal.addEventListener('abort',clear,{once:true});
  return clear;
}
async function nav(key,fromReview=false,automatic=false){
 if(user&&!canVisit(key))throw Error('当前账号无权查看');
 if(automatic&&navigationCount)return false;
 if(typeof stopHomeQueue==='function')stopHomeQueue();
 if(typeof clearIdleReads==='function')clearIdleReads(!automatic&&key!=='home');
 navigationRequest?.abort();
 const request=navigationRequest=new AbortController();
 const expected=generation+1;
 navigationCount++;
 let clear;
 try{
   if(user&&!automatic)clear=showNavigationProgress(key,request.signal);
   return await renderNavigation(key,fromReview,automatic,request.signal);
 }
 catch(e){
   if(request.signal.aborted)return false;
   // Leaving review or cloud clears the old page before a request. On
   // failure offer a retry, without restoring sensitive or stale rows.
   if(!automatic&&generation===expected&&token&&user&&
      (key==='review'||current==='review'||current==='cloud')){
     const main=$('main');
     if(main){
       main.dataset.view='unavailable';
       main.innerHTML='<p class="empty" role="alert">'+esc(e.message||'页面暂时无法载入')+'</p>'+
         button('重新载入','nav','',key);
     }
   }
   request.abort();
   throw e;
 }finally{
   if(navigationRequest===request){
     navigationRequest=null;
     clear?.();
   }
   navigationCount--;
 }
}
async function renderNavigation(key,fromReview,automatic,signal){
  if(current==='center'&&key!=='center')filters.delete('centerScope');
  if(current==='review'&&!automatic){clearTimeout(cloudTimer);reviewRows=[];$('main').textContent='正在加载…'}
  if(current==='cloud' && key!=='cloud'){
    clearTimeout(cloudTimer);items=[];dialog.close();dialog.innerHTML='';$('main').textContent='正在加载…'
  }
  // Preserve event handlers on the existing view when an automatic refresh
  // is postponed. Manual navigation always supersedes this request.
  let version=automatic?generation:++generation;
  if(key==='review'&&!automatic){
    $('main').dataset.view='loading';
    $('main').innerHTML='<p class="empty" role="status">正在汇总复核事项…</p>';
  }
  const section=Object.hasOwn(casePages,key);
  const endpoint=section?'procedure':['home','accounts','shares','checks','trace','cloud','center','govern','board'].includes(key)?key:'list/'+key;
  const stale=()=>signal.aborted||version!==generation||(automatic&&document.hidden);
  // Authenticate first. Sample the home revision before loading its dependent
  // data. Preserve the review batch and its existing audit and error handling.
  const initial=key==='trace'?'trace?view=overview':key==='board'?'board?view=summary':
    key==='govern'?governEndpoint():endpoint;
  const checked=!automatic&&user&&typeof takeHomeReads==='function'&&takeHomeReads(key,initial,signal);
  const warm=checked?await checked:null;
  if(stale())return false;
  const read=(path,request=signal)=>warm?.has(path)?Promise.resolve(warm.get(path)):
    api(path,undefined,false,false,2,request);
  const primary=key==='review'?getReviews(signal):read(initial);
  if(!user){
    const h=await primary;
    if(stale())return false;
    const valid=passwordEntry ? !h.user.cloud && (h.user.level==='admin')===adminEntry : h.user.cloud&&(h.user.level==='operator'||(h.user.team&&['lawyer','reader'].includes(h.user.level)));
    if(!valid)throw Error('当前账号与登录入口不匹配');
    const projects=h.unified?await read('projects'):null;
    if(stale())return false;
    if(h.user.independent&&h.user.roster&&h.user.level!=='guest'){
      const result=await read('team/names');
      if(stale())return false;
      h.user.roster=result.labels;
    }
    catalog=projects;
    if(!selectedProject&&catalog?.primary)selectedProject=catalog.primary;
    user=h.user;
    shell();
    if(user.level==='guest'){views.shares[2]='id 副本编号|expires 有效期至';return nav('shares')}
    views.shares[2]='title 来源|edition 版次|recipient 接收账号|expires 有效期至|status 状态'
  }else if(key==='home'||key==='review'){
    await primary;
    if(stale())return false;
  }
  const trace=key==='trace'&&catalog&&(['operator','admin'].includes(user.level)||user.teamWork===true);
  const origin=(selectedProject||catalog?.primaryAutomation)&&(trace||canReadFile()&&['home','claims','checks','trace'].includes(key));
  const research=trace&&(!selectedProject||catalog.independentResearch!==false);
  const incoming=catalog&&canReadFile()&&['trace','checks','disposal','valuation','procedure','opinion','review','contracts','payments'].includes(key);
  const routed=(selectedProject||catalog?.primaryAutomation)&&canReadFile()&&['checks','review','trace'].includes(key);
  // At most three independent reads at a time outside the review batch.
  // Header failures stay distinguishable from empty lists and from each other.
  const extras=()=>Promise.allSettled([
    incoming?read('incoming?view='+key):null,routed?read('list/tasks?area='+key):null
  ]);
  const source=origin?read('origins'):null;
  const catalogRequest=research?read('investigation?view=summary'):null;
  const state=trace&&canReadFile()?filters.get('traceView'):null;
  const staged=trace&&research&&origin&&incoming&&routed&&!state?.investigation;
  let scopeRequest,selection,headers;
  if(staged){
    // Run three lanes. The primary payment verification keeps its own slot.
    // As each independent input finishes, reuse its slot for a dependent read.
    const pick=state?.product||'primary';
    const next=path=>stale()?null:read(path);
    scopeRequest=source.then(()=>next('trace/scope?pick='+encodeURIComponent(pick))).catch(()=>null);
    const tasks=catalogRequest.then(()=>next('list/tasks?area=trace'));
    const intake=tasks.catch(()=>null).then(()=>next('incoming?view=trace'));
    headers=Promise.allSettled([intake,tasks]);
    selection=Promise.all([scopeRequest,source,catalogRequest]).then(([scope,origins,index])=>{
      if(stale()||!scope||pick==='all'||!index?.catalog)return null;
      const item=scope.products.find(p=>!p.deferred&&(pick==='primary'||p.key===pick));
      if(!item)return null;
      const product=researchProduct(origins.rows||[],index,item);
      if(!product||!Object.hasOwn(index.catalog,product))return null;
      const key=index.catalog[product];
      const request=new AbortController();
      const cancel=()=>request.abort();
      signal.addEventListener('abort',cancel,{once:true});
      const result=read('investigation?view=product&key='+encodeURIComponent(key),request.signal).catch(()=>null)
        .finally(()=>signal.removeEventListener('abort',cancel));
      return {key,result,cancel};
    }).catch(()=>null);
  }
  const [h,origins,investigation,early]=await Promise.all([
    primary,source,catalogRequest,headers||(incoming&&!routed?extras():null)
  ]);
  if(stale())return false;
  if(origin)h.origin=origins;
  if(research){
    if(!h.origin?.rows?.length)h.origin={rows:investigation.rows||[],reports:{},primaryLedger:true};
    h.origin.research=investigation;
    if(selection)h.origin.firstSelection=selection;
  }
  if(scopeRequest)h.scopeRequest=scopeRequest;
  else if(key==='trace'&&canReadFile()&&!state?.investigation){
    const pick=state?.product||h.pendingSeries||h.plan?.id||'first';
    h.scopeRequest=read('trace/scope?pick='+encodeURIComponent(pick)).catch(()=>null);
  }
  const [materials,tasks]=early||await extras();
  if(stale())return false;
  // The user may have started an edit while the refresh request was in flight.
  if(automatic&&holdLiveView()){
    liveNotice();
    return false;
  }
  const restore=automatic?keepReadingPosition():null;
  if(automatic){
    if(version!==generation)return false;
    version=++generation;
  }
  if(key==='home'){
    if(h.user.roster&&!user.independent)user.roster=h.user.roster;
    refreshDrive(h.user);
    if(typeof h.revision==='string'){liveProject=selectedProject;liveRevision=h.revision}
  }
  if(key==='files')refreshDrive(h.drive);
  const changed=key!==current;
  if(changed&&current==='govern')govData=null;
  if(changed&&current==='board')boardData=null;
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
  if((h.origin?.research||h.origin?.rows.length||(key==='checks'&&h.origin?.retiredReviews?.length))&&key!=='claims'){
    if(key==='checks'&&!h.lines.length)main.querySelector('p.empty')?.remove();
    const primary=key==='home'?main.querySelector('.homeSheet'):null;
    (primary||main.querySelector('.pageHead'))?.insertAdjacentHTML('afterend',originBlock(key,h.origin));
    bindOrigin(h.origin)
    if(key==="trace"&&h.origin.research)bindResearch(h.origin)
  }
  if(materials.value?.items.length)main.querySelector('.pageHead')?.insertAdjacentHTML('afterend',supplementList(materials.value.items));
  if(tasks.value)routedTasks(tasks.value,key);
  if(incoming||routed)movePageAlerts(main,key);
  const missing=[materials.status==='rejected'?'补充材料':'',tasks.status==='rejected'?'待处理事项':''].filter(Boolean);
  if(missing.length)main.querySelector('.pageHead')?.insertAdjacentHTML('afterend','<p class="note" role="alert">'+missing.join('、')+'未能载入，请刷新重试。</p>');
  if(viaReview){
    const tools=main.querySelector('.pageHead .tools');
    if(tools)tools.insertAdjacentHTML('afterbegin',button('‹ 返回复核清单','nav','link returnReview','review'));
  }
  restore?.();
  if(key==='home'&&!automatic&&typeof scheduleHomeReads==='function')scheduleHomeReads();
}
function locateOrigin(field,value){
  if(value==null||!String(value))return false;
  const matches=Array.from(document.querySelectorAll('[data-origin-number]')).filter(el=>el.dataset[field]===String(value));
  if(matches.length!==1)return false;
  const row=matches[0];
  for(const el of row.querySelectorAll('details'))el.open=true;
  row.tabIndex=-1;
  row.focus({preventScroll:true});
  row.scrollIntoView({block:'center'});
  return true;
}
async function inspectClaim(seq){
  const project=selectedProject,next=generation+1;
  await nav('checks');
  if(current!=='checks'||next!==generation||project!==selectedProject)return;
  if(locateOrigin('originSeq',seq))return;
  const item=ledger.lines.find(r=>String(r.seq)===String(seq));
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
async function getReviews(signal){
  const endpoints=['checks','procedure','trace','center','govern','cloud/pending'];
  if(user.independent)endpoints.pop();
  if(selectedProject||catalog?.primaryAutomation)endpoints.push('origins');
  if(user.level==='admin'||(user.level==='lawyer'||user.teamWork===true))endpoints.push('releases');
  const rows=[],unavailable=[];
  const other=author=>!!author&&author!==user.login;
  const push=(group,title,state,go,id,seq,eligible,selection)=>{
    if(['待律师复核','待复核','送审','需重核','退回','复核退回','待发布','已签收','接收','通过','认可','撤销','保留意见','排除','已发布'].includes(state))
      rows.push({group,title,state,go,id,seq,selection,canAct:(user.level==='lawyer'||user.teamWork===true)&&eligible&&['待律师复核','待复核','送审'].includes(state)});
  };
  const results=await Promise.allSettled(endpoints.map(p=>api(['center','govern','trace'].includes(p)?p+'?view=review':p)));
  if(signal?.aborted)return;
  for(const [i,result] of results.entries()){
    const key=endpoints[i];
    if(result.status!=='fulfilled'){unavailable.push(key==='cloud/pending'?'云盘资料':key==='releases'?'客户稿':key==='procedure'?'办理记录':views[key]?.[0]||'部分事项');continue}
    const h=result.value;
    if(key==='origins'){
      for(const x of h.rows){
        if(x.legacyReason)continue;
        const state=x.review.state.startsWith('证据变化')?'需重核':x.review.state;
        push('申报',(x.postedSeq?'#'+x.postedSeq:'未入账')+' · '+x.product+' · 合同尾号 '+x.number.slice(-8),state,'originReview',x.number,x.postedSeq??null,!h.pending&&x.review.canReview===true)
      }
    }
    if(key==='checks'){
      h.lines.forEach(r=>push('申报','第 '+r.seq+' 笔 · '+r.label,r.state,'inspect',r.id,r.seq,other(r.history?.[0]?.actor)));
      h.issues.forEach(r=>push('差异',r.kind,r.state,'inspect',r.id,null,other(r.history?.[0]?.actor)));
    }
    if(key==='procedure')h.items.forEach(r=>push(r.kind,r.title+(r.seq?' · #'+r.seq:''),r.state,'bizShow',r.id,r.seq,other(r.author)));
    if(key==='trace')for(const r of h.nodes){
      const stale=r.stale&&['待复核','认可'].includes(r.state);
      if(r.closeout){
        const title=(r.closeout.archived?'批次已归档 · ':'')+r.label+' · '+r.closeout.ref;
        rows.push({group:'资金去向',title,state:stale?'需重核':r.state,go:'traceCloseout',id:r.id,
          trace:r,canAct:(user.level==='lawyer'||user.teamWork===true)&&r.closeout.canAct});
      }else push('资金去向',r.label,stale?'需重核':r.state,'traceReview',r.id,null,other(r.author),r.selection);
    }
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
  const states={'待复核':['待律师复核','待复核','送审'],'退回与重核':['退回','复核退回','需重核','待补证'],'待发布':['待发布'],'已处理':['已签收','接收','通过','认可','撤销','保留意见','排除','已发布']};
  if(user.level==='operator'&&!user.teamWork)delete states.待发布;
  const filter=filters.get('review')||{};
  if(filter.state==='需重核')states.需重核=['需重核'];
  const groups=Object.keys(states);
  if((user.level==='lawyer'||user.teamWork===true))groups.unshift('我可复核');
  const matches=(row,mode)=>mode==='我可复核'?row.canAct===true:states[mode].includes(row.state);
  const fallback=groups.find(k=>h.rows.some(r=>matches(r,k)))||groups[0];
  const incomplete=h.unavailable.length>0;
  const active=!!(filter.q||filter.group||filter.source);
  if(filter.group&&filter.group!=='_procedure'&&!types.includes(filter.group))types.push(filter.group);
  const tools=(canVisit('cloud')?button('查看云盘资料','nav','link','cloud'):'')+iconButton('refresh','刷新','nav','quietAction','review');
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
      option.textContent=((user.level==='lawyer'||user.teamWork===true)&&option.value==='待复核'?'团队待复核':option.value)+'（'+count+'）';
    }
    const found=subset.filter(r=>matches(r,state.value));
    const scoped=!!(q||group.value);
    $('#reviewReset').hidden=!scoped&&state.value===fallback;
    index=Math.min(index,Math.max(0,Math.ceil(found.length/30)-1));
    filters.set('review',{q:search.value,state:state.value,group:group.value,source:group.value==='_procedure'?'procedure':'',page:index});
    $('#reviewList').innerHTML=found.length?table('group 类型|title 复核事项|state 状态',found.slice(index*30,index*30+30),
      r=>iconButton('arrow-up-right','打开','openReview','link',h.rows.indexOf(r)))+
      '<div class="row pager"><small>共 '+found.length+' 条</small><div>'+(index?'<button id="rvPrev">上一页</button>':'')+((index+1)*30<found.length?'<button id="rvNext">下一页</button>':'')+'</div></div>':
      '<div class="reviewEmpty">'+uiIcon(incomplete?'triangle-alert':scoped?'file-search':'clipboard-check',24)+
      '<div><h2>'+(incomplete?'未匹配到已加载的记录':scoped?'当前筛选下没有'+esc(state.value)+'的事项':h.rows.length?'当前没有'+esc(state.value)+'的事项':'暂无复核记录')+'</h2>'+
      '<p>'+(incomplete?'部分数据尚未载入，请刷新重试。':scoped?'可更换关键词或清除筛选。':h.rows.length?'可切换状态查看其他事项。':'申报、金额或办理记录送审后会出现在这里。')+'</p></div></div>'+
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
  if(r.go==='traceCloseout')return traceCloseout(r.trace);
  if(r.go==='originReview'){
    const project=selectedProject,next=generation+1;
    await nav('checks',true);
    if(current!=='checks'||next!==generation||project!==selectedProject)return;
    const btn=Array.from(document.querySelectorAll('[data-origin-review]')).find(el=>el.dataset.originReview===r.id);
    if(btn&&!r.seq&&r.state!=='通过')btn.click();
    else if(!locateOrigin('originNumber',r.id))say('合同已变化，请刷新复核清单');
    return;
  }
  if(r.go==='cloudOpinion'){
    const [job,n]=r.id.split('/');await nav('cloud',true);
    if(current==='cloud')return openCloudJob(job,40*Math.floor(Number(n)/40),Number(n));
    return;
  }
  const page={inspect:'checks',traceReview:'trace',bizShow:'log',centerAmount:'center',bizOpen:'center',govDetail:'govern',bizRelease:'board'}[r.go];
  if(r.go==='traceReview')filters.set('traceView',{mode:'bank',product:r.selection,drawer:'nodes',reviewNode:r.id});
  await nav(page,true);
  if(current!==page||r.go==='traceReview')return;
  await action({dataset:{action:r.go,id:String(r.id)}});
}
