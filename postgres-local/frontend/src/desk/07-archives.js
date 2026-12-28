const archiveActions=['retryMinutes','retrySync','history','upload','category','link','preview','readShare','revoke'];
const fileApi=(id,path)=>'files/'+id+'/'+path;
const deliveryRetries=new Set();
// The login is shared across projects. Only the selected project determines
// where an upload goes. Cloud login alone is not a project binding.
function deliveryAccess(){
  return !!user&&!user.independent&&canEdit()&&(user.level==='admin'||projectBound());
}
function deliveryLabel(state){
  if(!state||state==='包内原件')return state||'';
  if(user.independent||state==='本地保存')return '本地保存';
  return ({'同名冲突':'云盘同名冲突，未覆盖，请核对原路径','需处理':'云盘同步失败，需核对授权和目录',
    '重试中':'云盘自动重试中','待同步':'已保存，等待云盘同步','已同步':'云盘已同步'})[state]||'同步状态待核';
}
function retryableDelivery(r){
  return deliveryAccess()&&!!r?.file&&['同名冲突','需处理','重试中'].includes(r.sync);
}
function deliveryDetails(id){
  if(current!=='files'||user.independent||!canReadFile())return '';
  const paths=items.find(r=>r.file===id)?.sources?.filter(x=>x.source&&x.sync)||[];
  if(!paths.length)return '';
  return '<details><summary>同步记录 · '+paths.length+' 个来源</summary>'+
    paths.map(x=>'<p>'+esc(x.source)+' · '+esc(deliveryLabel(x.sync))+'</p>').join('')+
    '<small>同名文件不会覆盖。清理路径冲突后，请由原上传人或管理员重试。重试会处理这份案卷中有权限的全部失败来源。</small></details>';
}
async function retryDelivery(id){
  const project=selectedProject,epoch=authEpoch,stamp=generation,key=JSON.stringify([epoch,project,id]);
  const same=()=>epoch===authEpoch&&project===selectedProject&&current==='files';
  const row=items.find(r=>r.file===id);
  if(!same()||!retryableDelivery(row))throw Error('当前项目没有可重试的同步记录，请刷新目录');
  if(deliveryRetries.has(key))return;
  deliveryRetries.add(key);
  try{
    const receipt=await api(fileApi(id,'retry-sync'),{});
    if(!same()||stamp!==generation)return;
    if(receipt?.ok!==true)throw Error('未收到同步回执，请刷新目录核对');
    await nav('files');
    if(!same())return;
    const result=items.find(r=>r.file===id);
    say(result?.sync==='已同步'?'云盘已同步':result?.sync==='同名冲突'?'云盘已有同名文件，请核对原路径后重试':'已安排重试，请在文件名下查看同步结果');
  }catch(e){
    if(!same())return;
    if(e.message==='该文件当前无需重试')throw Error('同步状态已变更或当前用户无权重试，请刷新目录或联系原上传人');
    throw e;
  }finally{deliveryRetries.delete(key)}
}
function analysisNotice(){
  const location=user.independent?'本项目仅在本机保存文件。':projectBound()?'仅同步到当前项目绑定的云盘目录。':'云盘绑定或授权待核，请以文件同步状态为准。';
  return '<p class="muted">'+location+'请只上传已脱敏的材料。会议纪要、沟通记录、律师反馈的正文可能自动发送给 DeepSeek 分析，日期请写在文件名或正文开头。资料保存成功不代表已建档，识别异常请查看文件状态。</p><label class="localPolicy"><input type="checkbox" name="skipMinutes" value="1"> 本次上传的跟进材料仅在本机解析，不发送正文给大模型</label>'
}
async function archiveAction(a,id,origin){
  if(a==='retryMinutes'){
    const here=current,stamp=generation;
    await api('minutes/retry',{file:id});
    if(generation===stamp){if(dialog.open)dialog.close();await nav(here);say('已安排重新分析，完成后自动更新跟进记录')}
    return;
  }
  if(a==='retrySync')return retryDelivery(id);
  if(a==='upload'){
    if(!id)return openBulk();
    modal(id?'上传新版本':'上传案卷',a,analysisNotice()+'<p class="muted">单件上限 10 GiB。支持 PDF、Word、Excel、PPTX、图片、ZIP、HTML、UTF-8 文本。识别后自动归档，依据不足时可在待归档中确认。</p><label>选择本机文件<input type="file" name="file" required accept=".pdf,.doc,.docx,.xlsx,.xls,.pptx,.jpg,.jpeg,.png,.zip,.html,.htm,.txt"></label>'+(id?'<p>保留原版本、原批注及原引证。新版本需重新核对。</p>':''),id,'上传并分类');return;
  }
  if(a==='history'||a==='category'){
    const stamp=generation;
    const [h,related]=await Promise.all([api(fileApi(id,'history')),
      canReadFile()&&(a==='history'||current!=='files')?api(fileApi(id,'related')):null]);
    if(stamp!==generation)return;
    const r=h.versions.find(v=>v.file===id),base=r.classification||{};
    const derived=related?.analysis?.archive??(a==='category'&&current==='files'&&items.find(x=>x.file===id)?.followCategory);
    const c=derived&&!h.changes.length&&!base.code&&base.status==='unclassified'?derived:base;
    const candidates=(c.candidates||[]).map(k=>h.names[k]).join('、');
    const info='<p><b>'+esc(r.filename)+'</b> · 第 '+r.edition+' 版</p><details><summary>查看文件校验值</summary><small>'+esc(r.sha256)+'</small></details><article>'+esc(displayTerm(c.reason))+'<small>'+(c.status==='classified'?'归档目录　':'候选目录　')+esc(c.status==='classified'?h.names[c.code]||candidates:candidates||'暂无')+'</small>'+esc(c.excerpt||'')+'</article>';
    if(a==='category'){
      modal('确认归档目录',a,info+'<input type="hidden" name="revision" value="'+h.changes.length+'"><label>归档目录<select name="code" required><option value="">请选择</option>'+Object.entries(h.names).sort().map(([k,n])=>'<option value="'+esc(k)+'" '+(k===(h.changes[0]?.code||c.code)?'selected':'')+'>'+esc(k+'　'+n)+'</option>').join('')+'</select></label>',id,'确认归档');return;
    }
    const latest=h.versions[0].file===id;
    const controls=latest?(
      (canReadFile()?button('核对本版文字与金额','centerFile','link',id):'')+
      (canEdit()?button(h.changes.length||c.status==='classified'?'调整目录':'确认目录','category','',id)+button('关联证据','link','',id)+
       button('建立跟进任务','newFromFile','link',id):'')+
      (canSubmitCase()?button('上传新版本','upload','',id):'')+
      ((user.level==='admin'||user.teamOwner)?button('脱敏预览','preview','primary',id):'')):
      '<p class="note">正在查阅历史版本。旧版引证和批注保留在原版，请核对现版后再操作。'+button('查看现版','history','link',h.versions[0].file)+'</p>';
    const refs=[...(related?.tasks||[]).map(t=>button(t.title,'bizTask','link',t.id)+(t.cited?' · 原始引证':'')+' · '+esc(followStatus(t))),
       ...(related?.progress||[]).map(t=>button(t.title,'followEntry','link',t.id)+' · 跟进记录 · '+esc(t.kind)+' · '+esc(t.day)),
       ...(related?.actions||[]).map(t=>button(t.title,'openSchedule','link',t.id)+' · '+esc(t.kind)+' · '+esc(t.state)+' · '+esc(t.locator)),
       ...(related?.materials||[]).map(t=>button(t.title,'openSchedule','link',t.id)+' · 事项'+esc(t.state)+' · 辅助材料 · '+esc(t.purpose)+' · '+esc(t.locator)+(t.newer?' · 已换版待核':''))];
    const check=related?.analysis;
    const analysis=check?'<p data-follow-revision="'+esc(check.revision)+'">'+esc(check.label)+
      (check.retry&&canEdit()?button(check.local?'仅在本机重新分析':'用 DeepSeek 重新分析','retryMinutes','link',id):'')+'</p>':'';
    const follow=(analysis||refs.length)?'<h3>本版关联的跟进与办理</h3>'+analysis+refs.map(s=>'<article>'+s+'</article>').join(''):'';
    const reference=l=>{
      const seq=archiveClaimSeq(l.target);
      return seq?button('核对第 '+seq+' 笔','openClaim','link',seq):'';
    };
    modal('版本与归档','',info+deliveryDetails(id)+'<div class="row">'+controls+'</div><h3>版本记录</h3>'+h.versions.map(v=>'<article>第 '+v.edition+' 版　'+esc(v.filename)+'<small>'+esc(v.created)+' · '+v.citations+' 条引证</small>'+(id===v.file?'当前查看':button('查看该版','history','link',v.file))+button('批注','notes','link',v.file)+(items?.some(r=>r.file===v.file&&r.canDownload===false)?'<small>原件待核验</small>':canDownloadOriginal()?button('下载','download','link',v.file):'')+'</article>').join('')+
      '<h3>本版人工归档记录</h3>'+h.changes.map(x=>'<article>'+esc(h.names[x.code])+' · '+esc(displayTerm(x.author))+' · '+esc(x.at)+'</article>').join('')+
      follow+((!follow||h.links.length)?'<h3>本版证据关联</h3>'+table('target 事项|locator 定位|purpose 用途',h.links,canReadFile()&&h.links.some(l=>archiveClaimSeq(l.target))?reference:null):''),id,'');return;
  }
  if(a==='link'){
    const form=dialog.querySelector('form'),version=generation;
    const h=await api('targets');
    if(!form?.isConnected||!dialog.open||version!==generation)return;
    const source=origin?.source||(form.dataset.id===id?form.querySelector('p b')?.textContent:'');
    modal('关联本版证据',a,(source?'<p>'+esc(source)+'</p>':'')+
      '<label>筛选业务记录<input id="archiveTarget" type="search" placeholder="输入 #23、合同号、任务或付款用途"></label>'+
      '<label>业务记录<select name="target" required>'+archiveTargetOptions(h.items,'')+'</select></label>'+
      input('locator','定位 · 页码、段落或单元格','text','required maxlength="160"')+
      '<label>凭证类别<select name="proofKind"><option value="">其他</option>'+['合同','付款','份额','费用','受让'].map(x=>'<option>'+x+'</option>').join('')+'</select></label>'+
      input('purpose','证明事项','text','required maxlength="240"')+'<small>按当前版本登记，换版后保留原引证。</small>',id,'登记引证');
    $('#archiveTarget').oninput=e=>{
      dialog.querySelector('[name=target]').innerHTML=archiveTargetOptions(h.items,e.target.value);
    };
    if(origin){
      dialog.querySelector('[name=locator]').value=origin.locator;
      if(origin.seq){
        $('#archiveTarget').value='#'+origin.seq;
        $('#archiveTarget').dispatchEvent(new Event('input'));
      }
    }
    dialog.querySelector('[name=proofKind]').onchange=e=>{
      const field=dialog.querySelector('[name=purpose]');
      field.maxLength=240-(e.target.value?e.target.value.length+2:0);
    };
    return;
  }
  if(a==='preview'){
    const h=await api(fileApi(id,'preview'));
    const extra=h.guests.length?'<label>接收访客<select name="guest" required><option value="">请选择账号</option>'+h.guests.map(x=>'<option>'+esc(x.login)+'</option>').join('')+'</select></label><label>有效期<select name="days"><option value="1">1 天</option><option value="7">7 天</option><option value="30">30 天</option></select></label><label><input type="checkbox" name="confirmed" required>我已逐段核对内容和接收人，并确认有权共享</label>':'<p>请在账号与权限中创建并启用共享访客。</p>';
    modal('脱敏文字副本',a,'<p class="note">仅分享下方文字，不含附件。自动遮盖可能遗漏姓名、地址和交易信息，请逐段删改。'+esc(displayTerm(h.warnings.join(' ')))+'</p><label>待共享文字<textarea rows="11" name="text" required maxlength="80000">'+esc(h.text)+'</textarea></label>'+extra,id,h.guests.length?'送交律师审稿':'');return;
  }
  if(a==='readShare'){
    const h=await api('shares/'+id);
    modal('脱敏文字副本','', '<article>'+esc(h.text)+'</article>',id,'');
    if(user.level==='guest'){
      const timer=setInterval(async()=>{
        try{
          const fresh=await api('shares');
          if(!fresh.items.some(x=>x.id===id)){dialog.close();await nav('shares');say('副本已失效')}
        }catch{dialog.close()}
      },15000);
      dialog.addEventListener('close',()=>{clearInterval(timer);dialog.innerHTML=''},{once:true});
    }
    return;
  }
  if(a==='revoke')modal('撤销访问',a,'<p>撤销后访客不能再次打开此副本。</p>',id,'确认撤销');
}
async function archiveSave(f,a,id,d){
  const epoch=authEpoch,scope=selectedProject;
  if(a==='upload'){
    if(!d.file.size||d.file.size>10*1024**3)throw Error('请选择不超过 10 GiB 的非空文件');
    const localOnly=!!f.querySelector('[name=skipMinutes]')?.checked;
    const data=new FormData(f);data.delete('skipMinutes');if(id){data.append('prior',id);data.append('relative',d.file.name)}
    const h=d.file.size>16*1024**2?await transferCase(d.file,d.file.name,id,(label,n)=>{f.querySelector('.error').textContent=label+' '+Math.floor(n/d.file.size*100)+'%'},()=>false,localOnly):await api('upload',data,false,localOnly);
    if(scope!==selectedProject||epoch!==authEpoch)return;
    id=h.file;trackImport(id);
  }
  if(a==='category')await api(fileApi(id,'category'),{...d,revision:Number(d.revision)});
  if(a==='link'){
    if(!d.locator.trim()||!d.purpose.trim())throw Error('请填写原件位置和证明事项');
    const purpose=(d.proofKind?'【'+d.proofKind+'】':'')+d.purpose.trim();
    if(purpose.length>240)throw Error('类别和证明事项合计最多 240 个字');
    await api(fileApi(id,'link'),{...d,locator:d.locator.trim(),purpose,rev:Number(f.elements.target.selectedOptions[0].dataset.rev)});
  }
  if(a==='preview')await api(fileApi(id,'share'),{...d,days:Number(d.days),confirmed:d.confirmed==='on'});
  if(a==='revoke')await api('shares/'+id+'/revoke',{});
  if(scope!==selectedProject||epoch!==authEpoch)return;
  dialog.close();dialog.innerHTML='';
  if(a==='preview'){await nav('board');say('已送审。请在交付材料中查看审批进度。');return}
  if(a==='revoke'){await nav('shares');say('已撤销');return}
  if(a==='upload'&&current==='files')filters.delete('files');
  await nav(current);
  if(scope!==selectedProject||epoch!==authEpoch)return;
  if(a==='category'&&current==='files'&&filters.get('files')?.path?.[0]==='待归档'){say('归档目录已更新');return}
  await archiveAction('history',id);
}


