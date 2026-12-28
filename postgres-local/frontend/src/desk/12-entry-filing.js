async function finishCloudLogin(){
  if(entry==='/recover'&&themedLogin){signIn();return showRecovery()}
  if(entry==='/signed-out'&&themedLogin){
    sessionStorage.setItem('zr-reauth','1');
    return enterCloud();
  }
  if(passwordEntry||entry==='/signed-out')return signIn();
  const hash=location.hash,match=/^#cloud-login(?:\.([a-f0-9]{24}))?$/.exec(hash);
  if(!hash.startsWith('#cloud-'))return enterCloud();
  history.replaceState(null,'',deskPrefix+'/');
  if(!match){
    const lastAttempt=Number(sessionStorage.getItem('zr-login-retry')||0);
    if(hash==='#cloud-failed' && Date.now()-lastAttempt>60000){
      sessionStorage.setItem('zr-login-retry',String(Date.now()));
      sessionStorage.setItem('zr-reauth','1');
      return enterCloud();
    }
    return cloudNotice('登录未完成','请重试，或联系管理员。');
  }
  const stamp=++authEpoch;
  cloudNotice('正在核对项目权限','请稍候。','');
  try{
    const result=await api('opencloud/session',match[1]?{flow:match[1]}:{});
    if(stamp!==authEpoch)return;
    token=result.token;last=Date.now();
    sessionStorage.removeItem('zr-reauth');sessionStorage.removeItem('zr-login-retry');
    await nav('home');
  }catch(e){
    if(stamp!==authEpoch)return;
    releaseSession();resetView();
    cloudNotice('未能进入工作台',e.message||'请稍后重试。');
  }
}
finishCloudLogin();

