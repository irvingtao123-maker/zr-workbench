function modal(title,action,html,id='',save='保存'){
  dialog.innerHTML='<div class="row dialogTitle"><h2>'+esc(title)+'</h2>'+iconButton('close','关闭','close','link')+'</div><form data-form="'+action+'" data-id="'+esc(id)+'">'+html+'<p class="error" role="alert"></p>'+(save?'<button class="primary">'+save+'</button>':'')+'</form>';
  dialog.scrollTop=0;
  dialog.showModal();
}
const level='<label>权限<select name="level"><option value="reader">内部只读</option><option value="operator">经办人</option><option value="lawyer">复核律师（须核实身份）</option></select></label>';
function newTeamPassword(){
  return pass+input('confirm','再输入一次新密码','password','required maxlength="128" autocomplete="new-password"');
}
function showRecovery(){
  modal('重置团队账号密码','teamRecover','<p>请输入固定登录账号和本人的一次性恢复码。重置后请保存新恢复码。</p>'+
    account+input('recovery','离线恢复码','password','required maxlength="80" autocomplete="off"')+newTeamPassword(),'','重置密码');
}
function clearTeamDialog(){
  dialog.close();dialog.replaceChildren();
}
dialog.addEventListener('close',()=>{
  if(!dialog.open&&dialog.querySelector('form[data-form^="team"]'))dialog.replaceChildren();
});
async function action(b){
  if(b.dataset.action==='ownerInfo')return modal('账号与安全','','<p>该账号兼作本机统一登录的管理身份。改密需同步更新服务凭据，请由部署管理员办理。</p>','','');
  if(['teamCreate','teamRole','teamReset','teamEnable','teamDisable'].includes(b.dataset.action)){
    const op=b.dataset.action,id=b.dataset.id;
    const choose='<label>项目权限<select required name="level"><option value="">请选择权限</option><option value="reader">全卷只读</option><option value="lawyer">项目成员（可编辑和复核）</option></select></label>';
    const title={teamCreate:'新增成员',teamRole:'调整权限',teamReset:'重置密码',teamEnable:'启用成员',teamDisable:'停用成员'}[op];
    const info=op==='teamCreate'?account+input('display','姓名','text','required maxlength="20"')+input('email','邮箱（选填）','email','maxlength="254"')+choose+newTeamPassword():
      op==='teamRole'?choose:op==='teamReset'?newTeamPassword()+'<p>旧密码和恢复码将失效。</p>':
      '<p>'+(op==='teamEnable'?'按原有权限恢复项目访问。':'撤销本项目访问，保留历史记录和其他项目权限。')+'</p>';
    return modal(title+(id?' · '+esc(id):''),op,info,id,'确认');
  }
  if(b.dataset.action==='teamRecover')return showRecovery();
  if(b.dataset.action==='teamSettings')return modal('个人资料','teamDisplay',
    '<p>登录账号　'+esc(user.login)+'（固定）</p>'+input('display','显示名','text','required maxlength="20" value="'+esc(user.display)+'"')+
    '<small>仅修改显示名称，登录账号保持不变。</small>','','保存显示名');
  if(b.dataset.action==='teamPassword')return modal('修改密码','teamPassword',
    '<p>工作台和云盘共用此密码。修改后需重新登录。</p>'+input('old','当前密码','password','required autocomplete="current-password"')+newTeamPassword(),'','修改并退出');
  const {action:a,id}=b.dataset;
  if(['followNode','followLog','followEntry'].includes(a)){
    if(dialog.open)dialog.close();
    filters.set('tasks',a==='followEntry'?{tab:'log',entry:id}:{tab:a==='followLog'?'log':'tasks',node:id});
    await nav('tasks');
    if(current==='tasks'&&a==='followNode')$('#currentWork')?.scrollIntoView();
    return;
  }
  if(['claimRelated','claimEvidence','traceJump','bizFollow','history'].includes(a)&&dialog.open){
    const form=dialog.querySelector('form[data-form=route]');
    if(form?.elements.namedItem('reason')&&[...form.elements].some(el=>el.name&&(el.tagName==='SELECT'?el.selectedIndex>0:el.value))){
      const item=itemById(form.dataset.id);
      claimDrafts.set(item.id,{stamp:item.stamp,fields:[...new FormData(form)]});
    }
  }
  if(a.startsWith('oc'))return cloudAction(a,id,b);
  if(a.startsWith('biz'))return practiceAction(a,id,b);
  if(a.startsWith('gov'))return govAction(a,id);
  if(a.startsWith('center'))return centerAction(a,id);
  if(a==='cloudHistory'){
    const r=items.find(x=>x.fid===id);
    return modal('版本记录','',r.history?.length?table('time 时间|reason 操作|rev 版次|sha 版本校验值',r.history):'<p>当前授权范围内暂无版本记录。</p>','','')
  }
  if(a.startsWith('trace'))return traceAction(a,id);
  if(checkActions.includes(a))return checkAction(a,id,b);
  if(archiveActions.includes(a))return archiveAction(a,id);
  if(a==='loginCloud')return enterCloud();
  if(a==='toggle')return signIn(!setup);
  if(a==='logout')return explicitLogout();
  if(a==='close')return dialog.close();
  if(a==='nav'){
    if(id==='trace'&&b.closest?.('aside'))filters.delete('traceView');
    if(id==='tasks'&&b.closest?.('aside'))filters.delete('tasks');
    // Overview totals cover every line. Side navigation still restores the last working filter.
    if(b.closest?.('.homeSheet')){
      if(id==='checks'){filters.delete('checkIssues');checkFilter='全部';checkSearch=''}
      if(id==='claims')filters.delete('claims');
    }
    return nav(id);
  }
  if(a==='openReview')return openReview(id);
  if(a==='openClaim'){if(dialog.open)dialog.close();return inspectClaim(id)}
  if(a==='taskRange'){
    filters.set('tasks',id==='全部未结'?{}:{range:id});
    await nav('tasks');
    if(current==='tasks')$('#currentWork')?.scrollIntoView();
    return
  }
  if(a==='reviewRange'){filters.set('review',{state:id,source:'procedure'});return nav('review')}
  if(a==='openSchedule'){if(dialog.open)dialog.close();await nav('log');if(current==='log')return practiceAction('bizShow',id);return}
  if(a==='openIssue'){
    await nav('checks');
    if(current!=='checks')return;
    const match=ledger.issues.filter(x=>String(x.id)===id);
    if(match.length===1)return inspect(match[0]);
    if(!filters.get('checkIssues'))$('#checkIssues').click();
    say('该事项已有变化，请在差异清单重新选择。');return;
  }
  if(a==='claimEvidence'){
    dialog.close();govMode='申报';govPage=0;govQ='#'+id;
    await nav('govern');
    if(current==='govern'&&govData.facts.some(x=>x.key==='L'+id))return govAction('govDetail','L'+id);
    return;
  }
  if(a==='prev'||a==='next'){page+=a==='next'?1:-1;list();if(current==='files')$('.fileBar').scrollIntoView({block:'start'});return}
  if(a==='reviewers'){
    const {items}=await api('project-reviewers');
    return modal('当前项目 · 复核授权','',items.length?items.map(x=>'<article>'+esc(displayTerm(x.login))+'　'+button(x.granted?'撤销授权':'授权律师',x.granted?'removeReviewer':'grantReviewer','link',x.login)+'</article>').join(''):'<p>暂无已启用的复核律师，请管理员先登记律师账号。</p>','','')
  }
  if(['grantReviewer','removeReviewer'].includes(a)){
    await api('project-reviewers',{login:id,enabled:a==='grantReviewer'});dialog.close();say('本项目复核权限已更新');return
  }
  if(a==='password')return modal('修改密码并退出','password',input('old','当前密码','password')+pass);
  if(a==='create')return modal('新增内部账号',a,account+level.replace('<select name="level">','<select name="level"><option value="guest">共享访客（仅脱敏稿）</option>')+pass);
  if(a==='role')return modal('调整权限 · '+id,a,level+'<p>保存后该账号需重新登录。</p>',id);
  if(a==='reset')return modal('重置密码 · '+id,a,pass,id);
  if(['enable','disable'].includes(a))return modal(b.textContent+'账号',a,'<p>确认'+b.textContent+' '+esc(displayTerm(id))+'？</p>',id,'确认');
  if(a==='new'||a==='newFromFile')return editWork(null,a==='newFromFile'?id:'');
  if(a==='routeWork'){
    const key=current,stamp=generation;
    const t=(await api('list/tasks?area='+key)).items.find(x=>x.id===id);
    if(stamp!==generation)return;
    if(!t)throw Error('事项已变化，请刷新');
    return editWork(t)
  }
  if(a==='edit'){
    const t=items.find(x=>x.id===id);if(!t)throw Error('任务已变化，请刷新后重试');
    const record=b.closest('[data-origin] tr');
    return editWork(t,record?.querySelector('[data-action=history]')?.dataset.id)
  }
  if(a==='notePage'){
    const box=b.closest('article').querySelector('.sourceRegion');
    if(box.childElementCount){box.hidden=!box.hidden;return}
    const res=await api(id,null,true),blob=await res.blob();
    if(!box.isConnected||!dialog.open)return;
    const img=document.createElement('img'),paper=document.createElement('div');
    img.alt='批注对应的整页原件';img.src=URL.createObjectURL(blob);
    img.onload=img.onerror=()=>URL.revokeObjectURL(img.src);
    img.onclick=()=>img.classList.toggle('zoom');
    paper.className='paper';paper.append(img);box.append(paper);
    return;
  }
  if(a==='noteLink'){
    const form=b.closest('form');
    if([...new FormData(form).values()].some(x=>x.trim()))throw Error('请先保存或清空正在编辑的批注');
    return archiveAction('link',id,{locator:b.closest('article').dataset.locator,source:form.querySelector('b').textContent});
  }
  if(a==='notes'||a==='clauseNote'){
    const stamp=generation,h=await api('files/'+id+'/notes');
    if(stamp!==generation)return;
    const entries=h.notes.map(n=>{
      const page=/^第\s*([1-9]\d*)\s*页(?=$|[，, ·、：:])/.exec(n.locator||'')?.[1];
      const region=h.scope?.[page]?'trace/scope/'+h.scope[page]+'/'+id+'/'+page:
        page&&h.pages?.includes(+page)?'pp/'+id+'/'+page+'/original':'';
      const view=region?button('查看第 '+page+' 页','notePage','link',region):'';
      const link=n.locator&&h.latest&&canEdit()?button('用此定位关联证据','noteLink','link',id):'';
      return '<article data-locator="'+esc(n.locator||'')+'"><small>'+esc(displayTerm(n.author))+' · '+esc(n.time)+
        (n.tags?.length?' · '+esc(n.tags.map(t=>'#'+t).join(' ')):'')+'</small>'+
        (n.locator?'<div>'+esc(n.locator)+view+link+'</div>':'')+
        (n.excerpt?'<blockquote>'+esc(n.excerpt)+'</blockquote>':'')+
        '<div class="noteBody">'+esc(n.body)+'</div>'+(view?'<div class="sourceRegion"></div>':'')+'</article>';
    }).join('');
    const fields=canSubmitCase()?'<label>追加批注<textarea required rows="3" name="body" maxlength="2000"></textarea></label>'+
      '<details class="noteDetails"'+(a==='clauseNote'?' open':'')+'><summary>定位、摘录和标签</summary>'+
      input('locator','原件位置','text','maxlength="160" placeholder="第 3 页、合同条款或单元格"')+
      '<label>原文摘录<textarea rows="2" name="excerpt" maxlength="800"></textarea></label>'+
      input('tags','内部标签','text','maxlength="240" placeholder="用逗号分隔，最多 8 个"')+
      '<small>批注仅供内部核对，引用原件需另行登记证据。</small></details>':'';
    modal('内部批注','notes','<p><b>'+esc(h.title)+'</b> · 第 '+h.edition+' 版'+(h.latest?'':' · 历史版本')+(canReadFile()?button('本版原件','download','link',id):'')+'</p>'+
      (entries||'<p>暂无批注</p>')+fields,id,canSubmitCase()?'追加':'');
    if(a==='clauseNote'&&canSubmitCase()){
      if(!h.latest){say('此版本已有新版，请核对现版。');return}
      const form=dialog.querySelector('form');
      form.elements.locator.value=b.dataset.locator;
      form.elements.excerpt.value=b.dataset.quote||'';
    }
    return;
  }
  if(a==='download'){
    const item=items.find(r=>r.file===id);
    if(item?.large&&window.showSaveFilePicker){
      try{
        const handle=await showSaveFilePicker({suggestedName:item.title});
        const response=await api('files/'+id,null,true);
        await response.body.pipeTo(await handle.createWritable());
        return say('原件已保存');
      }catch(e){if(e.name==='AbortError')return;throw Error('保存失败，请核对磁盘空间和文件权限')}
    }
    const res=await api('files/'+id,null,true), link=document.createElement('a');
    link.href=URL.createObjectURL(await res.blob());
    const cd=res.headers.get('Content-Disposition')||'';
    const encoded=cd.split("UTF-8''")[1];
    link.download=encoded?decodeURIComponent(encoded):(cd.match(/filename="?([^";]+)/i)?.[1]||'原件');
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  }
}
async function submit(f){
  const {form:a,id,rev}=f.dataset,d=Object.fromEntries(new FormData(f));
  if(['teamCreate','teamRole','teamReset','teamEnable','teamDisable'].includes(a)){
    const result=await api('admin/member',{...d,login:id||d.login,action:a.slice(4).toLowerCase()});
    clearTeamDialog();
    if(result.recovery)modal('保存一次性恢复码','teamReceipt','<p>请单独安全交给本人。关闭后无法再查看。</p><code class="personCode">'+esc(result.recovery)+'</code>'+button('已保存','close'),'','');
    else say(result.pending?'正在同步权限，请稍后刷新':'已暂停项目访问');
    return nav('accounts');
  }
  if(a==='teamDisplay'){
    const result=await api('team/display',d);
    user.display=result.display;
    if(user.roster)user.roster[user.login]=user.display;
    mountPerson();
    clearTeamDialog();return;
  }
  if(a==='teamPassword'){
    const confirmed=await api('team/password',d);
    clearTeamDialog();return explicitLogout(confirmed);
  }
  if(a==='teamRecover'){
    const result=await api('team/recover',d);
    sessionStorage.setItem('zr-reauth','1');
    return modal('密码已重置','teamReceipt','<p>旧恢复码已失效。请单独离线保管新恢复码，关闭后无法再次查看。</p>'+
      input('receipt','新恢复码','text','readonly autocomplete="off" value="'+esc(result.recovery)+'"')+
      button('已保存，返回登录','close'),'','');
  }
  if(a==='originDecision'){
    const query=f.dataset.query;
    if(f.dataset.due){
      const v=originSplit(f);
      if(v.left!==0n)throw Error(v.message);
      d.allocations=v.allocations
    }
    await api(query,{...d,number:id,rev:Number(rev),fingerprint:f.dataset.fingerprint});
    dialog.close();await nav(current);say('处理意见已记录');return
  }
  if(a==='createProject'){
    const result=await api('projects',{title:d.title});
    await switchProject(result.id);return;
  }
  if(a==='logFollow'){
    const record=await api('follow-activity',{...d,files:new FormData(f).getAll('files')});
    dialog.close();filters.set('tasks',{node:d.node,tab:'log',entry:record.id});
    await nav('tasks');say('进展已登记');return;
  }
  if(a==='updateProgress'){
    await api('project-progress',{...d,rev:Number(rev)});
    dialog.close();await nav(current);say('项目进度已登记');return;
  }
  if(a==='ocFeedback')return cloudSubmit(f,d);
  if(a.startsWith('biz'))return practiceSubmit(a,id,d,f);
  if(a==='govSave'){
    await api('govern/'+id,{...d,rev:Number(rev),stamp:f.dataset.stamp});
    dialog.close();await nav('govern');say('核对意见已记录');return
  }
  if(a==='centerSave'||a==='centerCategory'){
    if(a==='centerSave')await api('center/'+id,{...d,rev:Number(rev)});
    else await api('files/'+id+'/category',{...d,revision:Number(rev)});
    dialog.close();await nav('center');say('已记录');return
  }
  if(a.startsWith('trace'))return traceSave(a,id,d);
  if(checkActions.includes(a))return checkSave(a,id,d,f);
  if(archiveActions.includes(a))return archiveSave(f,a,id,d);
  if(a==='login'){
    const stamp=++authEpoch;
    const result=await api(setup?'setup':adminEntry?'admin/login':'login',d);
    if(stamp!==authEpoch)return;
    token=result.token;last=Date.now();
    try{await nav('home')}catch(e){releaseSession();signIn();throw e}return;
  }
  if(a==='password'){await api('password',d);signIn();say('密码已修改，请重新登录');return}
  if(a==='new'||a==='edit'){
    if(!d.node)delete d.node;
    await api('tasks',a==='new'?d:{...d,id,rev:Number(rev),minutes:d.minutes===''?null:Number(d.minutes)});
    if(a==='new')filters.set('tasks',{node:d.node||f.dataset.node||''});
    if(current!=='tasks'){dialog.close();await nav(a==='edit'&&['checks','review','trace'].includes(current)?current:'tasks');say('已保存');return}
  }
  else if(a==='notes')await api('files/'+id+'/notes',d);
  else await api('accounts',{...d,login:id||d.login,action:a});
  dialog.close();dialog.innerHTML='';await nav(current);say('已保存');
}
async function busy(b,fn){
  b.disabled=true;try{await fn()}catch(e){if(b.isConnected||e.message!=='会话已变化')say(e.message)}finally{b.disabled=false}
}
document.addEventListener('click',e=>{const b=e.target.closest('[data-action]');if(b)busy(b,()=>action(b))});
document.addEventListener('submit',e=>{e.preventDefault();const save=e.target.querySelector('button.primary');if(save&&!save.disabled)busy(save,()=>submit(e.target))});
window.addEventListener('pagehide',()=>{releaseSession();resetView();app.replaceChildren()});
window.addEventListener('pageshow',e=>{if(e.persisted)signIn()});
let last=Date.now();
for(const event of ['pointerdown','keydown'])document.addEventListener(event,()=>{last=Date.now()});
setInterval(()=>{if(token&&Date.now()-last>=1800000){releaseSession();signIn();say("会话已超时，请重新登录")}},10000);
