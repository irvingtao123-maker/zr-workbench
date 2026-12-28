async function cloudAction(a,id,b){
 const [job,num]=id.split('/'),idx=Number(num||0), path='cloud/input/'+job, offset=40*Math.floor(idx/40);
 const point=b.closest('.cloudPoint'), version=generation;
 if(a==='ocLocalLookup'){
   if(!canReadFile()||current!=='cloud')return;
   const file=items.find(x=>x.fid===id&&x.linked);
   if(!file)throw Error('该文件已变化，请刷新后核对。');
   const name=file.path.split('/').at(-1);
   if(!name)return;
   filters.set('files',{q:name});
   await nav('files');
   if(current==='files')say('已按文件名查找，请核对原件和版次。');
   return;
 }
 if(a==='ocForClaim'){
   const label=b.closest('.cloudForClaim');
   const data=await api('cloud/claim/'+id);
   if(version!==generation||!dialog.open||!b.isConnected)return;
   label.querySelector('.cloudRelated').innerHTML=(data.items.length?data.items.map(x=>'<p>'+esc(x.kind)+'　'+button(x.path+' · 第 '+x.rev+' 版 · 线索 '+(x.idx+1),'ocProposal','link',x.id+'/'+x.idx)+'</p>').join(''):'<p>当前没有可见的新增的云盘金额线索。</p>')+(data.truncated?'<p>只列前 40 条，其余请在云盘资料中查看。</p>':'');
   return;
 }
 if(a==='ocProposal'){
   dialog.close();await nav('cloud');
   if(current==='cloud')return openCloudJob(job,offset,idx);
   return;
 }
 if(a==='ocOpen')return openCloudJob(job);
 if(a==='ocPage')return openCloudJob(job,idx);
 if(a==='ocBack')return openCloudJob(job,offset,idx);
 if(a==='ocRetry'){await api(path+'/retry',{});await nav('cloud');return say('已重新排队')}
 if(a==='ocGovern'){
   if(/^L\d+$/.test(id)){govMode='申报';govQ='#'+id.slice(1);govPage=0}
   dialog.close();await nav('govern');if(current==='govern')return govAction('govDetail',id);return}
 if(a==='ocLocate'){
   const data=await api(path+'?offset='+idx);
   if(!point?.isConnected||version!==generation||!dialog.open)return;
   if(data.items[0]?.page){
     dialog.querySelectorAll('.scanFocus').forEach(el=>el.remove());
     dialog.querySelectorAll('.cloudMedia').forEach(x=>x.innerHTML='');
     point.querySelector('.cloudMedia').innerHTML='<div class="sourceRegion">正在核验云盘原件…</div>';
     return showRegion(path+'/image/'+idx);
   }
   point.querySelector('.cloudQuote').scrollIntoView({block:'center'});
   point.querySelector('.cloudQuote mark').focus();
   return say(data.items[0]?.where+' · 原文金额已高亮，完整内容见现版原件');
 }
 if(a==='ocPeers'){
   const related=await api(path+'/links/'+idx);
   if(!point?.isConnected||version!==generation||!dialog.open)return;
   const entries=related.local.map(r=>button(r.title,'ocGovern','link',r.key)).concat(related.cloud.map(r=>button(r.path,'ocBack','link',r.id+'/'+r.idx)));
   point.querySelector('.cloudRelated').innerHTML=entries.length?
    '<h4>同产品同金额的材料 · 已合并副本</h4>'+entries.join('<br>')+(related.truncated?'<p>每类展示前 20 项</p>':''):'<p>暂未找到可见的同产品同额材料。</p>';
   return;
 }
 if(a==='ocDownload'){
   const response=await api(path+'/source',null,true),blob=await response.blob();
   if(version!==generation||!dialog.open||!b.isConnected)return;
   const url=URL.createObjectURL(blob), link=document.createElement('a');
   link.href=url;link.download=dialog.querySelector('.cloudDoc > h3:first-child').textContent.split('/').at(-1);
   link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);return;
 }
 if(a==='ocEdit'){
   const data=await api(path+'?offset='+idx);
   if(!point?.isConnected||version!==generation||!dialog.open)return;
   if(!data.editable)return say('当前云盘权限只允许查看。');
   const item=data.items[0], last=item?.reviews[0], lawyer=cloudReviewMode(last);
   if(!item||item.idx!==idx||!cloudMayAct(last))return say('处理意见或权限已变化，请刷新结果后核对。');
   const waiting=last?.decision==='待补证';
   const options=lawyer?(waiting?['复核退回']:['复核通过','复核退回']):['建议关联','待补证','建议排除'];
   const suggestions=new Set((item.match?.lines||[]).map(String));
   const choices=[...data.lines].sort((a,b)=>Number(suggestions.has(String(b.seq)))-Number(suggestions.has(String(a.seq))));
   const body='<div class="cloudDoc" data-uid="'+job+'"><p>'+esc(displayTerm(item.where))+'　'+esc(item.before)+'<mark>'+esc(item.raw)+'</mark>'+esc(item.after)+'</p>'+
    (last?'<p>上次意见　'+esc(last.decision)+'　'+esc(last.reason)+'</p>':'')+
    (waiting?'<p class="note">待补证金额须由经办人补齐凭证并重新提出建议，暂不能通过。</p>':'')+
    '<input type="hidden" name="revision" value="'+(last?.revision||0)+'"><label>处理建议<select name="decision" required>'+
    (lawyer?'<option value="">请选择复核意见</option>':'')+options.map(d=>'<option>'+d+'</option>').join('')+'</select></label>'+
    (lawyer?'<input type="hidden" name="seq" value="'+(last?.seq||'')+'"><p>对应申报　'+(last?.seq?'#'+last.seq:'无')+'</p>':
      '<label>申报行<select name="seq" required><option value="">请选择对应申报</option>'+choices.map(l=>'<option value="'+l.seq+'">#'+l.seq+' '+esc(l.label)+(suggestions.has(String(l.seq))?' · 待核线索':'')+'</option>').join('')+'</select></label>')+
    '<label>核验依据<textarea name="reason" required maxlength="500"></textarea></label><p class="note">处理意见只适用于这个版本，不改变申报金额。</p>'+
    button('返回金额线索','ocBack','link',id)+'</div>';
   dialog.close();modal(lawyer?'复核金额线索':'处理金额线索','ocFeedback',body,id,'提交意见');
   if(!lawyer)dialog.querySelector('[name=decision]').onchange=e=>{
     const seq=dialog.querySelector('[name=seq]'),need=e.target.value==='建议关联';
     seq.required=need;seq.disabled=!need;
     if(!need)seq.value='';
     seq.options[0].textContent=need?'请选择对应申报':'无需关联申报';
   };
 }
}
async function cloudSubmit(f,d){
 const [job,index]=f.dataset.id.split('/');
 await api('cloud/input/'+job+'/feedback/'+index,{...d,seq:d.seq||'',revision:Number(d.revision)});
 if(!f.isConnected||!dialog.open||current!=='cloud')return;
 dialog.close();dialog.innerHTML='';
 // Retire the old permission snapshot and the pre-review filters' results before reloading.
 clearTimeout(cloudTimer);items=[];$('main').textContent='核验意见已保存，正在更新进度…';
 const version=generation+1;
 try{
   await nav('cloud');
   if(version!==generation||current!=='cloud'||!user)return;
   await openCloudJob(job,40*Math.floor(index/40),Number(index));
   if(version===generation&&current==='cloud')say('核验意见已保存');
 }catch(e){
   if(version!==generation||current!=='cloud'||!user)return;
   if(!$('#ocFound')&&!$('.cloudQueue'))$('main').innerHTML=button('刷新云盘资料','nav','','cloud');
   say('核验意见已保存，暂时无法重新读取该版本，请刷新云盘资料。');
 }
}

