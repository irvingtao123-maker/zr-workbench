'use strict';
let registry=null,boardData=null;
function clearPractice(){registry=null;boardData=null}
function relationPanel(h){
 const r=h.relation;
 const links=(items)=>items.map((x,i)=>button((i+1)+' · '+(x.sourceRole?x.sourceRole+' · ':'')+(x.sourceUse?x.sourceUse+' · ':'')+x.title,'govDetail','link related',x.key)).join('');
 if(!r)return h.proposals?.length?'<h3>待核对的跨文档线索</h3>'+links(h.proposals):'';
 return '<article><b>'+esc(r.status||'待分析')+'</b>'+(r.sourceRole?'<p class="note">'+esc(r.sourceRole)+' · '+esc(r.sourceUse)+(({'计算底稿':' · 仅用于核账，不能证明独立付款。','证据目录':' · 目录仅列出证据。请另取回单和流水，切勿将目录金额当成实际付款。','起诉状':' · 诉讼主张待查。请对照原始交易凭证。','计划说明书':' · 须核对计划门槛及示例，不能直接据以确认实际出资。','信托合同':' · 请区分合同约定、申购门槛和实际付款。'})[r.sourceRole]||' · 文种待核，请查阅原件。')+'</p>':'')+'<p>'+esc(r.context)+'</p><small>匹配依据　'+esc(r.tag)+' '+esc(r.word) + (r.suggest?' · 复核建议　'+esc(r.suggest):'')+'</small><p>'+esc(r.basis)+'　'+esc(r.plans?.join('、')||'未识别产品')+'</p>金额相符的申报字段　'+esc(r.same?.join('、')||'无')+'<p>产品和金额均相符　'+esc(r.lines?.map(n=>'#'+n).join('、')||'无')+'</p>同额或同产品不能单独证明同一事件。'+(r.peer_count?'<h3>其他同产品同金额材料 · '+r.peer_count+' 组</h3>'+links(r.related.slice(0,12))+(r.peer_count>12?'<details><summary>查看其余 '+(r.peer_count-12)+' 组</summary>'+links(r.related.slice(12))+'</details>':''):'')+'</article>';
}
function options(data){return '<option value="">请选择</option>'+data.map(([v,t])=>'<option value="'+esc(v)+'">'+esc(t)+'</option>').join('')}
// Use the unchanged register as the only source for approved facts. A filename is just a search hit.
const caseHints={
 disposal:['先核对财产披露和权属，区分信托财产与公司自有财产。成交后凭收款凭证另记回款。',/财产(清单|披露|报告|保全)|保全(申请|裁定)|查控申请|续封申请|调查报告|权属|查封|抵押|质押|处置|拍卖|成交|回款|管理报告/],
 valuation:['先在资产处置中登记并复核权属，再按评估报告核对标的范围和基准日。',/评估报告|估值|估价|可比交易|拍卖|询价|起拍价/],
 procedure:['按授权书、会议通知或送达凭证登记。会议改期后按最新通知跟进。',/委托|授权|债权人会议|会议通知|改期|表决|会议纪要|送达|起诉状|保全申请|查控申请|执行异议|续封申请|质证意见|答辩意见/],
 filing:['先核实委托授权。递交、回执、确认和到账各留凭证。沟通日不能代替递交日。',/债权申报|申报说明|收件|回执|补正|受理通知|分配方案/],
 opinion:['请先核实调查、权属、审查反馈或会议结果等依据。初步判断仅供内部复核。',/类案综述|要点分析|法律意见|法律分析|起诉状|裁定书|判决书|答辩|审查反馈|补正通知/],
 log:['有原件时登记办理事项。尚缺凭证时先建立补证任务。']
};
const caseDate=()=>new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'});
const caseMeet=k=>k==='会议通知'||k==='改期通知';
const caseOpen=r=>['通过','待律师复核','已签收','接收'].includes(r.state);
const casePending=r=>r.state==='待律师复核';
const caseCredit=k=>['到账核销','处置回款','冲正'].includes(k);
const caseView=k=>Object.keys(casePages).find(key=>casePages[key][1]?.includes(k))||'log';
const caseAmount=(raw)=>raw==null?'—':money(raw)+' 元';
const toCaseCents=v=>{
 const [whole,frac='']=String(v).split('.');
 return BigInt(whole)*100n+BigInt(frac.padEnd(2,'0'));
};
const caseYuan=cents=>{
 const n=cents<0n?-cents:cents;
 return (cents<0n?'−':'')+money(n/100n)+'.'+String(n%100n).padStart(2,'0')+' 元';
};
function caseBook(h){
 const byId=new Map(),children=new Map(),counts=new Map();
 for(const r of h.items){
   byId.set(r.id,r);
   if(!children.has(r.parent))children.set(r.parent,[]);
   children.get(r.parent).push(r);
 }
 for(const f of h.files)counts.set(f.title,(counts.get(f.title)||0)+1);
 const seen=new Map();
 const labels=new Map(h.files.map(f=>{
   const n=(seen.get(f.title)||0)+1;seen.set(f.title,n);
   return [f.id,f.title+' · 第 '+f.edition+' 版'+(counts.get(f.title)>1?' · 同名 '+n:'')];
 }));
 const next=r=>children.get(r.id)||[];
 const chain=r=>{
   const result=[],visited=new Set();
   for(let p=byId.get(r.parent);p&&!visited.has(p.id);p=byId.get(p.parent)){
     result.unshift(p);visited.add(p.id)
   }
   return result;
 };
 const confirmedTotal=h.items.find(x=>x.kind==='确认总额'&&caseOpen(x));
 const available=(k,p)=>{
   if(k==='确认总额'&&confirmedTotal)return false;
   if(!h.kinds[k].includes(p.kind)||p.state!=='通过')return false;
   if(caseMeet(p.kind)&&next(p).some(c=>caseOpen(c)&&['改期通知','会议结果'].includes(c.kind)))return false;
   return true;
 };
 const parents=k=>k?h.items.filter(r=>available(k,r)):[];
 const eligible=k=>!h.kinds[k].length||parents(k).length>0;
 return {byId,next,chain,parents,eligible,available,labels,confirmedTotal};
}
// Distinguish confirmed values from pending submissions. Only confirmed reversals free capacity.
function caseLimit(h,parent,k){
 if(!parent||parent.amount==null||!['确认明细','分配方案','到账核销','冲正','处置回款'].includes(k))return null;
 let posted=0n,pending=0n,count=0;
 for(const item of h.book.next(parent).filter(r=>r.kind===k&&caseOpen(r))){
   const value=toCaseCents(item.amount);
   if(casePending(item)){pending+=value;continue}
   count++;posted+=value;
   if(k==='到账核销'){
     for(const rev of h.book.next(item))if(rev.kind==='冲正'&&rev.state==='通过')posted-=toCaseCents(rev.amount);
   }
 }
 return {posted,pending,count,remaining:toCaseCents(parent.amount)-posted-pending};
}
function caseLimitLine(h,parent,k){
 const cap=caseLimit(h,parent,k);
 if(!cap)return '';
 const name=k==='到账核销'?'实收净额':k==='处置回款'?'已核回款':'已核'+k;
 return '<small>'+name+'　'+(cap.count?caseYuan(cap.posted):'尚无核准记录')+(cap.pending?'　待复核占用 '+caseYuan(cap.pending):'')+
   '　可登记上限 '+caseYuan(cap.remaining)+'</small>';
}
function caseSchedule(h,visible){
 const today=caseDate();
 const rows=visible.filter(x=>x.due&&x.state==='通过').map(x=>{
   const closing=caseMeet(x.kind)?['会议结果','改期通知']:x.kind==='补正通知'?['补件办理','实际递交']:[];
   const progress=h.book.next(x).filter(y=>closing.includes(y.kind)&&caseOpen(y));
   if(progress.some(y=>y.state==='通过'))return null;
   const status=progress.length?progress[0].kind+'待复核':x.due<today?'日期已过，请核实结果':x.due===today?'今天':'待办理';
   return {...x,status,dateLabel:(caseMeet(x.kind)?'会议日　':'期限　')+x.due};
 }).filter(Boolean).sort((a,b)=>a.due.localeCompare(b.due));
 return rows;
}
function caseReminders(rows){
 return rows.length?'<section class="card"><h2>期限与分工</h2>'+table('dateLabel 安排|title 事项|owner 经办|status 提醒',rows,x=>button('查看','bizShow','link',x.id))+'</section>':'';
}
function caseAssets(h,id){
 const right=h.book.byId.get(id);
 if(!right||right.kind!=='权属登记'||right.state!=='通过')throw Error('请先核实最新权属记录。');
 const verified=(r,k)=>h.book.next(r).filter(v=>v.kind===k&&v.state==='通过');
 const rows=[];
 const add=(valuation,sale,split=false)=>{
   const paid=sale&&caseLimit(h,sale,'处置回款');
   const diff=valuation&&sale&&!split&&valuation.amount!=null&&sale.amount!=null?
     caseYuan(toCaseCents(sale.amount)-toCaseCents(valuation.amount)):null;
   rows.push({valuation,sale,
     price:valuation?valuation.day+'　'+caseAmount(valuation.amount):null,
     saleValue:sale?sale.ref+'　'+caseAmount(sale.amount):null,
     received:paid?.count?caseYuan(paid.posted):sale?'待核回款':null,
     difference:split?'分笔待核':diff});
 };
 const prices=verified(right,'评估'),direct=verified(right,'处置成交');
 for(const sale of direct)add(null,sale);
 for(const p of prices){
   const sales=verified(p,'处置成交');
   if(!sales.length)add(p);
   for(const sale of sales)add(p,sale,sales.length>1);
 }
 const burdens=verified(right,'权利负担');
 modal('核对估值与成交','','<p>'+esc(right.title)+' · '+esc(right.ref)+' '+button('查看权属','bizShow','link',right.id)+'</p>'+
   (burdens.length?'<p>已核负担 '+burdens.map(r=>button(r.title,'bizShow','link',r.id)).join('')+'</p>':'<p class="muted">尚无已核实的权利负担记录。</p>')+
   '<div class="caseComparison">'+(rows.length?table('price 评估基准日与金额|saleValue 成交编号与金额|difference 成交减评估|received 已核处置回款',rows,r=>
      (r.valuation?button('评估','bizShow','link',r.valuation.id):'')+(r.sale?button('成交','bizShow','link',r.sale.id):'')):'<p class="muted">尚无已核实的评估或成交记录。</p>')+'</div>'+
   '<small>只对直接引用本次评估的单笔已核成交计算差额。处置回款不计入本户受偿。</small>'+
   (canEdit()?button('登记评估','bizNext','','评估/'+right.id):''),'','');
 dialog.scrollTop=0;
}
function caseSourceList(h,key,canStart){
 const pattern=caseHints[key][1];
 if(!pattern||!h.files.length)return '';
 const files=h.files.filter(f=>pattern.test(f.title));
 if(!files.length)return '<p class="muted">文件名中暂未找到相关资料。可到「项目资料」核查其他标题或补件。</p>';
 return '<details class="caseCandidates"><summary>按文件名找到 '+files.length+' 份可能相关的材料</summary>'+
   '<small>请先读原件确认用途。这里列出的材料不会自动成为办理记录。</small>'+
   table('title 文件|edition 版次',files,r=>button('查看原件','download','link',r.id)+(canEdit()&&canStart?button('用此件登记','bizWithFile','link',r.id):''))+'</details>';
}
// Keep suggestions outside the register. A search here covers all current versions, not only the title suggestions.
function caseFiles(h,key,canStart){
 if(!$('#bizFileQuery'))return;
 const suggestions=h.files.filter(f=>caseHints[key][1].test(f.title)), q=$('#bizFileQuery');
 const rows=$('#bizFiles'),more=$('#bizMoreFiles'),caption=$('#bizFileCount');
 let expanded=false;
 const show=()=>{
   const term=q.value.trim().toLowerCase();
   const files=term?h.files.filter(f=>f.title.toLowerCase().includes(term)):suggestions;
   caption.querySelector('span').textContent=term?'找到 '+files.length+' 份资料':files.length?'按文件名匹配到 '+files.length+' 份资料':'查找卷内资料';
   rows.innerHTML=files.length?table('title 卷内资料|edition 版次',expanded?files:files.slice(0,4),f=>
     button('原件','download','link',f.id)+(canEdit()&&canStart?button('用此件登记','bizWithFile','link',f.id):'')):
     '<p class="muted">'+(term?'未找到匹配文件，请换个关键词。':'暂无匹配文件，可按文件名查找。')+iconButton('folder-closed','查看项目资料','nav','link','files')+'</p>';
   more.hidden=files.length<=4;
   more.textContent=expanded?'收起':'查看全部 '+files.length+' 份';
   more.setAttribute('aria-expanded',String(expanded));
 };
 q.oninput=()=>{expanded=false;show()};
 more.onclick=()=>{expanded=!expanded;show()};
 show();
}
function caseFileTools(empty){
 return '<details class="caseCandidates"'+(empty?' open':'')+'><summary id="bizFileCount"><span>卷内资料</span>'+uiIcon('chevron-down',15)+'</summary>'+
   '<div class="row"><small>文件名仅供查找，登记前请核对原件。</small><label class="caseFind">'+uiIcon('search')+'<input type="search" id="bizFileQuery" aria-label="按文件名查找全部项目资料" placeholder="搜索全部项目资料"></label></div>'+
   '<div id="bizFiles"></div><button type="button" class="link" id="bizMoreFiles" aria-controls="bizFiles" hidden></button></details>';
}
// These links are evidence for examination only. Reviewed amounts come solely from case_action.
function caseMaterials(r){
 const rows=r.materials||[],removed=new Set(rows.map(m=>m.removed));
 return rows.filter(m=>!m.removed&&!removed.has(m.rev));
}
function materialSummary(r){
 if(!r.purposes)return '';
 const canAdd=canEdit()&&!['撤回','退回','需重核'].includes(r.state);
 const evidence=caseMaterials(r),history=r.materials.filter(m=>m.removed);
 if(!canAdd&&!evidence.length&&!history.length)return '';
 const version=m=>m.title+' · 第 '+m.edition+' 版 · '+m.locator;
 return '<details class="caseGuide"><summary>辅助材料 · '+evidence.length+(evidence.some(m=>m.newer)?' · 有换版待核':'')+'</summary>'+
   '<small>仅供核查，不改变原复核结果或金额。</small>'+
   evidence.map(m=>'<div><b>'+esc(m.purpose)+'</b> '+button(version(m),'download','link',m.file)+
      '<small>'+esc(m.at)+' · '+esc(displayTerm(m.actor))+(m.newer?' · 此件已换版，请重核':'')+'</small>'+
      (canEdit()?button('解除关联','bizMaterial','link',r.id+'/'+m.rev):'')+'</div>').join('')+
   (canAdd?button('关联材料','bizMaterial','link',r.id):'')+
   (history.length?'<details><summary>解除记录 · '+history.length+'</summary>'+history.map(m=>{
     const old=r.materials.find(v=>v.rev===m.removed);
     return '<p>'+esc(m.purpose+' · '+version(m))+'<small>'+esc(old?.at)+' '+esc(displayTerm(old?.actor))+' 关联 · '+esc(m.at)+' '+esc(displayTerm(m.actor))+' 解除</small>'+esc(m.reason)+'</p>';
   }).join('')+'</details>':'')+'</details>';
}
function materialForm(h,id){
 if(!canEdit())throw Error('当前账号没有登记权限');
 const [subject,rev]=id.split('/'),r=h.book.byId.get(subject);
 const m=rev&&caseMaterials(r).find(x=>String(x.rev)===rev);
 if(rev&&!m)throw Error('材料已变化，请刷新');
 modal(m?'解除关联':'关联辅助材料','bizSaveMaterial','<p>'+esc(r.title+' · '+r.ref)+'</p>'+(m?
   '<p>'+esc(m.purpose+' · '+m.title+' · 第 '+m.edition+' 版 · '+m.locator)+'</p>'+
   input('reason','解除原因','text','required maxlength="300"')+'<small>仅解除本事项的关联，保留原件和操作记录。</small>':
   caseSelect('材料用途','purpose',r.purposes.map(x=>[x,x]))+
   '<label>筛选原件<input type="search" id="bizMaterialQuery" placeholder="输入文件名"></label>'+
   caseSelect('凭证版本','file',Array.from(h.book.labels))+'<div id="bizPreview"></div>'+
   input('locator','页码、条款或单元格','text','required maxlength="150"')+
   '<small>材料仅作辅助，不计入已核金额。</small>'),id,m?'确认解除':'保存关联');
 if(!m){
   const pick=dialog.querySelector('[name=file]');
   pick.onchange=()=>{$('#bizPreview').innerHTML=pick.value?button('核对原件','download','link',pick.value):''};
   $('#bizMaterialQuery').oninput=e=>{
     const q=e.target.value.trim().toLowerCase(),old=pick.value;
     pick.innerHTML=options(Array.from(h.book.labels).filter(([,name])=>name.toLowerCase().includes(q)));
     pick.value=old;pick.onchange();
   };
 }
 dialog.scrollTop=0;
}
function practiceGuide(key){
 const label={disposal:'处置步骤与标的材料',valuation:'核价步骤与标的材料',procedure:'行动条件与相关跟进',opinion:'依据与待核事项'}[key];
 return '<details class="caseGuide" id="bizGuide"><summary>'+label+uiIcon('chevron-down',14)+'</summary><div></div></details>';
}
function bindPracticeGuide(h,key){
 const guide=$('#bizGuide'),box=guide.querySelector('div');
 const detail=r=>button(r.kind+' · '+r.title+' · '+r.ref,'bizShow','link',r.id)+'<small>'+esc(r.state)+'　'+esc(h.book.labels.get(r.file)||r.source)+' · '+esc(r.locator)+'</small>';
 const link=(node,label)=>button(label,'followNode','link',node);
 let request=0;
 const update=async()=>{
   if(!guide.open)return;
   if(key==='disposal'||key==='valuation'){
     const right=$('#bizRight')?.value,other=key==='disposal'?'valuation':'disposal';
     const investigation=right&&h.book.byId.get(right)?.parent;
     const records=h.items.filter(r=>(casePages.disposal[1].includes(r.kind)||r.kind==='评估')&&
       (!right||r.id===investigation||[r,...h.book.chain(r)].some(p=>p.id===right)));
     const refs=records.filter(x=>caseMaterials(x).length);
     box.innerHTML='<p>'+(key==='disposal'?'核对披露清单、权属与负担，查明处置方案和公告。取得成交文件后，再按收款凭证逐笔核对回款。':
       '核对标的范围、评估基准日和假设，再比对同条件成交、核查价差。挂牌价和起拍价不能当成交价。')+'</p>'+
       button((right?'本标的':'查看')+casePages[other][0],'bizSwitchAsset','link',other)+link('property-evidence','跟进财产核查')+
       (refs.length?refs.map(r=>'<div>'+(r.id===investigation?'<small>上游调查 · 可能涉及多项权属</small>':'')+detail(r)+caseMaterials(r).map(m=>button(m.purpose+' · '+m.title+' · 第 '+m.edition+' 版 · '+m.locator+(m.newer?' · 已换版':''),'download','link',m.file)).join('')+'</div>').join(''):
       '<small>查看具体事项可关联方案、公告、评估报告和可比交易资料。</small>');
     return;
   }
   if(key==='opinion'){
     const ready=h.book.parents('律师意见');
     box.innerHTML=(ready.length?'<small>请选择已复核的具体依据。可在登记时关联申报笔次。</small>'+
       ready.map(r=>'<div>'+detail(r)+(canEdit()?button('据此起草','bizNext','link','律师意见/'+r.id):'')+'</div>').join(''):
       '<p>尚无可引用的已核依据。先核实审查反馈、会议结果或财产调查记录。</p>')+
       link('claim-feedback','跟进审查与补正')+link('claim-meeting','跟进会议')+link('property-evidence','跟进财产核查');
     return;
   }
   box.textContent='正在核对项目跟进…';
   const seq=++request;
   try{
     const home=await api('home');
     if(!guide.isConnected||registry!==h||request!==seq)return;
     const steps=['meeting-vote','feedback-objection','property-question','review-distribution','filing-proof'];
     box.innerHTML='<small>按实际情况办理。跟进和沟通记录不能代替正式凭证。</small>'+steps.map(id=>{
       const n=home.milestones.find(n=>n.steps.some(s=>s.id===id));
       if(!n)return '';
       const s=n.steps.find(s=>s.id===id),events=home.events.filter(e=>e.node===n.id),records=n.records||[];
       const tasks=n.tasks.filter(t=>t.step===s.id),related=n.tasks.filter(t=>t.step!==s.id&&t.status!=='已完成');
       const taskLink=t=>button(t.title+' · '+t.status,'bizTask','link',t.id);
       return '<div><b>'+esc(s.title)+'</b>　'+esc(s.trigger)+'　'+link(n.id,'查看跟进')+
         '<small>'+esc(s.action)+'　所需材料　'+esc(s.evidence)+'</small>'+
         tasks.map(taskLink).join('')+
         (related.length?'<details><summary>同节点其他待办 · '+related.length+'</summary>'+related.map(taskLink).join('')+'</details>':'')+
         (events.length||records.length?'<details><summary>节点依据 · '+(events.length+records.length)+'</summary>'+
           events.map(e=>'<p>'+esc(e.reported)+' · '+esc(e.kind)+' · '+esc(e.title)+'<small>'+esc(e.note||'')+'</small></p>').join('')+
           records.map(t=>h.book.byId.has(t.id)?detail(h.book.byId.get(t.id)):esc(t.title+' · '+t.state)).join('')+'</details>':'')+'</div>';
     }).join('');
   }catch(e){if(guide.isConnected&&request===seq)box.textContent='暂时无法读取跟进，请收起后重试。'}
 };
 guide.ontoggle=update;
 return update;
}
function renderPractice(h){
 registry=h;
 h.book=caseBook(h);
 const key=current,[title,kinds]=casePages[key];
 const compact=['disposal','valuation','procedure','opinion'].includes(key);
 const property=key==='disposal'||key==='valuation';
 const visible=h.items.filter(r=>!kinds||kinds.includes(r.kind));
 const canStart=(kinds||Object.keys(h.kinds)).some(h.book.eligible);
 const target=key==='valuation'?'disposal':key==='filing'?'procedure':'log';
 const targetLabel=key==='valuation'?'查看权属登记':key==='filing'?'查看委托授权':'查看前序依据';
 const newLabel=({disposal:visible.length?'登记处置事项':'登记调查记录',procedure:'登记法律行动',opinion:'写初步判断',valuation:'登记评估'})[key]||'登记事项';
 const actions=canStart?(canEdit()?iconButton('plus',newLabel,'bizNew','primary deskAction'):''):
   (canEdit()||compact?iconButton('arrow-up-right',targetLabel,'nav','quietAction',target):'');
 const totals=Object.entries(h.totals).filter(([name])=>key==='log'||(key==='filing'&&name!=='处置回款'));
 const notice=totals.some(([,v])=>v!=null)?'<div class="auditGrid">'+totals.map(([k,v])=>'<section class="card"><small>'+esc(k)+' · 元</small><b>'+esc(v==null?'尚无记录':money(v))+'</b></section>').join('')+'</div>':'';
 const proceeds=key==='disposal'&&h.totals['处置回款']!=null?'<small>全项目已核处置回款 '+esc(caseAmount(h.totals['处置回款']))+'，不计入本户受偿。</small>':'';
 const schedule=caseSchedule(h,visible),dates=new Map(schedule.map(r=>[r.id,r]));
 const rights=property?h.book.parents('评估'):[];
 const rightFor=r=>property?[r,...h.book.chain(r)].find(x=>x.kind==='权属登记'&&x.state==='通过'):null;
 const states=[...new Set(visible.map(x=>x.state))];
 const asset=rights.length>1?'<select id="bizRight" aria-label="按已核权属筛选标的"><option value="">全部标的</option>'+rights.map(r=>'<option value="'+esc(r.id)+'">'+esc(r.title+' · '+r.ref)+'</option>').join('')+'</select>':'';
 const tools=visible.length?'<input type="search" id="bizSearch" aria-label="搜索办理台账" placeholder="'+(key==='opinion'?'意见、依据或 #申报序号':'事项、编号或凭证')+'">'+
   (states.length>1?'<select id="bizStatus" aria-label="办理状态"><option value="">全部状态</option>'+states.map(s=>'<option>'+esc(s)+'</option>').join('')+'</select>':''):'';
 const emptyTitle=({disposal:'尚无处置记录',valuation:canStart?'待核对评估报告':'待核实估值标的',procedure:'尚未登记法律行动',opinion:'尚无初步判断'})[key];
 const emptyText=key==='valuation'&&canStart?'从已核实的权属记录选择标的，按报告登记基准日和估值。':caseHints[key][0];
 const symbol={disposal:'layers',valuation:'chart-no-axes-combined',procedure:'scale',opinion:'notebook-pen'}[key];
 const lead=!compact?'<h2>'+esc(title)+' · '+visible.length+' 项</h2>':visible.length?'<b id="bizCount"></b>':'';
 const sources=compact?(h.files.length?caseFileTools(!visible.length&&!rights.length):''):caseSourceList(h,key,canStart);
 $('main').innerHTML=pageHead(key,actions+(compact?'':iconButton('refresh','刷新','nav','quietAction',key)))+
   (compact?'':'<p class="muted">'+caseHints[key][0]+'</p>'+notice+caseReminders(schedule))+
   '<section class="card'+(compact?' caseList':'')+'">'+
   (compact&&!visible.length?'<div class="caseIntro">'+uiIcon(symbol,23)+'<div><h2>'+emptyTitle+'</h2><p>'+emptyText+'</p></div></div>':'')+
   (lead||asset?'<div class="row listTools">'+lead+asset+tools+'</div>':'')+proceeds+
   (compact?practiceGuide(key):'')+'<div id="bizTable"></div>'+sources+'</section>';
 if(compact)caseFiles(h,key,canStart);
 const refreshGuide=compact?bindPracticeGuide(h,key):null;
 const search=$('#bizSearch'),status=$('#bizStatus'),right=$('#bizRight');
 if(!visible.length&&!rights.length){
   if(!compact)$('#bizTable').innerHTML='<p class="empty">尚无'+esc(title)+'记录。'+(!canStart?'请先取得并复核前序依据。':'')+'</p>';
   return;
 }
 const list=()=>{
   const q=search?.value.trim()||'',subject=right?.value||'';
   filters.set(key,{q:search?.value||'',state:status?.value,right:subject});
   const exact=q.match(/^(?:#|第\s*)(\d+)\s*笔?$/);
   const records=visible.filter(x=>!subject||rightFor(x)?.id===subject).filter(x=>!status?.value||x.state===status.value).filter(x=>exact?String(x.seq)===exact[1]:
     [x.ref,x.kind,x.title,x.owner,displayTerm(x.owner),x.state,x.source,...caseMaterials(x).flatMap(m=>[m.purpose,m.title,m.locator]),x.day,x.due,x.seq?'#'+x.seq:'',key==='opinion'?x.note:'',...h.book.chain(x).flatMap(p=>[p.ref,p.title])]
      .join(' ').toLowerCase().includes(q.toLowerCase()));
   if(compact&&visible.length)$('#bizCount').textContent=records.length+' 项';
   if(!visible.length||(key==='valuation'&&subject&&!records.length&&!q&&!status?.value)){
     const picks=rights.filter(r=>!subject||r.id===subject);
     $('#bizTable').innerHTML=(visible.length?'<p class="muted">该标的尚无评估记录。</p>':'')+table('title 可估值标的|ref 权属编号|day 依据日期',picks,r=>
       button('权属','bizShow','link',r.id)+(canEdit()?button('登记评估','bizNext','link','评估/'+r.id):''));
     return;
   }
   const spec=(kinds?.length===1?'':'kind 类型|')+'title '+(key==='opinion'?'初步判断':'事项')+'|state 状态|day '+(key==='valuation'?'基准日':'日期')+
     (compact&&records.some(x=>dates.has(x.id))?'|dateLabel 会议日或期限':'')+
     (records.some(x=>x.amount!=null)?'|amount 金额（元）':'')+(records.some(x=>x.seq)?'|seq 申报行':'')+
     (records.some(x=>x.owner)?'|owner 经办':'')+(compact?'':'|ref 编号');
   const ready=compact?records.map(r=>{
     const d=dates.get(r.id);
     return {...r,title:r.title+'\n'+r.ref,dateLabel:d?d.dateLabel+' · '+d.status:null};
   }).sort((a,b)=>(dates.get(a.id)?.due||'9999-12-31').localeCompare(dates.get(b.id)?.due||'9999-12-31')):records;
   $('#bizTable').innerHTML=ready.length?table(spec,ready,x=>{
     let links=button(compact?'查看':'办理记录','bizShow','link',x.id);
     const asset=rightFor(x);
     if(asset)links+=button('估值与成交','bizPrices','link',asset.id);
     if(key==='opinion'&&x.seq)links+=button('核对申报','openClaim','link',x.seq);
     if(canEdit()&&compact){
       const next=({'调查记录':'权属登记','权属登记':'评估','评估':'处置成交','处置成交':'处置回款','会议通知':'会议结果','改期通知':'会议结果','会议结果':'律师意见'})[x.kind];
       if(next&&h.book.available(next,x)&&(next!=='处置回款'||caseLimit(h,x,next)?.remaining>0n)){
         links+=button('登记'+next,'bizNext','link',next+'/'+x.id);
       }
     }
     return links;
   }):'<p class="empty">没有符合条件的记录，请调整筛选。</p>';
 };
 const prior=filters.get(key);
 if(search){search.value=prior?.q||'';search.oninput=list}
 if(status){status.value=states.includes(prior?.state)?prior.state:'';status.onchange=list}
 if(right){right.value=rights.some(r=>r.id===prior?.right)?prior.right:'';right.onchange=()=>{list();refreshGuide()}}
 list();
}
const casePrompts={
 '调查记录':['调查日期','列明标的、对方、线索来源和归属待核事项。'],
 '权属登记':['权属依据日期','注明权利人、标的范围、权利类型、份额及与项目的关系。'],
 '权利负担':['负担依据日期','注明抵押、查封、顺位、金额范围和有效期间。'],
 '评估':['评估基准日','核对标的范围、估价方法、可比条件、税费及价格限制。不同基准日分别登记。'],
 '处置成交':['成交日','注明成交标的、轮次、买方及付款约定。实际收款须按回单另记。'],
 '处置回款':['收款入账日','核对收款户名、流水、归属和到账金额。不要代入本户申报受偿。'],
 '会议通知':['收到通知日','核对议题、参会方式、授权范围、表决要求和下一步。','通知载明的会议日'],
 '改期通知':['收到改期通知日','说明改期依据与新安排，保留原通知。','新的会议日'],
 '会议结果':['实际召开日','核实出席授权、议题、表决、异议和会议纪要。未记录的结论留待核实。'],
 '补正通知':['收到通知日','按通知列出缺件、补正要求和期限依据。','补正截止日'],
 '律师意见':['意见日期','内部讨论，律师复核通过后仍须另行核准才能向外披露。'],
 '收件回执':['回执记载的收件日','核对接收方、回执号和收件范围。'],
 '实际递交':['实际递交日','按递交版本核对申报人、相对方、附件及金额。'],
 '确认明细':['确认日期','按文书指定的明细填写，不能按比例推算。'],
 '到账核销':['银行入账日','逐笔核实收款方、用途和归属，按流水编号去重。'],
 '冲正':['冲正日期','填正数，按原到账流水对应的冲正凭证登记。']
};
function caseSelect(title,name,choices,required=true){
 return '<label>'+title+'<select name="'+name+'" '+(required?'required':'')+'>'+options(choices)+'</select></label>';
}
function caseCreate(h,{kind='',parent='',file='',asset=[],prior=null}={}){
 if(!canEdit())throw Error('当前账号没有登记权限');
 const {book}=h,kinds=kind?[kind]:(casePages[current][1]||Object.keys(h.kinds));
 if(!kinds.every(k=>Object.hasOwn(h.kinds,k)))throw Error('请选择有效的事项类型。');
 modal(prior?'补证重报 · '+kind:kinds.length===1?'登记'+kinds[0]:'登记事项','bizCreate',caseSelect('事项类型','kind',kinds.map(k=>[k,k]))+
    (prior?'<p class="note">保留旧记录和核验意见。请补齐双方名称，核准凭证、金额及前序事项，说明本次修订原因。重新复核通过后才记账。</p>':'')+
    '<div id="depends"></div><div class="caseFields">'+input('title','事项摘要','text','required maxlength="160"')+
    input('ref','唯一编号或银行流水号','text','required maxlength="100"')+'<div id="caseDay"></div><div id="caseDue"></div></div>'+
    '<div id="caseOwner"></div><label>筛选凭证<input id="fileQ" type="search" placeholder="输入文件名"></label>'+
    caseSelect('凭证版本','file',Array.from(book.labels))+'<div id="caseFile"></div>'+
    input('locator','页码、条款或单元格','text','required maxlength="150"')+
    '<div id="caseDetail"></div><label id="caseNote">办理依据与核验说明<textarea name="note" maxlength="1200" required rows="3"></textarea></label>','','登记并送审');
 dialog.scrollTop=0;
 const form=dialog.querySelector('form'),controls=form.elements;
 const totalOption=Array.from(controls.kind.options).find(o=>o.value==='确认总额');
 if(totalOption&&book.confirmedTotal){
   totalOption.disabled=true;
   totalOption.textContent='确认总额（已有记录 · '+book.confirmedTotal.state+'）';
 }
 const refreshFile=()=>{
   const fid=controls.file.value;
   $('#caseFile').innerHTML=fid?button('核对所选原件','download','link',fid):'';
 };
 controls.file.onchange=refreshFile;
 if(file&&book.labels.has(file)){controls.file.value=file;refreshFile()}
 $('#fileQ').oninput=e=>{
   const q=e.target.value.trim().toLowerCase(),prior=controls.file.value;
   const data=Array.from(book.labels).filter(([,name])=>name.toLowerCase().includes(q));
   controls.file.innerHTML=options(data);
   if(data.some(([key])=>key===prior))controls.file.value=prior;
   refreshFile();
 };
 const parentChanged=()=>{
   const r=book.byId.get(controls.parent?.value),k=controls.kind.value;
   controls.day.min=r?.day||'';
   const msg=$('#caseParent');
   if(msg)msg.innerHTML=r?
      '<p class="muted">'+esc(r.kind)+' · '+esc(r.ref)+' · '+esc(r.day)+'　'+esc(r.source)+' · '+esc(r.locator)+'</p>'+
      (k==='律师意见'?button('查阅前序原件','download','link',r.file):'')+caseLimitLine(h,r,k)+(k==='收件回执'&&r.kind==='委托授权'?'<label><input type="checkbox" name="unknown_day" required>只有收件依据，提交时间待核。</label>':''):'';
   if(controls.amount)controls.amount.setCustomValidity('');
   if(controls.seq)controls.seq.setCustomValidity('');
 };
 const kindChanged=async()=>{
   const k=controls.kind.value,needs=h.kinds[k]||[],choices=book.parents(k);
   const [dayLabel,prompt,dueLabel]=casePrompts[k]||['依据日期','按凭证核对事项内容、日期和涉及的人员。'];
   const disabled=needs.length&&!choices.length;
   controls.ref.setCustomValidity('');
   $('#depends').innerHTML=(disabled?'<p class="note">请先登记并复核以下依据之一。'+esc(needs.join('、'))+'。'+(k==='改期通知'||k==='会议结果'?'已改期或已登记结果的通知不可重复使用。':'')+'</p>':'')+
    (k==='调查记录'&&h.assetLinks?.length?'<div id="assetBindings"><label>关联依据（选填）<select name="asset_link">'+options(h.assetLinks.map(x=>[x.key,x.caption]))+'</select></label><button type="button" class="link" id="addBinding">再关联一个批次或调查</button></div>':'')+
    (needs.length?caseSelect('前序依据 · '+needs.join(' / '),'parent',choices.map(r=>[r.id,r.kind+' · '+r.ref+' · '+r.title]))+'<div id="caseParent"></div>':'')+
    (h.amounts.includes(k)?input('amount',k==='实际递交'?'实交金额（元），未列明留空':'人民币元，最多两位小数','text',(k==='实际递交'?'':'required ')+'inputmode="decimal"'):'')+
    (k==='确认明细'?caseSelect('申报明细','seq',[]):k==='律师意见'?caseSelect('关联申报笔次（选填）','seq',[],false):'');
   $('#caseDay').innerHTML=input('day',dayLabel,'date','required max="'+caseDate()+'"');
   $('#caseDue').innerHTML=input('due',dueLabel||'截止日（选填）','date',dueLabel?'required':'');
   const handover=k==='内部移交',people=h.people.filter(r=>!handover||r.login!==(h.principal||user.login));
   $('#caseOwner').innerHTML=caseSelect(handover?'接手人':dueLabel?'经办人':'经办人（选填）','owner',people.map(r=>[r.login,displayTerm(r.login)]),handover||!!dueLabel)+
     (handover&&!people.length?'<p class="note">尚无其他可接手的项目成员。</p>':'');
   form.querySelector('button[type=submit],button.primary').disabled=!!disabled||(handover&&!people.length);
   const opinion=k==='律师意见';
   $('#caseDetail').innerHTML='<p class="muted">'+prompt+'</p>'+(opinion?
     input('question','需要判断的问题','text','required maxlength="180"')+
     '<label>事实依据、反证及待核事项<textarea name="analysis" maxlength="600" required rows="3"></textarea></label>':'')+
     (['到账核销','处置回款','冲正'].includes(k)?
       input('payer','凭证付款人','text','required maxlength="120"')+
       input('payee','凭证收款人','text','required maxlength="120"')+
       '<p class="muted">请填凭证流水号，定位到单笔交易所在行或页，例如第1行或第2页。冲正须列明原流水号。</p>':
       '<details><summary>非标准依据</summary><label>例外复核理由（至少十字，仍需核对定位、金额和日期）<textarea name="proof_exception" maxlength="500" minlength="10"></textarea></label></details>');
   $('#caseNote').firstChild.textContent=opinion?'初步判断和适用前提':'办理依据与核验说明';
   controls.note.maxLength=opinion?350:1200;
   const add=$('#addBinding');
   if(add){
     const source=add.previousElementSibling;
     const append=(value='')=>{
       const label=source.cloneNode(true);
       label.querySelector('select').value=value;
       add.before(label);
     };
     add.onclick=()=>append();
     const chosen=asset.filter(key=>h.assetLinks.some(x=>x.key===key));
     if(chosen.length){source.querySelector('select').value=chosen[0];chosen.slice(1).forEach(append)}
   }
   controls.day.onchange=()=>{controls.due.min=controls.day.value};
   if(controls.parent){
     controls.parent.onchange=parentChanged;
     if(parent&&choices.some(r=>r.id===parent))controls.parent.value=parent;
   }
   parentChanged();
   if(k==='确认明细'||k==='律师意见'){
     const select=controls.seq;
     try{
       const {items}=await api('list/claims');
       if(!select.isConnected)return;
       select.innerHTML=options(items.map(x=>[x.seq,'第 '+x.seq+' 笔 · '+x.label+' · 申报 '+caseAmount(x.amount)]));
     }catch(e){if(select.isConnected)say('未读到申报明细，请重选事项类型。')}
   }
 };
 controls.kind.onchange=kindChanged;
 if(kinds.length===1){controls.kind.value=kinds[0];controls.kind.closest('label').hidden=true}
 else if(current==='disposal'&&!book.parents('权属登记').length)controls.kind.value='调查记录';
 kindChanged();
 if(prior){
   form.dataset.supersedes=prior.id;
   form.dataset.priorRev=String(prior.rev);
   controls.ref.value=prior.ref;
   controls.ref.readOnly=true;
   controls.title.value=prior.title;
   controls.day.value=prior.day;
   controls.amount.value=prior.amount??'';
   controls.locator.value=prior.locator;
   controls.payer.value=prior.proof_payer||'';
   controls.payee.value=prior.proof_payee||'';
   controls.note.placeholder='请说明修订原因及本次核验依据';
 }
 form.addEventListener('input',e=>{
   if(e.target.name==='amount'||e.target.name==='seq'||e.target.name==='ref')e.target.setCustomValidity('');
 });
}
function casePayload(h,d,form){
 const k=d.kind,p=h.book.byId.get(d.parent);
 if(k==='调查记录'){
   d.asset_links=[...new Set(new FormData(form).getAll('asset_link').filter(Boolean))];
   delete d.asset_link;
 }
 const invalid=(name,msg)=>{
   const field=form.elements.namedItem(name);
   field.setCustomValidity(msg);field.reportValidity();
   throw Error(msg);
 };
 if(k==='确认总额'&&h.book.confirmedTotal)throw Error('已有确认总额，请核对原记录。');
 const ref=d.ref.replace(/\s+/g,'').toUpperCase();
 if(form.dataset.supersedes){
   d.supersedes=form.dataset.supersedes;
   d.priorRev=Number(form.dataset.priorRev);
 }else if(h.items.some(r=>r.ref===ref&&r.kind===k)){
   invalid('ref',caseCredit(k)?'已有该笔流水。请从已撤回或退回的最新记录补证重报。':'该类型的编号已经登记，请核对原记录。');
 }
 if(caseCredit(k)&&h.items.some(r=>r.ref===ref&&!['撤回','退回'].includes(r.state)&&caseCredit(r.kind)))invalid('ref','该流水已经登记，请核对实际收款。');
 if(k==='确认明细'&&h.book.next(p).some(x=>caseOpen(x)&&x.kind===k&&x.seq===Number(d.seq)))invalid('seq','本笔已有确认明细，请先核对原记录。');
 if(d.amount){
   const raw=d.amount.trim().replace(/，/g,',');
   if(!/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?$/.test(raw))invalid('amount','金额应为元，最多两位小数。请检查千分位和小数点。');
   d.amount=raw.replace(/,/g,'');
   if(d.amount.split('.')[0].length>20)invalid('amount','金额整数部分最多 20 位。');
   const value=toCaseCents(d.amount),cap=caseLimit(h,p,k);
   if(!value&&!['确认总额','确认明细'].includes(k))invalid('amount','该项金额必须大于零。');
   if(cap&&value>cap.remaining)invalid('amount','本次可登记上限为 '+caseYuan(cap.remaining)+'，请核对已登记和待复核记录。');
 }
 if(k==='律师意见'){
   if(![d.question,d.analysis,d.note].every(v=>v.trim()))throw Error('请补齐问题、依据和初步判断。');
   d.note='问题　'+d.question.trim()+'\n依据与反证　'+d.analysis.trim()+'\n初步判断　'+d.note.trim();
   if(d.note.length>1200)throw Error('意见内容合计不能超过 1200 字。');
   delete d.question;delete d.analysis;
 }
 return d;
}
function caseShow(h,id){
 const {book}=h,r=book.byId.get(id);
 if(!r)throw Error('事项已变化，请刷新办理记录。');
 const children=book.next(r),chain=book.chain(r);
 const decisions=[];
 if((user.level==='lawyer'||user.teamWork===true)){
   if(casePending(r)&&r.author!==(h.principal||user.login))decisions.push('通过','退回');
   if(['通过','接收','已签收','需重核'].includes(r.state)&&!children.some(caseOpen))decisions.push('撤回');
   if(r.kind==='送达登记'&&r.state==='通过')decisions.push('已签收');
 }
 if(r.kind==='内部移交'&&r.owner===(h.principal||user.login)&&r.state==='通过')decisions.push('接收');
 const kinds=Object.keys(h.kinds).filter(k=>book.available(k,r));
 const total=book.confirmedTotal;
 const existing=total&&h.kinds['确认总额'].includes(r.kind)&&r.state==='通过'&&total.parent!==id?
   button('查阅已有确认总额 · '+total.state,'bizShow','link',total.id):'';
 const next=existing+(canEdit()?kinds.map(k=>button('登记'+k,'bizNext','link',k+'/'+id)).join(''):'');
 const successor=h.items.find(x=>x.supersedes===r.id);
 const revision=caseCredit(r.kind)?
   (r.supersedes?button('查看修订前记录','bizShow','link',r.supersedes):'')+
   (successor?button('查看修订后记录','bizShow','link',successor.id):
    ['撤回','退回'].includes(r.state)?(canEdit()?button('补证重报','bizCorrect','link',r.id):''):
    r.missing_parties?'<p class="note">旧凭证缺少收付双方，暂停记账。请律师先退回或撤回，再由经办人打开本记录补证重报。</p>':''):'';
 const due=caseMeet(r.kind)?'会议日':'期限';
 const steps=(title,items)=>items.length?'<h3>'+title+'</h3>'+
   table('kind 类型|title 事项|ref 编号|day 日期|state 状态|amount 金额（元）',items,x=>button('查阅','bizShow','link',x.id)):'';
 const context=(r.unconfirmed_day?'<p class="note">仅核对收件凭证，实际递交日期待核。</p>':'')+
   (r.state==='需重核'||r.newer?'<p class="note">依据已换版或前序事项已变化，请逐项重核。</p>':'')+
   (r.kind==='律师意见'?'<p class="muted">内部意见，不能直接对外披露。</p>':'');
 const keyData=[
    [casePrompts[r.kind]?.[0]||'依据日期',r.day],
    ...(r.proof_payer?[['付款人',r.proof_payer],['收款人',r.proof_payee]]:[]),
    ...(r.proof_exception?[['例外复核理由',r.proof_exception]]:[]),
    ...(r.due?[[due,r.due]]:[]),
    ...(r.owner?[[r.kind==='内部移交'?'接手人':'经办人',displayTerm(r.owner)]]:[]),
    ...(r.asset_link?[['关联调查依据',r.asset_link]]:[]),
    ...(r.seq?[['申报序号','第 '+r.seq+' 笔']]:[]),
    ...(h.amounts.includes(r.kind)?[['登记金额',r.amount==null?'未列明':caseAmount(r.amount)]]:[])
 ];
 const details=keyData.map(([key,value])=>'<div><small>'+esc(key)+'</small><b>'+esc(value)+'</b></div>').join('');
 const values=kinds.map(k=>caseLimitLine(h,r,k)).join('');
 modal(r.title,'bizReview','<p>'+esc(r.kind)+' · '+esc(r.ref)+' · '+esc(r.state)+' · 登记人 '+esc(displayTerm(r.author))+'</p>'+
   context+revision+'<div class="caseFields">'+details+'</div>'+values+'<article class="caseMemo">'+esc(r.note)+'</article>'+
   '<p>'+esc(book.labels.get(r.file)||r.source)+' · '+esc(r.locator)+'</p>'+button('查看凭证','download','link',r.file)+button('补证任务','bizFollow','link','程序/'+r.id)+
   (r.asset_sources||[]).map(x=>x.file?button('关联合同 · '+x.product,'history','link',x.file):'').join('')+
   (r.seq?button('核对第 '+r.seq+' 笔申报','openClaim','link',r.seq):'')+
   materialSummary(r)+(next?'<div class="caseSteps">'+next+'</div>':'')+
   steps('前序依据',chain)+steps('后续办理',children)+
   (r.history.length?'<h3>核验记录</h3>'+table('at 时间|actor 人员|decision 处理|reason 理由',r.history):'')+
   (decisions.length?caseSelect('操作','decision',decisions.map(v=>[v,v]))+'<label>核验依据<textarea name="reason" required maxlength="1000"></textarea></label>':''),
   id,decisions.length?'提交':'');
 dialog.querySelector('form').dataset.rev=r.rev;
 dialog.scrollTop=0;
}
function renderBoard(h){
 // Detail rows belong only to this rendering, even on a refresh with the same digest.
 boardData={...h,details:null};
 $('main').innerHTML=pageHead('board',button('刷新','nav','','board'))+
 '<div class="auditGrid">'+[['案卷',h.quality.files],['初次识别未完成',h.quality.limited],['扫描页数（含副本）',h.quality.pages],['跨文件金额分组',h.quality.groups]].map(([k,v])=>'<article>'+k+'<br><b>'+esc(v)+'</b></article>').join('')+'</div>'+
 '<section class="card"><h2>内部核对表 · 人民币元</h2>'+table('name 统计口径|count 覆盖|expected 应核|amount 金额',h.body.metrics)+table('name 办理口径|amount 金额',Object.entries(h.body.collections).map(([name,amount])=>({name,amount})))+
 '<p class="muted">空白表示尚未核齐。向客户共享时，请从项目资料生成脱敏稿。</p><div class="row">'+button('逐笔明细','bizLines')+button('按产品查看','bizProduct')+(user.level==='operator'&&!user.teamWork?'':button('客户稿审定','bizReleases'))+button('核对口径','bizQuestions')+button('查看金额核对','nav','','govern')+((user.level==='lawyer'||user.teamWork===true)?button('冻结内部核对表','bizFreeze','primary'):'')+button('打印当前核对表','bizPrint')+'</div></section>'+
 '<section class="card"><h2>版本记录</h2>'+table('at 冻结时间|author 律师|digest 版本校验值',h.snapshots.map(x=>({...x,digest:x.digest.slice(0,16)})),x=>button('查看版本','bizVersion','link',x.id)+button('导出明细','bizExport','link',x.id))+'</section>';
 if(h.digest&&canReadFile()&&typeof queueIdleRead==='function')queueIdleRead('board?view=details');
}
async function boardDetail(view){
 const board=boardData,stamp=generation,epoch=authEpoch,project=selectedProject;
 if(!board||current!=='board')return;
 if(!user||!canReadFile()){
   board.details=null;
   throw Error('当前账号无权查看');
 }
 const login=user.login;
 const products=view==='products';
 const title=products?'按产品查看 · 申报金额':'逐笔申报明细 · 元';
 modal(title,'','<p class="muted" data-board-pending role="status">正在核对最新明细…</p>','','');
 const pending=dialog.querySelector('[data-board-pending]');
 const request=new AbortController();
 const stop=()=>{if(!dialog.open)request.abort()};
 const active=()=>dialog.open&&pending.isConnected&&board===boardData&&current==='board'&&generation===stamp&&
   authEpoch===epoch&&selectedProject===project&&user?.login===login&&canReadFile();
 dialog.addEventListener('close',stop);
 try{
   let h=board.details;
   if(!h||h.stamp!==stamp||h.epoch!==epoch||h.project!==project||h.login!==login||h.expires<=Date.now()||$('[data-live-notice]')){
     board.details=null;
     const path='board?view=details';
     const warm=typeof takeIdleRead==='function'&&takeIdleRead(path);
     let rows=warm?await warm:null;
     if(!active())return;
     if(!rows)rows=await api(path,undefined,false,false,2,request.signal);
     if(!active())return;
     if(!board.digest||rows.digest!==board.digest)throw Error('依据已更新，请关闭窗口并刷新交付材料后再核对。');
     if(!Array.isArray(rows.body?.products)||!Array.isArray(rows.body?.contributions))throw Error('明细不完整，请刷新交付材料后重试。');
     h=board.details={stamp,epoch,project,login,body:rows.body,expires:Date.now()+30000};
   }
   pending.outerHTML=products?
     '<p>原件复核仅列已确认的申报金额，与说明书分别统计。未核齐的金额保留空白。</p>'+table('name 产品|lines 申报行|amount 申报合计',h.body.products.map(x=>({...x,lines:x.seq.join('、')}))):
     '<p>说明书按原列金额展示，原件建档仅列复核通过的记录。可在债权申报逐笔核对依据。</p>'+contributionTable(h.body);
 }catch(e){
   if(active()){
     pending.setAttribute('role','alert');
     pending.textContent=e.message||'加载失败，请关闭窗口后重试。';
   }
 }finally{dialog.removeEventListener('close',stop)}
}
async function showRegion(path){
 const host=dialog.querySelector('.sourceRegion'),start=token;
 const ticket=String(Number(host?.dataset.ticket||0)+1);
 if(host)host.dataset.ticket=ticket;
 const res=await api(path,null,true),hits=res.headers.get('X-Hits'),mark=res.headers.get('X-Mark'),blob=await res.blob();
 if(token!==start||!dialog.open||!host?.isConnected||host.dataset.ticket!==ticket)return;
 const img=document.createElement('img');
 img.alt='原件影像 · 点击放大';img.src=URL.createObjectURL(blob);
 img.onload=img.onerror=()=>URL.revokeObjectURL(img.src);
 img.onclick=()=>img.classList.toggle('zoom');
 host.innerHTML='<b>'+(mark==='pending'?'人工框选 · 尚待律师复核':mark==='approved'?'人工框选 · 已经律师复核':hits==='0'?'未可靠匹配，请人工核对整页':Number(hits)>1?'本页有多处同值，请核对高亮区域':'原件区域 · 点击影像切换放大')+'</b><div class="paper"></div>';
 host.querySelector('.paper').append(img);
 host.scrollIntoView({block:'nearest'})
}
async function practiceAction(a,id){
 if(a==='bizIntake')return showIntake();
 if(a==='bizRetry'){await api('intake/'+id+'/retry',{});return showIntake()}
 if(a==='bizIntoDoc'){
    dialog.close();await nav('center');
    if(current==='center'&&centerData.docs.has(id))return centerAction('centerDoc',id);
    return
 }
 if(a==='bizProduct'||a==='bizLines')return boardDetail(a==='bizProduct'?'products':'lines');
 if(a==='bizExport'){
    const res=await api('board/'+id+'?export=1',null,true),url=URL.createObjectURL(await res.blob());
    const link=document.createElement('a');link.href=url;link.download='内部核对-'+id+'.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);return
 }
 if(a==='bizEmpty'){
    const h=await api('pp/empty');
    return modal('未识别到文字的原页','','<div class="sourceRegion"></div>'+table('title 原件|page 页码',h.items,r=>button('查阅整页','bizBox','link',r.file+'/'+r.page+'/original')),'','')
 }
 if(a==='bizReleases'||a==='bizRelease'){
    const {items}=await api('releases');dialog.close();
    if(a==='bizReleases')return modal('客户稿审批','','<p>管理员起草，律师独立核对。审核通过后由管理员发布给指定访客。原件换版后副本撤销。</p>'+table('title 来源|edition 版次|recipient 访客|days 有效天数|status 进度',items.map(r=>({...r,status:r.stale?'已换版':r.blocked?'接收账号停用':r.published?'已办理发布':r.decision||'待律师审定'})),r=>button('核验客户稿','bizRelease','link',r.id)),'','');
    const r=items.find(x=>x.id===id);
    const act=r.stale||r.blocked||r.published?'':!r.decision&&r.author!==user.login&&(user.level==='lawyer'||user.teamWork===true)?'审稿':r.decision==='通过'&&(user.level==='admin'||user.teamOwner)&&r.author===user.login?'发布':'';
    return modal('客户稿核验','bizPublish','<p>'+esc(r.title)+' · 第 '+r.edition+' 版 · '+esc(displayTerm(r.author))+' → '+esc(displayTerm(r.recipient))+' · '+r.days+' 天</p><pre>'+esc(r.body)+'</pre>'+button('核验原件','download','link',r.file)+'<p>复核人 '+esc(displayTerm(r.actor))+'　'+esc(r.reason)+'</p>'+(act==='审稿'?'<label>处理意见<select name="decision" required>'+options([['退回','退回'],['通过','通过']])+'</select></label>'+input('reason','脱敏、接收人和披露范围核验'):act?'<input name="decision" type="hidden" value="发布">':''),r.id,act==='审稿'?'提交审稿意见':act?'发布给指定访客':'')
 }
 if(a==='bizTask'){
   if(dialog.open)dialog.close();
   filters.set('tasks',{task:id});await nav('tasks');
   if(current!=='tasks')return;
   const r=items.find(x=>x.id===id);
   if(r&&mayHandle(r))return editWork(r);
   if(r)return modal('跟进任务','','<p><b>'+esc(r.title)+'</b></p><p>'+esc(followStatus(r))+'</p>'+followEvidence(r)+
     (canReadFile()?button('办理历史','bizChanges','link',r.id):''),r.id,'');
   if(!r)say('未找到对应任务，请清除筛选后重试。');
   return
 }
 if(a==='bizOrigin'){
   const r=items.find(x=>x.id===id),k=r.kind==='金额'?'govern':'log';
   await nav(k);
   if(current!==k)return;
   return k==='govern'?govAction('govDetail',r.origin):practiceAction('bizShow',r.origin)
 }
 if(a==='bizChanges'){
   const stamp=generation;
   const trail=items.find(x=>x.id===id)?.feedbackTrail||[];
   const reply=await api('tasks/'+id+'/history');
   if(stamp!==generation)return;
   const evidence=trail.length?'<h3>资料反馈</h3>'+trail.map(x=>'<article>'+esc(x.day+' · '+x.state)+'　'+button(x.title,'followEntry','link',x.entry)+'</article>').join(''):'';
   const plans=reply.plans?.length?'<h3>分派与依据</h3>'+table('at 时间|rev 版本|actor 登记人|assignee 经办人|due 期限|reason 依据|seq 申报行|document 凭证|edition 版次',reply.plans,r=>r.file?button('查看依据','history','link',r.file):''):'';
   return modal('办理与工时历史','',evidence+plans+'<h3>办理进度</h3>'+table('at 时间|rev 版本|actor 经办|status 进度|outcome 办理结果|minutes 分钟',reply.items),'','')
 }
 if(a==='bizFollow'){
   const h=await api('follow/'+id);dialog.close();
   const enabled=canEdit()&&!h.items.some(r=>r.fresh&&r.status!=='已完成');
   modal('补证任务','bizAssign',table('title 任务|assignee 负责人|deadline 期限|reason 依据|status 进度|version 来源',h.items.map(r=>({...r,version:r.fresh?'当前':'依据已变'})),r=>button('查看任务','bizTask','link',r.id))+(enabled?input('title','所需材料或核验事项','text','required maxlength="180"')+'<label>负责人<select name="assignee" required>'+options(h.people.map(x=>[x.login,displayTerm(x.login)]))+'</select></label>'+input('due','期限 · 无依据留空','date','')+input('reason','补证与期限依据','text','required maxlength="500"'):''),id,enabled?'派发补证':'');
   Object.assign(dialog.querySelector('form').dataset,{stamp:h.stamp,rev:h.rev});return
 }
 if(a==='bizFind')return modal('搜索扫描件文字','bizSearchPP',input('term','金额或原文关键词','search','required maxlength="60"')+'<p>在已识别的扫描页和图片中查找。请对照原件核实。</p><div id="ppResults"></div><div class="sourceRegion"></div>','','检索');
 if(a==='bizMore')return findPP(dialog.querySelector('form'),Number(id));
 if(a==='bizBank'){
   const h=await api('pp/'+id+'/1');
   const i=h.amountIndex??-1;
   if(i<0)return practiceAction('bizPP',id+'/1');
   dialog.close();modal('银行影像 · 金额核对','','<div class="sourceRegion"></div>'+button('查看本页文字','bizPP','link',id+'/1')+button('原件','download','link',id),'','');
   return showRegion('pp/'+id+'/1/'+i)
 }
 if(a==='bizQuestions'){
    const h=boardData.body;
    const metric=(...names)=>h.metrics.filter(m=>names.includes(m.name)&&m.expected);
    const q=[
      ['申报总额为什么有三种数值？',metric('正文列示','表一申报','表二分项'),'表一是逐笔申报合计，表二是本金、利息和已列费用相加。差额须逐笔回查。'],
      ['专项银行去账能计作收回吗？',metric('专项去账 · 非入账'),'不能。去账仅说明付款侧证据，实际收回以通过复核的到账流水扣除冲正为准。'],
      ['目前已确认和实际到账分别是多少？',Object.entries(h.collections).map(([name,amount])=>({name,amount})),'只有总额反馈时不分摊，空白表示尚无有效记录。处置回款和委托人实收分别统计。'],
      ['已复核采用多少？',metric('全批复核采用','原件复核 · 已确认申报'),'原件只计已复核的明细，说明书逐笔复核完毕才汇总。两种口径不能相加。']
    ].filter(([,values])=>values.length);
    return modal('按当前台账核对 · 人民币元','',q.map(([t,v,n])=>'<details><summary>'+t+'</summary>'+table('name 口径|amount 金额',v)+'<p>'+n+'</p></details>').join(''),'','')
 }
 if(a==='bizPrint')return window.print();
 if(a==='bizFreeze'){await api('board',{digest:boardData.digest});return nav('board')}
 if(a==='bizVersion'){
   const h=await api('board/'+id);
   return modal('内部核对表','', '<p>'+ (h.current?'与当前口径一致':'历史版本 · 需重新核查')+'</p>'+table('name 统计口径|count 覆盖|amount 金额',h.body.metrics)+table('name 办理口径|amount 金额',Object.entries(h.body.collections).map(([name,amount])=>({name,amount})))+contributionTable(h.body)+table('label 采用项|rev 修订|choice 口径|value 采用值',h.body.adopted)+table('kind 事项|ref 依据|state 状态',h.body.basis),'','')
 }
 if(a==='bizLocate')return showRegion('locate/'+id);
 if(a==='bizBox')return showRegion('pp/'+id);
 if(a==='bizPP'){
   const h=await api('pp/'+id);
   dialog.close();modal('识别文字 · 第 '+h.page+' 页','','<div class="sourceRegion"></div>'+h.boxes.map((b,i)=>button(b.text,'bizBox','link related',id+'/'+i)).join('')+(h.boxes.length?'':'未识别文字，请核对原件'),'','');return
 }
 if(a==='bizOpen'){
   const x=await api('center/'+id);
   const [where,text,mode]=x.fragment,s=Array.from(text),off=x.offset_start,end=off+Array.from(x.raw).length;
   const scan=/^(第\d+页|图片)/.test(where);
   const prev=x.marks[0],choose=scan&&x.can_mark&&canEdit()&&(!prev||['退回','撤回'].includes(prev.state)),judge=(user.level==='lawyer'||user.teamWork===true)&&prev?.state==='送审'&&prev.actor!==user.login,undo=(user.level==='lawyer'||user.teamWork===true)&&prev?.state==='通过';
   const markForm=(choose?'<button type="button" id="pickBox" disabled>手工框选金额</button><small id="boxHelp">点击按钮后依次点选左上角和右下角</small><input type="hidden" name="state" value="送审">':judge||undo?'<label>区域复核<select name="state" required>'+options(undo?[['撤回','撤回']]:[['退回','退回'],['通过','通过']])+'</select></label>':'')+((choose||judge||undo)?input('reason','区域校对说明','text','required maxlength="500"'):'')+(prev?table('rev 版本|actor 经办|state 区域核对|reason 说明',x.marks):'');
   dialog.close();modal('金额原文','bizMark','<p>'+esc(displayTerm(where))+' · '+esc(displayTerm(mode))+' · '+esc(x.kind)+'</p><article>'+esc(s.slice(Math.max(0,off-160),off).join(''))+'<mark>'+esc(x.raw)+'</mark>'+esc(s.slice(end,end+160).join(''))+'</article><div class="sourceRegion"></div>'+button('下载对应版本','download','link',x.file)+markForm,id,choose?'提交定位复核':judge||undo?'记录定位意见':'');
   const form=dialog.querySelector('form');form.dataset.rev=prev?.rev||0;
   if(scan)await showRegion('locate/'+id);
   if(choose&&form.isConnected)$('#pickBox').disabled=false;
   if(choose&&form.isConnected)$('#pickBox').onclick=function begin(){
     const img=form.querySelector('img'),msg=$('#boxHelp');if(!img)return;
     delete form.dataset.box;let start=null;
     msg.textContent='请点左上角';
     img.onclick=ev=>{
       const rect=img.getBoundingClientRect();
       const pt=[Math.round((ev.clientX-rect.left)*10000/rect.width),Math.round((ev.clientY-rect.top)*10000/rect.height)];
       if(!start){start=pt;msg.textContent='请点右下角';return}
       if(pt[0]<=start[0]||pt[1]<=start[1]){msg.textContent='请重新点右下角';return}
       form.dataset.box=JSON.stringify(start.concat(pt));
       const canvas=document.createElement('canvas');canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;
       const c=canvas.getContext('2d');c.drawImage(img,0,0);c.strokeStyle='#1765d1';c.lineWidth=4;
       c.strokeRect(start[0]*canvas.width/10000,start[1]*canvas.height/10000,(pt[0]-start[0])*canvas.width/10000,(pt[1]-start[1])*canvas.height/10000);
       msg.textContent='蓝框为本次选择，点按钮可重选';form.querySelector('canvas')?.remove();img.hidden=true;
       img.after(canvas);
       canvas.onclick=()=>{canvas.remove();img.hidden=false;$('#pickBox').onclick=begin;begin()}
       $('#pickBox').onclick=()=>canvas.click();canvas.scrollIntoView({block:'nearest'})
       img.onclick=null
     }
   };return
 }
 const h=registry;
 if(a==='bizSwitchAsset'&&['valuation','disposal'].includes(id)){
   filters.set(id,{right:$('#bizRight')?.value||''});
   return nav(id);
 }
 if(a==='bizMaterial')return materialForm(h,id);
 if(a==='bizNew'||a==='bizWithFile')return caseCreate(h,{file:a==='bizWithFile'?id:'',parent:current==='valuation'?$('#bizRight')?.value:''});
 if(a==='bizPrices')return caseAssets(h,id);
 if(a==='bizCreateFrom')return caseCreate(h,{kind:id});
 if(a==='bizCorrect'){
   const prior=h.book.byId.get(id);
   if(!prior||!caseCredit(prior.kind)||!['撤回','退回'].includes(prior.state)||h.items.some(x=>x.supersedes===id))
     throw Error('原记录已变化，请刷新后核对。');
   return caseCreate(h,{kind:prior.kind,parent:prior.parent,file:prior.file,prior});
 }
 if(a==='bizNext'){
   const [kind,parent]=id.split('/');
   const record=h.book.byId.get(parent);
   if(!record||!h.book.available(kind,record))throw Error('前序依据已变化，请刷新后核对。');
   return caseCreate(h,{kind,parent});
 }
 if(a==='bizShow')return caseShow(h,id);
}
async function findPP(f,start){
 const term=f.elements.term.value;
 const h=await api('pp/find',{term,start});
 if(!f.isConnected||term!==f.elements.term.value)return;
 f.querySelector('.sourceRegion').replaceChildren();
 $('#ppResults').innerHTML=table('title 原件|page 页|note 匹配原文',h.items,r=>button('定位此处','bizBox','link',[r.file,r.page,r.idx].join('/')))+(start?button('前20条','bizMore','',start-20):'')+(h.more?button('后20条','bizMore','',start+20):'')
}
async function practiceSubmit(a,id,d,f){
 if(a==='bizSaveMaterial'){
   const [subject,remove]=id.split('/'),r=registry.book.byId.get(subject);
   await api('procedure/'+subject+'/materials',{...d,rev:r.materials.length,subjectRev:r.rev,...(remove?{removed:Number(remove)}:{})});
   if(!f.isConnected)return;
   dialog.close();const page=current;await nav(page);
   if(page===current&&registry?.book.byId.has(subject)){
     caseShow(registry,subject);
     const guide=dialog.querySelector('.caseGuide');
     if(guide){guide.open=true;guide.scrollIntoView({block:'nearest'})}
   }
   if(!dialog.open)say(remove?'已解除关联，原件保留':'已关联辅助材料');
   return;
 }
 if(a==='bizAssign'){
    await api('follow/'+id,{...d,rev:Number(f.dataset.rev),stamp:f.dataset.stamp});
    dialog.close();await nav('tasks');say('已生成补证任务');return
 }
 if(a==='bizMark'){
    if(d.state==='送审'&&!f.dataset.box)throw Error('请先框选金额');
    await api('box/'+id,{...d,rev:Number(f.dataset.rev),box:JSON.parse(f.dataset.box||'null')});
    dialog.close();await nav(current);say('定位意见已记录，金额未改变');return
 }
 if(a==='bizPublish'){
    await api('releases/'+id,d);dialog.close();
    if(d.decision==='发布')return nav('shares');
    say('审稿意见已保存。已通过的稿件可由管理员发布。');return
 }
 if(a==='bizSearchPP')return findPP(f,0);
 if(a!=='bizCreate'&&a!=='bizReview')throw Error('请选择有效的办理操作。');
 const creating=a==='bizCreate';
 const target=creating&&current==='log'?'log':caseView(creating?d.kind:registry.book.byId.get(id)?.kind);
 const payload=creating?casePayload(registry,d,f):{...d,rev:Number(f.dataset.rev)};
 const saved=await api(creating?'procedure':'procedure/'+id,payload);
 if(!f.isConnected||!dialog.open)return;
 filters.delete(target);
 dialog.close();await nav(target);
 if(current!==target)return;
 const key=creating?saved.id:id,record=registry.book.byId.get(key);
 const row=Array.from(document.querySelectorAll('#bizTable [data-action=bizShow]')).find(b=>b.dataset.id===key);
 if(row){row.focus({preventScroll:true});row.scrollIntoView({block:'nearest'})}
 say(record?record.kind+' · '+record.ref+' · '+record.state:creating?'已登记，待律师复核。':'办理记录已保存。')
}

function contributionTable(h){return table('label 申报|amount 来源金额|state 核对状态|chosen 采用值|rev 复核版次',h.contributions||[])}

// A live working paper. It has no approval, publication or account-changing actions.
async function tracePaper(printing=false){
 if(!canReadFile()||current!=='trace')return;
 const version=++generation, fresh=await api('trace?series='+encodeURIComponent(traced.plan.id));
 if(version!==generation||current!=='trace')return;
 if(!fresh.verification)throw Error('请先核验原件');
 const build=tracePaperBody(fresh);
 if(printing){
   const prev=$('#paperBody');
   if(!prev||prev.sourceData!==JSON.stringify(fresh)){
     renderTrace(fresh);
     throw Error('来源或办理状态有变化，请重新打开复核稿核对。');
   }
   if(fresh.nodes.some(n=>n.stale)||fresh.legs.concat(fresh.reports).some(x=>x.proofs.some(e=>e.newer))){
     throw Error('存在换版依据，请先完成原件复核。')
   }
   const sheet=$('#workPaper');
   sheet.classList.add('verifiedPrint');
   try{window.print()}finally{sheet.classList.remove('verifiedPrint')}
   return
 }
 traced=fresh;
 $('main').innerHTML='<div class="row paperActions">'+button('返回去向核查','traceBack')+
   button('核对后打印','tracePrint','primary')+'<small>只供内部复核 · 不含审批及对外发布</small></div>'+
   '<div id="workPaper"><div class="stamp">本项目　/　内部复核稿　/　生成于 '+esc(new Date().toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}))+'（北京时间）</div><div id="paperBody">'+build+'</div></div>';
 $('#paperBody').sourceData=JSON.stringify(fresh);
 window.scrollTo(0,0)
}
function tracePaperBody(h){
 const t=h.totals, legs=h.legs;
 const bank=l=>l.proofs.filter(e=>e.role==='银行影像');
 const active=h.nodes.filter(n=>n.state==='认可'&&!n.stale);
 const stale=h.nodes.filter(n=>n.stale).length;
 const staleSources=legs.flatMap(l=>l.proofs).concat(h.reports.flatMap(r=>r.proofs)).some(e=>e.newer);
 const rows=legs.map(l=>{
   const paid=bank(l)[0];
   const link=paid?button(tMoney(l.paid),'bizBank','link',paid.file):'';
   const value=x=>Number(x)>0?esc(tMoney(x)):'待取证';
   return '<tr><td>F0'+l.seq+'　#'+l.seq+'</td><td>'+esc(l.paid_at.slice(0,10))+'</td><td>'+link+'<span class="'+(paid?'valuePrint':'')+'">'+esc(tMoney(l.paid))+'</span></td><td>'+value(l.received)+'</td><td>'+value(l.sent)+'</td><td>'+esc(tMoney(l.untraced))+'</td></tr>'
 }).join('');
 const evidence=legs.map(l=>{
   const proof=(role,caption)=>{
     const e=l.proofs.find(e=>e.role===role);
     return e?tdoc(e.file,caption):'<span>缺'+esc(caption)+'</span>'
   };
   return '<div class="proof"><b>E0'+l.seq+'　申报第 '+l.seq+' 笔</b>　说明书表一第 '+esc(l.row1)+' 行、表二第 '+esc(l.row2)+' 行。合同专户第 '+esc(l.bank_page)+' 页、投资范围第 '+esc(l.scope_page)+' 页。'+
    '银行影像 '+l.copies+' 个路径、'+l.images+' 种内容。份额确认日 '+esc(l.day)+'。<br>'+
    '<span class="'+(l.matching==='conflict'?'warn':'')+'">付款匹配 · '+esc(labels[l.matching]||l.matching)+'</span>　用途原列「'+esc(l.memo)+'」。'+
    '<div class="row">'+proof('申报','说明书')+proof('合同','合同')+proof('份额确认','确认书')+button('全部出处与版本','traceLeg','link',l.seq)+'</div></div>'
 }).join('');
 const reports=h.reports.map((r,i)=>'<div class="proof">D0'+(i+1)+'　'+esc(r.end)+' 管理报告组合第 '+esc(r.portfolio_page)+' 页。第 '+esc(r.date_pages.join('、'))+' 页列示 '+esc(r.as_of)+'，'+(r.end===r.as_of?'与期末一致。':'与期末日期不一致，需核对统计时点。')+tdoc(r.file,'报告原件')+'</div>').join('');
 const conflicts=legs.filter(l=>l.matching==='conflict').map(l=>'第 '+l.seq+' 笔');
 const needs=legs.filter(l=>Number(l.untraced)>0).map(l=>'F0'+l.seq);
 const count=k=>active.filter(n=>n.kind===k).length;
 const outstanding=legs.filter(l=>Number(l.pending)>0).map(l=>'F0'+l.seq);
 return '<h1>'+esc(h.plan.raw_label)+' · 付款与专户入账核查</h1><p>所选期类及关联申报　 /　金额单位为人民币元</p>'+
  ((staleSources||stale)?'<p class="warn">有依据已换版。原列数字仅供历史核对，穿透记录中有 '+stale+' 条须重核。请先查看版本记录。</p>':'')+
  '<h2>'+legs.length+' 笔去账能追到哪里</h2><p>申报合计 <b>'+esc(tMoney(t.amount))+'</b>，其中本金 '+esc(tMoney(t.principal))+'。去账影像按交易去重后合计 '+esc(tMoney(t.paid))+'。'+
  (count('专户入账')?'见下表的逐笔核准金额。':'尚无经复核的专户入账。当前凭证只能支持核对付款和份额。')+
  (conflicts.length?'<strong class="warn">'+conflicts.join('、')+' 原始付款用途存在冲突，须另查入账与交易指令。</strong>':'')+'</p>'+
  '<div class="scroll"><table><thead><tr><th>编号与申报行</th><th>去账日期</th><th>去账</th><th>已核入账</th><th>首层划付</th><th>去账待核入账</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
  '<p>已核下游划付 '+count('下游划付')+' 条，底层标的 '+count('底层标的')+' 条。首层仅统计专户直接划付。待核金额不能据以推算损失或回款。</p>'+
  '<h2>补件建议</h2><ol>'+
  (needs.length?'<li><b>经办人向付款行、保管行及受托人核对</b>　'+needs.join('、')+' 的去账流水、专户入账回执、申购匹配记录和流水编号。逐笔比对产品名称、户名及日期。</li>':'')+
  '<li><b>财务向受托人核对</b>　期初 '+esc(tMoney(legs[0].opening))+' 份的取得、转让及赎回台账。'+legs.length+' 次新增共 '+esc(tMoney(t.change))+' 份，末次 '+esc(tMoney(legs.at(-1).closing))+' 份。不能将期末持仓全部归到本次申报。</li>'+
  '<li><b>律师向受托人及保管行核对</b>　'+(outstanding.length?outstanding.join('、')+' 仍有入账待追踪。':'')+'按入账批次取得交易指令、持仓清单、成交凭证及权属登记。管理报告披露是计划整体数据，不能分摊到个人。</li></ol>'+
  '<div class="evidenceBlock"><h2>证据目录</h2><p>同序号的 F 和 E 分别表示去账与对应凭证。核对申报原列和合同后，再按银行流水编号辨认同笔影像。</p>'+evidence+reports+
  (h.leads?.length?'<h2>调查范围</h2><p>取自 '+esc(h.leads[0].source_date)+' 历史调查的 '+h.leads[0].entries.length+' 条主体线索，未据此推定归入本产品。'+button('查看历史报告','traceSource','link',h.leads[0].digest)+'</p>':'')+
  '<small>本页按当前项目授权读取，供内部补证。实际关联和核准意见须在资金穿透页逐笔查阅。</small></div>'
}