// Read all chunks. Chromium can return as few as 100 entries per read.
async function readDropped(entry,add,prefix=''){
  if(skipUpload(entry.name))return;
  if(entry.isFile){
    const file=await new Promise((ok,fail)=>entry.file(ok,fail));
    add(file,prefix+file.name);
    return;
  }
  const reader=entry.createReader();
  while(true){
    const entries=await new Promise((ok,fail)=>reader.readEntries(ok,fail));
    if(!entries.length)break;
    for(const child of entries)await readDropped(child,add,prefix+entry.name+'/');
  }
}
function skipUpload(name){return /^(\.|~\$|__MACOSX$|Thumbs\.db$|desktop\.ini$)/i.test(name)}
function openBulk(){
  if(user.level==='operator'&&!user.cloud&&!user.independent){say('请使用项目云盘账号上传');return}
  const session=authEpoch,scope=selectedProject;
  dialog.innerHTML='<section class="importBox"><div class="row dialogTitle"><h2>上传案卷</h2><button class="link" id="finishImport">'+uiIcon('close',15)+'关闭</button></div>'+
    '<div id="dropCase"><strong>把文件或文件夹拖到这里</strong><div class="importButtons"><button id="pickFiles">'+uiIcon('file-text')+'选择文件</button><button id="pickFolder">'+uiIcon('folder-closed')+'选择文件夹</button></div>'+
    '<input type="file" hidden multiple id="manyFiles"><input type="file" hidden webkitdirectory multiple id="manyFolders">'+
    '<small>可多次添加，保留原目录。相同内容只处理一次，同名冲突不覆盖。</small></div>'+
    '<p class="muted">单件上限 10 GiB，单批 50 GiB，受剩余空间限制。支持 PDF、Office 文档、图片、ZIP、HTML 和文本。ZIP 自动展开。大于 50 MiB 的 Office 文档、图片仅保存，建议转为 PDF。大文件中断后 7 天内重选原件可续传。</p>'+
    analysisNotice()+
    '<div id="caseSummary" role="status"></div><progress hidden id="caseProgress"></progress><details hidden id="caseDetails"><summary></summary><div></div></details>'+
    '<p class="error" role="alert"></p><div class="importButtons"><button class="link" id="clearCase" hidden>清空选择</button><button class="primary" id="startImport" disabled>开始上传</button></div></section>';
  const box=$('.importBox'),policy=box.querySelector('[name=skipMinutes]'),zone=$('#dropCase'),start=$('#startImport'),finish=$('#finishImport'),clear=$('#clearCase');
  const summary=$('#caseSummary'),details=$('#caseDetails'),bar=$('#caseProgress');
  const pending=[],errors=[],roots=new Set(),counts={'已收录新件':0,'合并来源':0,'已收录':0};
  let running=false,stop=false,done=0,total=0,bytes=0,skipped=0,reading=false;
  const active=()=>box.isConnected&&session===authEpoch&&scope===selectedProject&&dialog.open;
  function add(file,path){
    if(path.split('/').some(skipUpload)){skipped++;return}
    roots.add(path.includes('/')?path.split('/')[0]:'散件');
    bytes+=file.size;total++;
    pending.push({file,path});
  }
  function render(){
    finish.disabled=reading||running;policy.disabled=running||done>0;
    for(const b of zone.querySelectorAll('button,input'))b.disabled=reading||running;
    clear.hidden=reading||running||done>0||!total;
    start.disabled=reading||(!running&&!pending.length&&!errors.length)||stop;
    start.textContent=running?(stop?'正在停止':'暂停上传'):pending.length?(done?'继续上传':'开始上传'):errors.length?'重试失败项':'开始上传';
    finish.textContent=done?'完成并查看':'关闭';
    bar.hidden=!done&&!running;bar.max=total||1;bar.value=done;
    summary.textContent=reading?'正在读取目录…':done||running?
      '已处理 '+done+' / '+total+' 份　新增 '+counts['已收录新件']+'　合并来源 '+counts['合并来源']+'　已收录 '+counts['已收录']+'　失败 '+errors.length:
      (total?'已选 '+total+' 份 · '+(bytes/1048576).toFixed(1)+' MiB　'+[...roots].slice(0,3).join('、')+(roots.size>3?' 等':''):'');
    if(skipped)summary.textContent+='　已忽略 '+skipped+' 个系统项';
    if(done===total&&done&&!running&&done>errors.length)summary.textContent+=user.independent?'。文件保存在本项目，归档进度请看项目资料。':'。收录成功后请在项目资料核对云盘同步和归档结果。';
    if(!running){
      details.hidden=!errors.length;
      details.querySelector('summary').textContent=errors.length+' 份未上传，查看原因';
      details.querySelector('div').innerHTML=errors.map(e=>'<p>'+esc(e.path)+' · '+esc(e.reason)+'</p>').join('');
    }
  }
  async function collect(read){
    if(running||reading)return;
    reading=true;render();
    try{await read()}catch{if(active())say('有目录无法读取，请检查权限后重新选择。')}
    finally{reading=false;render()}
  }
  for(const [trigger,input] of [['pickFiles','manyFiles'],['pickFolder','manyFolders']]){
    const control=$('#'+input);
    $('#'+trigger).onclick=()=>control.click();
    control.onchange=()=>collect(()=>{
      for(const f of control.files)add(f,f.webkitRelativePath||f.name);
      control.value='';
    });
  }
  box.ondragover=e=>{e.preventDefault();zone.classList.add('over')};
  box.ondragleave=()=>zone.classList.remove('over');
  box.ondrop=e=>{
    e.preventDefault();zone.classList.remove('over');
    const entries=[...e.dataTransfer.items].filter(x=>x.kind==='file').map(x=>({entry:x.webkitGetAsEntry?.(),file:x.getAsFile()}));
    collect(async()=>{
      for(const {entry,file} of entries){
        if(entry)await readDropped(entry,add);
        else if(file)add(file,file.webkitRelativePath||file.name);
        else throw Error();
      }
    });
  };
  clear.onclick=()=>{pending.length=0;roots.clear();total=bytes=skipped=0;render()};
  start.onclick=async()=>{
    if(running){stop=true;render();return}
    if(bytes>50*1024**3){say('本批超过 50 GiB，请清空后分批添加');return}
    if(!pending.length){done-=errors.length;for(const item of errors)pending.push(item);errors.length=0}
    const localOnly=policy.checked;
    running=true;details.hidden=true;render();
    while(active()&&pending.length&&!stop){
      const item=pending.shift(),form=new FormData();
      form.append('file',item.file,item.file.name);form.append('relative',item.path);
      try{
        if(!item.file.size)throw Error('文件为空');
        const report=(label,n)=>{
          summary.textContent=label+' '+(done+1)+' / '+total+' · '+item.file.name+' · '+Math.floor(n/item.file.size*100)+'%';
          bar.value=done+n/item.file.size;
        };
        const result=item.file.size>16*1024**2?await transferCase(item.file,item.path,'',report,()=>stop,localOnly):await api('upload',form,false,localOnly);
        if(!active())return;
        if(!(result.status in counts))throw Error('未收到上传回执，请核对后重试');
        counts[result.status]++;
        if(result.status==='已收录新件')trackImport(result.file);
      }catch(e){
        if(stop&&e.message==='暂停'){pending.unshift(item);break}
        errors.push({...item,reason:e.message||'上传中断，请重试'})
      }
      done++;render();
    }
    running=stop=false;render();
  };
  finish.onclick=()=>dialog.close();
  const onCancel=e=>{if(running||reading)e.preventDefault()};
  dialog.addEventListener('cancel',onCancel);
  dialog.addEventListener('close',()=>{
    dialog.removeEventListener('cancel',onCancel);box.remove();
    if(done&&session===authEpoch&&scope===selectedProject&&current==='files'){filters.delete('files');nav('files').catch(e=>say(e.message))}
  },{once:true});
  dialog.scrollTop=0;
  dialog.showModal();
}


