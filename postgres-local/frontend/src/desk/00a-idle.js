// One rendering owns at most two read-only projections. Never speculate on
// arbitrary URLs, document contents, searches or actions that start work.
const idlePaths=new Map([
  ['board',['board?view=details']],
  ['trace',['investigation?view=products','trace/scope?pick=all']],
  ['govern',['govern?view=candidates&page=0','govern']]
]);
let idlePage=null,foregroundCount=0;
function clearIdleReads(keepHome=false){
  if(!keepHome&&typeof clearHomeReads==='function')clearHomeReads();
  const page=idlePage;
  idlePage=null;
  if(typeof boardData!=='undefined'&&boardData)boardData.details=null;
  if(!page)return;
  clearTimeout(page.timer);
  clearTimeout(page.expiry);
  if(page.idle!=null)window.cancelIdleCallback?.(page.idle);
  page.active?.controller.abort();
  page.entries.clear();
}
function idleAllowed(){
  return token&&user&&!signingOut&&!document.hidden&&canReadFile()&&canVisit(current)&&
    !$('[data-live-notice]')&&!navigator.connection?.saveData&&
    !['slow-2g','2g'].includes(navigator.connection?.effectiveType);
}
function idleCurrent(page){
  if(!page||page!==idlePage)return false;
  if(idleAllowed()&&page.owner===user&&page.login===user.login&&page.level===user.level&&
     page.team===user.teamWork&&page.project===selectedProject&&page.epoch===authEpoch&&
     page.generation===generation&&page.view===current&&Date.now()<page.until)return true;
  clearIdleReads();
  return false;
}
function queueIdleRead(path){
  if(!idlePaths.get(current)?.includes(path)||!idleAllowed())return;
  if(!idleCurrent(idlePage)){
    const page=idlePage={owner:user,login:user.login,level:user.level,team:user.teamWork,
      project:selectedProject,epoch:authEpoch,generation,view:current,until:Date.now()+30000,
      entries:new Map(),queue:[]};
    page.expiry=setTimeout(()=>{if(page===idlePage)clearIdleReads(true)},30000);
  }
  const page=idlePage;
  if(page.entries.has(path))return;
  const entry={path};
  page.entries.set(path,entry);
  page.queue.push(entry);
  scheduleIdle(page);
}
function scheduleIdle(page){
  if(!page||page!==idlePage||page.active||page.timer!=null||page.idle!=null||
     foregroundCount||!page.queue.length)return;
  // Let the first paint and any immediate user clicks go first.
  const delay=page.started?80:320;
  page.timer=setTimeout(()=>{
    page.timer=null;
    if(!idleCurrent(page))return;
    if(window.requestIdleCallback)page.idle=window.requestIdleCallback(()=>startIdle(page));
    else startIdle(page);
  },delay);
}
function startIdle(page){
  page.idle=null;
  if(!idleCurrent(page)||foregroundCount||page.active||!page.queue.length)return;
  page.started=true;
  const entry=page.active=page.queue.shift();
  const controller=entry.controller=new AbortController();
  const deadline=setTimeout(()=>controller.abort(),8000);
  entry.promise=api(entry.path,undefined,false,false,0,controller.signal,true)
    .then(data=>{
      if(!controller.signal.aborted&&idleCurrent(page))entry.data=data;
    })
    .catch(()=>{}) // A speculative failure falls back to the normal request and error UI.
    .finally(()=>{
      clearTimeout(deadline);
      page.active=null;
      entry.promise=null;
      if(page===idlePage)scheduleIdle(page);
    });
}
function peekIdleRead(path){
  return idleCurrent(idlePage)?idlePage.entries.get(path)?.data??null:null;
}
function takeIdleRead(path){
  const page=idlePage;
  if(!idleCurrent(page))return null;
  const entry=page.entries.get(path);
  if(!entry||(!entry.data&&!entry.promise)||entry.controller.signal.aborted)return null;
  entry.claimed=true;
  return Promise.resolve(entry.promise).then(()=>idleCurrent(page)?entry.data??null:null);
}
function foregroundRead(path,write){
  if(write)clearIdleReads();
  if(path==='revision'||path==='team/names')return;
  if(typeof stopHomeQueue==='function')stopHomeQueue();
  foregroundCount++;
  const page=idlePage,entry=page?.active;
  if(entry&&!entry.claimed&&!entry.controller.signal.aborted){
    entry.controller.abort();
    if(!entry.retried&&entry.path!==path){
      entry.retried=true;
      page.queue.push(entry);
    }
  }
  if(page)page.queue=page.queue.filter(e=>e.path!==path);
  return ()=>{
    foregroundCount--;
    scheduleIdle(idlePage);
  };
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)clearIdleReads()});
