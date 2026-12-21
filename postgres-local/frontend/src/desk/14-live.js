let liveBusy=false,liveProject='',liveRevision='';
async function pollBusiness(){
 if(navigationCount||liveBusy||!selectedProject||!token||!user?.independent)return;
 const id=selectedProject,stamp=generation;
 liveBusy=true;
 try{
  const {rev}=await api('revision');
  if(id!==selectedProject)return;
  if(liveProject!==id){liveProject=id;liveRevision=rev;return}
  if(navigationCount||stamp!==generation||liveRevision===rev)return;
  if(dialog.open||document.activeElement?.matches('input,textarea,select,[contenteditable]')||$('main form:focus-within')||$('main [data-cut]')?.value||$('main input[type=checkbox]:checked')){
    if(!$('[data-live-notice]'))$('.pageHead')?.insertAdjacentHTML('beforeend','<button data-live-notice data-action="nav" data-id="'+esc(current)+'">数据已更新，点击刷新</button>');
    return
  }
  const view=current;
  if(!['home','files','claims','checks','tasks','trace','procedure','valuation','opinion','review','disposal'].includes(view))return;
  const y=window.scrollY;
  const open=[...document.querySelectorAll('main details[open] summary')].map(x=>x.textContent);
  await nav(view);
  if(selectedProject===id&&view===current){
    liveRevision=rev;
    for(const el of document.querySelectorAll('main details summary'))if(open.includes(el.textContent))el.parentElement.open=true;
    window.scrollTo(0,y)
  }
 }catch(e){if(user&&selectedProject===id)say('自动刷新暂不可用，将重试')}
 finally{liveBusy=false}
}
setInterval(pollBusiness,4500);