// Shared controls for 项目资料. Document and revision IDs stay internal.
function archiveClaimSeq(label){
 return /^申报\s*#(\d+)(?=\s|·|$)/.exec(label||'')?.[1]||'';
}
function archiveEvidenceFlag(row){
 const reasons=[];
 if(row.superseded)reasons.push('原件已换版');
 if(row.rev!=null&&row.target_rev!=null&&row.rev!==row.target_rev)reasons.push('事项已更新');
 return reasons.length?'需重核 · '+reasons.join('、'):(labels[row.status]||row.status||'待核读');
}
function archiveTools(key){
 const files=key==='files', field=files?'category':'subject';
 const subjects={line:'申报行',lot:'取得批次',task:'任务',clause:'合同条款',position:'份额',payment:'付款',disclosure:'披露',tranche:'期类',holding:'持仓',contract:'合同',exception:'差异'};
 const available=new Map();
 for(const item of items){
   const value=files&&!item.archiveParent?'待归档':item[field];
   if(value)available.set(value,(available.get(value)||0)+1);
 }
 const groups=[...available].sort(([a],[b])=>a.localeCompare(b,'zh-CN'));
 const opts=groups.map(([name,n])=>'<option value="'+esc(name)+'">'+esc((files?name:(subjects[name]||name))+'（'+n+'）')+'</option>').join('');
 const tools=$(files?'#filterBody':'main .listTools');
 tools.insertAdjacentHTML('beforeend',
   '<select id="archiveGroup" aria-label="'+(files?'归档目录':'对应事项类型')+'"><option value="">'+(files?'所有归档目录':'所有事项类型')+'</option>'+opts+'</select>'+
   '<select id="archiveUse" aria-label="'+(files?'引用与批注':'关联情况')+'">'+
   (files?'<option value="">全部资料</option><option value="linked">已引证</option><option value="unlinked">尚未引证</option><option value="noted">有批注</option>':
    '<option value="">全部关联</option><option value="changed">需重核</option><option value="superseded">原件已换版</option>')+'</select>'+
   (files?'':'<button type="button" class="link" id="archiveReset" hidden>清除筛选</button>'));
 if(!files)$('#search').placeholder='搜索文件、证明事项或 #申报序号';
 const last=filters.get(key);
 for(const id of ['archiveGroup','archiveUse']){
   const field=$('#'+id);
   field.value=last?.[id]||'';
   if(field.selectedIndex<0)field.value='';
   field.onchange=()=>{page=0;list()};
 }
 $('#archiveReset').onclick=()=>{
   for(const el of tools.querySelectorAll('select,input[type=search]'))el.value='';
   if(files){$('#search').value='';setCabinet([]);$('#fileFilters').parentElement.open=false}
   page=0;list();
 };
}
function archiveList(query){
 const archiveGroup=$('#archiveGroup').value, archiveUse=$('#archiveUse').value, read=canReadFile();
 const spec='title 原件|edition 版次|target 对应事项|locator 定位|purpose 用途|check 核验|target_rev 关联修订|rev 当前修订';
 const fields=spec.split('|').map(k=>k.split(' ')[0]);
 const rows=items.map(r=>({...r,check:archiveEvidenceFlag(r)})).filter(r=>{
   if(archiveGroup&&r.subject!==archiveGroup)return false;
   if(archiveUse==='changed'&&!r.check.startsWith('需重核')||archiveUse==='superseded'&&!r.superseded)return false;
   if(!query)return true;
   if(/^#\d+$/.test(query))return archiveClaimSeq(r.target)===query.slice(1);
   return fields.some(k=>includesValue(String(r[k]??''),query));
 });
 page=Math.max(0,Math.min(page,Math.ceil(rows.length/40)-1));
 filters.set(current,{q:$('#search').value,page,archiveGroup,archiveUse});
 $('#archiveReset').hidden=!(query||archiveGroup||archiveUse);
 const action=r=>{
   const seq=archiveClaimSeq(r.target);
   return (seq?button('核对 #'+seq,'openClaim','link',seq):r.subject==='task'&&r.target_id&&read?button('查看任务','bizTask','link',r.target_id):'')+
     button('版本与归档','history','link',r.file)+(r.canDownload===false?'<small>原件待核验</small>':canDownloadOriginal()?button('原件','download','link',r.file):'');
 };
 const pages=Math.max(1,Math.ceil(rows.length/40));
 $('#results').innerHTML=(rows.length?table(spec,rows.slice(page*40,(page+1)*40),action):
   '<p class="empty">'+(items.length?'没有匹配的记录，请调整关键词或清除筛选。':'尚无已登记的证据关联。')+'</p>')+
   '<div class="row pager"><small>共 '+rows.length+' 条　 第 '+(page+1)+' / '+pages+' 页</small><div>'+
   (page?button('上一页','prev'):'')+(page+1<pages?button('下一页','next'):'')+'</div></div>';
}
function archiveTargetOptions(items,q){
 const query=q.trim().toLowerCase();
 const found=items.filter(x=>/^#\d+$/.test(query)?archiveClaimSeq(x.label)===query.slice(1):x.label.toLowerCase().includes(query));
 return '<option value="">'+(found.length?'请选择对应事项（'+found.length+' 条）':'未找到对应事项')+'</option>'+
   found.map(x=>'<option value="'+esc(x.id)+'" data-rev="'+esc(x.rev)+'">'+esc(x.label)+'</option>').join('');
}

// The two directory views share the same file identities and access checks.
function cabinetItems(original){
 return original?items.flatMap(r=>r.sources?.length?r.sources.map(s=>({...r,...s})):r):items;
}
function cabinetPath(r,original){
 if(!original&&r.packet)return ['原始压缩包'];
 if(original)return r.folder?.length?r.folder:['未标明来源'];
 if(r.archiveParent)return [r.archiveParent,r.category];
 return ['待归档',r.state];
}
const inCabinet=(r,path,original)=>path.every((name,i)=>cabinetPath(r,original)[i]===name);
function setCabinet(path,original=filters.get('files')?.original||false){
 const previous=filters.get('files')||{};
 const prefs={...previous,path,original};
 filters.set('files',prefs);
 const children=new Map(),entries=cabinetItems(original);
 for(const f of entries){
   if(!inCabinet(f,path,original))continue;
   const name=cabinetPath(f,original)[path.length];
   if(name)children.set(name,(children.get(name)||0)+1);
 }
 const up=path.slice(0,-1), paths=[];
 const folder=(p,name,count,cls='')=>{
   paths.push(p);
   return '<button type="button" data-folder="'+esc(name)+'" data-at="'+(paths.length-1)+'" class="'+cls+'"'+(p.length>1?' data-sub':'')+'>'+
    (p.length?'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h7l2 2h9v12H3zM3 10h18"/></svg>':'')+
    '<span>'+esc(name||'全部文件')+'</span><b>'+count+'</b></button>';
 };
 const rank=name=>name==='待归档'?-1:0;
 const order=[...children].sort(([a],[b])=>rank(a)-rank(b)||a.localeCompare(b,'zh-CN'));
 let html=folder([],'',entries.length,!path.length?'chosen':'');
 if(!original && archiveGroups.length){
   const entry=(p,cls='')=>folder(p,p[p.length-1],items.filter(f=>inCabinet(f,p,false)).length,
     path.length===p.length&&path.every((s,i)=>s===p[i])?'chosen':cls);
   html+=entry(['待归档']);
   if(items.some(r=>r.packet))html+=entry(['原始压缩包']);
   for(const g of archiveGroups){
     html+=entry([g.name],path[0]===g.name?'ancestor':'');
     if((path[0]||archiveGroups[0].name)===g.name){
       for(const name of g.children)html+=entry([g.name,name],'child');
     }
   }
 }else{
 if(path.length){
   html+=path.map((name,i)=>{
     const p=path.slice(0,i+1);
     return folder(p,name,entries.filter(f=>inCabinet(f,p,original)).length,i===path.length-1?'chosen':'ancestor')
   }).join('');
 }
 html+=order.map(([n,count])=>folder([...path,n],n,count,path.length?'child':'')).join('');
 }
 const area=$('#folderTree');
 area.innerHTML=html;
 if(!area.querySelector('.chosen'))return setCabinet([],original);
 const chosen=area.querySelector('.chosen');
 chosen.setAttribute('aria-current','true');
 const bounds=area.getBoundingClientRect(),item=chosen.getBoundingClientRect();
 if(item.left<bounds.left)area.scrollLeft+=item.left-bounds.left;
 if(item.right>bounds.right)area.scrollLeft+=item.right-bounds.right;
 if(item.top<bounds.top)area.scrollTop+=item.top-bounds.top;
 if(item.bottom>bounds.bottom)area.scrollTop+=item.bottom-bounds.bottom;
 area.onclick=e=>{
   const b=e.target.closest('button[data-at]');if(!b)return;
   setCabinet(paths[+b.dataset.at],original);page=0;list();
   $('#folderTree .chosen').focus({preventScroll:true});
   if($('.fileBar').getBoundingClientRect().top<60)$('.fileBar').scrollIntoView({block:'start'});
 };
 const crumbs=$('#cabinetPath');
 crumbs.innerHTML=path.length?'<button class="link" type="button" aria-label="上一级目录">‹ 上一级</button> '+esc(path.join(' / ')):'全部文件';
 if(path.length)crumbs.querySelector('button').onclick=()=>{setCabinet(up,original);page=0;list()};
 $('#folderArchive').setAttribute('aria-pressed',String(!original));
 $('#folderOriginal')?.setAttribute('aria-pressed',String(original));
}
let archiveGroups=[];
function renderFiles(groups){
 archiveGroups=groups||[];
 const read=canReadFile(),last=filters.get('files')||{};
 const more='<details class="fileExtra"><summary id="fileMore">更多'+uiIcon('chevron-down',14)+'</summary><div class="filePop">'+
    sections.files.slice(1).filter(([id])=>canVisit(id)).map(([id,name])=>button(name,'nav','link',id)).join('')+
    (canEdit()?cabButton('批量移除','batch')+cabButton('回收站','trash'):'')+
    (read?button('搜索原文','bizFind','link')+button('新增处理进度','bizIntake','link'):'')+
    '<button type="button" class="link" id="fileReload">刷新目录</button></div></details>';
 const actions=(canSubmitCase()?iconButton('upload','上传案卷','upload','primary deskAction'):'')+more;
 const options=['自动分类','候选待核','未分类','人工确认'].map(s=>'<option>'+s+'</option>').join('');
 $('main').innerHTML=pageHead('files',actions)+
  '<div class="cabinet"><div class="cabinetSide"><div class="cabinetMode" role="group" aria-label="目录视图">'+
  '<button id="folderArchive" type="button">归档目录</button>'+(read?'<button id="folderOriginal" type="button">原始目录</button>':'')+
  '</div><nav id="folderTree" aria-label="案卷目录"></nav>'+
  (projectLink()?'<a class="diskLink" target="_blank" rel="noopener noreferrer" href="'+projectLink()+'">打开项目云盘 ↗</a>':
    projectBound()?'<small class="diskManaged">项目云盘已绑定，当前请在工作台查阅案卷。</small>':'')+'</div>'+
  '<section class="cabinetBody"><div class="fileBar"><div class="cabinetSearch">'+uiIcon('search',16)+'<input id="search" type="search" placeholder="'+(read?'搜索文件名、目录或标签':'搜索文件名或目录')+'" aria-label="'+(read?'搜索文件名、目录或标签':'搜索文件名或目录')+'"></div>'+
  '<details class="fileExtra"><summary id="fileFilters">'+uiIcon('filter',15)+'<span>筛选</span></summary><div id="filterBody" class="filePop">'+
  '<select id="filter" aria-label="归档状态"><option value="">所有归档状态</option>'+options+'</select></div></details>'+
  '<button type="button" class="link" id="archiveReset" hidden>清除筛选</button></div>'+
  '<div class="fileStatus"><div id="cabinetPath"></div><span id="fileCount" aria-live="polite"></span></div><div id="results"></div></section></div>';
 archiveTools('files');
 $('#results').addEventListener('toggle',event=>{
   const menu=event.target;
   if(!menu.open||!menu.matches('.fileRowMenu'))return;
   const rect=menu.getBoundingClientRect(),below=innerHeight-rect.bottom;
   menu.classList.toggle('openAbove',below<menu.querySelector('.filePop').offsetHeight+10&&rect.top>below);
 },true);
 $('#fileReload').onclick=()=>nav('files').catch(e=>say(e.message));
 $('#search').value=last.q||'';$('#filter').value=last.state||'';
 $('#search').oninput=$('#filter').onchange=()=>{page=0;list()};
 $('#filterBody').onchange=()=>{
   const toggle=$('#fileFilters');
   toggle.parentElement.open=false;
   toggle.focus({preventScroll:true});
 };
 const switchFolder=original=>{
   $('#archiveGroup').value=$('#archiveUse').value=$('#filter').value='';
   page=0;setCabinet([],original);list();
 };
 $('#folderArchive').onclick=()=>switchFolder(false);
 if(read)$('#folderOriginal').onclick=()=>switchFolder(true);
 const original=!!(read&&last.original);
 setCabinet(last.path?.length&&(!original||cabinetItems(true).some(r=>inCabinet(r,last.path,original)))?last.path:[],original);
 page=last.page||0;list();
}
function fileList(query,state){
 const {path,original}=filters.get('files');
 const group=$('#archiveGroup').value,use=$('#archiveUse').value,read=canReadFile();
 const rows=cabinetItems(original).filter(r=>{
   if(!inCabinet(r,path,original)||state&&r.state!==state||group&&(r.archiveParent?r.category:'待归档')!==group)return false;
   if(use==='linked'&&!r.citations||use==='unlinked'&&r.citations||use==='noted'&&!r.notes)return false;
   return !query||[...(!original&&r.sources?r.sources.flatMap(s=>[s.title,...s.folder]):[]),r.title,r.ext,r.category,r.state,r.archiveParent,r.batch,...(r.folder||[]),...(read?r.tags||[]:[]),
       read&&r.pp_pages?r.pp_pages+' 页':'',read?r.ocr:''].some(v=>v&&includesValue(String(v),query))
 });
 const pages=Math.max(1,Math.ceil(rows.length/40));
 page=Math.max(0,Math.min(page,pages-1));
 filters.set('files',{path,original,q:$('#search').value,page,state,archiveGroup:group,archiveUse:use});
 $('#archiveReset').hidden=!(query||state||group||use||path.length);
 const filterCount=[state,group,use].filter(Boolean).length;
 $('#fileFilters span').textContent=filterCount?'筛选 · '+filterCount:'筛选';
 $('#fileFilters').classList.toggle('filtered',!!filterCount);
 cabinetSelection=rows;
 $('#fileCount').textContent=rows.length+' 份';
 const line=r=>{
   const ext=r.ext||(r.title.match(/\.([a-z0-9]{1,5})$/i)?.[1]||'文件').toUpperCase();
   const type=ext.startsWith('XLS')?'sheet':ext.startsWith('DOC')?'doc':ext==='PDF'?'pdf':'other';
   const meta=[r.edition>1?'第 '+r.edition+' 版':'',r.citations?r.citations+' 处引证':'',r.notes?r.notes+' 条批注':''].filter(Boolean);
   const pathHint=original?(r.folder||[]).join(' / '):'';
   const folder=r.archiveParent?r.category:r.state==='候选待核'?(r.category==='待归档'?'分类待核':'待核 · '+r.category):'待归档';
   if(original&&pathHint)meta.unshift(pathHint);
   if(!original&&r.sources?.length>1)meta.push(r.sources.length+' 个来源');
   if(r.sync)meta.push(deliveryLabel(r.sync));
   if(r.processing)meta.push(r.processing);
   if(read&&r.ledgerStatus)meta.push(r.ledgerStatus);
   if(read&&r.followStatus)meta.push(r.followStatus);
   if(read&&r.tags?.length)meta.push(r.tags.slice(0,3).map(t=>'#'+t).join(' ') + (r.tags.length>3?' …':''));
   return '<tr><td><div class="fileNameBox"><span class="fileIcon '+type+'">'+esc(ext)+'</span><div>'+
     button(r.title,'history','link filename',r.file)+(meta.length?'<small>'+meta.map(t=>'<span>'+esc(t)+'</span>').join(' ')+'</small>':'')+
     '</div></div></td><td class="filePlace'+(!r.packet&&!r.archiveParent?' awaiting':'')+'">'+esc(r.packet?'压缩包 · 按内件归档':folder)+'</td><td><div class="fileOps">'+
     (canEdit()&&r.followRetry?button('重试分析','retryMinutes','link',r.file):'')+
     (retryableDelivery(r)?button('重试同步','retrySync','link',r.file):'')+
     (r.canDownload===false?'<small>原件待核验</small>':canDownloadOriginal()?button('原件','download','link',r.file):'')+
     (r.expand&&canEdit()?cabButton('解析压缩包','expand',r.file):'')+
     (!r.packet&&!r.archiveParent&&canEdit()?button('确认目录','category','link',r.file):'')+
     '<details class="fileExtra fileRowMenu"><summary aria-label="文件操作">'+uiIcon('more-horizontal',17)+'</summary><div class="filePop">'+
     (r.details?.length?cabButton('查看处理明细','detail',r.file):'')+
     (read?button('查看文字',r.pp_pages?'centerFile':'scan','link',r.file):'')+button('批注','notes','link',r.file)+
     button('版本与归档','history','link',r.file)+
     (canEdit()&&movableSources(r).length?cabButton('移到回收站','remove',r.file,r.source):'')+'</div></details></div></td></tr>';
 };
 $('#results').innerHTML=(rows.length?'<table class="fileRows"><thead><tr><th>文件名</th><th class="filePlace">归档目录</th><th>操作</th></tr></thead><tbody>'+
    rows.slice(page*40,page*40+40).map(line).join('')+'</tbody></table>':
    '<p class="empty">没有匹配的文件，请调整目录或筛选条件。</p>')+
   '<div class="row pager"><small>共 '+rows.length+' 条　 第 '+(page+1)+' / '+pages+' 页</small><div>'+
   (page?button('上一页','prev'):'')+(page+1<pages?button('下一页','next'):'')+'</div></div>';
}
document.addEventListener('click',e=>{
 for(const m of document.querySelectorAll('.fileExtra[open]')){
   if(!m.contains(e.target)||e.target.closest('button[data-action],button[data-bin]'))m.open=false;
 }
},true);
document.addEventListener('keydown',e=>{
 if(e.key!=='Escape')return;
 const m=document.querySelector('.fileExtra[open]');
 if(m){m.open=false;m.querySelector('summary').focus()}
});

let cabinetSelection=[];
function cabButton(label,act,id='',source=''){
 return '<button type="button" class="link" data-bin="'+act+'" data-file="'+esc(id)+'" data-source="'+esc(source)+'">'+esc(label)+'</button>';
}
function movableSources(r){
 return (r.source?[r]:filters.get('files')?.original?[]:r.sources||[]).filter(s=>s.source).map(s=>({file:r.file,path:s.source}));
}
function showMoves(list,trash){
 const project=selectedProject,epoch=authEpoch;
 const active=()=>current==='files'&&epoch===authEpoch&&project===selectedProject;
 const check=(label,id)=>'<label style="display:flex;align-items:center;gap:.6rem;overflow-wrap:anywhere"><input style="width:auto" type="checkbox" '+id+'>'+label+'</label>';
 const info=trash?'恢复会放回原目录。'+(user.independent?'仅恢复当前项目的本地副本。':'云盘同步失败时，确认原路径没有冲突后再重试。'):'按所选来源移除，原件可恢复。压缩包内的独有文件会一起移除。已引用的资料受保护。多版本案卷需选择全部版本的来源。';
 modal(trash?'回收站':'移到回收站','', '<p>'+info+'</p>'+(list.length?
 check('全选 '+list.length+' 个来源','id="binAll"')+'<div style="max-height:45vh;overflow:auto">'+list.map((s,i)=>check(esc(s.path)+(trash?'　'+esc(s.status)+' · '+esc(s.removed.slice(0,10)):''),'data-pos="'+i+'"'+(!trash&&list.length===1?' checked':''))).join('')+'</div>'+
 '<div class="row">'+(trash?cabButton('恢复所选','恢复')+(deliveryAccess()&&list.some(s=>s.status==='需处理')?cabButton('重试同步','重试'):'')+(user.level==='admin'&&list.some(s=>s.eligible)?cabButton('封存满 30 天的所选项','封存'):''):cabButton('移到回收站','回收'))+'</div>':
 (trash?'暂无回收记录':'当前目录没有可移除的上传来源。请在原始目录选择压缩包或上传件。')),'','');
 if(!list.length)return;
 const boxes=[...dialog.querySelectorAll('[data-pos]')];
 $('#binAll').onchange=e=>boxes.forEach(b=>b.checked=e.target.checked);
 dialog.querySelectorAll('[data-bin]').forEach(btn=>btn.onclick=async e=>{
   e.stopPropagation();
   const action=btn.dataset.bin;
   if(!active()||!btn.isConnected||!dialog.open||action==='重试'&&!deliveryAccess())return;
   const selected=boxes.filter(b=>b.checked).map(b=>list[Number(b.dataset.pos)]);
   if(!selected.length)return say('请先选择来源');
   if(selected.length>5000)return say('单次最多选择 5000 项，请分批操作');
   if(action==='重试'&&selected.some(s=>s.status!=='需处理'))return say('只能重试标记为需处理的记录');
   if(action==='封存'&&selected.some(s=>!s.eligible||s.status!=='已回收'))return say('仅可封存已回收满 30 天的记录');
   if(!confirm('确认'+action+' '+selected.length+' 个来源？'+(action==='封存'?'封存后不能从回收站恢复，仍保留原件。':'')))return;
   btn.disabled=true;
   try{
     await api('recycle',{action,items:selected.map(({file,path})=>({file,path}))});
     if(!active())return;
     dialog.close();await nav('files');if(active())say('已提交'+action+(user.independent?'，请核对本项目目录':'，可在回收站核对同步结果'));
   }catch(err){if(active())say(err.message)}finally{btn.disabled=false}
 });
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('[data-bin]');
 if(!b||current!=='files'||dialog.open)return;
 const stamp=generation,project=selectedProject;
 const active=()=>current==='files'&&stamp===generation&&project===selectedProject&&!dialog.open;
 const {bin,file,source}=b.dataset;
 const row=items.find(r=>r.file===file);
 try{
   if(bin==='detail')return modal('处理明细','',row.details.map(d=>'<p>'+esc(d)+'</p>').join(''),'','');
   if(!canEdit())return;
   if(bin==='expand'){
     if(!confirm('保留原包，展开并按包内文件识别归档？'))return;
     await api('files/'+file+'/expand',{});await nav('files');say('已加入解析队列');return;
   }
   if(bin==='trash'){const result=await api('recycle');if(active())showMoves(result.items,true);return}
   if(bin==='remove'&&user.independent&&row?.edition>1){
   const group=await api('files/'+file+'/sources');
   if(active())showMoves(group.items,false);
   return
 }
 if(bin==='batch'||bin==='remove')showMoves(cabinetSelection.filter(r=>!file||r.file===file).flatMap(movableSources).filter(s=>!source||s.path===source),false);
 }catch(err){say(err.message)}
});