// Project registers share the existing review status, evidence and permissions.
function renderLedger(h){
  const books={claims:'债权台账',procedure:'程序台账',assets:'资产台账'};
  let request=0;
  const show=async key=>{
    const turn=++request,stamp=generation;
    if(key==='claims'){
      renderClaimLedger(h);
      if(!canReadFile())return;
    }else{
      const [proc,home]=await Promise.all([api('procedure'),key==='procedure'?api('home'):null]);
      if(stamp!==generation||turn!==request||current!=='claims')return;
      $('main').innerHTML=pageHead('claims')+'<section class="card ledgerCard"></section>';
      renderRegister(proc,home);
    }
    const card=$('.ledgerCard');
    card.insertAdjacentHTML('afterbegin','<div class="ledgerBooks" role="group" aria-label="选择台账">'+
      Object.entries(books).map(([id,title])=>'<button type="button" data-book="'+id+'" aria-pressed="'+(id===key)+'">'+title+'</button>').join('')+'</div>');
    card.querySelectorAll('[data-book]').forEach(b=>b.onclick=()=>busy(b,()=>show(b.dataset.book)));
    if(turn>1)card.querySelector('[aria-pressed="true"]').focus();
  };
  return show('claims');
}
function renderRegister(proc,home){
  const book=caseBook(proc),items=proc.items.filter(r=>r.state!=='撤回');
  const rows=[],assetKinds=[...casePages.disposal[1],'评估'];
  const detail=r=>button(r.title,'openSchedule','link',r.id)+' · '+esc(r.kind)+' · '+esc(r.state)+
    (r.amount!=null?' · '+esc(caseAmount(r.amount)):'')+(r.unconfirmed_day?' · 递交日期待核':'');
  const sources=r=>[r.ref,r.source,r.locator].filter(Boolean).join(' · ');
  const index=r=>[r.kind,r.title,r.state,r.day,r.amount,r.note,sources(r)].join(' ');
  const add=(date,text,body)=>rows.push({date:date||'',text,body});
  if(home){
    for(const event of home.events){
      const node=home.milestones.find(n=>n.id===event.node);
      const direct=event.tasks||[],next=node?.tasks.find(activeTask)||node?.tasks.find(t=>t.status==='预置待核');
      const task=t=>button(t.title,'bizTask','link',t.id)+' · '+esc(followStatus(t));
      const when=[event.reported&&(event.kind==='沟通'?'沟通日 ':'记录日 ')+event.reported,event.day&&'事项日 '+event.day].filter(Boolean).join(' · ');
      add(event.reported||event.day,[when,event.kind,event.title,event.note,event.source,...direct.map(t=>t.title)].join(' '),
        '<small>'+esc(when||'日期待核')+'</small><b>'+esc(event.title)+'</b>'+
        '<small>'+esc([event.note,event.source].filter(Boolean).join(' · '))+'</small>'+
        (direct.length?'关联任务 '+direct.map(task).join('　'):next?'同一里程碑 '+task(next):''));
    }
    for(const node of home.milestones){
      for(const update of node.updates||[]){
        const files=(update.files||[]).map(f=>f.title+' · 第 '+f.edition+' 版'+(f.superseded?' · 已换版待核':''));
        add(update.day,[node.name,update.day,update.kind,update.title,update.source,update.note,...files].join(' '),
          '<small>'+esc(update.day)+' · '+esc(update.kind)+'记录 · '+esc(node.name)+'</small>'+
          button(update.title,'followEntry','link',update.id)+
          (files.length?'<small>'+esc(files.join('　'))+'</small>':''));
      }
    }
    for(const r of items.filter(r=>!assetKinds.includes(r.kind))){
      add(r.day,index(r),'<small>'+esc(r.day||'日期待核')+(r.due?' · 依据日期 '+esc(r.due):'')+'</small><div>'+detail(r)+'</div><small>'+esc(sources(r))+'</small>');
    }
  }else{
    const investigations=items.filter(r=>r.kind==='调查记录');
    const rights=items.filter(r=>r.kind==='权属登记');
    const groups=new Map(rights.map(r=>[r.id,[]]));
    for(const r of items){
      if(!assetKinds.includes(r.kind)||r.kind==='权属登记')continue;
      const right=book.chain(r).find(a=>groups.has(a.id));
      if(right)groups.get(right.id).push(r);
    }
    for(const right of rights){
      const path=book.chain(right),related=groups.get(right.id).sort((a,b)=>a.day.localeCompare(b.day));
      add(right.day,[...path,right,...related].map(index).join(' '),
        '<div>'+detail(right)+(right.state==='通过'?' <button type="button" class="link" data-prices="'+esc(right.id)+'">估值与成交</button>':'')+'</div>'+
        '<small>'+esc(right.day)+' · '+esc(sources(right))+'</small>'+
        path.map(r=>'<div>'+detail(r)+'</div>').join('')+
        related.map(r=>'<div>'+esc(r.day)+'　'+detail(r)+'</div>').join(''));
    }
    for(const r of investigations.filter(x=>!book.next(x).some(a=>groups.has(a.id)))){
      add(r.day,index(r),'<div>'+detail(r)+'</div><small>'+esc(r.day)+' · 尚无权属登记 · '+esc(sources(r))+'</small>');
    }
  }
  rows.sort((a,b)=>b.date.localeCompare(a.date));
  const links=home?button('办理记录','nav','link','log')+button('项目跟进','nav','link','tasks'):button('资产处置','nav','link','disposal')+button('资产估值','nav','link','valuation');
  const hint=home?'尚无程序记录。':'尚无调查或权属记录。可先到资产处置核实线索。';
  $('.ledgerCard').innerHTML='<div class="row listTools">'+(rows.length?'<input type="search" id="bookSearch" aria-label="搜索台账" placeholder="事项、日期、来源或编号">':'')+
    links+'</div><div id="registerItems" aria-live="polite"></div>';
  const input=$('#bookSearch'),list=$('#registerItems');
  function draw(){
    const q=input?.value.trim().toLowerCase()||'';
    const results=rows.filter(r=>r.text.toLowerCase().includes(q));
    list.innerHTML=results.length?results.map(r=>'<article>'+r.body+'</article>').join(''):'<p class="empty">'+(q?'没有匹配的记录。':hint)+'</p>';
  }
  list.onclick=e=>{
    const b=e.target.closest('[data-prices]');
    if(b)busy(b,async()=>{await nav('disposal');if(current==='disposal')await practiceAction('bizPrices',b.dataset.prices)});
  };
  if(input)input.oninput=draw;
  draw();
}
function filingNextTask(filing){
  const verified=(filing?.records||[]).filter(r=>r.state==='通过');
  const filed=verified.filter(r=>r.kind==='实际递交');
  const receipts=verified.filter(r=>r.kind==='收件回执');
  const complete=filed.length>0&&filed.every(f=>receipts.some(r=>!r.unconfirmed_day&&r.parent===f.id))&&
    receipts.every(r=>!r.unconfirmed_day&&filed.some(f=>f.id===r.parent));
  const step=complete?'filing-reconcile':'filing-request';
  const choices=(filing?.tasks||[]).filter(t=>t.step===step);
  return choices.find(activeTask)||choices.find(t=>t.status==='预置待核');
}
async function loadFilingStatus(box){
  const stamp=generation;
  try{
    const home=await api('home');
    if(stamp!==generation||!box.isConnected)return;
    const filing=home.milestones.find(n=>n.id==='claim-filing');
    const event=home.events.find(e=>e.node==='claim-filing');
    const proof=filingEvidence(home),stage=(filingStages[home.project.stage]||'申报环节待登记')+
      (home.project.status==='迁移待复核'&&!home.project.registered?'（待核实）':'');
    const next=filingNextTask(filing);
    const trail=home.milestones.flatMap(n=>n.records||[]).filter(r=>casePages.filing[1].includes(r.kind))
      .sort((a,b)=>b.day.localeCompare(a.day));
    const last=trail[0];
    const when=event?[event.kind==='沟通'?'沟通日':'记录日',event.reported,event.title].filter(Boolean).join(' · '):'';
    const update=home.milestones.filter(n=>['claim-filing','claim-feedback'].includes(n.id))
      .flatMap(n=>n.updates||[]).sort(newestFollow)[0];
    const recent=last&&last.day>=(update?.day||'')&&last.day>=(event?.reported||'')?
      button(last.kind+' · '+last.day+' · '+last.state,'openSchedule','link',last.id):
      update&&update.day>=(event?.reported||'')?
        button(update.day+' · '+update.kind+'记录 · '+update.title,'followEntry','link',update.id):
        event?'<button type="button" class="link" id="filingSource">'+esc(when)+'</button>':'';
    box.innerHTML='<strong>'+esc(stage)+'</strong>'+recent+'<span>'+esc(proof||'尚无已核实的提交凭证。')+'</span>'+
      (next?'<span>下一步 '+button(next.title,'bizTask','link',next.id)+'</span>':
        button('查看递交与回执','nav','link','filing'));
    const source=box.querySelector('#filingSource');
    if(source)source.onclick=()=>modal('申报进展依据','','<b>'+esc(when)+'</b><p>'+esc(event.note||'')+'</p>'+
      '<small>'+esc(event.source||'')+'</small>','','');
  }catch{
    if(stamp===generation&&box.isConnected)box.textContent='申报进展暂未载入，可在递交与回执中核对。';
  }
}
