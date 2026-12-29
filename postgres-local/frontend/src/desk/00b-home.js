// The primary project's landing page may prepare three one-use snapshots.
// They never grant access. Every hit requires a new authenticated server check.
let homeReads=null;
const homeRevisionPath='revision?view=warm';
function stopHomeQueue(){
  const batch=homeReads;
  if(!batch||batch.stopped)return;
  batch.stopped=true;
  clearTimeout(batch.timer);
  if(batch.idle!=null)window.cancelIdleCallback?.(batch.idle);
  batch.controller?.abort();
}
function clearHomeReads(){
  if(!homeReads)return;
  stopHomeQueue();
  clearTimeout(homeReads.expiry);
  homeReads.pages.clear();
  homeReads=null;
}
function homeAllowed(){
  return !selectedProject&&catalog?.primaryAutomation===true&&idleAllowed()&&
    (user.level==='operator'||user.level==='admin'||user.teamWork===true);
}
function validHome(batch){
  return batch&&batch===homeReads&&homeAllowed()&&batch.owner===user&&batch.login===user.login&&
    batch.level===user.level&&batch.team===user.teamWork&&batch.ownerRole===user.teamOwner&&
    batch.epoch===authEpoch&&batch.revision===liveRevision&&Date.now()<batch.until;
}
function scheduleHomeReads(){
  clearHomeReads();
  if(current!=='home'||!homeAllowed())return;
  const batch=homeReads={owner:user,login:user.login,level:user.level,team:user.teamWork,
    ownerRole:user.teamOwner,epoch:authEpoch,revision:liveRevision,pages:new Map(),
    until:Date.now()+60000,generation};
  batch.expiry=setTimeout(()=>{if(batch===homeReads)clearHomeReads()},60000);
  // Start after paint and spread logins out. No automatic retry loop.
  const steps=[
    ['guard',homeRevisionPath],['govern','govern?view=core'],['trace','trace?view=overview'],
    ['board','board?view=summary'],['trace','origins'],['trace','investigation?view=summary'],
    ['trace','trace/scope?pick=primary'],['trace','list/tasks?area=trace'],['trace','incoming?view=trace']
  ];
  const active=()=>!batch.stopped&&batch.generation===generation&&current==='home'&&validHome(batch);
  function schedule(delay){
    if(!active()||!steps.length)return;
    batch.timer=setTimeout(()=>{
      if(!active())return;
      if(window.requestIdleCallback)batch.idle=window.requestIdleCallback(next);
      else next();
    },delay);
  }
  async function next(){
    batch.idle=null;
    if(!active()||foregroundCount||navigationCount)return;
    const [key,path]=steps.shift();
    if(key!=='guard'&&!canVisit(key))return;
    const controller=batch.controller=new AbortController();
    const deadline=setTimeout(()=>controller.abort(),7000);
    try{
      const value=await api(path,undefined,false,false,0,controller.signal,true);
      if(!active()||controller.signal.aborted)return;
      if(key==='guard'){
        if(!/^[a-f0-9]{64}$/.test(value?.stamp)||value.rev!==batch.revision)return clearHomeReads();
        batch.stamp=value.stamp;
      }else{
        if(!batch.pages.has(key))batch.pages.set(key,new Map());
        const reads=batch.pages.get(key);
        reads.set(path,value);
        if(path==='trace/scope?pick=primary'){
          const index=reads.get('investigation?view=summary');
          const item=value.products.find(p=>!p.deferred);
          const name=item&&index?.catalog&&researchProduct(reads.get('origins')?.rows||[],index,item);
          const id=name&&Object.hasOwn(index.catalog,name)&&index.catalog[name];
          if(typeof id==='string'&&/^[a-f0-9]{64}$/.test(id))steps.unshift(['trace','investigation?view=product&key='+id]);
        }
      }
    }catch{
      // Leave failed reads to normal navigation. No partial trace on error.
      if(!active())return;
      if(key==='guard')return clearHomeReads();
      batch.pages.delete(key);
      for(let i=steps.length-1;i>=0;i--)if(steps[i][0]===key)steps.splice(i,1);
    }finally{
      clearTimeout(deadline);
      batch.controller=null;
    }
    schedule(45);
  }
  schedule(450+Math.floor(Math.random()*200));
}
function takeHomeReads(key,path,signal){
  const batch=homeReads;
  if(!batch)return null;
  if(!validHome(batch))return clearHomeReads();
  const reads=batch.pages.get(key);
  if(!reads)return null;
  batch.pages.delete(key);
  // Explicit reloads, non-default selections and searches always use fresh reads.
  if(current===key||!reads.has(path)||!canVisit(key))return null;
  const state=key==='trace'&&filters.get('traceView');
  if(state&&(state.product||state.investigation))return null;
  return api(homeRevisionPath,undefined,false,false,0,signal).then(value=>{
    if(signal.aborted||!validHome(batch))return null;
    if(value?.stamp===batch.stamp&&value.rev===batch.revision)return reads;
    clearHomeReads();
    return null;
  }).catch(()=>{
    if(!signal.aborted&&batch===homeReads)clearHomeReads();
    return null;
  });
}