function sourceSupplement(record,file){
 if(!record)return '';
 if(record.label==='压缩包核对'){
    return '<h3>压缩包成员核对</h3><p>按文件内容对照当前登记版本。同一成员的多个出处只作参考，未找到的材料需单独上传。</p>'+
      record.items.map(x=>'<article>成员 '+x.item+'　'+(x.matches.length?x.matches.map(m=>button(m.title+' · 第 '+m.edition+' 版','download','link related',m.file)).join(''):'当前无匹配原件')+'</article>').join('');
 }
 return '<h3>补充识别 · 原台账未变更</h3><p>以下页面已重新识别。请对照原件核验，避免重复入账。</p><div class="sourceRegion"></div>'+
 record.items.map(p=>'<article>'+button('第 '+p.page+' 页','bizPP','link',file+'/'+p.page)+' · '+p.boxes+' 处文字　'+
   (p.hits.length?p.hits.map(x=>button(x.raw+' · '+x.kind+'（'+x.unit+'）','bizBox','link',file+'/'+p.page+'/'+x.idx)).join(''):p.boxes?'未发现可提取的金额':button('无文字，查原页','bizBox','link',file+'/'+p.page+'/original'))+'</article>').join('')
}
async function showIntake(){
 const data=await api('intake');
 if(!['files','center'].includes(current))return;
 const stage=(v,s,fallback)=>v.steps?.[s]?.state||fallback;
 const records=data.items.map(x=>({...x,parse:stage(x,'解析',x.parsed||'排队中'),link:stage(x,'关联','待处理'),
  inference:x.steps?.['关联']?.state==='完成'&&!x.links?(x.parsed==='已解析'?'无金额组':'待核原件'):stage(x,'判读',data.automatic?'待处理':'未开启'),note:Object.entries(x.steps||{}).filter(([,v])=>v.reason).map(([k,v])=>k+' · '+v.tries+' 次 · '+displayTerm(v.reason)).join(' / ')}));
 modal('新增案卷处理进度','','<p>仅列从工作台上传的当前版本。约每 40 秒检查一次，识别失败会自动重试。</p><p>自动分析　'+(data.automatic?'已开启，外部服务仅接收授权范围内的脱敏特征':'未开启，仅在本机匹配资料')+'</p>'+
 button('更新进度','bizIntake')+table('title 资料|edition 版次|parse 提取任务|parsed 结果|pages 扫描页|candidates 金额线索|link 关联|links 关联组|inference 分析|note 待处理',records,x=>(x.note&&canEdit()?button('重新排队','bizRetry','link',x.file):'')+(x.parsed?button('查看解析','bizIntoDoc','link',x.file):'')),'','')
}
function modelCard(x){
 const d=x.judgement;
 if(!d)return x.kind==='候选组'?'<p class="note">本组暂无核查建议。请结合原件核对。</p>':'';
 return '<section class="card"><h3>本组核查建议</h3><strong>'+esc(d.kind)+'　'+esc(d.link)+'</strong>'+(d.caution?'<p class="note">'+esc(d.caution)+'</p>':'')+'<p>优先核查　'+esc(d.next)+'<br>主要风险　'+esc(d.risk)+'</p><small>'+esc(d.at)+' · 根据当时的脱敏信息自动生成。请核对最新证据，申报额和律师意见保持不变。</small></section>'
}
