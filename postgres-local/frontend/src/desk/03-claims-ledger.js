function renderClaimLedger(h){
  const rows=h.items,heading=pageHead('claims')+(rows.length&&h.origin?.rows.length?'<details><summary>对照原始合同与份额凭证</summary>'+originBlock('trace',h.origin)+'</details>':'')+(rows.length?supplementList(h.supplements):'');
  if(!rows.length&&h.origin?.rows.length){
    $('main').innerHTML=heading+'<div class="ledgerCard">'+originBlock('claims',h.origin)+'</div>';bindOrigin();return
  }
  if(!rows.length&&h.supplements?.length){
    const body=h.supplements.map(x=>'<tr><td>'+button(esc(x.title),'history','link',x.file)+'</td><td>'+esc(x.kind)+'</td><td>'+esc(x.product||'待核')+(x.peer?button('核对'+x.peer.kind,'history','link',x.peer.file):'')+'</td><td>'+esc([x.summary,x.extra].filter(Boolean).join(' · ')||'待核')+'</td><td>'+esc(x.status)+'</td></tr>').join('');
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

