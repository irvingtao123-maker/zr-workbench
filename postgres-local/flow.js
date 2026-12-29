'use strict';
// Based on the local case viewer's case-scopes.js. Keep match offsets in the displayed text.
const renderSankey=(()=>{
// Only named instruments in an investment-scope clause are used for the coverage graph.
// A match is a citation to a permitted category, never a holding or an allocation amount.
const categories = [
  ['deposit', '存款与存单', /银行存款|定期存款|活期存款|大额可转让存单|大额存单/u],
  ['trust', '信托产品与受益权', /信托计划份额|其他信托计划|信托产品|信托受益权|信托计划受益权/u],
  ['asset-plan', '资产管理计划', /资产管理计划(?:收益权|份额)?|资管计划(?:收益权|份额)?/u],
  ['fund', '投资基金', /契约型基金(?:份额)?|货币市场基金|债券型?基金|证券投资基金|股权投资基金/u],
  ['bond', '债券与票据', /(?:场外债券|国债|中央银行票据|公司债券|企业债券|金融债券|金融债(?!券)|短期融资券|中期票据|(?:银行间市场|交易所)债券|债券)(?!型?(?:基金|证券投资基金)|逆回购|收益权|型(?:资产管理|资管)计划)/u],
  ['repo', '债券逆回购', /债券逆回购/u],
  ['bank-wealth', '银行理财产品', /(?:固定收益类)?银行理财产品/u],
  ['income-right', '收益权与附回购权益', /附(?:加)?回购的(?:债权或债权收益权|股权收益权|债权收益权|股权|债权)|债权收益权|股权收益权|份额收益权|(?:^|(?<=[、，：:）]))收益权(?=[、，；。]|$)/u],
  ['equity', '股权投资', /股权投资(?!基金|收益权|计划)|(?:^|(?<=[、，：:）]))股权(?=[、，；。]|$)/u],
  ['credit', '债权投资', /债权投资(?!基金|收益权|计划)|(?:^|(?<=[、，：:）]))债权(?=[、，；。]|$)/u],
  ['loan', '贷款', /(?:融资贷款|发放贷款|贷款)(?!收益权|资产支持证券)/u],
  ['partnership', '合伙企业份额', /有限合伙(?:企业)?份额/u],
  ['protection', '保障基金', /(?:信托业)?保障基金/u],
  ['pool', '资金池', /资金池/u],
];

const scopeLead = /投资范围(?:包括|为|是|如下)?\s*[：:]?|(?:信托资金|信托计划)(?:依法|主要|可)?(?:投资于|用于|运用于)|(?:可|允许)投资于/u;
const restricted = /不(?:得|能|可|应|允许|包括|投|涉及|纳入|作为|直接|间接|高于|超过|低于)|未(?:经|获|明确|约定|确定|涉及|纳入)|禁(?:止|投)|无权|除[^；。]{0,60}外|排除|仅在|以[^；。]{0,30}为前提|经[^；。]{0,35}(?:批准|同意|许可)|(?:须|需)[^；。]{0,30}(?:批准|同意|核准)|限制|上限/u;

function contractScopes(quote) {
  if (typeof quote !== 'string' || !quote.trim()) return [];
  const found = new Map();
  const withheld = new Set();
  let cursor = 0;
  for (const sentence of quote.split(/[。！？\n]/u)) {
    let offset = cursor;
    cursor += sentence.length + 1;
    const lead = scopeLead.exec(sentence);
    const fragments = sentence.split(/[；;]|[，,](?=(?:但|并|且)?(?:禁止|不得|不包括|未经|仅在|须经|除外))/u);
    let inScope = false;
    let restrictedList = false;
    for (let fragment of fragments) {
      const start = offset;
      offset += fragment.length + 1;
      const opening = scopeLead.exec(fragment);
      // Truncated text can end halfway through a compound such as 债券基金.
      if (/(?:…|\.{3})/.test(fragment)) fragment = fragment.replace(/[^、，,（(；;。]*(?:…|\.{3})[\s\S]*$/u, '');
      const hasLimit = restricted.test(fragment);
      if (opening) inScope = true;
      if (hasLimit || opening) restrictedList = hasLimit;
      const isRestricted = restrictedList;
      if (!isRestricted && (!lead || !inScope)) continue;
      const instruments = opening && !isRestricted ? fragment.slice(opening.index + opening[0].length) : fragment;
      for (const [id, label, pattern] of categories) {
        const match = pattern.exec(instruments);
        if (!match) continue;
        if (isRestricted) withheld.add(id);
        else if (!found.has(id)) found.set(id, {id, label, term: match[0], at: start + fragment.length - instruments.length + match.index});
      }
    }
  }
  return [...found.values()].filter(scope => !withheld.has(scope.id));
}


const colours=['#258e85','#538ac1','#c16820','#8679bf','#3b9fb4','#659454','#d17a61','#5685a0','#a37599','#b49e4f','#5072ac','#35896f','#b76871'];
const exact=cents=>money(ledgerFixed(cents))+' 元';
const total=paths=>paths.reduce((a,p)=>a+p.value,0n);
const option=(id,title)=>'<option value="'+esc(id)+'">'+esc(title)+'</option>';
function scopeGraph(products,key){
 const selected=products.filter(p=>key==='all'||p.key===key),paths=[];
 for(const p of selected){
   if(!p.clause)continue;
   for(const c of contractScopes(p.clause.quote)){
     paths.push({from:p.name,left:p.key,to:c.label,right:c.id,value:1n,product:p,category:c});
   }
 }
 const count=new Set(paths.map(x=>x.left)).size;
 const missing=selected.length-count;
 const general=selected.filter(p=>p.clause?.scope==='计划层面').length;
 return {paths,cols:['产品期类','约定投向'],metric:(selected.length>1?count+' 个期类 · ':'')+new Set(paths.map(x=>x.right)).size+' 类投向'+(selected.length>1?' · '+paths.length+' 条关联':''),
   hint:'每个期类每类投向计一次。实际投资金额须查流水。'+
     (general&&selected.length>1?'其中 '+general+' 个期类仅有计划层面依据。':'')+(missing?'有 '+missing+' 个期类待补依据，未画入图。':''),
   empty:selected[0]?.reason||'暂无可核对的投向条款。'};
}
function bankGraph(h){
 const paths=h.legs.map(l=>{
   const matched=h.verification&&l.recipient_check?.complete;
   return {from:'第 '+l.seq+' 笔'+(l.matching==='conflict'?' · 用途冲突':''),left:l.seq,
     to:matched?'合同专户 · '+h.verification.tail:'收款账户待核',right:matched?'matched':'unknown-'+l.seq,
     value:ledgerCents(l.paid),leg:l};
 });
 if(total(paths)!==ledgerCents(h.totals.paid))throw Error('去账合计不符，暂停绘图。');
 return {paths,cols:['申报对应的去账','凭证所列收款账户'],metric:h.plan.raw_label+' · '+paths.length+' 笔去账 · '+exact(total(paths)),
   hint:'流带按去账金额绘制。'+(paths.every(p=>p.right==='matched')?'收款账号均相符，仍需核实专户入账和认购归属。':'部分收款账号待核。专户入账和认购归属需另行核实。')};
}
function reportGraph(r,name='所选产品'){
 if(!r)return {paths:[],empty:'暂无管理报告。'};
 const paths=r.holdings.map((x,i)=>({from:name,left:r.file,to:x.category,right:i,value:ledgerCents(x.amount),
   report:r,holding:x,percent:x.percent+'%'}));
 if(total(paths)!==ledgerCents(r.total))throw Error('组合与报告总额不符，暂停绘图。');
 return {paths,cols:['计划整体','披露类别'],metric:name+' · '+r.end+' · 运用总额 '+exact(total(paths)),
   hint:'流带按当期报告的金额绘制。各期余额分开查看，不能分摊到个人。'};
}
function flowNodes(paths,isLeft){
 const map=new Map();
 paths.forEach((p,i)=>{
   const key=isLeft?p.left:p.right;
   if(!map.has(key))map.set(key,{name:isLeft?p.from:p.to,idx:map.size,links:[],value:0n});
   const node=map.get(key);
   node.links.push(i);node.value+=p.value;
   if(!isLeft)node.percent=p.percent;
 });
 return [...map.values()];
}
function plot(graph,host,select){
 const {paths,cols}=graph, left=flowNodes(paths,true),right=flowNodes(paths,false);
 const count=Math.max(left.length,right.length),sum=total(paths);
 if(paths.some(p=>p.value<=0n))throw Error('需要核实金额，暂停绘图。');
 const width=Math.max(320,Math.floor(host.getBoundingClientRect().width)),small=width<460;
 // A single contract counts one link per class. Money and report graphs still
 // use the original, amount-proportional geometry and explicit column titles.
 const compact=!!paths[0].product&&left.length===1;
 const fs=small?11:13,space=count>5?31:64;
 const height=compact?Math.max(180,count*28):Math.max(204,count*space);
 const unit=compact?Math.min(24,height/count-12):(height-(count-1)*(count>5?12:25)-22)/Number(sum);
 const x1=small?104:compact?Math.min(162,width*.24):Math.min(168,width*.29);
 const x2=width-(small?132:compact?Math.min(191,width*.325):Math.min(176,width*.31));
 const gap=compact?6:7,top=compact?0:35;
 const bottom=compact?0:paths[0].product?12:27;
 const pos=paths.map(p=>({thickness:Number(p.value)*unit}));
 const clips=s=>s.length>16?s.slice(0,15)+'…':s;
 const title=i=>paths[i].from+' → '+paths[i].to+(paths[i].product?'':' · '+exact(paths[i].value));
 // Stack in opposite-node order so ribbons in the same bundle never cross.
 function layout(nodes,isLeft){
   const other=isLeft?right:left,side=isLeft?'a':'b',x=isLeft?x1-gap:x2;
   const tx=isLeft?x-9:x+gap+9,anchor=isLeft?'end':'start';
   const pad=(height-Number(sum)*unit)/nodes.length;
   let y=top+pad/2;
   let svg=compact?'':'<text x="'+tx+'" y="18" text-anchor="'+anchor+'" class="flowCol">'+cols[isLeft?0:1]+'</text>';
   for(const node of nodes){
     const size=Number(node.value)*unit,cy=y+size/2;
     let edgeY=y;
     node.links.sort((i,j)=>other.findIndex(n=>n.links.includes(i))-other.findIndex(n=>n.links.includes(j)));
     for(const i of node.links){
       pos[i][side]=edgeY;
       edgeY+=pos[i].thickness;
       if((left.length>1)===isLeft)pos[i].colour=colours[node.idx%colours.length];
     }
     const parts=compact&&isLeft?node.name.split(/\s*·\s*(?=[^·]+$)/):[node.name];
     const sub=parts[1]||node.percent||(paths[0].product?(nodes.length===1?node.links.length+' 类':''):exact(node.value));
     const accessible=node.name+'，'+(sub||node.links.length+' 条关联');
     const drawSub=sub&&(!small||sub.length<=14);
     const hit=Math.min(30,size+pad);
     svg+='<g class="flowNode" role="button" tabindex="0" data-bundle="'+node.links.join(',')+'" aria-label="'+esc(accessible)+'">'+
      '<title>'+esc(accessible)+'</title><rect fill="transparent" x="'+(isLeft?0:x)+'" y="'+(cy-hit/2)+'" width="'+(isLeft?x1:width-x2)+'" height="'+hit+'"/>'+
      '<rect x="'+x+'" y="'+y+'" width="'+gap+'" height="'+size+'" rx="2" fill="'+(nodes.length===1?'#186961':colours[node.idx%colours.length])+'"/>'+
      '<text x="'+tx+'" y="'+(cy+(drawSub?-3:4))+'" text-anchor="'+anchor+'" font-size="'+fs+'">'+esc(clips(parts[0]))+'</text>'+
      (drawSub?'<text x="'+tx+'" y="'+(cy+14)+'" text-anchor="'+anchor+'" font-size="'+(fs-1)+'" class="flowSub">'+esc(sub)+'</text>':'')+'</g>';
     y+=size+pad;
   }
   return svg;
 }
 const nodes=layout(left,true)+layout(right,false);
 const bend=(x2-x1)*.47;
 const ribbons=pos.map(({a,b,thickness:t,colour},i)=>{
   const d='M'+x1+' '+a+'C'+(x1+bend)+' '+a+' '+(x2-bend)+' '+b+' '+x2+' '+b+'v'+t+
     'C'+(x2-bend)+' '+(b+t)+' '+(x1+bend)+' '+(a+t)+' '+x1+' '+(a+t)+'Z';
   return '<path d="'+d+'" fill="'+colour+'" color="'+colour+'" data-flow="'+i+'" class="flowBand'+(t<1?' hairline':'')+'" aria-label="'+esc(title(i))+'" role="button" tabindex="'+(paths.length>20?'-1':'0')+'"><title>'+esc(title(i))+'</title></path>';
 }).join('');
 host.innerHTML='<svg role="group" aria-label="投向关系，选择流带或两端节点查看依据" viewBox="0 0 '+width+' '+(top+height+bottom)+'">'+ribbons+nodes+'</svg>';
 for(const label of host.querySelectorAll('text')){
   const max=(label.getAttribute('text-anchor')==='end'?x1:width-x2)-gap-14;
   if(label.getComputedTextLength()>max){
     label.setAttribute('lengthAdjust','spacingAndGlyphs');label.setAttribute('textLength',max);
   }
 }
 const bands=[...host.querySelectorAll('.flowBand')],groups=[...host.querySelectorAll('.flowNode')];
 const indices=b=>b.dataset.bundle?b.dataset.bundle.split(',').map(Number):[+b.dataset.flow];
 let selected=0;
 function focus(ids){
   const matched=i=>ids.includes(i);
   for(const g of groups)g.classList.toggle('picked',indices(g).some(matched));
   bands.forEach((b,i)=>{
     b.classList.toggle('picked',matched(i));b.classList.toggle('faint',paths.length>20&&!matched(i));
   });

 }
 const highlight=i=>{
   selected=i;
   const ids=paths.length>20?left.find(n=>n.links.includes(i)).links:[i];
   focus(ids);
   bands.forEach((b,j)=>{
     b.classList.toggle('chosen',j===i);
     b.setAttribute('aria-pressed',String(j===i));
   });
 };
 for(const el of [...bands,...groups]){
   const ids=indices(el);
   const choose=()=>select(ids[(ids.indexOf(selected)+1)%ids.length]);
   el.onmouseenter=el.onfocus=()=>focus(ids);
   el.onmouseleave=el.onblur=()=>{
     const focused=host.querySelector(':focus-visible');
     if(focused)focus(indices(focused));else highlight(selected);
   };
   el.onclick=choose;
   el.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();choose()}};
 }
 return highlight;
}

function edgeEvidence(p,read,excerptFirst){
 const heading='<h3>'+esc(p.leg?'申报第 '+p.leg.seq+' 笔':p.from)+'</h3><div class="flowTo">↳ '+esc(p.to)+'</div>';
 if(p.product){
   const {clause:c,seqs}=p.product,term=p.category.term,i=p.category.at;
   const note=canEdit()?'<button type="button" class="link" data-action="clauseNote" data-id="'+esc(c.file)+'" data-locator="第 '+esc(c.page)+' 页" data-quote="'+esc(c.quote.length<=800?c.quote:'')+'">批注此页</button>':'';
   const quote=i<0?esc(c.quote):esc(c.quote.slice(0,i))+'<mark>'+esc(term)+'</mark>'+esc(c.quote.slice(i+term.length));
   if(excerptFirst){
     const start=c.quote.slice(0,i).search(/[^；;。！？：:\n]*$/u);
     const tail=c.quote.slice(i+term.length).split(/[；;。！？\n]/u,1)[0];
     const excerpt=esc(c.quote.slice(start,i))+'<mark>'+esc(term)+'</mark>'+esc(tail);
     const level=c.scope==='计划层面'?'仅到计划层面，期类待核':c.status;
     return '<div class="scopeCitation"><div class="scopeLabel">'+uiIcon('book-open-text')+'条款依据<span>'+esc(level)+'</span></div>'+
       '<h3>'+esc(p.to)+'</h3><small>'+esc(c.label)+' · 第 '+esc(c.edition)+' 版</small>'+
       '<p class="scopeExcerpt">“'+excerpt+'”</p></div><div class="scopeActions">'+
       '<button id="flowPage" type="button">'+uiIcon('file-text',15)+'查看原页 · 第 '+esc(c.page)+' 页'+uiIcon('arrow-up-right',14)+'</button>'+
       '<details class="scopeContext"><summary><span class="expandContext">展开上下文</span><span class="collapseContext">收起上下文</span>'+uiIcon('chevron-down',14)+'</summary><blockquote>'+quote+'</blockquote>'+
       '<div>'+esc(c.title)+' · 第 '+esc(c.edition)+' 版 '+button('核对版本','history','link',c.file)+'</div>'+
       '<div class="flowLinks">'+tdoc(c.file,'原件')+note+(seqs.length?'　关联申报 ':'')+seqs.map(s=>button('第 '+s+' 笔','openClaim','link',s)).join('')+'</div></details></div>';
   }
   return heading+'<small>'+esc(c.label)+' · '+(c.scope==='计划层面'?'仅到计划层面，期类待核':esc(c.status))+'</small>'+
     '<div class="flowLinks"><button id="flowPage" type="button">查看原页 · 第 '+esc(c.page)+' 页</button>'+tdoc(c.file,'原件')+note+'</div>'+
     '<blockquote>'+quote+'</blockquote>'+
     '<details class="flowRef"><summary>来源文件</summary>'+esc(c.title)+' · 第 '+esc(c.edition)+' 版 '+button('核对版本','history','link',c.file)+'</details>'+
     '<div class="flowLinks">'+(seqs.length?'关联申报 ':'')+seqs.map(s=>button('第 '+s+' 笔','openClaim','link',s)).join('')+'</div>';
 }
 if(p.leg){
   const l=p.leg;
   return heading+'<strong>'+exact(p.value)+'</strong><p>'+esc(l.paid_at)+'<br>回单用途　'+esc(l.memo)+'</p>'+
    '<p class="'+(l.matching==='conflict'?'warn':'')+'">'+esc(traceAdvice(traced,l))+'</p><div class="flowLinks"><button id="flowLeg" type="button">核对付款凭证</button>'+
    (read?button('补证任务','bizFollow','link','金额/L'+l.seq):'')+'</div>';
 }
 const r=p.report;
 return heading+'<strong>'+exact(p.value)+' · '+esc(p.percent)+'</strong>'+
   '<p>报告期末　'+esc(r.end)+'<br>文内时点　'+esc(r.as_of)+'</p><p>'+esc(r.status)+'</p>'+
   '<p>'+(r.portfolio_page?'第 '+esc(r.portfolio_page)+' 页':'报告中')+'披露组合类别。具体底层标的需补持仓明细和交易凭证。</p>'+tdoc(r.file,'查看报告原件')+(read?button('核对版本','history','link',r.file):'');
}
function flowMaterials(h,products){
 const docs=new Map();
 const add=(source,note)=>{
   if(!source?.file||docs.has(source.file))return;
   docs.set(source.file,{...source,note});
 };
 for(const p of products)add(p.clause,p.name+' · '+(p.clause?.scope==='计划层面'?'计划层面':'投向依据'));
 if(products.some(p=>p.key===h.plan.id)){
   for(const l of h.legs){
     for(const e of l.proofs)if(['合同','份额确认'].includes(e.role))add(e,'第 '+l.seq+' 笔 · '+e.role);
   }
   for(const e of h.extra)add(e,e.role);
 }
 return [...docs.values()];
}
function scopeIndex(g,docs){
 const groups=flowNodes(g.paths,true);
 const list=groups.map(n=>'<div class="flowIndexRow"><b>'+esc(n.name)+'</b><div>'+n.links.map(i=>
   '<button type="button" data-path="'+i+'">'+esc(g.paths[i].to)+'</button>').join('')+'</div></div>').join('');
 return '<details class="flowDrawer"><summary>投向明细与卷内材料</summary>'+list+
   '<h3>卷内材料 · '+docs.length+' 份</h3>'+table('title 文件|note 依据|edition 版次',docs,r=>
      (r.newer?'已有新版 · ':'')+tdoc(r.file)+button('版本','history','link',r.file))+'</details>';
}
function paymentIndex(h,state){
 const kinds=[...new Set(h.nodes.map(n=>n.kind))];
 const filter=kinds.length>1?'<label>凭证环节<select id="flowKind">'+option('','全部环节')+
   kinds.map(k=>option(k,k)).join('')+'</select></label><small id="flowKindCount" role="status"></small>':'';
 return '<details class="flowDrawer" id="flowPayments"><summary>收付明细 · '+h.legs.length+' 笔</summary>'+
  '<div class="flowLinks">'+button('合同与份额','nav','link','contracts')+button('资金核对','nav','link','payments')+button('跟进资金去向','followNode','link','M22')+'</div>'+
  tracePayments(h)+'</details>'+
  (h.nodes.length?'<details class="flowDrawer" id="flowRecords"'+(state.drawer==='nodes'?' open':'')+'><summary>核查记录 · '+h.nodes.length+' 条</summary>'+filter+
   '<small>仅汇总律师认可且依据有效的金额。下游不重复加总，回款单列。</small>'+traceNodes(h)+'</details>':'');
}
function reportIndex(r){
 return '<details class="flowDrawer"><summary>当期组合明细</summary>'+
  '<p>实收信托 '+esc(r.paid_in||'见报告原件')+'　平均剩余期限 '+esc(r.duration||'见报告原件')+(r.duration?' 天':'')+'</p>'+
  table('category 类别|amount 金额（元）|percent 占比（%）',r.holdings)+button('查看各期披露明细','nav','link','holdings')+'</details>';
}
return function renderSankey(h,state){
 const root=$('#traceSankey'),read=canReadFile(),stamp=generation;
 const instance=Symbol();
 root.traceInstance=instance;
 const active=()=>root.isConnected&&generation===stamp&&root.traceInstance===instance;
 if(h.scopeOnly&&!read){root.textContent='暂无已核实的管理报告';return}
 const primary=h.plan.id;
 if(h.scopeOnly){state.mode??='scope'}
 // A verified payment graph belongs to exactly one tranche, not to every option.
 let products=[{key:primary,name:h.plan.raw_label,seqs:h.legs.map(l=>l.seq)}];
 state.product??=h.pendingSeries||primary;
 state.mode=read?(state.mode||'scope'):'report';
 if(!read)state.product=primary;
 const tabs=read?'<nav class="traceViews" aria-label="投向追踪视图">'+
    '<button type="button" id="viewScope">合同投向</button><button type="button" id="viewFunds">去向核查</button></nav>':'';
 root.innerHTML='<div class="traceBar"><div class="flowFields">'+
   (read?'<select id="flowSelect" aria-label="产品"></select>':'<b>'+esc(h.plan.name)+' · 管理报告</b>')+
   '</div><div id="flowResearch"></div></div>'+
   '<div class="traceModes">'+tabs+'<span id="flowMetric"></span>'+
   (h.leads?.length?button('历史主体线索','traceLeads','link'):'')+'</div><div id="flowBody"></div>';
 const choice=$('#flowSelect'),body=$('#flowBody');
 let loading=read,loadError=false,usingIdle=false;
 let redraw=()=>{},prevWidth;
 const resize=new ResizeObserver(()=>{
   if(!active()){resize.disconnect();return}
   const width=Math.floor(root.getBoundingClientRect().width);
   if(width!==prevWidth){prevWidth=width;redraw()}
 });
 resize.observe(root);
 function setupChoice(){
   if(!read)return;
   choice.innerHTML=option('all','全部期类（'+products.length+'）')+products.filter(p=>!p.file).map(p=>option(p.key,p.name)).join('')+products.filter(p=>p.file).map(p=>option(p.key,'原件 · '+p.name)).join('');
   if(!products.some(p=>p.key===state.product)&&state.product!=='all'){
     state.product=products.find(p=>p.key===primary)?.key||products[0]?.key||'all';
   }
   choice.value=state.product;
   if(!choice.value){
     choice.insertAdjacentHTML('beforeend',option(primary,h.plan.raw_label));
     choice.value=primary;
   }
   choice.disabled=false;
 }
 function change(mode,key=state.product){
   if(read&&key!==state.product&&!choice.disabled){
     // Returning to the still verified scope must not wait for an abandoned
     // "all" read, even if the server finishes it after the user moves on.
     if(loading&&request){request.abort();loadVersion++;loading=false}
     loadError=false;
   }
   if(mode!==state.mode||key!==state.product){
     state.drawer='';state.edge=null;state.seq=null;state.path=null;
     if(key!==state.product)state.period=null;
   }
   state.mode=mode;state.product=key;
   if(read)choice.value=key;
   if(read&&mode==='scope'&&(usingIdle||products.some(p=>p.deferred&&(key==='all'||key===p.key)))){
     loadProducts();
     return;
   }
   safeDraw();
 }
 function blank(message,actions='',missing=false){
   body.innerHTML='<section class="traceEmpty">'+(missing?'<div class="emptyIcon">'+uiIcon('file-search',24)+'</div>':'')+
     '<div>'+(missing?'<h3>合同投资范围待核对</h3>':'')+'<p>'+esc(message)+'</p>'+actions+'</div></section>';
 }
 function announce(product){
   root.traceDeferred=loading||loadError?null:products.filter(p=>p.deferred).length;
   root.traceProduct=product||null;
   root.dispatchEvent(new CustomEvent('trace-selection',{detail:root.traceProduct}));
 }
 function openReviewNode(chain){
   const id=state.reviewNode;
   if(!id||!active())return;
   delete state.reviewNode;
   if(!chain.nodes.some(n=>n.id===id))return say('当前版本找不到这项资金记录，请刷新复核中心');
   traceAction('traceReview',id).catch(e=>say(e.message));
 }
 let activePaymentRequest=0;
 async function attachOriginal(p,version){
   const req=++activePaymentRequest;
   const box=body.querySelector('[data-chain]');
   const valid=()=>active()&&box.isConnected&&state.product===p.key&&req===activePaymentRequest;
   try{
     const chain=await api('trace/original/'+encodeURIComponent(p.file));
     if(!valid())return;
     if(chain.originalFile!==p.file||chain.legs.length!==1||chain.legs[0].contract!==p.file||chain.revision!==version)throw Error('本笔复核已更新，请刷新');
     traced=chain;
     const leg=chain.legs[0];
     const credited=chain.nodes.filter(n=>n.kind==='处置回款'&&n.state==='认可'&&!n.stale);
     const text=v=>Number(v)?money(v)+' 元':'待取证';
     box.innerHTML='<p>专户入账 '+text(leg.received)+' · 首层划付 '+text(leg.sent)+' · 处置回款 '+
       (credited.length?ledgerAmount(credited,'amount')+' 元':'待取证')+'</p>'+
       (canEdit()?button('登记本笔证据','traceAdd','link',leg.lot):'')+
       (chain.nodes.length?'<details'+(state.drawer==='nodes'?' open':'')+'><summary>核查记录 · '+chain.nodes.length+' 条</summary>'+traceNodes(chain)+'</details>':'');
     openReviewNode(chain);
   }catch(e){if(valid())box.textContent=e.message||'暂无法核实下游凭证'}
 }
 function draftFunds(p){
   traced=h;
   const rows=(h.origin?.rows||[]).filter(x=>p.file===x.file);
   if(!rows.length)return false;
   const reports=h.origin.reports?.[p.plan]||[];
   const link=(id,label)=>id?button(label,'history','link',id):'';
   const x=rows[0],confirmed=x.review?.state==='通过';
   const transfer=x.source==='转让',payable=transfer?x.price:x.principal;
   const split=confirmed&&x.review.fields.allocations;
   const invoices=x.paymentCandidates||[];
   const parts=split||[{id:confirmed?x.review.fields.payment:x.paymentId,portion:payable}];
   const selected=parts.map(t=>{
     const q=invoices.filter(c=>c.id===t.id&&(split?c.allocatable:c.eligible));
     if(!t.id||!t.portion||q.length!==1)return null;
     const amount=ledgerCents(t.portion),full=ledgerCents(q[0].value);
     return amount>0n&&(split?amount<=full:amount===full)?{...q[0],portion:t.portion}:null;
   });
   const valid=payable&&selected.length&&selected.every(Boolean)&&new Set(parts.map(t=>t.id)).size===parts.length&&
     selected.reduce((v,t)=>v+ledgerCents(t.portion),0n)===ledgerCents(payable);
   const payments=valid?selected:[];
   const quote=x.shares?esc(tMoney(x.shares))+' 份'+((transfer?x.acquired:x.start)?' · '+esc(transfer?x.acquired:x.start):''):'份额待核';
   const docs='<div class="flowLinks">'+link(x.file,'信托合同')+link(x.proof,x.source||'份额凭证')+
       payments.map((t,i)=>link(t.file,confirmed?'已核付款凭证 '+(i+1):'付款候选')).join('')+link(x.accepted,'受理凭证')+
       reports.map((id,i)=>link(id,'管理报告 '+(i+1))).join('')+'</div>';
   const other=invoices.filter(t=>!payments.some(z=>t.id===z.id));
   const support=(other.length?'<details><summary>其他付款候选 · '+other.length+' 条</summary>'+
       table('day 日期|value 金额（元）|locator 定位|reason 核对情况',other,t=>link(t.file,'凭证'))+'</details>':'')+
       (x.flags?.length&&!confirmed?'<p class="note">'+esc(x.flags.join(' · '))+'</p>':'')+
       '<p class="muted">付款和份额按本笔合同核对。受托人实际划付、处置回款和客户到账分别凭证核实，不相互抵扣。</p>'+
       button('核对付款','nav','link','payments')+button('核对合同与份额','nav','link','contracts');
   const header='<section class="card flowFigure"><h2>'+esc(p.name)+' · '+esc(x.review?.state||'待核')+'</h2>'+
     (transfer?'<p>转让对价支付给转让人，不计入信托专户入账。受让本金和份额须另核。</p>':'');
   if(!payments.length){
     body.innerHTML=header+'<p>本金 '+(x.principal?esc(money(x.principal))+' 元':'待核')+' · '+quote+
       '</p><p>未确定唯一付款，不绘制交易金额。</p>'+docs+support+'</section>';
     return true;
   }
   body.innerHTML=header+'<div class="flowLayout"><div class="flowCanvas"><div class="flowPlot"></div>'+
     '<p class="muted">'+(split?'按本合同分摊金额绘制，整笔流水不重复计入。':'连线表示付款凭证与合同的匹配关系。')+'</p></div>'+
     '<section class="flowDetail"><h3>'+(confirmed?'付款已核对':'付款候选 · 待复核')+'</h3>'+
     payments.map(t=>'<p>'+esc(t.day)+' · '+esc(t.locator)+'<br>'+
       (split?'本笔 '+money(t.portion)+' 元 · 流水总额 '+money(t.value)+' 元':esc(t.reason||''))+'</p>').join('')+
      '<p>'+quote+'</p>'+docs+'</section></div>'+support+
      (confirmed&&!transfer?'<div data-chain role="status">正在核对本笔已复核凭证…</div>':'')+'</section>';
   if(confirmed&&!transfer)attachOriginal(p,x.review.rev);
   const paths=payments.map((t,i)=>({from:(t.day||'付款凭证')+(payments.length>1?' #'+(i+1):''),
     left:t.id,to:transfer?x.priorHolder:x.product,right:x.file,value:ledgerCents(t.portion)}));
   const host=body.querySelector('.flowPlot');
   redraw=()=>{
     const highlight=plot({paths,cols:[confirmed?'已核付款':'付款候选',transfer?'转让方':'合同本金']},host,i=>archiveAction('history',payments[i].file));
     highlight(0);
   };
   redraw();
   return true;
 }
 let pendingKey=null;
 async function loadSeries(p){
   if(pendingKey===p.key)return;
   pendingKey=p.key;
   blank('正在核查本期凭证…');
   try{
     const next=await api('trace?series='+encodeURIComponent(p.key));
     if(!active()||state.product!==p.key||state.mode==='scope')return;
     if(next.plan.id!==p.key)throw Error('产品依据已变化，请刷新后重试。');
     next.origin=h.origin;traced=next;
     resize.disconnect();
     renderSankey(next,state);
   }catch(e){if(active()&&state.product===p.key&&state.mode!=='scope')blank(e.message)}
   finally{pendingKey=null}
 }
 function draw(){
   redraw=()=>{};
   if(!active())return;
   const scope=state.mode==='scope',bank=state.mode==='bank',all=state.product==='all';
   const product=products.find(p=>p.key===state.product);
   const metric=$('#flowMetric');
   metric.textContent='';
   if(read){
     $('#viewScope').setAttribute('aria-pressed',String(scope));
     $('#viewFunds').setAttribute('aria-pressed',String(!scope));
   }
   if(loading&&(scope||!all&&state.product!==primary)){
     body.innerHTML='<p class="muted" role="status">正在核对投向依据…</p>';return;
   }
   if(loadError&&(scope||!all&&state.product!==primary)){
     blank('暂时无法读取期类依据。','<button id="flowRetry" type="button">重新读取</button>');
     $('#flowRetry').onclick=loadProducts;return;
   }
   if(!loading){traced=h;announce(product)}
   if(!scope&&all){blank('请选择要核对付款和持仓的具体产品。');return}
   if(!scope&&product?.file&&draftFunds(product))return;
   if(!scope&&product?.key===h.pendingSeries&&h.paymentWarning){
     blank('付款链待核实，'+h.paymentWarning+'。请核对最新合同与付款凭证。',button('查找卷内材料','traceFiles','',product.name));return;
   }
   if(!scope&&product?.mapped&&product.key!==primary){loadSeries(product);return}
   if(!scope&&h.scopeOnly){blank('尚无已核实的付款与持仓关联，请先核对候选凭证。');return}
   if(!scope&&!all&&state.product!==primary){
     const name=product?.name||'此期类';
     blank(name+' 暂无已关联的付款凭证或管理报告。',button('查找卷内材料','traceFiles','',name.replace(/0+(\d+号).*$/,'$1').replace(/(号).+$/,'$1').replace(/[A-Z]\d*类?$/,''))+button('跟进资金去向','followNode','link','M22')+
       '<button type="button" class="link" id="flowBackScope">查看合同投向</button>'+
       (product?.seqs||[]).map(s=>button('申报第 '+s+' 笔','openClaim','link',s)).join(''));
     $('#flowBackScope').onclick=()=>change('scope');
     return;
   }
   const r=h.reports.find(x=>x.end===state.period)||h.reports.at(-1);
   const g=scope?scopeGraph(products,state.product):bank?bankGraph(h):reportGraph(r,h.plan.raw_label);
   if(!g.paths.length){
     blank(g.empty,product?.file?tdoc(product.file,'合同原件')+button('核对合同与付款','nav','link','contracts'):
        product?button('查找卷内材料','traceFiles','',product.name):'',scope&&!all);return;
   }
   const title=scope?'合同约定的投资范围':bank?'认购付款':'计划资产组合';
   const excerptFirst=scope&&!all;
   const basis=scope?'条款依据':bank?'付款凭证':'报告依据';
   const controls=scope?'':'<select id="flowView" aria-label="核查内容">'+
      (read?option('bank','银行去账'):'')+h.reports.map(x=>option(x.end,'管理报告 · '+x.end)).join('')+'</select>';
   const actions=bank?'<div class="flowLinks">'+(canEdit()?button('登记凭证','traceAdd','link'):'')+
      (read?button('内部复核稿','tracePaper','link'):'')+'</div>':'';
   const detail=scope?scopeIndex(g,flowMaterials(h,all?products:[product].filter(Boolean))):bank?paymentIndex(h,state):reportIndex(r);
   if(scope)metric.innerHTML=esc(g.metric)+'<span>线宽不代表金额</span>';
   const summary=excerptFirst?'<div class="scopeFoot"><div>'+uiIcon('info',15)+'合同仅约定可投资的范围，实际投向需另核持仓和划付凭证。</div>'+
     (root.querySelector('#researchStart')?'<button class="link" type="button" id="toResearch">调查线索'+uiIcon('chevron-right',14)+'</button>':'')+'</div>':'';
   body.innerHTML='<section class="flowFigure'+(excerptFirst?' contractFigure':'')+'" aria-label="'+esc(title)+'">'+
     (scope?'':'<div class="flowHeading"><h2>'+title+'</h2><span>'+esc(g.metric)+'</span>'+controls+'</div>')+
     '<div class="flowLayout"><div class="flowCanvas"><div class="flowPlot"></div>'+(excerptFirst?'':'<div class="flowMeta">'+esc(g.hint)+'</div>')+'</div>'+
     '<section class="flowDetail" aria-label="所选流带的依据">'+(excerptFirst?'':'<div class="flowKicker">'+basis+'</div>')+
     '<div id="flowProof" aria-live="polite"></div></section></div>'+summary+
     '<div class="flowFoot">'+actions+detail+'</div></section>';
   const jump=$('#toResearch');
   if(jump)jump.onclick=()=>{
     const section=$('#productResearch');
     if(!section||section.hidden)return;
     section.focus({preventScroll:true});
     section.scrollIntoView({block:'start'});
   };
   if(!scope){
     const view=$('#flowView');
     view.value=bank?'bank':r.end;
     view.onchange=()=>{
       state.period=view.value;state.edge=null;
       change(view.value==='bank'?'bank':'report');
       $('#flowView')?.focus({preventScroll:true});
     };
   }
   const host=root.querySelector('.flowPlot'),proof=$('#flowProof');
   let highlight,selected=bank&&state.seq?g.paths.findIndex(x=>x.leg.seq===state.seq):state.edge;
   if(scope&&state.path)selected=g.paths.findIndex(x=>x.left===state.path[0]&&x.right===state.path[1]);
   if(!Number.isInteger(selected)||!g.paths[selected])selected=0;
   const select=i=>{
     const p=g.paths[i];
     selected=state.edge=i;state.seq=p.leg?.seq;
     state.path=p.product?[p.product.key,p.category.id]:null;
     highlight(i);proof.innerHTML=edgeEvidence(p,read,excerptFirst);
     if(excerptFirst){
       proof.style.setProperty('--ribbon',colours[i%colours.length]);
       const label=proof.querySelector('.scopeLabel span');
       if(label&&!/待|未|仅到|须核/.test(label.textContent))label.classList.add('settled');
     }
     for(const b of root.querySelectorAll('[data-path]'))b.setAttribute('aria-pressed',String(+b.dataset.path===i));
     if(p.leg)$('#flowLeg').onclick=()=>traceAction('traceLeg',String(p.leg.seq)).catch(e=>say(e.message));
     if(p.product){
       $('#flowPage').onclick=async()=>{
         const {key,clause:c}=p.product;
         modal('投向依据 · 第 '+c.page+' 页','','<div class="sourceRegion">正在读取原页…</div>','','');
         const region=dialog.querySelector('.sourceRegion');
         try{await showRegion('trace/scope/'+key+'/'+c.file+'/'+c.page)}
         catch(e){if(region.isConnected)region.textContent=e.message||'原件暂不可用，请重新核对。'}
       };
       const mark=proof.querySelector('mark');
       if(mark){
         // Keep the matched word visible even for long clauses without punctuation.
         // Scroll only the excerpt, never move the reader away from the selected band.
         const box=mark.parentNode;
         const top=mark.getBoundingClientRect().top-box.getBoundingClientRect().top;
         const line=parseFloat(getComputedStyle(box).lineHeight);
         if(top+mark.offsetHeight>box.clientHeight)
           box.scrollTop=Math.max(0,top-Math.min(2*line,box.clientHeight/2));
       }
     }
   };
   for(const b of root.querySelectorAll('[data-path]'))b.onclick=()=>{
     select(+b.dataset.path);
     proof.scrollIntoView({block:'nearest'});
   };
   const records=$('#flowRecords');
   if(records)records.ontoggle=()=>{if(records.isConnected)state.drawer=records.open?'nodes':''};
   const kind=$('#flowKind');
   if(kind){
     const nodes=new Map(h.nodes.map(n=>[n.id,n]));
     kind.onchange=()=>{
       const matches=h.nodes.filter(n=>!kind.value||n.kind===kind.value);
       const visible=new Set();
       for(let node of matches){
         while(node&&!visible.has(node.id)){visible.add(node.id);node=nodes.get(node.parent)}
       }
       for(const el of records.querySelectorAll('[data-trace-node]'))el.hidden=!visible.has(el.dataset.traceNode);
       $('#flowKindCount').textContent=kind.value?'匹配 '+matches.length+' 条，保留相关上游凭证。':'';
     };
   }
   if(records?.open)records.scrollIntoView({block:'nearest'});
   redraw=()=>{highlight=plot(g,host,select);highlight(selected)};
   redraw();select(selected);
   if(bank&&!loading)openReviewNode(h);
 }
 function safeDraw(){
   try{draw()}catch(e){redraw=()=>{};blank(e.message)}
 }
 // The selected clause is validated in the same guarded route as "all".
 // A late reply must not overwrite a newer selection or an unrelated view.
 let loadVersion=0,request=null;
 function sameScope(all){
   // Compare the authorised selector and already verified clauses. A changed
   // version must go back through the ordinary on-demand verification route.
   if(!Array.isArray(all?.products)||all.products.length!==products.length)return false;
   const identity=p=>[p.key,p.file,p.name,p.plan,p.mapped,p.seqs];
   return products.every((p,i)=>{
     const next=all.products[i];
     return next&&!next.deferred&&JSON.stringify(identity(p))===JSON.stringify(identity(next))&&
       (p.deferred||p.reason===next.reason&&JSON.stringify(p.clause)===JSON.stringify(next.clause));
   });
 }
 async function loadProducts(){
   const version=++loadVersion;
   const pick=state.product||'first',prefetch=h.scopeRequest;
   delete h.scopeRequest;
   request?.abort();
   request=prefetch?null:new AbortController();
   loading=true;loadError=false;
   if(version===1)choice.disabled=true;
   else announce(products.find(p=>p.key===state.product));
   if(state.mode==='scope')safeDraw();
   try{
     const signal=request?.signal;
     const all='trace/scope?pick=all';
     let ready=null;
     if(version>1&&typeof peekIdleRead==='function'){
       ready=peekIdleRead(all);
       if(!ready&&pick==='all'){
         const pending=takeIdleRead(all);
         if(pending)ready=await pending;
         if(!active()||version!==loadVersion)return;
       }
     }
     const cached=ready&&sameScope(ready);
     const data=cached?ready:await (prefetch||api('trace/scope?pick='+encodeURIComponent(pick),undefined,false,false,2,signal));
     if(!active()||version!==loadVersion)return;
     if(!data||!Array.isArray(data.products))throw Error('期类依据加载失败');
     loading=false;products=data.products;
     // Reconsult the page cache on every switch. Do not keep reusing a
     // complete snapshot after its permission or revision has expired.
     usingIdle=!!cached;
     setupChoice();
     if(state.mode==='scope'&&products.some(p=>p.deferred&&(state.product==='all'||state.product===p.key))){
       if(!prefetch&&pick===state.product)throw Error('期类依据已变化');
       return loadProducts();
     }
     safeDraw();
   }catch(e){
     if(!active()||version!==loadVersion)return;
     loading=false;loadError=true;announce(null);
     if(state.mode==='scope'||state.product!==primary&&state.product!=='all')safeDraw();
     else say('其他期类暂不可用，请重新打开投向追踪。');
   }
 }
 if(!read){safeDraw();return}
 $('#viewScope').onclick=()=>change('scope');
 $('#viewFunds').onclick=()=>change('bank');
 choice.onchange=()=>change(state.mode,choice.value);
 choice.innerHTML=option(state.product,state.product===primary?h.plan.raw_label:'正在读取产品…');
 if(state.mode!=='scope')safeDraw();
 loadProducts();
};
})();