// Stable chunk hashes make a changed local file a new transfer, even if its name and size match.
async function transferCase(file,path,prior='',notify=()=>{},paused=()=>false,localOnly=false){
  const chunk=16*1024**2,hashes=[],epoch=authEpoch,scope=selectedProject,container=dialog.firstElementChild;
  if(!file.size||file.size>10*1024**3)throw Error('文件为空或超过 10 GiB');
  const check=()=>{if(epoch!==authEpoch||scope!==selectedProject||!dialog.open||container!==dialog.firstElementChild)throw Error('会话已结束');if(paused())throw Error('暂停')};
  if(!crypto.subtle)throw Error('请使用受信任的安全连接上传大文件');
  const part=i=>file.slice(i*chunk,(i+1)*chunk);
  for(let i=0;i*chunk<file.size;i++){
    check();notify('校验',i*chunk);
    const hash=await crypto.subtle.digest('SHA-256',await part(i).arrayBuffer());
    hashes.push([...new Uint8Array(hash)].map(n=>n.toString(16).padStart(2,'0')).join(''));
  }
  check();
  const info=await api('transfers',{size:file.size,path,hashes,prior});
  check();
  if(info.receipt)return info.receipt;
  const url='transfers/'+info.token,done=new Set(info.done);
  let sent=info.done.reduce((n,i)=>n+part(i).size,0),cursor=0,failed;
  async function worker(){
    try{
      while(cursor<hashes.length&&!failed){
        const i=cursor++;
        if(done.has(i))continue;
        const piece=part(i);
        for(let tries=0;;tries++){
          check();notify('上传',sent);
          try{
            const response=await fetch(deskPrefix+'/api/'+url+'/'+i,{method:'POST',headers:{
              ...projectHeaders(),Authorization:'Bearer '+token,'Content-Type':'application/octet-stream'},body:piece,cache:'no-store'});
            check();
            if(response.ok)break;
            if(response.status===401)signIn();
            const msg=(await response.json().catch(()=>({}))).error||'分片未能上传';
            throw Object.assign(Error(msg),{reject:response.status<500||response.status===507});
          }catch(e){
            check();
            if(e.reject||tries>=3)throw e;
            notify('网络重试',sent);await new Promise(ok=>setTimeout(ok,800*2**tries));
          }
        }
        sent+=piece.size;notify('上传',sent);
      }
    }catch(e){failed=e}
  }
  await Promise.all([worker(),worker()]);
  if(failed)throw failed;
  check();notify('合并校验',file.size);
  return api(url+'/finish',{},false,localOnly);
}

