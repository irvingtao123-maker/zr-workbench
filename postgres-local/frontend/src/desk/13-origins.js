function originPayOptions(x){
 const owner=x.owner||x.ownerCandidate;
 return (x.paymentCandidates||[]).filter(p=>owner&&p.payer===owner&&ledgerCents(p.remaining??p.value)>0n&&
   (x.source!=='转让'||(p.payee&&p.payee===x.priorHolder))&&
   (p.allocatable||(p.eligible&&ledgerCents(p.remaining??p.value)===ledgerCents(p.value))));
}
function originSplit(f){
 const total=ledgerCents(f.dataset.due);
 let used=0n;
 const allocations=[];
 for(const item of f.querySelectorAll('[data-portion]')){
   if(!item.value&&!item.validity.badInput)continue;
   if(!item.validity.valid||!/^\d+(?:\.\d{1,2})?$/.test(item.value))throw Error('请填写正数金额，最多两位小数，且不能超过该笔余额。');
   const value=ledgerCents(item.value);
   if(value<=0n||value>ledgerCents(item.max))throw Error('请核对单笔可分摊额度。');
   allocations.push({id:item.dataset.portion,portion:ledgerFixed(value)});
   used+=value;
 }
 const left=total-used;
 const message=left>0n?'还差 '+money(ledgerFixed(left))+' 元':left<0n?'超出 '+money(ledgerFixed(-left))+' 元':'已足额';
 return {allocations,left,message:'已分摊 '+money(ledgerFixed(used))+' 元 · '+message}
}
function originReviewNotice(data){
 const retired=data?.retiredReviews;
 if(!retired?.length)return '';
 return '<p role="status">原复核依据已变化，需重核。当前不计入 '+retired.length+' 笔，请核对合同或压缩包版本。合同尾号 '+retired.map(number=>esc(number.slice(-8))).join('、')+'。</p>'
}
function originBlock(key,data,cut='',extend=false){
 const {rows,total,reports,templates}=data;
 if(key==='trace'&&data.research)return '<section data-origin class="card" id="productResearch"></section>';
 const notice=key==='checks'?originReviewNotice(data):'';
 if(!rows.length)return notice;
 const n=k=>rows.filter(x=>x[k]).length;
 const link=(id,label)=>id?button(label,'history','link',id):'';
 const detail=['checks','claims','trace','review','tasks'].includes(key);
 const compact=key==='claims'&&!data.legacy;
 const checking=key==='checks';
 const proofLinks=x=>(x.copies||[]).map(i=>link(i,'同号合同')).join('')+link(x.proof,x.source)+
   (x.contractTag&&x.proof&&!x.conflicts?.length?'<small>合同核验码一致</small>':'')+
   link(x.accepted,'受理单（非到账）')+link(x.payment,'回单 '+(x.paymentDay||''));
 const table=(head,body)=>'<div class="scroll"><table><thead><tr>'+head.split('|').map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+body.join('')+'</tbody></table></div>';
 const reviewLink=x=>{
   const v=x.review;if(!v)return '';
   if(x.legacyReason)return '<small>'+esc(x.legacyReason)+'</small>';
   const waiting=v.state==='待律师复核',role=waiting&&(user.level==='lawyer'||user.teamWork===true);
   const customer=x.owner||x.ownerCandidate;
   const ready=customer&&x.trustee&&x.subtotal&&x.proof&&x.shares&&(x.source==='转让'?x.fullTransfer&&x.price&&x.acquired&&x.priorHolder&&!x.proofChoices?.length:ledgerCents(x.principal)===ledgerCents(x.shares))&&!x.conflicts?.length&&originPayOptions(x).length;
   const label=v.state==='通过'?'已复核 '+money(v.fields.amount)+' 元 · '+(x.postedSeq?'已入账 #'+x.postedSeq:'等待入账核对'):v.state;
   return '<div><span class="reviewState">'+esc(label)+'</span>'+(v.reason?'<small>'+esc(v.reason)+'</small>':'')+
      (['checks','claims'].includes(key)&&v.state!=='通过'&&role===waiting&&!data.pending&&(role?v.canReview:canEdit()&&ready)?'<button class="link" data-origin-review="'+esc(x.number)+'">'+(role?'独立复核':'提交复核')+'</button>':'')+'</div>'
 };
 const conflicts=x=>(x.conflictSources||[]).map(c=>
    Object.entries(c.amountChoices||{}).map(([v,n])=>link(c.file,(c.amountContexts?.[v]||money(v)+' 元')+' · P'+n)).join('')+
    (c.rateChoices||[]).map(t=>link(c.file,(t.kind||'')+t.rate+'% · P'+t.page+(t.period?' · '+t.period:''))).join('')
 ).join('')+(x.conflicts?.length?(x.periodChoices||[]).map(t=>link(t.file,t.field+' '+(t.value||'日期待核')+' · P'+t.page)).join(''):'')+
   (x.trusteeFile?link(x.trusteeFile,x.trustee+' · P'+x.trusteePage):'')+
   (x.prioritySources||[]).map(t=>link(t.file,t.clause+' · P'+t.page)).join('')+
   (x.incompleteFiles||[]).map(id=>link(id,'解析不完整，补传原件')).join('')+
   (x.basisChoices||[]).map(t=>link(t.file,'计息基数 '+t.value+' · P'+t.page)).join('')+
   (x.ownerSources||[]).map(t=>link(t.file,t.owner+' · '+t.locator)).join('')+
   (x.applicationSources||[]).map(t=>link(t.file,'转让申请'+(t.requested?' '+money(t.requested)+' 份':'')+' · P'+t.page)).join('')+
   (x.priceSources||[]).map(t=>link(t.file,'转让对价 '+money(t.value)+' 元 · P'+t.page)).join('')+
   (x.unitConflicts||[]).map(t=>link(t.file,'核对读数 '+esc(t.value)+' · P'+t.page)).join('')+
   (x.verifiedPrincipal?link(x.file,'每份本金 '+money(x.unitPrincipal)+' 元 · P'+x.unitPage)+link(x.assignedFile,'全部受让 · 协议 P'+x.assignedPage):'')+
   (x.unconfirmedDebits||[]).map(t=>link(t.file,'同户同额去账 '+t.day+' · 未确认份额')).join('')+
   (x.transferDebit?link(x.transferDebit,'受让付款 · 待核'):'')+
   (x.feeAward?link(x.feeAward.file,'核对费用承担 '+money(x.feeAward.value)+' 元 · P'+x.feeAward.page):'')+
   (x.feeSources?.length?'<details><summary>费用依据 · '+x.feeSources.length+' 项待核</summary>'+x.feeSources.map(t=>link(t.file,t.kind+' '+money(t.value)+' 元 · P'+t.page)).join('')+link(x.feeSources[0].bridgeFile,'诉状合同依据')+'<small>仅证明开票或预交，未计入申报。</small></details>':'')+
   (x.rateHints||[]).map(t=>link(t.file,'拟认购 '+money(t.units)+' 份 · 参考 '+t.quotedRate+'% · P'+t.page)).join('');
 const customerLabel=x=>(x.review?.state==='通过'?esc(x.review.fields.owner):esc(x.owner||(x.ownerCandidate?x.ownerCandidate+' · 待核':null)))+(x.source==='转让'&&x.priorHolder?'<small>转让方 '+esc(x.priorHolder)+'</small>':'');
 const locked=x=>['通过','待律师复核'].includes(x.review?.state);
 const rateInfo=x=>{
   if(!cut&&!extend&&locked(x)){
     const f=x.review.fields;
     return {rate:esc(f.rate)+'%',source:'',days:esc((Date.parse(f.until)-Date.parse(f.start))/86400000),
       interest:money(f.interest),subtotal:money(ledgerFixed(ledgerCents(f.principal)+ledgerCents(f.interest))),
       note:'<small>'+(x.review.state==='通过'?'已复核':'已送审')+' · 不含费用</small>'};
   }
   return {rate:x.rate?esc(x.rate)+'%':'—',source:x.rpage?'P'+esc(x.rpage):'',days:esc(x.days),
     interest:money(x.interest),subtotal:x.subtotal?money(x.subtotal):'',note:''};
 };
 const calculation=x=>{
   const c=rateInfo(x);
   return '<td>'+c.rate+(c.source?' '+c.source:'')+'<br><span class="checkDays">'+c.days+'</span></td><td>'+
     (c.subtotal?c.interest+'<br>'+c.subtotal:'待核')+(c.note?'<br>'+c.note:'')+'</td>';
 };
 const details=x=>{
   if(!locked(x))return esc(x.flags.join('、')||'待复核');
   const f=x.review.fields;
   return '<small>截至 '+esc(f.until)+' · 利息 '+money(f.interest)+' · 费用 '+money(f.fee)+'</small>';
 };
 const candidates=(x,expanded=false)=>{
   const wrap=(name,links)=>expanded?links:'<details><summary>'+name+'</summary>'+links+'</details>';
   if(locked(x)){
     const f=x.review.fields;
     const parts=f.allocations||[{id:f.payment,portion:x.source==='转让'?x.price:x.principal}];
     return wrap((x.postedSeq?'采信':'送审')+'流水 · '+parts.length+' 笔',parts.map(t=>{
       const p=x.paymentCandidates.find(q=>q.id===t.id);
       return p?link(p.file,p.day+' · '+p.locator+' · 本笔 '+money(t.portion)+' 元'):'';
     }).join(''));
   }
   return x.paymentCandidates?.length?wrap('流水候选 · '+x.paymentCandidates.length,x.paymentCandidates.map(p=>link(p.file,p.day+' · '+money(p.value)+' · '+p.locator+' · '+(p.payer?p.payer+' · ':'')+(p.allocatable?(p.id===x.paymentId?'本笔建议 · ':p.eligible?'':p.reason+' · ')+'可分摊 '+money(p.remaining??p.value)+' 元':p.reason))).join('')):'';
 };
 const pending=(data.pending?'尚有 '+data.pending+' 份未完成建档，完成前暂停送审。':'')+(data.storedOnly?.length?'<details><summary>仅存储 '+data.storedOnly.length+' 份，未纳入申报</summary>如涉及申报，请在项目资料中上传拆分件或 PDF 版本。'+data.storedOnly.map((id,i)=>link(id,'附件 '+(i+1))).join('')+'</details>':'');
 const confirmed=(data.confirmed?' · 已复核 '+data.confirmed+' 笔，申报额 '+money(data.confirmedTotal)+' 元 · 已入账 '+data.posted+' 笔':'');
 const unmatched=(data.unmatched?' · 未配合同 '+data.unmatched+' 份':'');
 const payments=rows.filter(x=>!locked(x)&&x.payment).length;
 const summary='合同 '+rows.length+' 笔 · 原件识别本金（与台账不叠加） '+money(total)+' 元 · 份额凭证 '+n('shares')+' 笔 · 单笔付款候选 '+payments+' 笔'+confirmed;
 const group=new Map();
 for(const x of rows){if(!group.has(x.product))group.set(x.product,[]);group.get(x.product).push(x)}
 const fresh=rows.filter(x=>!x.legacyReason);
 const households=data.households||[];
 const canDraft=households.length>0&&!data.pending;
 const canFinal=canDraft&&data.confirmed===fresh.length&&data.posted===data.confirmed;
 const groups=!households.length?'<small>导出前请补齐申报人、受托人及完整依据。</small>':
   '<label>申报人<select data-household>'+(households.length>1?'<option value="">请选择申报人</option>':'')+
   households.map(h=>'<option value="'+esc(h.file)+'">'+esc(h.owner+' · '+h.trustee)+'</option>').join('')+'</select></label>';
 let body='';
 if(key==='trace'){
   body='<p>按合同笔数核对，下游实际投向须另查划付凭证。</p>'+table('产品|合同|份额凭证|付款待核候选|复核入账|管理报告',[...group].map(([p,a])=>'<tr><td>'+esc(p)+'</td><td>'+a.length+'</td><td>'+a.filter(x=>x.shares).length+'</td><td>'+a.filter(x=>!locked(x)&&x.payment).length+'</td><td>'+a.filter(x=>x.postedSeq).length+'</td><td>'+(reports[p]||[]).map((id,i)=>link(id,'报告 '+(i+1))).join(' ')+'</td></tr>'))
 }else if(detail){
   const calc=['checks','claims'].includes(key);
   if(calc){
     const rules='从取得日起算，默认不超过已知到期日，实际天数 × 本金 × 年率 ÷ 计息年基数。未识别基数时暂按 365 天试算，送审前核对。未选日期时，已送审或复核的行显示提交时的本息，其余试算至已知到期日。试算不含费用，复核金额以签核时的截止日和费用为准。';
     const count='可试算 '+n('subtotal')+' 笔';
     const cutoff='<span class="cutPicker"><input data-cut type="date" value="'+esc(cut)+'"'+(cut?'':' data-empty')+'><span aria-hidden="true">选择日期</span></span>';
     body='<div class="row originOptions"><label>试算截止日 '+cutoff+'</label><label><input type="checkbox" data-extend '+(extend?'checked':'')+'> 到期后按原年率继续试算</label>'+(Object.keys(templates).length?groups:'')+(canDraft?Object.entries(templates).map(([id,ext])=>'<span>'+esc(data.templateNames?.[id]||'')+'</span><button data-draft="'+esc(id)+'">下载 '+esc(ext.toUpperCase())+' 草稿</button>'+(data.draftReasons?.[id]?'<small>'+esc(data.draftReasons[id])+'</small>':canFinal?'<button data-draft="'+esc(id)+'" data-final="1">下载 '+esc(ext.toUpperCase())+' 复核版</button>':'')).join(''):'')+
       (checking?'<div class="bookRule"><span>'+count+'</span><details data-check-rule><summary>试算规则'+uiIcon('chevron-down',14)+'</summary><p>'+rules+'</p></details></div></div>':
        compact?'<div class="bookRule"><span>'+count+'</span><button type="button" class="link" aria-expanded="false" aria-controls="book-formula" data-book-rule>试算规则'+uiIcon('chevron-down',14)+'</button></div></div><p hidden id="book-formula">'+rules+'</p>':'</div><p>'+count+'。'+rules+'</p>');
   }
   if(calc&&data.legacy)body+='<p>本表有 '+(rows.length-fresh.length)+' 笔须回原台账核对，新增原件单独送审和导出。两份台账的本金请勿直接相加。</p>';
   if(calc&&fresh.some(x=>!x.owner&&!x.ownerCandidate))
     body+='<details><summary>如何补充匿名客户代号</summary><button type="button" class="link" data-alias-list>下载待补合同清单</button><p>请上传有依据的脱敏对照表。首行写“客户代号对照表”，次行起每笔一行，例如“合同编号：完整编号，客户代号：T-001”。Excel 从第二行 A、B 列分别写“合同编号”“客户代号”，第三行起填数据。使用台账中的完整编号，同一人沿用同一代号。缺少依据时保留待核，请勿填写真实姓名或证件号码。</p></details>';
   if(compact)body+=rawLedgerTable(rows,{customerLabel,link,rateInfo,reviewLink,details,candidates,conflicts,locked,proofLinks});
   else if(checking)body+=table('产品 / 尾号|客户 / 本金（元）|份额 / 取得日|证据|年率 / 天数|利息 / 本息（元）|核查事项',rows.map(x=>{
     const sources=proofLinks(x)+candidates(x)+conflicts(x);
     const expand=sources?'<details data-check-evidence><summary>证据明细'+uiIcon('chevron-down',14)+'</summary><div>'+sources+'</div></details>':'';
     return '<tr data-origin-number="'+esc(x.number)+'" data-origin-seq="'+esc(x.postedSeq??'')+'">'+
       '<td><b>'+esc(x.product)+'</b><small>'+esc(x.number.slice(-8))+'</small></td>'+
       '<td>'+customerLabel(x)+'<small>'+(x.principal?money(x.principal):'待核')+'</small></td>'+
       '<td>'+(x.shares?money(x.shares):'待核')+'<small>'+esc(x.source==='转让'?x.acquired:x.start)+'</small></td>'+
       '<td>'+link(x.file,'合同 P'+x.page)+expand+'</td>'+calculation(x)+
       '<td>'+reviewLink(x)+(locked(x)?details(x):x.flags.length?'<small class="checkFlag">'+details(x)+'</small>':x.review?'':'<small>待复核</small>')+'</td></tr>';
   }));
   else body+=table('产品 / 尾号|客户 / 本金（元）|份额 / 取得日|证据'+(calc?'|年率 / 天数|利息 / 本息（元）':'')+'|核查事项',rows.filter(x=>calc||(!x.postedSeq&&x.flags.length)).map(x=>'<tr data-origin-number="'+esc(x.number)+'" data-origin-seq="'+esc(x.postedSeq??'')+'"><td>'+esc(x.product)+'<br>'+esc(x.number.slice(-8))+'</td><td>'+customerLabel(x)+'<br>'+(x.principal?money(x.principal):'待核')+'</td><td>'+(x.shares?money(x.shares):'待核')+'<br>'+esc(x.source==='转让'?x.acquired:x.start)+'</td><td>'+link(x.file,'合同 P'+x.page)+proofLinks(x)+candidates(x)+conflicts(x)+'</td>'+(calc?calculation(x):'')+'<td>'+reviewLink(x)+details(x)+(key==='tasks'&&items.some(t=>t.id===x.task&&mayHandle(t))?button('办理','edit','link',x.task):'')+'</td></tr>'));
   if(!calc)body='<details><summary>展开核查事项（'+rows.filter(x=>!x.postedSeq&&x.flags.length).length+' 笔）</summary>'+body+'</details>'
 }
 if(compact||checking){
   const notices=pending+confirmed+unmatched;
   return '<section data-origin class="'+(checking?'card checkOrigin':'bookOrigin')+'"><div class="bookTitle">'+uiIcon('files',14)+'原件建档</div>'+notice+
     '<div class="bookTop"><span>原件识别本金（与台账不叠加）（元） <strong>'+money(total)+'</strong></span>'+
     '<div><span>合同 <b>'+rows.length+'</b> 笔</span><span>份额凭证 <b>'+n('shares')+'</b> 笔</span>'+
     '<span>单笔付款候选 <b>'+payments+'</b> 笔</span></div></div>'+
     (notices?'<div class="bookNotice">'+notices+'</div>':'')+body+'</section>';
 }
 if(key==='home')return homeOrigin(data,pending,confirmed,unmatched,n('shares'),payments);
 return '<section class="card" data-origin><strong>原件建档</strong>'+notice+'<div>'+pending+summary+unmatched+' '+
   (key==='checks'?'':button('逐笔核对','nav','link','checks'))+'</div>'+body+'</section>'
}
function checkViewState(el){
 const scroll=el.querySelector('.scroll');
 const expanded=new Map();
 for(const row of scroll.querySelectorAll('tr[data-origin-number]:has(details[open])')){
   expanded.set(row.dataset.originNumber,new Set(Array.from(row.querySelectorAll('details[open] > summary'),s=>s.textContent)));
 }
 return {expanded,top:scroll.scrollTop,rule:el.querySelector('[data-check-rule]').open};
}
function bindOrigin(data,view){
 const el=$('[data-origin]');if(!el)return;
 const stamp=generation,field=el.querySelector('[data-cut]');
 if(!field)return;
 if(el.classList.contains('bookOrigin'))bindLedgerDetails(el,view);
 if(view&&el.classList.contains('checkOrigin')){
   el.querySelector('[data-check-rule]').open=view.rule;
   for(const row of el.querySelectorAll('tr[data-origin-number]')){
     const open=view.expanded.get(row.dataset.originNumber);
     if(open)for(const summary of row.querySelectorAll('details summary'))if(open.has(summary.textContent))summary.parentElement.open=true;
   }
   el.querySelector('.scroll').scrollTop=view.top;
 }
 const aliases=el.querySelector('[data-alias-list]');
 if(aliases)aliases.onclick=()=>{
   if(stamp!==generation||!el.isConnected)return;
   const lines=data.rows.filter(x=>!x.owner&&!x.ownerCandidate&&!x.legacyReason)
       .map(x=>'合同编号：'+x.number+'，客户代号：');
   const a=document.createElement('a');
   a.href=URL.createObjectURL(new Blob(['客户代号对照表\r\n'+lines.join('\r\n')],{type:'text/plain;charset=utf-8'}));
   a.download='客户代号对照表.txt';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)
 };
 const mode=el.querySelector('[data-extend]');
 const query=()=> 'origins?cutoff='+encodeURIComponent(field.value)+'&extend='+Number(mode.checked);
 const displayed=query(),project=selectedProject,epoch=authEpoch;
 const disableActions=()=>{
   field.toggleAttribute('data-empty',!field.value&&!field.validity.badInput);
   for(const btn of el.querySelectorAll('[data-origin-review],[data-draft]'))btn.disabled=true;
 };
 field.oninput=mode.oninput=disableActions;
 mode.onchange=field.onchange=async()=>{
   disableActions();
   const value=field.value,q=query();
   try{const data=await api(q);if(stamp===generation&&el.isConnected&&query()===q){const view=el.classList.contains('checkOrigin')?checkViewState(el):ledgerViewState(el);
     el.outerHTML=originBlock(current,data,value,mode.checked);bindOrigin(data,view)}}catch(e){say(e.message)}
 };
 el.querySelectorAll('[data-origin-review]').forEach(b=>b.onclick=()=>{
    if(!el.isConnected||project!==selectedProject||epoch!==authEpoch||displayed!==query()||b.disabled)return;
    const x=data.rows.find(x=>x.number===b.dataset.originReview),v=x.review,lawyer=v.state==='待律师复核'&&(user.level==='lawyer'||user.teamWork===true);
    const info='<p>'+esc(x.product)+'　'+esc(x.number)+'</p><p>申报相对方 '+esc(x.trustee||'待核')+'</p><p>本金 '+esc(x.principal||'待核')+' 元，年率 '+esc(x.rate||'待核')+'%，年基数 '+esc(x.basis||'365（默认，须核对）')+' 天</p>'+
      (x.source==='转让'?'<p>受让人 '+esc(x.owner)+' 向 '+esc(x.priorHolder)+' 支付转让对价 '+money(x.price)+' 元，受让 '+esc(x.shares)+' 份，确认日 '+esc(x.acquired)+'</p>':'');
    const customer=x.owner||x.ownerCandidate;
    const chosen=originPayOptions(x);
    const reason='<label>核对依据与意见<textarea name="reason" required minlength="5" maxlength="500"></textarea></label>';
    const award=x.feeAward;
    const proof=award?'<p>费用承担依据 · 第 '+esc(award.page)+' 页 · '+money(award.value)+' 元。请在台账中打开依据核对。</p>':'';
    if(lawyer){
      const y=v.fields;
      const detail=(y.allocations||[{id:y.payment,portion:y.price||y.principal}]).map(a=>{
        const p=x.paymentCandidates.find(c=>c.id===a.id);
        return '<p>'+esc(p.day)+' · '+esc(p.payer)+' · '+esc(p.locator)+'　流水 '+money(p.value)+' 元，采信 <b>'+money(a.portion)+' 元</b>'+button('查原件','history','link',p.file)+'</p>'
      }).join('');
      modal('复核申报金额','originDecision',info+proof+'<p>'+esc(y.owner)+' · '+esc(y.start)+' 至 '+esc(y.until)+' · 利息 '+money(y.interest)+' · 费用 '+money(y.fee)+' · 申报额 '+money(y.amount)+'</p>'+detail+'<p>经办意见　'+esc(v.reason)+'</p><label>复核结论<select name="decision" required><option value="">请选择</option><option>通过</option><option>退回</option></select></label>'+reason,x.number,'确认复核')
    }else{
      if(!x.trustee||!x.subtotal||!x.proof||!chosen.length||x.conflicts?.length)return modal('暂不能提交','',info+'<p>须有份额依据、有效计息区间和可匹配的付款凭证。'+esc(x.flags.join('、'))+'</p>','','')
      const payable=x.source==='转让'?x.price:x.principal;
      const proposed=chosen.find(p=>p.id===x.paymentId&&p.eligible&&ledgerCents(p.remaining??p.value)===ledgerCents(payable));
      const split=chosen.every(p=>p.allocatable)&&(chosen.length>1||!chosen[0].eligible||ledgerCents(chosen[0].value)!==ledgerCents(payable));
      const payments=split?'<p>按实际去账分摊，未用的流水留空。多份合同共用一笔时只填本合同金额。</p>'+chosen.map(p=>
        '<label>'+esc(p.day)+' · '+esc(p.locator)+' · 流水 '+money(p.value)+' 元，可用 '+money(p.remaining??p.value)+' 元<input type="number" min="0.01" step="0.01" max="'+esc(p.remaining??p.value)+'" placeholder="本合同分摊（元）" '+(p===proposed?'value="'+esc(payable)+'" ':'')+'data-portion="'+esc(p.id)+'"></label>').join('')+'<p role="status" data-split-total></p>':
        '<label>采信流水<select required name="payment"><option value="">请选择</option>'+chosen.map(p=>'<option '+(p===proposed?'selected ':'')+'value="'+esc(p.id)+'">'+esc(p.day+' · '+money(p.value)+' · '+p.locator+' · '+p.payer+' · '+p.reason)+'</option>').join('')+'</select></label>';
      modal('提交复核','originDecision',info+'<p>'+esc(x.start)+' 至 '+esc(x.until)+' · 利息 '+money(x.interest)+' 元</p>'+
        input('owner',x.ownerCandidate?'客户代号 · 对照表待核':'客户代号','text','required readonly value="'+esc(customer||'')+'"')+
        (proposed?'<p>已按同户、产品、金额与日期预选 '+esc(proposed.day)+' 的去账，请核对后提交。</p>':'')+payments+
        '<input type="hidden" name="displayUntil" value="'+esc(x.until)+'"><input type="hidden" name="displayInterest" value="'+esc(x.interest)+'">'+
        (award?proof+'<label>费用计入（元）<select name="fee" required><option value="">请选择</option><option value="0">不计入</option><option value="'+esc(award.value)+'">已核对承担依据，计入 '+money(award.value)+'</option></select></label><input type="hidden" name="feeFile" value="'+esc(award.file)+'">':
          '<p>未匹配费用承担依据，费用暂计 0 元。预缴或开票材料仅供核对。</p><input type="hidden" name="fee" value="0">')+reason+
        '<input type="hidden" name="decision" value="待律师复核">',x.number,'提交复核')
      if(split){
        const f=dialog.querySelector('form'),sum=f.querySelector('[data-split-total]'),submit=f.querySelector('.primary');
        f.dataset.due=payable;
        f.oninput=()=>{
          submit.disabled=true;
          try{const v=originSplit(f);sum.textContent=v.message;submit.disabled=v.left!==0n}
          catch(e){sum.textContent=e.message}
        };
        f.oninput()
      }
    }
    Object.assign(dialog.querySelector('form').dataset,{rev:v.rev,fingerprint:v.fingerprint,query:displayed})
 });
 el.querySelectorAll('[data-draft]').forEach(b=>b.onclick=()=>busy(b,async()=>{
   const selector=el.querySelector('[data-household]'),group=selector?.value;
   if(!group){say('请先选择申报人');selector?.focus();return}
   const current=()=>el.isConnected&&project===selectedProject&&epoch===authEpoch&&displayed===query()&&group===selector.value;
   if(!current())return;
   const res=await api(query()+'&template='+b.dataset.draft+'&group='+encodeURIComponent(group)+'&scope='+encodeURIComponent(data.exportScope)+(b.dataset.final?'&confirmed=1':''),null,true);
   const blob=await res.blob();
   if(!current())return;
   const url=URL.createObjectURL(blob);
   const a=document.createElement('a');a.download=(b.dataset.final?'复核申报表.':'待核草稿.')+b.textContent.split(' ')[1].toLowerCase();a.href=url;a.click();setTimeout(()=>URL.revokeObjectURL(url),30000)
 }))
}


