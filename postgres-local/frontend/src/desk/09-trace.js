const tdoc=(id,label='原件')=>canReadFile()?button(label,'download','link',id):button('版本','history','link',id);
const tMoney=n=>money(String(n).replace(/(\.\d\d)0+$/,'$1'));
const tKinds=['专户入账','下游划付','底层标的','权属负担','处置回款','财产线索'];
function traceAdvice(h,leg){
  const valid=h.nodes.filter(n=>n.lot===leg.lot&&n.state==='认可'&&!n.stale);
  const todo=[];
  if(leg.matching==='conflict')todo.push('回单用途「'+leg.memo+'」与合同产品不符，核实认购归属');
  if(leg.recipient_check&&!leg.recipient_check.complete)todo.push('核实回单收款账号');
  if(ledgerCents(leg.untraced)>0n)todo.push('待核入账 '+money(leg.untraced)+' 元，补专户流水与申购回执');
  if(leg.pending!=null&&ledgerCents(leg.pending)>0n)todo.push('待追首层划付 '+money(leg.pending)+' 元，补保管行流水');
  if(valid.some(n=>n.kind==='下游划付'&&!valid.some(x=>x.parent===n.id&&['下游划付','底层标的'].includes(x.kind))))todo.push('划付去向待补交易凭证');
  if(h.nodes.some(n=>n.lot===leg.lot&&n.stale&&['待复核','认可'].includes(n.state)))todo.push('存在换版或上游变化，须重核');
  return todo.join('。')||'按实际凭证复核权属和处置结果';
}
// Reuse the actual task and attachment lists. Their permission checks and actions
// stay on the same elements when moved to the compact header.
function movePageAlerts(main,key){
  const head=main.querySelector('.pageHead'),tools=head?.querySelector('.tools');
  const lists=main.querySelectorAll(':scope > details.supplements');
  if(!tools||!lists.length)return;
  head.classList.add('alertHead');
  const before=tools.querySelector(':scope > button:not(.link),:scope > button.quietAction')||null;
  for(const list of lists){
    const summary=list.querySelector('summary');
    if(list.dataset.area)summary.insertAdjacentHTML('afterbegin',uiIcon('triangle-alert',15));
    summary.insertAdjacentHTML('beforeend',uiIcon('chevron-down',14));
    list.name=key+'-alerts';
    list.onkeydown=e=>{
      if(e.key==='Escape'&&list.open){list.open=false;summary.focus()}
    };
    tools.insertBefore(list,before);
  }
}
function renderTrace(h){
  traced=h;
  const state=filters.get('traceView')||{};
  filters.set('traceView',state);
  if(state.investigation)return traceInvestigation(h);
  $('main').innerHTML=pageHead('trace')+'<div class="card" id="traceSankey"></div>';
  renderSankey(h,state);
}
// Drill-downs replace the chart or open below it, keeping the same selection on return.
function traceInvestigation(h){
  if(!h.leads?.[0]){
    $('main').innerHTML=pageHead('trace',button('‹ 返回投向追踪','traceBack','link'))+
      '<p id="leads">暂无历史调查线索。</p>'+button('调查记录','nav','','runs')+button('跟进财产线索','followNode','link','property-evidence');
    return;
  }
  $('main').innerHTML=pageHead('trace',button('‹ 返回投向追踪','traceBack','link'))+
    '<div class="traceResearch">'+button('调查记录','nav','','runs')+button('跟进财产线索','followNode','link','property-evidence')+'</div>'+
    '<section class="card"><div class="row"><h2>历史主体线索</h2>'+(canReadFile()?button('查阅检索报告','traceSource','',h.leads[0].digest):'')+'</div><p class="note">'+esc(h.leads[0].source_date)+' 历史报告。主体线索尚未证实归属具体产品，金额不计入计划。</p><div class="row listTools"><input id="leadSearch" type="search" aria-label="查找历史线索" placeholder="搜索主体、来源或待补资料"><label>筛选　<select id="pool"><option value="">全部</option><option>P1</option><option>P1 明细</option><option>P2</option><option>P3</option></select></label></div><div id="leads"></div></section>';
  window.scrollTo(0,0);
  const priority=$('#pool'),search=$('#leadSearch'),previous=filters.get('trace');
  priority.value=previous?.priority||'';search.value=previous?.q||'';
  const show=()=>{
    filters.set('trace',{priority:priority.value,q:search.value});
    const q=search.value.trim().toLowerCase();
    const selected=h.leads[0].entries.filter(x=>(!priority.value||x.priority===priority.value)&&
      includesValue([x.label,x.sources,x.gap,x.next].join(' '),q));
    $('#leads').innerHTML=table('priority 层级|label 主体线索|sources 来源|note 待补资料',selected.map(x=>({...x,note:x.gap})),r=>button('核查','traceLead','link',r.key));
  };
  priority.onchange=search.oninput=show;show();
}

