function renderCenter(h){
 const docs=new Map(h.docs.map(d=>[d.file,d]));
 for(const d of h.docs){
   d.label=h.codes[d.manual]||h.codes[d.category.code]||'待归类';
   d.hint=d.category.suggestions.map(x=>h.codes[x]).join('、');
   d.count=0;
 }
 for(const a of h.items){
   const d=docs.get(a.file);d.count++;
   a.displayKind=a.purpose||a.kind;
   a.title=d.title;a.flags=a.checks.join(' · ');a.source=a.raw+' '+a.unit;
 }
 const alertMode=centerMode==='原页数字异常';
 const alerts=(h.alerts||[]).filter(x=>docs.has(x.file)&&Number.isInteger(x.page)&&x.page>0)
   .map((x,index)=>({...x,index,reason:displayTerm(x.reason),note:displayTerm(x.note),state:x.state==='已纠正'?'已纠正':'待核',title:docs.get(x.file).title,edition:docs.get(x.file).edition}));
 const file=filters.get('centerScope'),doc=file&&docs.get(file);
 const activeDocs=file?h.docs.filter(d=>d.file===file):h.docs;
 const activeItems=file?h.items.filter(item=>item.file===file):h.items;
 const activeAlerts=file?alerts.filter(item=>item.file===file):alerts;
 const fixed=activeAlerts.filter(x=>x.state==='已纠正').length;
 const scopedNotice=!file?'':(
   '<div id="centerScope" class="card"><div class="row"><b>'+
   (doc?esc(doc.title)+' · 第 '+doc.edition+' 版':'本版尚无当前核验结果')+'</b>'+
   button('查看全部案卷','centerClear','link')+'</div>'+
   (doc?button('查看本版文字','centerDoc','link',file)+button('版本与引证','history','link',file):
    '<p>文件可能正在处理或已换版。请查阅「新增处理进度」或「版本与引证」。</p>'+button('版本与引证','history','link',file))+'</div>');
 centerData={...h,docs,alerts};
 $('main').innerHTML=pageHead('center',button('新增处理进度','bizIntake')+button('搜索原文','bizFind')+button('无文字页','bizEmpty')+button('刷新','nav','','center'))+
 scopedNotice+
 '<div class="auditGrid archiveSummary">'+
 [[file?'本版归档':'已处理案卷',file?doc?.label||'待核':activeDocs.length,'docs'],
  ['部分解析或需转换',activeDocs.filter(d=>d.state!=='已解析').length,'partial'],
  ['金额候选与空值',activeItems.length,'amounts'],
  ['待律师复核',activeItems.filter(a=>a.state==='送审').length,'review']]
 .map(([t,n,key])=>'<button type="button" data-action="centerShortcut" data-id="'+key+'">'+t+'<br><b>'+esc(n)+'</b></button>').join('')+'</div>'+
 '<section class="card"><div class="row">'+['申报核对','全部候选','解析与分类','原页数字异常'].map(t=>button(t==='申报核对'?'申报金额':t,'centerMode',t===centerMode?'primary':'',t)).join('')+
 (activeAlerts.length?'<small>原页共 '+activeAlerts.length+' 条 · 已纠正 '+fixed+' 条 · '+
 (fixed<activeAlerts.length?button('待核 '+(activeAlerts.length-fixed)+' 条','centerShortcut','link warn','alerts'):'待核 0 条')+'</small>':'')+'</div>'+
 (alertMode?'<p class="note">点原件读数或「定位原页」核对原件。已纠正仅指识别结果，待核项仍需核实。此表按文件版本列示，不计入申报合计，也不代表律师已复核。</p>':
 '<p class="note">同一金额可有多份证据。原文横线和不明单位保留空值，复核结果不直接写回申报台账。范围限本地已登记的案卷。</p>')+
 '<div class="row"><input id="centerSearch" type="search" placeholder="序号、文件名、金额或异常" value="'+esc(centerSearch)+'"><select id="centerState" aria-label="处理状态"><option value="">全部状态</option>'+
 (alertMode?['已纠正','待核']:centerMode==='解析与分类'?['部分解析或需转换','已解析','部分解析','待转换','待归类','复读补充','原页待查','压缩包核对']:['待核对','送审','通过','退回','排除','撤回','金额空缺','含提示','仅原页','同页多处','单处命中','框选待复核','框选已通过']).map(s=>'<option value="'+s+'">'+displayTerm(s)+'</option>').join('')+'</select></div><div id="centerList"></div></section>';
 if(centerMode==='解析与分类')$('#centerSearch').placeholder='文件名、分类或归档建议';
 if(alertMode)$('#centerSearch').placeholder='案卷、页码、数字、用途、单位或原因';
 $('#centerState').value=centerState;
 $('#centerSearch').oninput=e=>{centerSearch=e.target.value;centerPage=0;centerList()};
 $('#centerState').onchange=e=>{centerState=e.target.value;centerPage=0;centerList()};
 centerList();
}
function includesValue(text,q){
 const haystack=text.toLowerCase();
 if(haystack.includes(q))return true;
 if(!/^\d[\d，,.\s]*$/.test(q))return false;
 const compact=v=>v.replace(/[,，][ \u00a0\u3000\u202f]*/g,'');
 return compact(haystack).includes(compact(q));
}
function centerList(){
 const documents=centerMode==='解析与分类',alerts=centerMode==='原页数字异常',q=centerSearch.trim().toLowerCase(),s=centerState;
 const file=filters.get('centerScope');
 const data=alerts?centerData.alerts.filter(x=>(!file||x.file===file)&&(!s||s===x.state)&&includesValue([x.title,'第'+x.page+'页',x.issue,x.reading,x.raw,x.kind,x.unit,x.reason,x.note,x.state].join(' '),q)):
  (documents?[...centerData.docs.values()]:centerData.items).filter(x=>
   (!file||x.file===file)&&(centerMode!=='申报核对'||x.seq)&&
   (!s||x.state===s||x.locating===s||x.supplement===s||x.label===s||(s==='金额空缺'&&x.amount==null)||(s==='含提示'&&x.flags)||(s==='部分解析或需转换'&&x.state!=='已解析'))&&
   (!q||(/^#\d+$/.test(q)&&!documents?String(x.seq)===q.slice(1):includesValue([x.title,x.label,x.hint,x.flags,x.kind,x.displayKind,x.raw,x.amount,x.seq,displayTerm(x.supplement)].join(' '),q))));
 const limit=30,last=Math.max(0,Math.ceil(data.length/limit)-1);centerPage=Math.min(last,centerPage);
 $('#centerList').innerHTML='<div class="row pager"><small>'+data.length+' 条 · '+(centerPage+1)+' / '+(last+1)+' 页'+(alerts||documents?'':'　按申报序号可输入 #23')+'</small><div>'+
 (s||q?button('清除筛选','centerMode','link',centerMode):'')+
 (centerPage?button('上一页','centerPrev'):'')+(centerPage<last?button('下一页','centerNext'):'')+'</div></div>'+
 (!data.length?'<p class="empty">'+(s||q?'没有匹配的记录，请调整关键词或清除筛选。':file?'当前版本没有这类记录。':'暂无记录。')+'</p>':
 table(alerts?'state 状态|raw 原件读数|unit 单位|issue 初次读数|kind 用途|reason 异常原因|note 核对说明|title 案卷|edition 版次|page 页码':
 documents?'title 案卷|edition 版次|state 初次解析|supplement 补充核验|label 分类|hint 建议|parts 片段|count 候选|copies 同内容份数':'seq 申报行|displayKind 性质|source 原值|amount 折元|locating 影像定位|state 状态|proposed 送审值|title 来源|flags 核对提示',data.slice(centerPage*limit,(centerPage+1)*limit),
 x=>alerts?button('定位原页','centerAlert','link',x.index):documents?
 button('查看解析','centerDoc','link',x.file)+(x.count?button('核对 '+x.count+' 个金额','centerOnly','link',x.file):''):
 button('定位与复核','centerAmount','link',x.id)));
}
function scanWarnings(issues,geometry,file,cloud=false){
 return (issues||[]).map(t=>{
   const m=/^需人工核对 · 第(\d+)页 框 (\d+),(\d+),(\d+),(\d+) 数字复读 (.+)$/.exec(t);
   if(!m||!geometry?.[m[1]])return '<p>'+esc(displayTerm(t))+'</p>';
   return '<article class="scanWarning"><b>第 '+m[1]+' 页 · 数字待核</b>　'+esc(m[6])+
     button('定位原页','centerScan','link',[cloud?'cloud':'local',file,m[1],...m.slice(2,6),...geometry[m[1]]].join('/'))+'</article>';
 }).join('');
}
async function showReading(x,path){
 const host=dialog.querySelector('.sourceRegion');
 const active=()=>dialog.open&&host.isConnected;
 try{
   await showRegion(path||'pp/'+x.file+'/'+x.page+'/original');
   if(!active())return;
   const img=host.querySelector('img');
   await img.decode();
   if(!active())return;
   // The PP page and the original endpoint use the same renderer. Never guess a scale for stale coordinates.
   if(!Array.isArray(x.box)||x.box.length!==4||!x.box.every(Number.isFinite)||
      !Array.isArray(x.size)||x.size.length!==2||x.size[0]!==img.naturalWidth||x.size[1]!==img.naturalHeight)return;
   const [left,top,w,h]=x.box,[width,height]=x.size;
   if(left<0||top<0||w<=0||h<=0||left+w>width||top+h>height)return;
   const paper=img.parentElement,frame=document.createElement('div'),box=document.createElement('span');
   frame.style.position='relative';
   box.dataset.readingBox='';
   Object.assign(box.style,{position:'absolute',pointerEvents:'none',outline:'2px solid #c6371e',
     left:100*left/width+'%',top:100*top/height+'%',width:100*w/width+'%',height:100*h/height+'%'});
   paper.append(frame);frame.append(img,box);
   host.querySelector('b').textContent='红框标出本条读数，点击影像可切换放大。';
   const focusBox=()=>{
     paper.scrollLeft=box.offsetLeft+(box.offsetWidth-paper.clientWidth)/2;
     paper.scrollTop=box.offsetTop+(box.offsetHeight-paper.clientHeight)/2;
     box.scrollIntoView({block:'nearest',inline:'nearest'});
   };
   img.onclick=()=>{frame.style.width=img.classList.toggle('zoom')?width+'px':'100%';focusBox()};
   focusBox();
 }catch(err){
   if(active())host.textContent='当前版本的原页暂时无法查看，请刷新后重试。';
 }
}
async function centerAction(a,id){
 if(a==='centerLink'){
   if(!canEdit()||current!=='center')return;
   const form=dialog.querySelector('form[data-form=centerSave]');
   if(!form||!dialog.open||form.dataset.id!==id)return;
   if([...form.querySelectorAll('textarea,input')].some(el=>el.value!==el.defaultValue)){
     return say('核对意见还未提交，请先办理或还原填写内容，再登记引证。');
   }
   const item=centerData.items.find(x=>x.id===id);
   if(!item)return say('本版金额已更新，请刷新后重试。');
   const file=centerData.docs.get(item.file);
   return archiveAction('link',item.file,{locator:form.dataset.locator,seq:item.seq,source:file.title+' · 第 '+file.edition+' 版 · 原值 '+item.raw+' '+item.unit});
 }
 if(a==='centerFile'){
   if(!canReadFile())return;
   dialog.close();
   centerMode='全部候选';centerPage=0;centerSearch=centerState='';
   filters.set('centerScope',id);
   if(current==='center'){
     renderCenter({...centerData,docs:[...centerData.docs.values()]});
   }else{
     try{await nav('center')}catch(e){filters.delete('centerScope');throw e}
   }
   if(current==='center'&&centerData.docs.has(id)&&filters.get('centerScope')===id)return centerAction('centerDoc',id);
   return;
 }
 if(a==='centerShortcut'||a==='centerOnly'||a==='centerClear'){
   if(current!=='center'||!canReadFile())return;
   const options={docs:['解析与分类',''],partial:['解析与分类','部分解析或需转换'],amounts:['全部候选',''],review:['全部候选','送审'],alerts:['原页数字异常','待核']};
   if(a==='centerOnly'){
     if(!centerData.docs.has(id))throw Error('材料已更新，请刷新核验结果');
     filters.set('centerScope',id);dialog.close();
   }
   if(a==='centerClear')filters.delete('centerScope');
   [centerMode,centerState]=a==='centerShortcut'?options[id]:a==='centerOnly'?options.amounts:[centerMode,''];
   centerSearch='';centerPage=0;
   renderCenter({...centerData,docs:[...centerData.docs.values()]});
   return;
 }
 if(a==='centerNext'||a==='centerPrev'){centerPage+=a==='centerNext'?1:-1;return centerList()}
 if(a==='centerMode'){centerMode=id;centerPage=0;centerSearch=centerState='';return renderCenter({...centerData,docs:[...centerData.docs.values()]})}
 if(a==='centerScan'){
   const [kind,file,n,...dims]=id.split('/'),x={file,page:Number(n),box:dims.slice(0,4).map(Number),size:dims.slice(4).map(Number)};
   dialog.querySelectorAll('.scanFocus').forEach(el=>el.remove());
   dialog.querySelectorAll('.cloudMedia').forEach(el=>el.replaceChildren());
   const b=[...dialog.querySelectorAll('[data-action=centerScan]')].find(el=>el.dataset.id===id);
   if(!b)return;
   const host=document.createElement('div');
   host.className='scanFocus';
   host.innerHTML='<div class="sourceRegion">正在核对当前原件…</div>';
   b.closest('.scanWarning').append(host);
   return showReading(x,kind==='cloud'?'cloud/input/'+file+'/scan/'+n:null);
 }
 if(a==='centerAlert'){
   const x=centerData?.alerts[Number(id)];
   if(!x||current!=='center'||centerMode!=='原页数字异常'||!canReadFile())return;
   const ref=x.file+'/'+x.page;
   modal('核对原页 · 第 '+x.page+' 页','','<p>'+esc(x.title)+' · 第 '+esc(x.edition)+' 版</p>'+
     '<article><strong>'+esc(x.state)+' · '+esc(x.kind)+'</strong><br>初次读数　'+esc(x.issue)+
     '<br>原件读数　'+esc(x.raw)+'　'+esc(x.unit)+
     '<br>异常原因　'+esc(x.reason)+(x.note?'<br>核对说明　'+esc(x.note):'')+
     '</article><p>仅供核查，不计入合计，也不代表律师已复核。</p>'+
     (x.candidate?button('查看对应金额候选','centerAmount','link',x.candidate):'<small>本条未关联金额候选。</small>')+
     button('查看识别文字','bizPP','link',ref)+'<div class="sourceRegion">正在核对当前版本的原页…</div>','','');
   return showReading(x);
 }
 const requestView=generation,doc=a==='centerDoc',x=await api('center/'+(doc?'file/':'')+id);
 if(current!=='center'||generation!==requestView)return;
 const f=centerData.docs.get(doc?id:x.file);
 if(!f)throw Error('该版已变化，请刷新资料核验');
 const snippet=v=>v?'<article><small>'+esc(displayTerm(v[0]))+' · '+esc(displayTerm(v[2]))+'</small><p>'+esc(v[1].slice(0,500))+'</p></article>':'';
 let body='<p>'+esc(f.title)+' · 第 '+f.edition+' 版</p><details><summary>查看文件校验值</summary><small>'+esc(x.sha)+'</small></details>'+button('下载原件','download','link',f.file);
 if(doc){
   body+=button('版本与引证','history','link',f.file)+
      (f.count?button('核对本版金额（'+f.count+'）','centerOnly','link',f.file):'<small>未提取到本版金额，需核对原件。</small>')+
      (/\.(pdf|jpe?g|png)$/i.test(f.title)?button('单页补识别','scan','link',f.file):'')+sourceSupplement(x.supplement,f.file);
   if(x.pages?.length)body+='<h3>原页文字</h3>'+x.pages.map(n=>button('第 '+n+' 页','bizPP','link',f.file+'/'+n)).join('');
   body+='<p>分类依据　'+esc(displayTerm(x.category.source))+' · '+esc(f.label)+'</p><p>建议归档　'+esc(centerData.codes[x.category.ai]||'暂无建议')+'</p>'+scanWarnings(x.issues,x.geometry,f.file)+(!f.parts?'<p>未识别到文字，请查看原件</p>':'')+snippet(x.first)+snippet(x.second);
   if(canEdit())body+='<label>人工归档<select required name="code"><option value="">选择核实的分类</option>'+Object.entries(centerData.codes).map(([k,v])=>'<option value="'+esc(k)+'">'+esc(v)+'</option>').join('')+'</select></label>';
   modal('解析依据','centerCategory',body,id,canEdit()?'确认归档':'');dialog.querySelector('form').dataset.rev=x.revision;return
 }
 const [loc,t,mode]=x.fragment,offset=Array.from(t),end=x.offset_start+Array.from(x.raw).length;
 body+='<h3>'+esc(displayTerm(loc))+' · '+esc(displayTerm(mode))+'</h3>'+snippet(x.before)+'<article>'+esc(offset.slice(Math.max(0,x.offset_start-200),x.offset_start).join(''))+'<mark>'+esc(x.raw)+'</mark>'+esc(offset.slice(end,end+200).join(''))+'</article>'+snippet(x.after)+
 '<p>'+esc(x.purpose||x.kind)+' · 原单位 '+esc(x.unit)+' · 折元 '+esc(x.amount)+'</p><p class="warn">'+esc(displayTerm(x.checks.join(' · ')))+'</p>';
 if(/^(第\d+页|图片)/.test(loc))body=button('打开原页定位','bizLocate','primary',id)+'<div class="sourceRegion"></div>'+body;
 const prev=x.history[0],send=canEdit()&&(!prev||['退回','撤回'].includes(prev.state)),review=(user.level==='lawyer'||user.teamWork===true)&&prev?.state==='送审'&&prev.actor!==user.login,undo=(user.level==='lawyer'||user.teamWork===true)&&['通过','排除'].includes(prev?.state);
 if(prev)body+='<h3>办理记录</h3>'+table('at 时间|actor 办理人|state 结果|kind 性质|proposed 送审值|reason 理由',x.history);
 if(send)body+='<input type="hidden" name="state" value="送审">'+input('kind','金额性质','text','required maxlength="40" value="'+esc(x.purpose||x.kind)+'"')+input('proposed','送审金额（元），空值只能退回或排除','text','value="'+esc(x.amount??'')+'"');
 if(review||undo)body+='<label>复核结果<select name="state" required><option value="">请选择</option>'+(undo?'<option>撤回</option>':'<option>退回</option><option>排除</option><option>通过</option>')+'</select></label>';
 if(send||review||undo)body+='<label>核对依据与差异说明<textarea required maxlength="1000" name="reason"></textarea></label>';
 if(canEdit()&&loc&&loc.length<=160)body=button('按此位置关联证据','centerLink','link',id)+body;
 modal('原文与复核','centerSave',body,id,send?'提交律师复核':review||undo?'登记意见':'');
 dialog.querySelector('form').dataset.rev=prev?.rev||0;
 dialog.querySelector('form').dataset.locator=loc;
}
// All pages for these ranges share the same compact, authorized projection.
// Cross-document filters need all candidates to preserve global search semantics.
function governEndpoint(){
 if(govMode==='候选组'&&!govQ.trim())return 'govern?view=candidates&page='+govPage;
 return ['申报','总额','去账','季末运用'].includes(govMode)?'govern?view=core':'govern';
}
// A projected page must not outlive the read which authorised it. Do not
// retain the full source behind a single page just to compare identities.
const governOrigins=new WeakMap();
function governCurrent(h){
 const origin=governOrigins.get(h);
 return !origin||origin.source.has(peekIdleRead(origin.path));
}
// Keep only the visible page in govData. Other pages stay in the short-lived
// read cache until the user explicitly requests a global search or filter.
function governPage(full,page){
 const candidates=full.facts.filter(x=>x.kind==='候选组');
 const index=Math.min(page,Math.max(0,Math.ceil(candidates.length/25)-1));
 return {core:true,metrics:full.metrics,advice:full.advice,
   candidatePage:index,candidateTotal:candidates.length,
   facts:full.facts.filter(x=>x.kind!=='候选组').concat(candidates.slice(index*25,index*25+25))};
}
async function requestGovernRange(mode,page,q,typing=false){
 const h=govData,filter=$('#govFilter'),search=$('#govSearch');
 const previous=[govMode,govPage,govQ];
 govMode=mode;govPage=page;govQ=q;search.value=q;
 const path=governEndpoint(),valid=governCurrent(h);
 if(valid&&(!h.core||path==='govern?view=core'))return govList();
 // Navigation discards responses superseded by a different project or page.
 // Keep the search field editable while loading all candidates. Repeated input
 // updates the local query without sending the search text or another request.
 filter.disabled=true;
 search.disabled=!typing||path.startsWith('govern?view=candidates');
 $('#govResults').innerHTML='<p role="status">正在载入跨文档金额依据…</p>';
 try{
   let data=null;
   if(valid&&typeof takeIdleRead==='function'){
     const view=generation;
     // Prefer the most recent complete snapshot, then an in-flight exact page.
     const ready=peekIdleRead('govern');
     const pending=!ready&&(takeIdleRead(path)||(path!=='govern'&&takeIdleRead('govern')));
     data=ready||(pending&&await pending);
     if(view!==generation||current!=='govern'||govData!==h)return;
   }
   // New identity even when reselecting a cached first page. The identity
   // also guards failed ranges and outstanding detail dialogs below.
   if(data){
     const shown=path!=='govern'&&!data.core?governPage(data,page):{...data};
     governOrigins.set(shown,{path:data.core?path:'govern',source:new WeakSet([data])});
     renderGovern(shown,true);
   }else await nav('govern');
   if(typing&&current==='govern'&&govData!==h)$('#govSearch')?.focus?.();
 }catch(e){
   if(govData===h&&current==='govern')say(e.message||'金额依据未能载入，请重试');
 }finally{
   if(govData===h&&current==='govern'){
     [govMode,govPage,govQ]=previous;
     filter.value=govMode;search.value=govQ;
     filter.disabled=search.disabled=false;
     if(governCurrent(h))govList();
     else $('#govResults').innerHTML='<p role="alert">金额依据需重新载入，请刷新金额核对。</p>';
   }
 }
}
function governAnalysis(h){
 return '已分析 '+h.modelCount+' / '+h.groupCount+' 组，自动建议仅供核对。';
}
function renderGovern(h,fromIdle=false){
 govData=h;
 const modes=['申报','总额','去账','季末运用','收付与回款线索','候选组','跨文档','产品及金额相符','底稿以外匹配','仅底稿匹配','缺单位或金额','背景或条款','重复出处','冲突与提示','送审','通过','已判读','待判读'];
 const back=fromIdle&&$('.returnReview')?button('‹ 返回复核清单','nav','link returnReview','review'):'';
 $('main').innerHTML=pageHead('govern',back+button('刷新','nav','','govern'))+
 '<details class="card compact" id="govMetrics"><summary>金额汇总与计算口径</summary><div class="auditGrid">'+h.metrics.map(m=>'<article><small>'+esc(m.name)+'　'+m.count+' / '+m.expected+'</small><b>'+esc(m.amount==null?'待核齐':money(m.amount))+'</b></article>').join('')+'</div>'+
 '<p>正文、表一、表二分别列示。律师逐笔复核后再汇总采用额。<span id="govAnalysis">'+(h.core?'':esc(governAnalysis(h)))+'</span></p></details>'+
 '<section class="card"><div class="row listTools"><select id="govFilter" aria-label="核对范围">'+modes.map(t=>'<option value="'+t+'">'+(t==='申报'?'逐笔申报':displayTerm(t))+'</option>').join('')+'</select>'+
 '<input id="govSearch" type="search" placeholder="搜索 #23、金额、文件或提示" aria-label="搜索金额依据" value="'+esc(govQ)+'"></div><div id="govResults"></div></section>';
 const filter=$('#govFilter'),search=$('#govSearch'),metrics=$('#govMetrics'),analysis=$('#govAnalysis');
 if(h.core){
   let loading=false;
   metrics.ontoggle=async()=>{
     if(!metrics.open||loading||govData!==h)return;
     loading=true;
     analysis.textContent='正在统计判读结果…';
     try{
       const pending=typeof takeIdleRead==='function'&&takeIdleRead('govern');
       let counts;
       if(pending){
         const view=generation;
         counts=await pending;
         if(view!==generation||govData!==h||current!=='govern')return;
       }
       if(!counts)counts=await api('govern?view=counts');
       if(govData===h&&current==='govern'){
         analysis.textContent=governAnalysis(counts);
         metrics.ontoggle=null;
       }
     }catch{
       if(govData===h&&current==='govern')analysis.textContent='判读统计暂不可用，收起后重新展开可重试。';
     }finally{loading=false}
   };
 }
 filter.value=govMode;
 filter.onchange=()=>requestGovernRange(filter.value,0,'');
 search.oninput=e=>{
   const value=e.target.value;
   if(filter.disabled){if(!search.disabled)govQ=value;return}
   if(!governCurrent(h)||h.core&&govMode==='候选组'&&value.trim())return requestGovernRange(govMode,0,value,true);
   govPage=govMode==='候选组'&&h.core?h.candidatePage:0;govQ=value;govList()
 };
 govList();
 if(h.core&&!fromIdle&&typeof queueIdleRead==='function'){
   // A single compressed list supplies every later page, search and count.
   // Fetching each page separately would rebuild all source groups each time.
   if(!Number.isInteger(h.candidatePage))queueIdleRead('govern?view=candidates&page=0');
   queueIdleRead('govern');
 }
}
function govList(){
 const q=govQ.trim().toLowerCase();
 const line=/^#([1-9]\d*)$/.exec(q);
 const rows=govData.facts.filter(r=>((govMode==='收付与回款线索'&&r.modelCaution)||(govMode==='已判读'&&r.judgement)||(govMode==='待判读'&&r.kind==='候选组'&&!r.judgement)||(govMode==='底稿以外匹配'&&r.sourceRole&&r.sourceRole!=='计算底稿')||(govMode==='仅底稿匹配'&&r.sourceRole==='计算底稿')||govMode===r.kind||govMode===r.association||(govMode==='跨文档'&&r.peers>0)||govMode===r.state||(govMode==='重复出处'&&r.flags.includes('同内容多出处'))||(govMode==='冲突与提示'&&r.flags.length))&&
 (line?(r.kind==='候选组'?r.proposals?.includes(Number(line[1])):['L'+line[1],'P'+line[1]].includes(r.key)):
 [r.label,r.kind,r.flags,r.amount,r.state,r.association,r.judgement,r.risk,r.modelCaution,r.verification,r.sourceRole,r.sourceUse,r.proposals?.map(n=>'#'+n)].join(' ').toLowerCase().includes(q)));
 const paged=govMode==='候选组'&&Number.isInteger(govData.candidatePage);
 const total=paged?govData.candidateTotal:rows.length,max=Math.max(0,Math.ceil(total/25)-1);
 govPage=paged?govData.candidatePage:Math.min(govPage,max);
 const summary=govMode==='收付与回款线索'?'<p class="note">收付线索 '+rows.length+' 组，含 '+rows.filter(r=>r.amount==null).length+' 组金额或单位未明。先核原件与收付方向，同额、诉状陈述及目录均不能单独证明到账。</p>':['产品及金额相符','底稿以外匹配','仅底稿匹配'].includes(govMode)?'<p class="note">当前 '+rows.length+' 组，涉及 '+new Set(rows.flatMap(r=>r.proposals)).size+' 笔申报。其中计算底稿 '+rows.filter(r=>r.sourceRole==='计算底稿').length+' 组，仅用于核账。其他材料按文首辨识。目录和诉状不证明付款，须回查银行原件。</p>':'';
 const pageRows=paged?rows:rows.slice(govPage*25,govPage*25+25);
 const columns=['title 业务对象','amount 来源值','state 核对状态','flags 核对事项','files 来源文件',
    'sourceRole 匹配来源','sourceUse 上下文初筛','association 关联情况','judgement 自动分析',
    'risk 风险提示','verification 复核建议','peers 其他位置','choice 处理口径','chosen 采用值']
   .filter((field,i)=>i<3||pageRows.some(x=>{
     const v=x[field.split(' ')[0]];
     return Array.isArray(v)?v.length>0:v!=null&&v!=='';
   })).join('|');
 $('#govResults').innerHTML=summary+'<div class="row pager"><small>'+total+' 条 · '+(govPage+1)+' / '+(max+1)+'</small><div>'+(govPage?button('上一页','govPrev'):'')+(govPage<max?button('下一页','govNext'):'')+'</div></div>'+
 table(columns,pageRows.map(x=>({...x,title:x.label,flags:x.flags.join(' · ')})),r=>button('证据与处理','govDetail','link',r.key))
}
async function govAction(a,id){
 if(a==='govPrev'||a==='govNext'){
   const next=govPage+(a==='govPrev'?-1:1);
   if(!governCurrent(govData)||govMode==='候选组'&&govData.core)return requestGovernRange(govMode,next,govQ);
   govPage=next;return govList();
 }
 const visible=govData,h=await api('govern/'+id);
 if(current!=='govern'||govData!==visible)return;
 if(dialog.open)dialog.close();
 const advice=govData.advice;
 let body='<p>'+esc(h.label)+' · '+esc(h.kind)+' · '+esc(h.state)+'</p>'+
 Object.entries(h.choices).filter(([k])=>!k.startsWith('佐证')).map(([k,v])=>'<span class="badge">'+esc(k)+'　'+esc(v??'空缺')+'</span>').join('')+
 h.flags.map(t=>'<article><b>'+esc(displayTerm(t))+'</b>　'+esc(displayTerm(advice.items[t]?'核查建议 · '+advice.items[t]:advice.local[t]||'请对照原件复核'))+'</article>').join('');
 if(h.kind==='去账')body+='<p>付款用途　'+esc(h.extra.memo)+' · 合同 '+esc(h.extra.contract)+' · '+h.extra.images+' 种影像。金额相同不能认定重复。</p>';
 if(h.kind==='申报')body+='<p>表一减分项　'+esc(h.extra.delta)+' 元</p>';
 body+=modelCard(h)+relationPanel(h)+button('补证任务','bizFollow','link','金额/'+id);
 if(h.kind==='申报')body+='<div class="cloudForClaim">'+button('返回第 '+h.extra.seq+' 笔核对','openClaim','link',String(h.extra.seq))+button('查云盘新增佐证','ocForClaim','link',String(h.extra.seq))+'<small>　仅供核查，不计入本笔合计</small><div class="cloudRelated"></div></div>';
 if(h.links.length)body+='<h3>已核佐证 · 不计入金额</h3>'+h.links.map((k,i)=>button('佐证 '+(i+1),'govDetail','link',k)).join('');
 body+='<h3>金额出处</h3>'+table('kind 性质|raw 原值|unit 单位|locator 原文位置|title 文件|review_state 原复核|proposed 建议值',h.sources.map(x=>({...x,locator:h.locators[x.id]})),x=>button('定位金额','bizOpen','link',x.id)+button('原件','download','link',x.file));
 if(h.proofs.length)body+='<h3>关联证据</h3>'+table('role 环节|title 文件|edition 版次|locator 位置',h.proofs,p=>(p.role==='银行影像'?button('查看银行金额','bizBank','link',p.file):'')+button('原件','download','link',p.file));
 if(h.pp.length)body+='<h3>影像文字</h3>'+h.pp.map(p=>'<details><summary>'+esc(h.proofs.find(x=>x.file===p.file)?.title)+'</summary>'+p.boxes.filter(b=>b.text?.trim()).map(b=>'<p>'+esc(b.text)+' · 框 '+[b.x,b.y,b.w,b.h].join(',')+'</p>').join('')+'</details>').join('');
 if(h.history.length)body+='<h3>核对记录</h3>'+table('at 时间|actor 办理人|state 结果|choice 口径|reason 依据',h.history);
 const send=canEdit()&&Object.keys(h.choices).length>0&&['待核','退回','撤回','需重核'].includes(h.state),judge=(user.level==='lawyer'||user.teamWork===true)&&h.state==='送审'&&h.history[0]?.actor!==user.login,undo=(user.level==='lawyer'||user.teamWork===true)&&['通过','排除'].includes(h.state);
 if(send)body+='<input name="state" type="hidden" value="送审"><label>处理口径<select name="choice" required><option value="">请选择</option>'+Object.keys(h.choices).map(c=>'<option>'+esc(c)+'</option>').join('')+'</select></label>';
 if(judge||undo)body+='<label>律师处理<select name="state" required><option value="">请选择</option>'+(undo?'<option>撤回</option>':'<option>通过</option><option>退回</option><option>排除</option>')+'</select></label>';
 if(send||judge||undo)body+='<label>证据及差异处理理由<textarea required maxlength="1000" name="reason"></textarea></label>';
 modal('证据与处理','govSave',body,id,send?'送交律师':judge||undo?'记录意见':'');
 Object.assign(dialog.querySelector('form').dataset,{rev:h.rev,stamp:h.stamp})
}

