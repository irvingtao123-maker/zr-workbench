function renderClaimLedger(h){
  const raw=h.origin?.rows.length&&!h.origin.legacy&&!h.items.length;
  const check=raw?'<button type="button" data-action="nav" data-id="checks" class="primary deskAction">逐笔核对'+uiIcon('arrow-right',15)+'</button>':'';
  const rows=h.items,heading=pageHead('claims',check)+originReviewNotice(h.origin)+(rows.length&&h.origin?.rows.length?'<details><summary>对照原始合同与份额凭证</summary>'+originBlock('claims',h.origin)+'</details>':'')+(rows.length?supplementList(h.supplements):'');
  if(raw){
    const view=ledgerViewState($('.rawLedger'));
    $('main').innerHTML=heading+'<div class="ledgerCard rawLedger card">'+originBlock('claims',h.origin)+'</div>';
    bindOrigin(h.origin,view);return
  }
  if(!rows.length&&h.supplements?.length){
    const body=h.supplements.map(x=>'<tr><td>'+button(x.title,'history','link',x.file)+'</td><td>'+esc(x.kind)+'</td><td>'+esc(x.product||'待核')+(x.peer?button('核对'+x.peer.kind,'history','link',x.peer.file):'')+'</td><td>'+esc([x.summary,x.extra].filter(Boolean).join(' · ')||'待核')+'</td><td>'+esc(x.status)+'</td></tr>').join('');
    $('main').innerHTML=heading+'<section class="card ledgerCard"><p>按上传资料自动登记，核对后再计入申报。</p><div class="scroll"><table><thead><tr><th>资料</th><th>类别</th><th>产品</th><th>金额</th><th>状态</th></tr></thead><tbody>'+body+'</tbody></table></div></section>';
    return
  }
  if(!rows.length){
    $('main').innerHTML=heading+'<section class="card ledgerCard"><p class="empty">尚未登记申报明细。</p></section>';
    return;
  }
  const keyOf=r=>r.product_id||'unknown', names=new Map(rows.map(r=>[keyOf(r),r.product||'待确认产品']));
  const perSheet=new Set(rows.map(r=>r.file)).size===1;
  const matches={'有补件':r=>r.supplements?.length,'有行差':r=>ledgerCents(r.line_delta)!==0n,'列有诉讼费':r=>r.fee!=null,'受让':r=>r.origin==='受让','可追踪资金':r=>r.traceable};
  $('main').innerHTML=heading+'<section class="card ledgerCard">'+(perSheet?ledgerHeader(rows):
      '<p class="note">当前包含多份说明书，需分别核对各版明细。</p>')+
    '<div class="row listTools"><input type="search" id="search" placeholder="产品、金额或第几笔" aria-label="搜索申报明细">'+
    '<select id="ledgerFilter" aria-label="按申报情况筛选"><option value="">全部明细</option>'+
    Object.keys(matches).map(name=>'<option>'+name+'</option>').join('')+'</select>'+
    '<button type="button" class="link" id="ledgerReset">清除筛选</button>'+
    (perSheet?'<button type="button" class="ledgerSummary"></button>':'')+'</div>'+
    '<div class="row ledgerSelection"><span id="ledgerSubtotal" aria-live="polite"></span><span id="ledgerOp"></span></div><div id="results"></div></section>';
  if(h.origin?.rows.length)bindOrigin(h.origin);
  const filter=$('#ledgerFilter'), search=$('#search'), summary=$('.ledgerSummary'), previous=filters.get('claims');
  let product=perSheet&&names.has(previous?.product)?previous.product:'', grouped=perSheet&&!!previous?.grouped;
  search.value=previous?.q||'';
  filter.value=Object.hasOwn(matches,previous?.mode)?previous.mode:'';
  function draw(){
    filters.set('claims',{q:search.value,product,grouped,mode:filter.value});
    const rowsHere=rows.filter(r=>(!product||keyOf(r)===product)&&(!filter.value||matches[filter.value](r))&&ledgerMatches(r,search.value));
    const active=!!(product||filter.value||search.value),results=$('#results'), op=$('#ledgerOp');
    if(summary)summary.textContent=grouped?'返回逐笔明细':product?'返回产品汇总':'按产品汇总';
    $('#ledgerReset').hidden=!active;
    $('#ledgerSubtotal').textContent=(product?names.get(product)+' · ':'')+
      (rowsHere.length?rowsHere.length+' 笔'+(perSheet?(active?'　筛选合计 '+ledgerAmount(rowsHere,'amount')+' 元':'')+
        '　本金 '+ledgerAmount(rowsHere,'principal')+' 元':''):'没有匹配的申报。');
    op.replaceChildren();
    results.className=grouped?'ledgerGroups':'ledgerLines';
    if(!rowsHere.length){results.replaceChildren();return}
    if(grouped){
      const groupedRows=new Map();
      for(const row of rowsHere){
        const key=keyOf(row);
        if(!groupedRows.has(key))groupedRows.set(key,[]);
        groupedRows.get(key).push(row);
      }
      const totals=[...groupedRows].map(([key,group])=>({key,name:names.get(key),count:group.length,
         ...Object.fromEntries(['amount','principal','interest','line_delta'].map(k=>[k,ledgerFixed(ledgerTotal(group,k))]))}));
      results.innerHTML=table('name 产品|count 笔数|amount 表一金额|principal 本金|interest 利息|line_delta 行差合计',
        totals,g=>'<button type="button" class="link" data-product="'+esc(g.key)+'">查看明细</button>');
      results.querySelectorAll('[data-product]').forEach(b=>b.onclick=()=>{product=b.dataset.product;grouped=false;draw()});
      return;
    }
    results.innerHTML=table(views.claims[2],rowsHere,r=>perSheet?
      button(r.supplements?.length?'核对补件':'核对','openClaim','link',r.seq)+(r.traceable?button('追踪资金','traceJump','link',r.seq):''):
      r.file&&canReadFile()?button('原件','download','link',r.file):'');
    if(perSheet&&rowsHere.length===1&&canEdit()){
      const r=rowsHere[0];
      op.innerHTML='<button type="button" class="link" id="ledgerTask">跟进第 '+esc(r.seq)+' 笔</button>';
      const b=$('#ledgerTask');
      b.onclick=()=>busy(b,()=>editWork(null,r.file,r.seq));
    }
  }
  if(summary)summary.onclick=()=>{grouped=!grouped;product='';draw()};
  function reset(mode=''){search.value='';product='';grouped=false;filter.value=mode;draw()}
  if($('#ledgerGaps'))$('#ledgerGaps').onclick=()=>reset('有行差');
  $('#ledgerReset').onclick=()=>reset();
  filter.onchange=search.oninput=draw;
  draw();
}


