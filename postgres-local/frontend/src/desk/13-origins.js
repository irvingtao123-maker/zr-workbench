function originBlock(key,data,cut='',extend=false){
 const {rows,total,reports,templates}=data;
 if(!rows.length)return '';
 const n=k=>rows.filter(x=>x[k]).length;
 const link=(id,label)=>id?button(label,'history','link',id):'';
 const detail=['checks','claims','trace','review','tasks'].includes(key);
 const table=(head,body)=>'<div class="scroll"><table><thead><tr>'+head.split('|').map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+body.join('')+'</tbody></table></div>';
 const summary='合同 '+rows.length+' 笔 · 合同及凭证本金小计 '+money(total)+' 元 · 份额凭证 '+n('shares')+' 笔 · 付款候选 '+n('payment')+' 笔';
 const group=new Map();
 for(const x of rows){if(!group.has(x.product))group.set(x.product,[]);group.get(x.product).push(x)}
 let body='';
 if(key==='trace'){
   if(data.research)return '<section data-origin class="card" id="productResearch"></section>';
   body='<p>合同 → 份额凭证 → 付款候选，按笔数核对。下游实际投向须另查划付凭证。</p>'+table('产品|合同|份额凭证|付款候选|管理报告',[...group].map(([p,a])=>'<tr><td>'+esc(p)+'</td><td>'+a.length+'</td><td>'+a.filter(x=>x.shares).length+'</td><td>'+a.filter(x=>x.payment).length+'</td><td>'+(reports[p]||[]).map((id,i)=>link(id,'报告 '+(i+1))).join(' ')+'</td></tr>'))
 }else if(detail){
   const calc=['checks','claims'].includes(key);
   if(calc)body='<div class="row"><label>试算截止日 <input data-cut type="date" value="'+esc(cut)+'"></label><label><input type="checkbox" data-extend '+(extend?'checked':'')+'> 到期后按原年率继续试算</label>'+Object.entries(templates).map(([id,ext])=>'<button data-draft="'+esc(id)+'">下载 '+esc(ext.toUpperCase())+' 草稿</button>').join('')+'</div><p>可试算 '+n('subtotal')+' 笔。从取得日起算，默认不超过已知到期日，实际天数 × 本金 × 年率 ÷ 365。未选日期仅算至已知到期日。未核费用、回款及受让对价，正式申报额留空。</p>';
   body+=table('产品 / 合同尾号|客户代号 / 本金（元）|份额 / 取得日|证据'+(calc?'|年率 / 天数|试算利息 / 本息（元）':'')+'|核查事项',rows.filter(x=>calc||x.flags.length).map(x=>'<tr><td>'+esc(x.product)+'<br>'+esc(x.number.slice(-8))+'</td><td>'+esc(x.owner)+'<br>'+(x.principal?money(x.principal):'待核')+'</td><td>'+(x.shares?money(x.shares):'待核')+'<br>'+esc(x.start)+'</td><td>'+link(x.file,'合同 P'+x.page)+(x.copies||[]).map(i=>link(i,'同号合同')).join('')+link(x.proof,x.source)+link(x.accepted,'受理单（非到账）')+link(x.payment,'回单 '+(x.paymentDay||''))+(x.alternatives||[]).map((id,i)=>link(id,'待核回单 '+(i+1))).join('')+'</td>'+(calc?'<td>'+(x.rate?esc(x.rate)+'%':'—')+(x.rpage?' P'+x.rpage:'')+'<br>'+esc(x.days)+'</td><td>'+(x.subtotal?money(x.interest)+'<br>'+money(x.subtotal):'待核')+'</td>':'')+'<td>'+esc(x.flags.join('、')||'待复核')+(key==='tasks'&&items.some(t=>t.id===x.task&&mayHandle(t))?button('办理','edit','link',x.task):'')+'</td></tr>'));
   if(!calc)body='<details><summary>展开核查事项（'+rows.filter(x=>x.flags.length).length+' 笔）</summary>'+body+'</details>'
 }
 return '<section class="card" data-origin><strong>原件建档 · 待核</strong><p>'+summary+(data.unmatched?' · 未配合同 '+data.unmatched+' 份':'')+' '+(key==='checks'?'':button('逐笔核对','nav','link','checks'))+'</p>'+body+'</section>'
}
function bindOrigin(){
 const el=$('[data-origin]');if(!el)return;
 const stamp=generation,field=el.querySelector('[data-cut]');
 if(!field)return;
 const mode=el.querySelector('[data-extend]');
 const query=()=> 'origins?cutoff='+encodeURIComponent(field.value)+'&extend='+Number(mode.checked);
 mode.onchange=field.onchange=async()=>{
   const value=field.value,q=query();
   try{const data=await api(q);if(stamp===generation&&el.isConnected&&query()===q){el.outerHTML=originBlock(current,data,value,mode.checked);bindOrigin()}}catch(e){say(e.message)}
 };
 el.querySelectorAll('[data-draft]').forEach(b=>b.onclick=()=>busy(b,async()=>{
   const res=await api(query()+'&template='+b.dataset.draft,null,true);
   const url=URL.createObjectURL(await res.blob());
   const a=document.createElement('a');a.download='待核草稿.'+b.textContent.split(' ')[1].toLowerCase();a.href=url;a.click();setTimeout(()=>URL.revokeObjectURL(url),30000)
 }))
}


