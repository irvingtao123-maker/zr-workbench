let signingOut=false,liveBusy=false,directoryBusy=false,liveProject=null,liveRevision='';
function pausePolling(){
  return !token||signingOut||document.hidden||navigationCount>0;
}
function disclosureKey(summary){
  const row=summary.closest('[data-origin-number],[data-follow-task]'),owner=row?.dataset.originNumber||row?.dataset.followTask||'';
  const detail=summary.parentElement;
  const group=detail.matches('.supplements')?detail.dataset.area||'incoming':summary.textContent;
  return JSON.stringify([owner,group]);
}
function holdLiveView(){
  const applicant=$('main [data-household]');
  return dialog.open||(applicant?.value&&applicant.options.length>1)||
    $('main [data-draft]:disabled')||document.activeElement?.matches('input,textarea,select,[contenteditable]')||
    $('main form:focus-within')||$('main [data-cut]')?.value||$('main input[type=checkbox]:checked')||
    $('#search')?.value||$('#bizFileQuery')?.value;
}
function liveNotice(){
  if(!$('[data-live-notice]'))$('.pageHead')?.insertAdjacentHTML('beforeend','<button data-live-notice data-action="nav" data-id="'+esc(current)+'">数据已更新，点击刷新</button>');
}
async function pollBusiness(){
 if(pausePolling()||liveBusy||!(user?.independent&&selectedProject||catalog?.primaryAutomation&&(['operator','admin','lawyer'].includes(user?.level)||user?.team===true)))return;
 const id=selectedProject,stamp=generation;
 liveBusy=true;
 try{
  const {rev}=await api('revision');
  if(id!==selectedProject)return;
  if(pausePolling()||stamp!==generation)return;
  if(liveProject!==id){liveProject=id;liveRevision=''}
  if(liveRevision===rev)return;
  if(typeof clearIdleReads==='function')clearIdleReads();
  if(holdLiveView()){
    liveNotice();
    return
  }
  const view=current;
  if(!['home','files','claims','checks','tasks','trace','procedure','valuation','opinion','review','disposal'].includes(view))return;
  const y=window.scrollY;
  if(await nav(view,false,true)===false||generation!==stamp+1)return;
  if(selectedProject===id&&view===current){
    if(view!=='home')liveRevision=rev;
    window.scrollTo(0,y)
  }
 }catch(e){if(!pausePolling()&&user&&selectedProject===id&&stamp===generation){
   if(typeof clearIdleReads==='function')clearIdleReads();
   say('自动刷新暂不可用，将重试')
 }}
 finally{liveBusy=false}
}
function keepReadingPosition(){
  const open=new Set([...document.querySelectorAll('main details[open]:not(.fileExtra) > summary')].map(disclosureKey));
  const work=$('[data-work-list][aria-pressed=true]')?.dataset.workList;
  const phase=$('#milestones [data-phase][aria-pressed=true]:not([aria-current])')?.dataset.phase;
  const scroll=$('.checkOrigin>.scroll')?.scrollTop;
  return ()=>{
    if(work==='1'||work==='2')$('[data-work-list="'+work+'"]')?.click();
    if(phase)for(const button of document.querySelectorAll('#milestones [data-phase]')){
      if(button.dataset.phase===phase)button.click();
    }
    for(const el of document.querySelectorAll('main details:not(.fileExtra) > summary')){
      if(open.has(disclosureKey(el)))el.parentElement.open=true;
    }
    if(scroll)$('.checkOrigin>.scroll')?.scrollTo(0,scroll);
  };
}
// The two follow-up views share a version. Wake a background tab as soon
// as it becomes visible and check more often while reading either page.
async function refreshDirectory(){
 if(pausePolling()||!user?.roster||user.level==='guest'||liveBusy||directoryBusy||dialog.open)return;
 const before=user;
 directoryBusy=true;
 try{
   const {labels}=await api('team/names');
   if(user!==before||dialog.open||pausePolling()||liveBusy)return;
   const changed=JSON.stringify(labels)!==JSON.stringify(user.roster);
   user.roster=labels;
   if(labels[user.login]&&labels[user.login]!==user.display){user.display=labels[user.login];mountPerson()}
   if((changed||current==='accounts'&&$('main').innerText.includes('同步中'))&&!holdLiveView())await nav(current,false,true);
 }catch(e){if(!pausePolling()&&user===before&&current==='accounts')say(e.message)}
 finally{directoryBusy=false}
}
setInterval(refreshDirectory,15000);
let liveCycle=0;
setInterval(()=>{
  liveCycle=(liveCycle+1)%3;
  if(!liveCycle||current==='home'||current==='tasks')pollBusiness()
},1500);
document.addEventListener?.('visibilitychange',()=>{if(!document.hidden)pollBusiness()});
