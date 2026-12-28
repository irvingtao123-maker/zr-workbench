let cloudTimer;
function cloudView(h){
 refreshDrive(h.drive);
 clearTimeout(cloudTimer);
 const state=generation;
 cloudTimer=setTimeout(async function renewCloud(){
   if(!user||current!=='cloud'||generation!==state)return;
   if(dialog.open||$('#search')?.value||page>0||$('#ocFind')?.value||$('#ocStatus')?.value){
     try{
       const latest=await api('cloud');
       if(!user||current!=='cloud'||generation!==state)return;
       const key=x=>JSON.stringify([x.fid,x.rev,x.sha,x.path]);
       const doc=dialog.open&&dialog.querySelector('.cloudDoc');
       const job=doc&&latest.input.find(x=>x.id===doc.dataset.uid);
       const editing=doc&&dialog.querySelector('form[data-form="ocFeedback"]');
       const next=new Set(latest.items.map(key));
       const intact=items.every(x=>next.has(key(x)));
       // Keep an in-memory draft when other people upload. A retired job, removal,
       // lost edit permission or failed authorization must discard the old view.
       if(intact&&(!doc||job)&&(!editing||job.editable)&&(editing||items.length===next.size)){
          if(!dialog.open){
            const active=document.activeElement;
            const focused=active?.id;
            const position=active?.selectionStart;
            cloudView(latest);
            if(['search','ocFind','ocStatus'].includes(focused)){
              const target=document.getElementById(focused);
              target?.focus({preventScroll:true});
              if(target&&position!=null)target.setSelectionRange(position,position);
            }
            return;
          }
          cloudTimer=setTimeout(renewCloud,30000);
          return;
       }
     }catch(e){if(!user||current!=='cloud'||generation!==state)return}
   }
   items=[];dialog.close();dialog.innerHTML='';
   $('main').textContent='正在重新核对授权…';
   try{await nav('cloud')}catch(e){say('请重新登录或刷新授权')}
 },30000);
 const last=h.scans[0], ok=last?.recent&&last.outcome==='完成';
 const metrics=h.scans.map(s=>({...s,...s.stats}));
 const tasks=new Map((h.input||[]).map(j=>[j.fid,j]));
 items=h.items.map(x=>({...x,job:tasks.get(x.fid)?.id,match:x.linked?'路径与内容一致':tasks.get(x.fid)?.state||'待核对'}));
 $('main').innerHTML=pageHead('cloud',button('刷新','nav','','cloud'))+
 '<p class="muted">每次扫描结束约 60 秒后复查。刷新仅查看已提交结果。</p>'+cloudQueue(h.input||[])+
 (user.level==='admin'?'<details class="card compact"><summary>'+(ok?'最近扫描完成':'暂停或结果已过期')+' · '+esc(last?.time||'待同步')+'</summary>'+ 
 table('time 扫描时间|outcome 状态|total 云端文件|linked 对应原卷|unmatched 待核对|hashed 读取内容|changed 变更|members 有效成员|epoch 授权代次',metrics)+
 '<small>仅统计托管目录。新增材料分开核验，不自动计入申报。</small></details>':'')+
 '<section class="card"><h2>获准查看的云盘文件</h2>'+(items.length?'<input type="search" id="search" aria-label="搜索云盘" placeholder="搜索文件名、路径或核对结果"><div id="results"></div>':'<p>暂无可见记录。请核对身份绑定、源端权限及同步状态。</p>')+'</section>';
 bindCloudQueue(h.input||[]);
 if(items.length){
   const last=filters.get('cloud');
   $('#search').value=last?.q||'';page=last?.page||0;
   $('#search').oninput=()=>{page=0;list()};list()
 }
}