function bindResearch(data){
 const root=$('#productResearch');if(!root)return;
 const products=[...new Set(data.rows.map(x=>x.product))].sort();
 const simple=s=>s.split('·')[0].replace(/\s/g,'');
 let selected=products.includes(filters.get('investProduct'))?filters.get('investProduct'):products[0];
 const htmlLink=(url,label)=>/^https:\/\/[^\s]+$/i.test(url||'')?'<a target="_blank" rel="noopener noreferrer" href="'+esc(url)+'">'+esc(label)+'</a>':esc(label);
 const section=(label,body)=>body?'<details><summary>'+esc(label)+'</summary>'+body+'</details>':'';
 function draw(){
 const {book,runs,sources,results}=data.research;
 const group=k=>(book[k]||[]).filter(x=>simple(x.values[0])===selected);
 const history=group('公开线索'),plans=group('合同与投向'),asks=group('逐项补证');
 const status=runs.find(x=>x.product===selected),r=results[selected];
 const pending=['排队中','调查中'].includes(status?.status);
 const file=(sha,page)=>'<button class="link" data-proof="'+esc(sha)+'" data-page="'+Number(page)+'">'+esc(sources[sha]||'公开原文')+' · 第 '+Number(page)+' 页</button>';
 const evidence=x=>'<p>'+(x.via?'<b>'+esc(x.term)+'</b> · 同文出现 '+file(x.via,x.bridge)+'（产品见第 '+Number(x.start)+' 页）<br>':'')+esc(x.quote)+'<br>'+file(x.sha,x.page)+'</p>';
 const web=r?.web.sources||[];
 const notices=r?.official?.items||[];
 const candidate=(r?.more||[]).map(x=>x.term);
 const unique=[...new Set(candidate)];
 const branch=unique.length?'<div class="scroll"><svg width="670" height="'+(unique.length*40+15)+'" role="img" aria-label="公开文档同现关系，虚线不代表资金流向">'+
 '<text x="8" y="'+(unique.length*20+8)+'" fill="currentColor">'+esc(selected)+'</text>'+
 unique.map((t,i)=>'<path d="M115 '+(unique.length*20+4)+' C180 '+(unique.length*20+4)+' 195 '+(i*40+22)+' 252 '+(i*40+22)+'" stroke="#9c7136" fill="none" stroke-dasharray="5 5"/><text x="264" y="'+(i*40+27)+'" fill="currentColor">'+esc(t)+'　·　另见 '+r.more.filter(x=>x.term===t).length+' 份公开件</text>').join('')+'</svg></div>':'';

 const records=data.rows.filter(x=>x.product===selected);
 const reports=(data.reports[selected]||[]).map((id,i)=>button('报告 '+(i+1),'history','link',id)).join(' ');
 const asset=(book['候选资产']||[]).filter(x=>history.some(y=>y.values.slice(2,5).join('').replace(/\s/g,'').includes(x.values[0].replace(/\s/g,''))));
 const depth=data.research.depth||[];
 const nearby=depth.filter(x=>x.products.includes(selected)),others=depth.filter(x=>!x.products.includes(selected));
 const opt=x=>'<option value="'+esc(x.plan)+'">'+esc(x.plan)+(x.plan===selected?' · 当前产品':x.products.includes(selected)?' · 待核关联':' · 外围')+'</option>';
 const depthPanel='<details id="depthPanel"><summary>追查融资、担保与回款</summary><p>先查持仓，再核交易。下层计划收到的钱不能直接计入客户回款。</p><label>查阅对象　<select id="depthPlan"><option value="">请选择计划</option><optgroup label="本产品及检索候选">'+nearby.map(opt).join('')+'</optgroup><optgroup label="其他计划，尚无本产品关联">'+others.map(opt).join('')+'</optgroup></select></label><div id="depthSteps"></div></details>';
 root.innerHTML='<div class="row"><select id="researchProduct" aria-label="选择信托产品">'+products.map(s=>'<option '+(s===selected?'selected':'')+'>'+esc(s)+'</option>').join('')+'</select><button id="researchStart" class="primary" '+(pending||!plans.length?'disabled':'')+'>主动调查</button></div>'+
 '<p>'+records.length+' 笔合同 · 本金 '+money(records.reduce((n,x)=>n+Number(x.principal||0),0).toFixed(2))+' 元　'+reports+' '+button('逐笔核对','nav','link','checks')+'</p>'+
 plans.map(({values:v})=>'<p><strong>'+esc(v[0])+'</strong><br>合同允许　'+esc(v[5])+'<br>报告披露　'+esc(v[7])+'</p>'+section('合同依据',esc(v[8]))).join('')+
 asks.map(({values:v})=>'<p><strong>下一步 · '+esc(v[0])+'</strong>　'+esc(v[1])+'<br>向'+esc(v[2])+'调取'+esc(v[3])+'。'+esc(v[4])+'</p>').join('')+
 (canEdit()&&asks.length?'<button id="researchTask" class="link">跟进补证</button>':'')+
 '<p id="researchState">'+esc(status?status.status+' · '+status.started.slice(0,16):'尚无调查记录')+'　公开资料仅供核查，不能据此认定本期持仓。</p>'+
 depthPanel+
 (r?'<p>本地提及 '+r.documents+' 份 · 巨潮核读命中 '+web.length+' 份 · '+esc(r.mode)+'</p>'+
 (branch?'<small>同文出现，虚线不代表资金流向</small>'+branch:'')+
 section('受托人公告目录 · '+notices.length+' 条（含历史）',notices.map(x=>'<p>'+esc(x.date)+(x.history?' · 历史 ':' ')+htmlLink(x.url,x.title)+'</p>').join('')+esc(r.official?.missing?.length?'本次仅查各栏目最近六页，历史页另列，仍有缺页。':''))+
 section('主案与主体核查',(r.court?htmlLink(r.court.url,r.court.status)+' · 识别到 '+r.court.files.length+' 个 PDF 链接，需核对动态附件。':'')+esc(data.research.entity||''))+

 section('查看本地命中（最多 24 份）',r.first.map(evidence).join(''))+
 section('继续追查的原文（最多 24 份）',r.more.map(evidence).join(''))+
 section('同一披露主体的其他文件 · 未确认属于本产品',(r.holders||[]).map(x=>'<p>'+esc(x.term)+' · 产品见 '+file(x.via,x.start)+'<br>'+esc(x.quote)+' '+file(x.sha,x.page)+'</p>').join(''))+
 section('联网查询记录',web.map(x=>'<p>'+htmlLink(x.url+'#page='+x.page,x.title+' · 第 '+x.page+' 页')+'<br>'+esc(x.quote)+'</p>').join('')+esc(r.web.notices.join(' ')||'本次查询结束')):'')+
 section('历史调查线索 · '+history.length+' 条',history.map(({values:v,link})=>'<p><b>'+esc(v[0]+' · '+v[1]+' · '+v[2])+'</b><br>'+esc(v[3])+'<br>'+esc(v[4])+' '+htmlLink(link,v[5]+' '+v[7])+'</p>').join(''))+
 section('候选计划涉及的资产 · 归属待核',asset.map(({values:v})=>'<p>'+esc(v.slice(0,7).join(' · '))+'</p>').join(''));
 const chooser=root.querySelector('#depthPlan'),output=root.querySelector('#depthSteps');
 chooser.onchange=async()=>{
   const plan=chooser.value;
   output.textContent=plan?'正在核对原文…':'';
   if(!plan)return;
   try{
     const {payload:d,checked}=await api('investigation?depth='+encodeURIComponent(plan));
     if(!chooser.isConnected||chooser.value!==plan)return;
     const stages=['融资','担保','执行','处置','回款'];
     const needs=['借款或回购合同及放款凭证','担保合同、登记和解除记录','执行裁定、案号和查封清单','成交裁定、拍卖成交款及分配表','计划收款回单、按期分配表及客户到账流水'];
     const lines=stages.map((k,i)=>{
       const hits=d.steps[k]||[];
       const detail=hits.map(x=>'<p><strong>'+esc((x.grade?x.grade+' · ':'')+(x.basis||'摘录')+' · '+x.state)+(d.ocr?.includes(x.sha)?' · 扫描识别待核':'')+'</strong>　'+(x.via?'经 '+esc(x.via)+' 追查':'')+'<br>'+esc(x.quote)+'<br>'+file(x.sha,x.page)+'</p>').join('');
       return '<details><summary>'+k+' · '+(hits.length?hits.length+' 条待核摘录':'待补证')+'</summary>'+detail+'<p>核对材料　'+needs[i]+'</p></details>';
     }).join('');
     const keys=Object.entries(d.keys).map(([k,[sha,p]])=>'<p>'+esc(k)+' '+file(sha,p)+'</p>').join('');
     const totals=(d.distributions||[]).map(x=>'<p>'+esc(x.quote)+' '+file(x.sha,x.page)+'</p>').join('');
     const review=(d.conflicts||[]).map(x=>'<p><strong>'+esc(x.review||'不同金额不一定属于同一口径')+'</strong><br>'+esc(x.quote)+' '+file(x.sha,x.page)+'</p>').join('');
     const parties=section('交易及担保相关主体 · 角色须核对',(d.parties||[]).map(x=>'<p><b>'+esc(x.name)+'</b><br>'+esc(x.quote)+' '+file(x.sha,x.page)+'</p>').join(''));
     const bridges=section('跨文件编号对应 · 同编号仍须核对当事人',d.links.slice(0,40).map(([key,sha,page,other,p])=>'<p>'+esc(key)+'<br>'+file(sha,page)+' ↔ '+file(other,p)+'</p>').join(''));
     output.innerHTML='<p><b>'+esc(plan)+'</b>　'+esc(checked.slice(0,10))+' 核查 · '+(plan===selected?'同名产品，期类另核':nearby.some(x=>x.plan===plan)?'候选关联，持仓未证实':'外围计划，未建立本产品关联')+'</p>'+
      '<p>融资 → 担保 → 执行 → 处置 → 回款　·　B 计划披露，C 编号或扫描待核，D 邻近提及。等级只针对单条摘录。</p>'+
      section('同页多笔金额，须核对口径',review)+parties+lines+section('清算报告 · 计划级收益，版本不得加总',totals)+section('案号、合同及权证编号',keys)+bridges+
      '<p><b>本案客户实际回款　待核</b>　未将上游付款、处置价或计划分配自动入账。</p>';
   }catch(e){output.textContent=e.message}
 };
 const taskButton=root.querySelector('#researchTask');
 if(taskButton)taskButton.onclick=async()=>{try{
   const product=selected,title=product+' · 核对本期持仓及划付凭证';
   const open=(await api('list/tasks')).items.find(t=>t.title===title&&t.status!=='已完成');
   if(!root.isConnected||selected!==product)return;
   if(open){await nav('tasks');say('已存在同一补证事项');return}
   await editWork(null);
   if(!root.isConnected||!dialog.open)return;
   dialog.querySelector('[name=title]').value=title;
   dialog.querySelector('[name=node]').value='property-evidence';
   const reason=dialog.querySelector('[name=reason]');
   if(reason)reason.value=asks.map(x=>x.values[0]+' · '+x.values[3]).join('；').slice(0,500)
 }catch(e){say(e.message)}};
 root.querySelector('select').onchange=e=>{selected=e.target.value;filters.set('investProduct',selected);draw()};
 root.querySelector('#researchStart').onclick=async e=>{
   e.target.disabled=true;
   try{const result=await api('investigation',{product:selected});await refresh();say(result.queued?'已安排调查':'已有近期调查，三分钟内不重复提交')}catch(x){say(x.message);e.target.disabled=false}
 };
 root.onclick=async ev=>{const b=ev.target.closest('[data-proof]');if(!b)return;
   try{
    const res=await api('investigation?sha='+b.dataset.proof,null,true);
    if(!root.isConnected)return;
    if(res.headers.get('content-type').includes('pdf')){
      const url=URL.createObjectURL(await res.blob());window.open(url+'#page='+b.dataset.page,'_blank','noopener');setTimeout(()=>URL.revokeObjectURL(url),90000);
    }else{
      const v=await res.json();dialog.innerHTML='<button class="link" data-action="close">关闭</button><p>'+esc(v.text)+'</p>';dialog.querySelector('button').onclick=()=>dialog.close();dialog.showModal()
    }
   }catch(x){say(x.message)}
 };
 }
 async function refresh(){const latest=await api('investigation');if(root.isConnected){data.research=latest;draw()}}
 draw();
 const timer=setInterval(async()=>{
   if(!root.isConnected){clearInterval(timer);return}
   if(data.research.runs.some(x=>['排队中','调查中'].includes(x.status)))try{const latest=await api('investigation');if(root.isConnected&&JSON.stringify(latest.runs)!==JSON.stringify(data.research.runs)){data.research=latest;draw()}}catch{clearInterval(timer)}
 },8000)
}