function bindResearch(data){
 const root=$('#productResearch');if(!root)return;
 let firstSelection=data.firstSelection;
 delete data.firstSelection;
 const simple=s=>s.split('·')[0].replace(/\s/g,'');
 const graph=$('#traceSankey');
 if(!graph){root.remove();return}
 // One authoritative contract/tranche selector drives the chart, evidence and investigation.
 let selected=null,scope=null,past=null;
 const index=data.research.catalog?data.research:null;
 const stamp=generation,batchPath='investigation?view=products';
 let scheduled=false;
 function prepareOtherSelections(){
   if(scheduled||!index||typeof queueIdleRead!=='function'||stamp!==generation||
      !root.isConnected||graph.traceDeferred==null||!canReadFile()||
      (selected&&data.research===index))return;
   scheduled=true;
   const count=Object.keys(index.catalog).length;
   if(graph.traceDeferred>0&&graph.traceDeferred<=64)queueIdleRead('trace/scope?pick=all');
   if(count>1&&count<=16)queueIdleRead(batchPath);
 }
 function readyProduct(key){
   // Never wait for all investigations to finish when the user wants one.
   const batch=typeof peekIdleRead==='function'&&peekIdleRead(batchPath);
   if(!batch?.catalog||!batch.products||!Object.hasOwn(batch.products,key)||
      JSON.stringify(batch.rows)!==JSON.stringify(index.rows))return null;
   const names=Object.keys(index.catalog);
   if(names.length!==Object.keys(batch.catalog).length||
      names.some(name=>!Object.hasOwn(batch.catalog,name)||batch.catalog[name]!==index.catalog[name]))return null;
   const item=batch.products[key];
   if(item?.key!==key||!Array.isArray(item.runs)||!item.book||!item.results||!item.sources||
      item.runs.some(r=>r.product!==selected||['排队中','调查中'].includes(r.status)))return null;
   // The depth dialog may extend the source labels for this view.
   return {...item,sources:{...item.sources}};
 }
 let detailRequest=null,unavailable=false;
 async function readSelection(signal){
   if(!index)return api('investigation');
   const key=Object.hasOwn(index.catalog,selected)?index.catalog[selected]:null;
   if(!key)throw Error('调查范围发生变化，请刷新重试');
   const once=firstSelection;
   firstSelection=null;
   const pending=once?await once:null;
   if(signal?.aborted){pending?.cancel();signal.throwIfAborted()}
   let result;
   if(pending?.key===key){
     signal?.addEventListener('abort',pending.cancel,{once:true});
     try{result=await pending.result}finally{signal?.removeEventListener('abort',pending.cancel)}
   }else{
     pending?.cancel();
     // Refreshes after an explicit investigation and polling always read live.
     result=(signal&&readyProduct(key))||
       await api('investigation?view=product&key='+encodeURIComponent(key),undefined,false,false,2,signal);
   }
   if(result.key!==key)throw Error('产品已更新，请刷新重试');
   return {...index,...result};
 }
 async function loadSelection(){
   detailRequest?.abort();
   const request=detailRequest=new AbortController();
   data.research=index;unavailable=false;
   draw();
   try{
     const detail=await readSelection(request.signal);
     if(!root.isConnected||request.signal.aborted)return;
     data.research=detail;
   }catch(e){
     if(!root.isConnected||request.signal.aborted)return;
     unavailable=true;
   }finally{
     if(detailRequest===request)detailRequest=null;
   }
   draw();
   prepareOtherSelections();
 }
 function select(item){
   const changed=scope?.key!==item?.key;
   if(changed)past=null;
   scope=item;
   const product=researchProduct(data.rows,index||data.research,item);
   const reload=changed||product!==selected;
   selected=product;
   if(index&&reload){
     detailRequest?.abort();
     data.research=index;
     past=null;
     if(selected)return loadSelection();
     firstSelection?.then(p=>p?.cancel());
     firstSelection=null;
   }
   draw();
   prepareOtherSelections();
 }
 graph.addEventListener('trace-selection',e=>select(e.detail));
 graph.after(root);
 root.tabIndex=-1;
 const htmlLink=(url,label)=>/^https:\/\/[^\s]+$/i.test(url||'')?'<a target="_blank" rel="noopener noreferrer" href="'+esc(url)+'">'+esc(label)+'</a>':esc(label);
 const section=(label,body)=>body?'<details><summary>'+esc(label)+'</summary>'+body+'</details>':'';
 function exactPrincipal(rows){
   return money(ledgerFixed(rows.reduce((sum,row)=>sum+ledgerCents(row.principal),0n)));
 }
 function draw(){
 // Re-query the slot when a payment selection rebuilds the Sankey shell.
 const toolbar=$('#flowResearch');
 root.hidden=!selected;
 if(!selected){
   root.replaceChildren();toolbar.replaceChildren();
   const ledger=data.research.ledger;
   if(!scope&&ledger?.lines)toolbar.textContent='台账本金 · '+ledger.lines+' 笔　'+money(ledger.principal)+' 元';
   return
 }
 const source=scope.file?data.rows:(data.research.rows?.length?data.research.rows:data.rows);
 const records=source.filter(x=>x.product===selected&&(scope.file?x.file===scope.file:x.series===scope.key));
 const principal=records.every(x=>x.principal!=null)&&records.length?exactPrincipal(records):'待核';
 const totals='<div class="researchTotals"><span>'+(scope.file?(records[0]?.postedSeq?'所选合同本金':'原件本金（待核）'):'所选期类本金')+'</span><strong>'+esc(principal)+'</strong><span>元</span><span class="researchCount">'+records.length+(scope.file?' 笔合同':' 笔申报')+'</span></div>';
 if(index&&data.research===index){
   toolbar.innerHTML=totals+'<div class="researchActions">'+button('逐笔核对','nav','link','checks')+'<button type="button" id="researchStart" disabled>调查资料待载入</button></div>';
   root.innerHTML='<h3>产品调查 · '+esc(scope.name)+'</h3>'+(unavailable?
     '<p role="alert">当前产品的调查资料暂不可用。</p><button type="button" id="researchRetry">重新载入调查</button>':
     '<p role="status">正在载入当前产品的调查资料…</p>');
   if(unavailable)root.querySelector('#researchRetry').onclick=loadSelection;
   return;
 }
 const {book,runs,sources,results,previous=[]}=data.research;
 const group=k=>(book[k]||[]).filter(x=>simple(x.values[0])===selected);
 const history=group('公开线索'),plans=group('合同与投向'),asks=group('逐项补证');
 const latest=runs.find(x=>x.product===selected),status=past||latest;
 const r=past?.result||(Object.hasOwn(results,selected)?results[selected]:null);
 const pending=['排队中','调查中'].includes(latest?.status);
 const file=(sha,page)=>'<button class="link" data-proof="'+esc(sha)+'" data-page="'+Number(page)+'">'+esc(past?.sources?.[sha]||sources[sha]||'公开原文')+' · 第 '+Number(page)+' 页</button>';
 const evidence=x=>'<p>'+(x.via?'<b>'+esc(x.term)+'</b> · 同文出现 '+file(x.via,x.bridge)+'（产品见第 '+Number(x.start)+' 页）<br>':'')+esc(x.quote)+'<br>'+file(x.sha,x.page)+'</p>';
 const web=r?.web?.sources||[];
 const notices=r?.official?.items||[];
 const candidate=(r?.more||[]).map(x=>x.term);
 const unique=[...new Set(candidate)];
 const branch=unique.length?'<div class="scroll"><svg width="670" height="'+(unique.length*40+15)+'" role="img" aria-label="公开文档同现关系，虚线不代表资金流向">'+
 '<text x="8" y="'+(unique.length*20+8)+'" fill="currentColor">'+esc(selected)+'</text>'+
 unique.map((t,i)=>'<path d="M115 '+(unique.length*20+4)+' C180 '+(unique.length*20+4)+' 195 '+(i*40+22)+' 252 '+(i*40+22)+'" stroke="#9c7136" fill="none" stroke-dasharray="5 5"/><text x="264" y="'+(i*40+27)+'" fill="currentColor">'+esc(t)+'　·　另见 '+r.more.filter(x=>x.term===t).length+' 份公开件</text>').join('')+'</svg></div>':'';

 const prior=previous.filter(x=>x.product===selected);
 const reports=(data.reports[selected]||[]).map((id,i)=>button('报告 '+(i+1),'history','link',id)).join(' ');
 const asset=(book['候选资产']||[]).filter(x=>history.some(y=>y.values.slice(2,5).join('').replace(/\s/g,'').includes(x.values[0].replace(/\s/g,''))));
 const nearby=(status?.plans||[]).map(plan=>({plan,run:status.id}));
 const oldDepth=(past?[]:data.research.depth||[]).filter(x=>x.products.includes(selected)&&!nearby.some(y=>y.plan===x.plan));
 const opt=x=>'<option value="'+esc(x.plan)+'" data-run="'+esc(x.run||'')+'">'+esc(x.plan)+(x.plan===selected?' · 当前产品':' · 待核关联')+'</option>';
 const depthPanel=nearby.length||oldDepth.length?'<details id="depthPanel"><summary>追查融资、担保与回款</summary><p>先查持仓，再核交易。下层计划收到的钱不能直接计入客户回款。</p><label>查阅对象　<select id="depthPlan"><option value="">请选择计划</option><optgroup label="本次调查">'+nearby.map(opt).join('')+'</optgroup><optgroup label="历史核查，非本次结果">'+oldDepth.map(opt).join('')+'</optgroup></select></label><div id="depthSteps"></div></details>':'';
 toolbar.innerHTML=totals+
 '<div class="researchActions">'+button('逐笔核对','nav','link','checks')+'<button type="button" id="researchStart" class="primary" '+(pending?'disabled':'')+'>'+uiIcon('scan-search',16)+(pending?'调查中':'主动调查')+'</button></div>';
 root.innerHTML='<div class="researchToolbar"><h3>产品调查 · '+esc(scope.name)+'</h3><div>'+reports+'</div></div>'+
 plans.map(({values:v})=>'<h3 class="researchPlan">'+esc(v[0])+'</h3><dl class="researchFacts"><dt>合同约定</dt><dd>'+esc(v[5])+section('合同依据',esc(v[8]))+'</dd><dt>报告披露</dt><dd>'+esc(v[7])+'</dd></dl>').join('')+
 asks.map(({values:v})=>'<p><strong>下一步 · '+esc(v[0])+'</strong>　'+esc(v[1])+'<br>向'+esc(v[2])+'调取'+esc(v[3])+'。'+esc(v[4])+'</p>').join('')+
 (canEdit()&&asks.length?'<button id="researchTask" class="link">跟进补证</button>':'')+
 '<p id="researchState">'+esc(latest?'当前调查 #'+latest.id+' · '+latest.status+' · '+latest.started.slice(0,16):'尚无调查记录')+'　公开资料仅供核查，不能据此认定本期持仓。</p>'+
 section('近期调查记录',prior.map(x=>'<p>'+esc('#'+x.id+' · '+x.status+' · '+x.started.slice(0,16))+
     (x.available?'<button class="link" type="button" data-run-history="'+esc(x.id)+'">查看当次结果</button>':' · 暂无可核查结果')+'</p>').join(''))+
 (past?'<p class="note">正在查看历史调查 #'+esc(past.id)+' · '+esc(past.started.slice(0,16))+' · '+esc(past.status)+' <button class="link" type="button" data-run-history="">返回本次调查</button></p>':'')+
 (canEdit()&&r?'<button type="button" class="link" id="researchBind">关联调查记录</button>':'')+
 depthPanel+
 (r?'<p>'+esc(r.coverage||'历史结果，具体渠道见来源')+' · 本地提及 '+esc(r.documents)+' 份'+(web.length?' · 巨潮核读命中 '+web.length+' 份':'')+' · '+esc(r.mode)+'</p>'+
 (branch?'<small>同文出现，虚线不代表资金流向</small>'+branch:'')+
 section('受托人公告目录 · '+notices.length+' 条（含历史）',notices.map(x=>'<p>'+esc(x.date)+(x.history?' · 历史 ':' ')+htmlLink(x.url,x.title)+'</p>').join('')+esc(r.official?.missing?.length?'本次仅查各栏目最近六页，历史页另列，仍有缺页。':''))+
 section('主案与主体核查',(r.court?htmlLink(r.court.url,r.court.status)+' · 识别到 '+r.court.files.length+' 个 PDF 链接，需核对动态附件。':'')+esc(data.research.entity||''))+

 section('查看本地命中（最多 24 份）',(r.first||[]).map(evidence).join(''))+
 section('继续追查的原文（最多 24 份）',(r.more||[]).map(evidence).join(''))+
 section('同一披露主体的其他文件 · 未确认属于本产品',(r.holders||[]).map(x=>'<p>'+esc(x.term)+' · 产品见 '+file(x.via,x.start)+'<br>'+esc(x.quote)+' '+file(x.sha,x.page)+'</p>').join(''))+
 section('检索范围及来源',web.map(x=>'<p>'+htmlLink(x.url+'#page='+x.page,x.title+' · 第 '+x.page+' 页')+'<br>'+esc(x.quote)+'</p>').join('')+esc(r.web?.notices?.join(' ')||'本次查询结束')):'')+
 section('历史调查线索 · '+history.length+' 条',history.map(({values:v,link})=>'<p><b>'+esc(v[0]+' · '+v[1]+' · '+v[2])+'</b><br>'+esc(v[3])+'<br>'+esc(v[4])+' '+htmlLink(link,v[5]+' '+v[7])+'</p>').join(''))+
 section('候选计划涉及的资产 · 归属待核',asset.map(({values:v})=>'<p>'+esc(v.slice(0,7).join(' · '))+'</p>').join(''));
 const bind=root.querySelector('#researchBind');
 if(bind)bind.onclick=async()=>{
   try{
     const ident='run:'+status.id,contract=scope.file?'file:'+scope.file:null;
     await nav('disposal');
     if(current!=='disposal'||!registry)return;
     if(!registry.assetLinks?.some(x=>x.key===ident))throw Error('调查依据已更新，请核对最新记录');
     caseCreate(registry,{kind:'调查记录',asset:[ident,contract].filter(Boolean)});
   }catch(e){say(e.message)}
 };
 const chooser=root.querySelector('#depthPlan'),output=root.querySelector('#depthSteps');
 if(chooser)chooser.onchange=async()=>{
   const plan=chooser.value;
   output.textContent=plan?'正在核对原文…':'';
   if(!plan)return;
   try{
     const run=chooser.selectedOptions[0]?.dataset.run||'';
     const {payload:d,checked,sources:labels}=await api('investigation?'+new URLSearchParams({depth:plan,product:selected,run,labels:'1'}));
     if(!chooser.isConnected||chooser.value!==plan)return;
     if(labels)Object.assign(sources,labels);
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
     output.innerHTML='<p><b>'+esc(plan)+'</b>　'+esc(checked.slice(0,10))+(run?' 调查 #'+esc(run):' 历史记录')+' 核查 · '+(plan===selected?'同名产品，期类另核':nearby.some(x=>x.plan===plan)?'候选关联，持仓未证实':'外围计划，未建立本产品关联')+'</p>'+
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
 toolbar.querySelector('#researchStart').onclick=async e=>{
   const start=e.currentTarget,product=selected;
   start.disabled=true;
   try{
     const result=await api('investigation',{product});
     if(!root.isConnected||product!==selected)return;
     if(start.isConnected)past=null;
     await refresh();
     if(root.isConnected&&product===selected)say(result.queued?'已安排调查':'已有近期调查，三分钟内不重复提交');
   }catch(x){if(start.isConnected){say(x.message);start.disabled=false}}
 };
 root.onclick=async ev=>{
   const history=ev.target.closest('[data-run-history]');
   if(history){
     try{
       const ident=history.dataset.runHistory,product=selected;
       const record=ident?await api('investigation?'+new URLSearchParams({history:ident,product,labels:'1'})):null;
       if(!history.isConnected||selected!==product)return;
       past=record;draw();
     }catch(e){say(e.message)}
     return;
   }
   const b=ev.target.closest('[data-proof]');if(!b)return;
   try{
    const res=await api('investigation?sha='+b.dataset.proof,null,true);
    if(!root.isConnected||!b.isConnected)return;
    if(res.headers.get('content-type').includes('pdf')){
      const url=URL.createObjectURL(await res.blob());window.open(url+'#page='+b.dataset.page,'_blank','noopener');setTimeout(()=>URL.revokeObjectURL(url),90000);
    }else{
      const v=await res.json();dialog.innerHTML='<button class="link" data-action="close">关闭</button><p>'+esc(v.text)+'</p>';dialog.querySelector('button').onclick=()=>dialog.close();dialog.showModal()
    }
   }catch(x){say(x.message)}
 };
 }
 async function refresh(){
   const before=data.research,product=selected;
   const latest=await readSelection();
   if(root.isConnected&&product===selected&&data.research===before){data.research=latest;draw()}
 }
 select(graph.traceProduct);
 let checking=false;
 const timer=setInterval(async()=>{
   if(!root.isConnected){clearInterval(timer);return}
   if(checking||pausePolling()||!data.research.runs.some(x=>['排队中','调查中'].includes(x.status)))return;
   checking=true;
   const before=data.research;
   try{
     const latest=await readSelection();
     if(root.isConnected&&!pausePolling()&&before===data.research&&JSON.stringify(latest.runs)!==JSON.stringify(before.runs)){
       data.research=latest;draw()
     }
   }catch{clearInterval(timer)}
   finally{checking=false}
 },8000)
}

function researchProduct(rows,index,item){
 const products=[...new Set([...rows,...(index.rows||[])].map(x=>x.product).filter(Boolean))].sort();
 const simple=s=>s.split('·')[0].replace(/\s/g,'');
 const raw=simple(item?.plan||'');
 const normalized=(products.includes(raw)?raw:raw.replace(/^中融[-－—–]?/,'').replace(/集合资金信托计划$/,'')).replace(/(?<!\d)0+(?=\d+号)/g,'');
 const names=products.filter(p=>simple(p).replace(/(?<!\d)0+(?=\d+号)/g,'')===normalized);
 return names.length===1?names[0]:null;
}