function tracePayments(h){
  const t=h.totals,v=h.verification,first=h.legs[0],last=h.legs.at(-1);
  const active=h.nodes.filter(n=>n.state==='认可'&&!n.stale);
  const cards=[[h.legs.length+' 笔申报合计 · 元',t.amount],['申报本金 · 元',t.principal],['去账影像 · 元',t.paid],['新增份额 · 份',t.change]];
  return '<div class="traceFigures">'+cards.map(([k,x])=>'<span>'+k+' <b>'+tMoney(x)+'</b></span>').join('')+'</div>'+
    '<p class="muted">申报含利息 '+money(t.interest)+' 元、诉讼费 '+money(t.fee)+' 元</p>'+
    '<div class="note">'+(v?'合同和管理报告共 '+v.matched+' 处专户账号一致，开户行 '+esc(v.bank)+'，尾号 '+esc(v.tail)+'。逐笔核对收款字段，'+v.receipt_matches+' / '+v.receipt_images+' 种影像全号相符，'+v.ocr_hits+' 笔有两种以上影像相互印证。':'专户登记需经办人员核查。')+'收款账号相符仅支持核对付款去向，实际入账和认购归属仍需单独核实。</div>'+
    table('seq 申报行|number 合同号|paid_at 去账时间|paid 付款（元）|memo 用途|status 匹配|note 下一步',h.legs.map(l=>({...l,paid:money(l.paid),status:l.matching,note:traceAdvice(h,l)})),
      l=>button('查看链路','traceLeg','link',l.seq)+(canReadFile()?button('补证任务','bizFollow','link','金额/L'+l.seq):''))+
    '<details class="traceAmounts"><summary>核对入账、划付及回款（元）</summary>'+
    table('seq 申报行'+(v?'|accountCheck 收款账号相符':'')+'|acquired 份额取得|received 已核入账|sent 已核首层划付|pending 入账待追踪|untraced 去账待核入账|recovered 已核处置回款',
      h.legs.map(l=>{
        const repayments=active.filter(n=>n.lot===l.lot&&n.kind==='处置回款');
        return {...l,accountCheck:l.recipient_check?l.recipient_check.matched+' / '+l.recipient_check.images+' 种'+(l.recipient_check.complete?'':' · 待核'):'待核',
         received:Number(l.received)?money(l.received):'待取证',sent:Number(l.sent)?money(l.sent):'待取证',
         pending:l.pending==null?'待核入账':money(l.pending),untraced:money(l.untraced),
         recovered:repayments.length?ledgerAmount(repayments,'amount'):'待取证'};
      }))+'<small>仅列复核认可且依据仍有效的记录。首层划付不与下游重复加总，处置回款不抵减申报金额。</small></details>'+
    '<h3>份额连续性 · 份</h3>'+table('seq 申报行|day 变动日|opening 期初|change 申购|closing 期末',h.legs,l=>button('确认书','traceProof','link',l.seq))+
    '<small>首笔期初 '+tMoney(first.opening)+' 份需补此前取得和变动依据。末笔期末 '+tMoney(last.closing)+' 份为确认书持仓口径，不能全部归入本次申报。</small>';
}
function traceNodes(h){
  const listNodes=(parent,depth=0)=>h.nodes.filter(n=>n.parent===parent).map(n=>'<article data-trace-node="'+esc(n.id)+'"><div class="row"><strong>'+('↳ '.repeat(Math.min(depth,6)))+'第 '+h.legs.find(l=>l.lot===n.lot)?.seq+' 笔 · '+esc(n.kind)+' · '+esc(n.label)+'</strong>'+button('详情与复核','traceReview','link',n.id)+'</div>'+esc(n.day)+'　'+(n.amount?money(n.amount)+' 元　':'')+esc(n.state)+(n.stale?' · 本项或上游凭证需重核':'')+'　'+esc(n.ref)+'</article>'+listNodes(n.id,depth+1)).join('');
  return '<div id="nodes">'+listNodes(null)+'</div>';
}
async function traceAction(a,id){
  if(a==='tracePaper'||a==='tracePrint')return tracePaper(a==='tracePrint');
  if(a==='traceJump'){
    dialog.close();filters.set('traceView',{mode:'bank',seq:Number(id)});
    await nav('trace');if(current!=='trace')return;
    if(!traced.legs.some(x=>x.seq===Number(id))){
      const stamp=generation,next=await api('trace?seq='+encodeURIComponent(id));
      if(current!=='trace'||stamp!==generation)return;
      next.origin=traced.origin;
      const state={mode:'bank',product:next.plan.id,seq:Number(id)};
      filters.set('traceView',state);traced=next;renderSankey(next,state);
    }
    a='traceLeg';
  }
  if(a==='traceBack'){
    const state=filters.get('traceView')||{};
    if(current==='trace'&&$('#leads'))state.investigation=false;
    await nav('trace');window.scrollTo(0,0);return;
  }
  if(a==='traceLeads'){
    const state=filters.get('traceView');
    state.investigation=true;return traceInvestigation(traced);
  }
  if(a==='traceFiles'){
    filters.set('files',{q:id});return nav('files');
  }
  const h=traced;
  if(a==='traceSource'){
    const res=await api('trace/report/'+id,null,true),link=document.createElement('a');
    link.href=URL.createObjectURL(await res.blob());link.download='历史调查-'+(h.leads.find(x=>x.digest===id)?.source_date||'报告')+'.md';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),60000);return;
  }
  if(a==='traceLeg'||a==='traceProof'){
    const l=h.legs.find(x=>x.seq===Number(id));
    if(!l)throw Error('此笔暂无可追踪的合同批次。');
    if(a==='traceProof'){
      const proof=l.proofs.find(e=>e.role==='份额确认'&&e.title.includes('份额确认书'));
      if(!proof)throw Error('暂未找到该笔份额确认书。');
      return archiveAction('history',proof.file);
    }
    const check=l.recipient_check;
    const back=button('核对第 '+l.seq+' 笔申报','openClaim','link',l.seq);
    const photo=(prefix)=>{
      const originals=l.proofs.filter(p=>p.role==='银行影像'&&!p.newer&&p.sha256.startsWith(prefix));
      return new Set(originals.map(x=>x.sha256)).size===1?button('核对影像','bizBank','link',originals[0].file):'';
    };
    const account=check?'<h3>收款字段核对 · 第 1 页</h3><p>按字段核对合同第 '+esc(l.bank_page)+' 页约定的专户账号。'+check.matched+' / '+check.images+' 种影像相符。同一内容仅列一次，不计入已核入账。</p>'+
      table('index 回单|field 影像字段|status 专户账号',check.evidence.map((e,i)=>({...e,index:'影像 '+(i+1)})),e=>photo(e.prefix))+
      check.gaps.map(gap=>'<p class="note">'+esc(gap)+'</p>').join(''):'';
    modal('第 '+id+' 笔 · '+l.number,'',back+'<article>申报 '+money(l.amount)+' 元 · 本金 '+money(l.principal)+' · 利息 '+money(l.interest)+' · 费用 '+esc(l.fee_raw)+'<br>表一第 '+l.row1+' 行，表二第 '+l.row2+' 行 · 最近办理记录 '+esc(l.steps[0]?.state||'待经办')+'</article>'+
      '<article>付款 '+esc(l.paid_at)+' · '+money(l.paid)+' 元 · '+esc(l.memo)+'<br>'+l.copies+' 个影像路径、'+l.images+' 份不同影像，仅按一笔去账统计。<br>批次 '+esc(l.acquired)+' · '+tMoney(l.opening)+' + '+tMoney(l.change)+' = '+tMoney(l.closing)+' 份</article>'+
      account+l.issues.map(x=>'<p class="note">'+esc(x.kind)+'　'+esc(x.observed)+' / '+esc(x.expected)+'</p>').join('')+
      '<details><summary>合同第 '+esc(l.section)+' 条 · 允许投向摘录</summary><article>'+esc(l.clause)+'</article></details><h3>逐件回查</h3>'+table('role 环节|title 材料|edition 版次|locator 定位|short 版本提示',l.proofs.map(e=>({...e,short:e.newer?'有新版，需重核':'当前版本'})),e=>(canReadFile()&&e.role==='银行影像'&&!e.newer?button('定位金额','bizBank','link',e.file):'')+tdoc(e.file)+(canReadFile()?button('核对版本','history','link',e.file):''))+
      (canEdit()?button('登记本笔证据','traceAdd','primary',l.lot):''),id,'');return;
  }
  if(a==='traceLead'){
    const report=h.leads?.[0],x=report?.entries.find(r=>r.key===id);
    if(!x)throw Error('调查线索已变化，请重新核对。');
    const sources=h.nodes.filter(n=>n.lead===id&&n.source_digest===report.digest);
    const linked=sources.length?'<h3>已关联凭证</h3>'+sources.map(n=>'<article>'+
      button(n.label,'traceReview','link',n.id)+' · '+esc(n.ref)+' · '+esc(n.state)+(n.stale?' · 需重核':'')+'</article>').join(''):'';
    modal(x.label,'','<small>原报告 '+esc(x.key)+' · '+esc(x.sources)+'</small><article>'+esc(x.scale)+'</article><article>'+esc(x.limits)+'</article><p>核查动作　'+esc(x.next)+'</p><p>缺口　'+esc(x.gap)+'</p>'+linked+(canEdit()?button('关联新凭证','traceAdd','primary',id):'')+button('跟进财产线索','followNode','link','property-evidence'),id,'');return
  }
  if(a==='traceAdd'){
    const docs=(await api('list/files')).items;
    if(current!=='trace'||h!==traced)return;
    const fromLead=id.startsWith('L');
    const options=(arr)=>arr.map(x=>'<option value="'+esc(x[0])+'">'+esc(x[1])+'</option>').join('');
    modal('登记穿透证据',a,'<p class="note">按实际凭证逐笔登记。资金仅按本批次可追溯金额填写。线索复核不等同于确认资产权属。</p><label>来源申报<select name="lot" required><option value="">请选择有凭证支持的申报行</option>'+options(h.legs.map(x=>[x.lot,'第 '+x.seq+' 笔 · '+x.number]))+'</select></label><label>环节<select name="kind">'+options((fromLead?['财产线索']:tKinds).map(x=>[x,x]))+'</select></label><label>已认可上游<select name="parent"></select></label><p id="traceHint" role="status" class="note"></p>'+
      input('label','交易对手、标的或线索名称','text','required maxlength="160"')+input('day','凭证日期','date')+input('ref','唯一流水编号或权属、调查文号','text','required maxlength="100"')+input('amount','可归属金额（元）','number','min="0.01" step="0.01"')+input('query','筛选原件名称','search','')+'<label>凭证版本<select name="file" required></select></label>'+input('locator','原件页码或流水行号','text','required maxlength="160"')+'<label>关联理由与金额依据<textarea required name="reason" maxlength="1600" rows="3"></textarea></label>',id,'提交复核');
    const f=dialog.querySelector('form').elements;
    if(id&&!fromLead)f.lot.value=id;
    const submit=dialog.querySelector('form button.primary');
    const hint=$('#traceHint');
    const limits=()=>{
      const k=f.kind.value,l=h.legs.find(x=>x.lot===f.lot.value);
      const parent=h.nodes.find(n=>n.id===f.parent.value);
      const notes=[];
      f.day.min=parent?.day||(k==='专户入账'?l?.paid_at.slice(0,10):'')||'';
      f.amount.removeAttribute('max');
      submit.disabled=false;
      if(!l)notes.push('请先核定属于哪一笔申报。');
      else if(f.parent.required&&!parent){
        if(f.parent.options.length===1){
          notes.push('该笔缺少经认可且仍有效的上游凭证，请先核实上游。');
          submit.disabled=true;
        }else notes.push('请选择本笔已认可的上游记录。');
      }else{
        if(k==='专户入账'&&l.matching==='conflict')notes.push('回单用途为「'+l.memo+'」，与合同产品不符，须另核认购归属。');
        if(k==='专户入账'||k==='下游划付'){
          const used=h.nodes.filter(n=>n.lot===l.lot&&n.state==='认可'&&!n.stale&&n.kind===k&&(n.parent||'')===f.parent.value);
          const remaining=ledgerCents(parent?parent.amount:l.matched)-ledgerTotal(used,'amount');
          if(remaining<=0n){
            notes.push('该笔暂未留有可归属余额，请核对已有记录及其版本。');
            submit.disabled=true;
          }else{
            f.amount.max=ledgerFixed(remaining);
            notes.push('按已认可记录，最多可归属 '+money(f.amount.max)+' 元。');
          }
        }
        if(f.day.min)notes.push('凭证日期不得早于 '+f.day.min+'。');
      }
      hint.textContent=notes.join('');hint.hidden=!notes.length;
    };
    const sync=()=>{
      const k=f.kind.value;
      const kinds={'下游划付':['专户入账','下游划付'],'底层标的':['下游划付'],'权属负担':['底层标的'],'处置回款':['底层标的'],'财产线索':tKinds.slice(0,4)}[k]||[];
      const valid=n=>n.lot===f.lot.value&&n.state==='认可'&&!n.stale&&kinds.includes(n.kind)&&
        !h.nodes.some(x=>x.parent===n.id&&x.state==='认可'&&(
          k==='底层标的'&&['下游划付','底层标的'].includes(x.kind)||k==='下游划付'&&x.kind==='底层标的'));
      const parents=h.nodes.filter(valid);
      f.parent.innerHTML='<option value="">'+(['专户入账','财产线索'].includes(k)?'直接关联本笔':'请选择上游记录')+'</option>'+options(parents.map(n=>[n.id,n.kind+' · '+n.ref+' · '+n.label]));
      f.parent.required=!['专户入账','财产线索'].includes(k);
      f.parent.parentElement.hidden=!f.parent.required&&!parents.length;
      f.amount.required=['专户入账','下游划付','处置回款'].includes(k);
      f.amount.disabled=!f.amount.required;f.amount.parentElement.hidden=!f.amount.required;
      limits();
    };
    f.lot.onchange=f.kind.onchange=sync;f.parent.onchange=limits;sync();
    f.query.oninput=()=>f.file.innerHTML='<option value="">选择资料</option>'+options(docs.filter(x=>x.title.includes(f.query.value)).map(x=>[x.file,x.title+' · 第 '+x.edition+' 版 · '+x.file.slice(0,8)]));f.query.oninput();return
  }
  if(a==='traceReview'){
    const n=h.nodes.find(n=>n.id===id);
    if(!n)throw Error('记录已变化，请刷新后查看。');
    const hasChildren=n.state==='认可'&&h.nodes.some(x=>x.parent===n.id&&['待复核','认可'].includes(x.state));
    const review=(user.level==='lawyer'||user.teamWork===true)&&n.author!==user.login&&['待复核','认可'].includes(n.state)&&!hasChildren;
    const lead=h.leads.find(r=>r.digest===n.source_digest)?.entries.find(x=>x.key===n.lead);
    modal(n.kind+' · '+n.state,a,(n.stale?'<p class="warn">本项或上游凭证有变动，请核对后重新登记。</p>':'')+
      (hasChildren?'<p class="note">已有下游记录。撤销前请先处理下游。</p>':'')+'<article>'+esc(n.label)+' · '+esc(n.ref)+'　'+esc(n.day)+'<br>金额 '+esc(n.amount||'—')+'　登记人 '+esc(displayTerm(n.author))+'<br>'+esc(n.reason)+'</article>'+
      '<p>'+esc(n.title)+' · v'+n.edition+' · '+esc(n.locator)+tdoc(n.file)+'</p>'+(lead?'<p>历史来源 '+esc(lead.label)+' · '+esc(lead.sources)+'</p>':n.lead?'<p>原报告或线索已变化，请重新核对。</p>':'')+
      h.reviews.filter(x=>x.node===id).map(x=>'<article>'+esc(displayTerm(x.actor))+' · '+esc(x.state)+' · '+esc(x.at)+'<br>'+esc(x.reason)+'</article>').join('')+
      (review?'<label>处理<select name="state">'+(n.state==='认可'?'<option>撤销</option>':'<option>退回</option>'+(n.stale?'':'<option>认可</option>'))+'</select></label>'+(n.kind==='专户入账'&&h.legs.some(l=>l.lot===n.lot&&l.matching==='conflict')?'<label><input name="resolved" type="checkbox">已核对用途冲突，并在意见中列明依据</label>':'')+'<label>复核意见<textarea name="reason" required maxlength="1600" rows="4"></textarea></label>':''),id,review?'保存意见':'');
    const confirmation=dialog.querySelector('[name=resolved]');
    if(confirmation){
      const state=dialog.querySelector('[name=state]');
      state.onchange=()=>{
        confirmation.required=state.value==='认可';
        confirmation.disabled=!confirmation.required;
        confirmation.parentElement.hidden=!confirmation.required;
      };
      state.onchange();
    }
  }
}
function traceCloseout(n){
  const detail=n.closeout;
  const state=n.state==='认可'?'撤销':n.state==='待复核'?'退回':'';
  const canAct=(user.level==='lawyer'||user.teamWork===true)&&state&&detail.canAct&&!detail.hasChildren;
  const note=detail.archived?'本批次已归档。':'本项或上游凭证已变化。';
  modal(detail.kind+' · '+n.state,'traceCloseout',
    '<p class="warn">'+note+'该记录不计入当前资金合计。</p>'+
    '<article>'+esc(n.label)+' · '+esc(detail.ref)+'　'+esc(detail.day)+
    '<br>金额 '+esc(detail.amount||'—')+'　登记人 '+esc(displayTerm(n.author))+'</article>'+
    (detail.actor?'<article>'+esc(displayTerm(detail.actor))+' · '+esc(n.state)+'<br>'+esc(detail.opinion)+'</article>':'')+
    (detail.hasChildren?'<p class="note">请先在复核中心处理下游记录。</p>':'')+
    (canAct?'<p>'+state+'后保留复核历史，恢复原件也不会重新入账。</p><input type="hidden" name="state" value="'+state+'">'+
      '<label>复核意见<textarea name="reason" required maxlength="1600" rows="4"></textarea></label>':''),
    n.id,canAct?state+'记录':'');
}
async function traceSave(a,id,d){
  if(a==='traceCloseout'){
    await api('trace/'+id,{...d,staleOnly:true});
    dialog.close();await nav('review');say('已'+d.state+'记录');return;
  }
  if(a==='traceAdd')await api('trace',{...d,revision:traced?.revision,lead:id.startsWith('L')?id:''});
  else await api('trace/'+id,{...d,resolved:d.resolved==='on'});
  const v=filters.get('traceView')||{};
  filters.set('traceView',{mode:'bank',product:traced?.originalFile||traced?.plan.id,drawer:'nodes',seq:traced?.legs.find(l=>l.lot===d.lot)?.seq||v.seq});
  dialog.close();await nav('trace');say('已登记');
}