// Keep contracts and totals on one line of sight. Evidence and the full
// computation remain with their contract and use the same actions as checks.
function rawLedgerTable(rows,render){
  const {customerLabel,link,rateInfo,reviewLink,details,candidates,conflicts,locked,proofLinks}=render;
  function breakdown(label,content){
    return content?'<div class="ledgerLine"><b>'+label+'</b><div>'+content+'</div></div>':'';
  }
  const contracts=rows.map((x,index)=>{
    const calc=rateInfo(x);
    const count=locked(x)?(x.review.fields.allocations?.length??1):x.paymentCandidates?.length;
    const payment=count?'<small>'+(locked(x)?(x.postedSeq?'采信流水':'送审流水'):'流水候选')+' '+count+'</small>':'';
    const contract=link(x.file,'合同 P'+x.page);
    const formula='年率 '+calc.rate+(calc.source?' '+link(x.file,'合同 '+calc.source):'')+
      '　天数 '+calc.days+'　利息 / 本息（元） '+(calc.subtotal?calc.interest+' / '+calc.subtotal:'待核')+calc.note;
    const body=breakdown('试算明细',formula)+
      breakdown('证据',contract+proofLinks(x))+breakdown('其他依据',conflicts(x))+
      breakdown(locked(x)?(x.postedSeq?'采信流水':'送审流水'):'付款候选',candidates(x,true));
    return '<tr data-origin-number="'+esc(x.number)+'" data-origin-seq="'+esc(x.postedSeq??'')+'">'+
      '<td><strong>'+esc(x.product)+'</strong><small>'+esc(x.number.slice(-8))+'</small></td>'+
      '<td>'+customerLabel(x)+'<small>'+esc(x.source==='转让'?x.acquired:x.start)+'</small></td>'+
      '<td><strong>'+(x.principal?money(x.principal):'待核')+'</strong><small>'+(x.shares?money(x.shares):'待核')+'</small></td>'+
      '<td>'+calc.rate+'</td><td>'+contract+payment+'</td>'+
      '<td>'+reviewLink(x)+(locked(x)?details(x):x.flags.length?'<small class="ledgerNeeds">'+details(x)+'</small>':'')+'</td>'+
      '<td><button type="button" class="link" data-ledger-toggle aria-expanded="false" aria-controls="ledger-detail-'+index+'">'+
      '<span>明细</span>'+uiIcon('chevron-down',14)+'</button>'+
      '<template><tr class="ledgerDetail" id="ledger-detail-'+index+'"><td colspan="7">'+body+'</td></tr></template></td></tr>';
  });
  return '<div class="scroll ledgerScroll"><table aria-label="债权台账"><thead><tr>'+
    ['产品 / 尾号','客户 / 取得日','本金（元）/ 份额（份）','年率','证据','核查事项','操作'].map(t=>'<th scope="col">'+t+'</th>').join('')+
    '</tr></thead><tbody>'+contracts.join('')+'</tbody></table></div>';
}

function ledgerViewState(root){
  const scroll=root?.querySelector('.ledgerScroll');
  if(!scroll)return;
  const expanded=new Set(Array.from(scroll.querySelectorAll('[data-ledger-toggle][aria-expanded="true"]'),
    b=>b.closest('tr').dataset.originNumber));
  return {expanded,rule:!root.querySelector('#book-formula').hidden,top:scroll.scrollTop,left:scroll.scrollLeft};
}
function bindLedgerDetails(el,view){
  const rule=el.querySelector('[data-book-rule]'),formula=el.querySelector('#book-formula');
  const setRule=show=>{
    formula.hidden=!show;
    rule.setAttribute('aria-expanded',String(show));
  };
  rule.onclick=()=>setRule(formula.hidden);
  if(view?.rule)setRule(true);
  for(const b of el.querySelectorAll('[data-ledger-toggle]')){
    const row=b.closest('tr');
    const toggle=()=>{
      const show=b.getAttribute('aria-expanded')!=='true';
      if(show)row.after(b.nextElementSibling.content.cloneNode(true));
      else row.nextElementSibling?.matches('.ledgerDetail')&&row.nextElementSibling.remove();
      row.classList.toggle('ledgerOpen',show);
      b.setAttribute('aria-expanded',String(show));
      b.querySelector('span').textContent=show?'收起':'明细';
    };
    b.onclick=toggle;
    if(view?.expanded.has(row.dataset.originNumber))toggle();
  }
  if(view)el.querySelector('.ledgerScroll').scrollTo(view.left,view.top);
}