// Only the tab which uploaded these versions polls. Never interrupt a form or a search.
let uploadWatch=null;
function trackImport(file){
  if(!catalog||!file)return;
  if(uploadWatch?.epoch===authEpoch&&uploadWatch.scope===selectedProject){uploadWatch.ids.add(file);return}
  const watch=uploadWatch={epoch:authEpoch,scope:selectedProject,ids:new Set([file])};
  const same=()=>watch===uploadWatch&&watch.epoch===authEpoch&&watch.scope===selectedProject&&!!token;
  async function poll(){
    if(!same())return;
    try{
      if(navigationCount||liveBusy||document.hidden||holdLiveView())return;
      const stamp=generation;
      const result=await api('intake');
      if(!same()||navigationCount||liveBusy||stamp!==generation||holdLiveView())return;
      let ready=0;
      for(const r of result.items){
        if(!watch.ids.has(r.file))continue;
        if(r.steps?.['关联']?.state==='完成'||r.steps?.['解析']?.state==='需处理'||r.steps?.['关联']?.state==='按包内文件处理'){
          watch.ids.delete(r.file);ready++
        }
      }
      if(ready&&!dialog.open&&!$('#search')?.value&&!document.activeElement?.matches('input,textarea,select')&&['files','home','tasks','claims','trace','checks','review','valuation','disposal','procedure','opinion'].includes(current)){
        const refreshed=await nav(current,false,true);
        if(same()&&refreshed!==false)say('资料处理状态已更新，请核对新记录')
      }
    }catch{}finally{
      if(same()&&watch.ids.size&&Date.now()-watch.started<1800000)setTimeout(poll,5000)
      else if(watch===uploadWatch)uploadWatch=null
    }
  }
  watch.started=Date.now();setTimeout(poll,3000)
}
