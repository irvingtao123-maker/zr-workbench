const checkActions=['inspect','claimRelated','route','scan','readScan','makePack','packList','getPack'];
var ledger;
const itemById=id=>[...ledger.lines,...ledger.issues].find(r=>r.id===id);
function claimBlocks(r){
  const notes=[];
  if(r.missing?.length)notes.push('待补关联　'+r.missing.join('、'));
  const unverified=(r.issue_states||[]).filter(x=>x[1]!=='通过');
  if(unverified.length)notes.push('关联差异尚未通过　'+unverified.map(x=>x[0]).join('、'));
  if((r.flags||[]).some(x=>['引用有新版','底稿有新版','底稿不一致','入库参数差异','补充材料金额待核'].includes(x))||r.evidence.some(x=>x.newer))
    notes.push('依据已换版或底稿有冲突');
  if(r.state==='送审'&&r.history[0]?.details.action==='补证后再核')notes.push('本次经办意见要求补证');
  return notes;
}
// Match the original source IDs. A repeated issue name alone cannot identify a line.
function linkedClaimIssue(line,issue){
  if(!line.issues.includes(issue.kind))return false;
  return issue.dst===line.id||
    line.lots.some(lot=>[lot.lot,lot.payment,lot.position].some(id=>id&&id===issue.dst))||
    issue.evidence.some(e=>e.purpose==='计算来源'&&line.checks.some(c=>c.file===e.file&&c.cell===e.locator));
}
function checkAmountHeader(h){
  const t=h.totals,file=h.lines[0]?.file;
  const changed=ledgerCents(t.gap)!==0n;
  const transferred=h.lines.filter(r=>r.origin==='受让');
  const transfer=transferred.length&&transferred.every(r=>r.recalc!=null)?money(t.transfer_gap)+' 元':'待核';
  const totals=[
    ['表一合计',t.amount],['表二本金',t.principal],['表二利息',t.interest],['表二诉讼费',t.fee],
    ['表二分项合计',t.components],['表一减表二',t.line_gap],['底稿重算利息',t.recalc],['本金＋重算利息＋费用（待核）',t.calculated]
  ];
  return '<div class="checkHead"><div class="row"><div>申报明细合计 <b>'+esc(money(t.amount))+'</b> 元　说明书正文 <b>'+esc(money(t.declared))+'</b> 元　'+
    '<span class="checkGap '+(changed?'warn':'muted')+'">'+(changed?'正文减表一 '+esc(money(t.gap))+' 元':'与表一合计一致')+'</span></div>'+
    '<div>'+(canReadFile()&&file?button('下载说明书','download','link',file):'')+
    '<button type="button" id="checkCompare" class="link" aria-controls="checkTotals" aria-expanded="false">核对总额</button></div></div>'+
    '<div id="checkTotals" hidden><dl>'+totals.map(([name,value])=>'<div><dt>'+name+'</dt><dd>'+esc(value==null?'待核':money(value))+'</dd></div>').join('')+'</dl>'+
    '<div class="row"><small>单位为元。费用横线仅在合计时按零计算。同笔多份底稿核对一致后只计一次。正式递交金额另按凭证核对。</small>'+
    button('重新核算','nav','link','checks')+'</div></div>'+
    (transferred.length?'<div class="checkTransfer">受让前利息归属待核 · 两种起息口径相差 <strong>'+esc(transfer)+'</strong>　'+
      '<button type="button" class="link" id="checkTransfers">查看受让 '+transferred.length+' 笔</button></div>':'')+'</div>';
}
function checkPrompt(r){
  const alerts=[];
  if(r.flags.includes('付款用途冲突'))alerts.push('付款用途冲突');
  if(Number(r.line_gap))alerts.push('行差 '+money(r.line_gap)+' 元');
  if(Number(r.delta))alerts.push('利息差 '+money(r.delta)+' 元');
  if(r.flags.some(v=>v.includes('起息日')||v.includes('期间差异')))alerts.push('计息期间有差异');
  const rest=r.flags.filter(v=>!['付款用途冲突','分项合计差异','分项利息差异','申报与批次为候选关联'].includes(v)&&!v.includes('起息日')&&!v.includes('期间差异'));
  alerts.push(...rest);
  if(r.missing.length)alerts.push('缺关联　'+r.missing.join('、'));
  if(!alerts.length&&r.issues.length)alerts.push(...r.issues);
  if(!alerts.length&&r.flags.includes('申报与批次为候选关联'))alerts.push('批次关联待核');
  return alerts.join(' · ')||'—';
}
function renderChecks(h){
  ledger=h;
  if(!h.lines.length){$('main').innerHTML=pageHead('checks')+'<p class="empty">尚无申报明细。上传合同、份额凭证和银行回单后自动建档，也可核对已有申报说明书和底稿。</p>';return}
  const checks={
    '有证据缺口':r=>r.missing.length,
    '期间差异':r=>r.flags.some(v=>v.includes('起息日')||v.includes('期间差异')),
    '金额差异':r=>Number(r.delta)||Number(r.line_gap)||r.flags.some(v=>['底稿不一致','本金差异','底稿计算差异'].includes(v)),
    '底稿缺序号':r=>r.flags.includes('底稿缺序号'),
    '费用缺证':r=>r.missing.includes('费用'),
    '付款用途冲突':r=>r.flags.includes('付款用途冲突'),
    '受让':r=>r.origin==='受让',
    '有关联差异':r=>r.issue_states.length
  };
  const diffs=h.lines.filter(checks['金额差异']);
  const controls=canReadFile()?button('历史材料','packList')+button('生成申报草稿','makePack','primary'):'';
  const modes=['全部',...Object.keys(checks),'待经办','送审','退回','保留意见','通过','需重核'];
  $('main').innerHTML=pageHead('checks',controls)+'<section class="card checkCard">'+(canReadFile()?'<div id="filingStatus" aria-live="polite">正在核对申报进展…</div>':'')+checkAmountHeader(h)+
    '<div class="row listTools"><input type="search" id="checkQuery" placeholder="产品、金额或第几笔" aria-label="搜索申报">'+
    '<select id="checkFilter" aria-label="筛选申报情况">'+modes.map(s=>'<option value="'+s+'">'+(s==='全部'?'全部申报':s)+(checks[s]?'（'+h.lines.filter(checks[s]).length+' 笔）':'')+'</option>').join('')+'</select>'+
    '<button type="button" class="link" id="checkReset">清除筛选</button>'+
    (diffs.length?'<button type="button" class="link" id="checkDiffs">金额差异 · '+diffs.length+' 笔</button>':'')+
    '<button type="button" id="checkIssues" aria-controls="checked"></button></div>'+
    '<p id="checkSubtotal" aria-live="polite"></p><div id="checked"></div></section>';
  if($('#filingStatus'))loadFilingStatus($('#filingStatus'));
  const compare=$('#checkCompare'),totals=$('#checkTotals'),search=$('#checkQuery'),filter=$('#checkFilter');
  compare.onclick=()=>{
    totals.hidden=!totals.hidden;
    compare.setAttribute('aria-expanded',String(!totals.hidden));
    compare.textContent=totals.hidden?'核对总额':'收起总额';
  };
  const toggle=$('#checkIssues'),result=$('#checked');
  let issues=!!filters.get('checkIssues');
  const draw=()=>{
    filters.set('checkIssues',issues);
    result.className=issues?'checkExceptions':'checkLines';
    toggle.textContent=issues?'‹ 返回逐笔核对':'差异事项 · '+h.issues.length+' 项';
    search.hidden=filter.hidden=issues;
    $('#checkReset').hidden=issues||checkFilter==='全部'&&!checkSearch;
    if($('#checkDiffs'))$('#checkDiffs').hidden=issues;
    if(issues){
      const pending=h.issues.filter(r=>r.state!=='通过').length;
      $('#checkSubtotal').textContent=h.issues.length?'申报与案卷差异 '+h.issues.length+' 项　尚未通过 '+pending+' 项':'暂无差异事项。';
      result.innerHTML=h.issues.length?table('kind 事项|observed 原记录|expected 对照|delta 差额（元）|state 进度',h.issues.map(r=>({...r,observed:formatDifference(r.observed),expected:formatDifference(r.expected)})),
        issue=>button('处理','inspect','link',issue.id)):'';
      return;
    }
    const records=h.lines.filter(r=>(checkFilter==='全部'||checkFilter===r.state||checks[checkFilter]?.(r))&&ledgerMatches(r,checkSearch));
    $('#checkSubtotal').textContent=records.length?records.length+' 笔　表一合计 '+ledgerAmount(records,'amount')+' 元　缺少关联证据 '+records.filter(r=>r.missing.length).length+' 笔':'没有符合条件的申报。';
    result.innerHTML=records.length?table('seq 序号|label 产品|amount 表一金额（元）|state 进度|note 核对提示',records.map(r=>({...r,note:checkPrompt(r)})),r=>button('核对','inspect','link',r.id)):'';
  };
  function select(mode){
    issues=false;filter.value=checkFilter=mode;search.value=checkSearch='';draw();
  }
  toggle.onclick=()=>{issues=!issues;draw()};
  filter.value=checkFilter;search.value=checkSearch;
  $('#checkReset').onclick=()=>select('全部');
  if($('#checkDiffs'))$('#checkDiffs').onclick=()=>select('金额差异');
  if($('#checkTransfers'))$('#checkTransfers').onclick=()=>select('受让');
  filter.onchange=search.oninput=()=>{checkFilter=filter.value;checkSearch=search.value;draw()};
  draw();
}
function inspect(r){
  if(!r)throw Error('当前记录已有变化，请刷新后重试。');
  const blocks=claimBlocks(r);
  let body='<div class="note">'+esc(r.state)+'　修订 '+r.rev+'</div>';
  if(r.seq&&canReadFile())body+='<div class="inlineTools">'+button('查看金额依据','claimEvidence','link',r.seq)+
    (r.traceable?button('追踪资金','traceJump','link',r.seq):'')+
    button('补证任务','bizFollow','link','金额/L'+r.seq)+'</div>';
  if(blocks.length)body+='<p class="warn" id="claimBlocks">通过前须处理　'+esc(blocks.join('。'))+'</p>';
  const related=r.seq?ledger.issues.filter(x=>linkedClaimIssue(r,x)):ledger.lines.filter(x=>linkedClaimIssue(x,r));
  if(related.length)body+='<div class="checkLinks">'+(r.seq?'关联差异':'关联申报')+related.map(x=>button((x.seq?'第 '+x.seq+' 笔':x.kind)+' · '+x.state,'claimRelated','link',x.id)).join('')+'</div>';
  if(r.seq){
    if(Number(r.line_gap)||Number(r.delta))body+='<article class="claimDifference">表一减分项 '+esc(money(r.line_gap))+' 元　底稿重算减表二利息 '+esc(money(r.delta))+' 元。两处差额需对照同一笔核实，不能直接相加。</article>';
    if(r.origin==='受让')body+='<p class="note">核对受让合同、转让价款、过户确认和转让日前的利息归属。两种起息口径的差额仅供复核。</p>';
    body+='<h3>本金、利息与诉讼费</h3><article>'+esc(r.basis)+' · 本金 '+money(r.principal)+' 元　表一金额 '+money(r.amount)+' 元<br>原列利息 '+money(r.interest)+' 元　底稿重算 '+money(r.recalc)+' 元　差 '+money(r.delta)+' 元<br>费用原文 '+esc(r.fee_raw)+' · '+esc(r.fee_check)+'</article>'+
    '<h3>计息参数与底稿</h3><p>按本金 × 年率 × 实际日期差 ÷ 年基数，逐笔四舍五入至分。到期后计息和受让前权益需另核依据。</p>'+
    '<article>说明书 '+esc(r.period)+' · '+r.word_days+' 天　年率 '+Number(r.word_rate*100).toFixed(2)+'%<br>按说明书期间试算 '+money(r.alternative)+' 元　与原列相差 '+money(r.alternative_gap)+' 元</article>'+
    table('title 文件|cell 位置|seq 原序号|principal 本金|start 起息|maturity 到期|end 截止|rate 年率|days 天数|base 年基数|interest 重算',r.checks,canReadFile()?c=>button('原件','download','link',c.file):null)+
    '<h3>证据完整性</h3><p>'+esc(r.missing.length?'尚未关联　'+r.missing.join('、'):'类别已覆盖，仍需逐项核对原件')+'</p><small>合同、付款、份额为基础核查项，受让和列支费用时另查相应依据。候选关联仅说明有材料可核。</small>'+
    (r.lots.length?table('number 合同|price 取得价|amount 付款额|memo 用途|matching 匹配',r.lots.map(x=>({...x,matching:labels[x.matching]||x.matching})),canReadFile()?x=>button('合同','download','link',x.file):null):'')+
    '<p class="warn">'+esc([...r.flags,...r.issue_states.map(x=>x[0]+'（'+x[1]+'）')].join(' · '))+'</p>';
  }else body+='<article>原值　'+esc(r.observed)+'<br>对照　'+esc(r.expected)+'</article>';
  body+=table('title 资料|edition 版次|locator 定位|purpose 证明事项',r.evidence,e=>button('版本','history','link',e.file)+(canReadFile()?button('原件','download','link',e.file):''));
  const fields={action:'建议处理',proposal:'拟调整',principal:'本金',interest:'计息',fee:'费用',proof:'证据'};
  if(r.history.length)body+='<h3>经办与复核记录</h3>'+r.history.map(h=>'<article><b>'+esc(h.state)+' · '+esc(displayTerm(h.actor))+'</b>　'+esc(h.at)+'<br>'+esc(h.reason)+'<small>'+esc(Object.entries(fields).filter(([key])=>h.details[key]).map(([key,name])=>name+'　'+h.details[key]).join(' ／ '))+'</small></article>').join('');
  const review=(user.level==='lawyer'||user.teamWork===true)&&r.state==='送审'&&r.history[0]?.actor!==user.login;
  const submit=canEdit()&&r.state!=='送审';
  if(submit)body+='<label>建议处理<select name="action"><option>保留原值</option><option>建议调整</option><option>补证后再核</option></select></label>'+input('proposal','拟调整内容和金额','text','maxlength="500"')+(r.seq?input('principal','本金核对意见')+input('interest','计息依据和期间意见')+input('fee','费用核验意见')+input('proof','证据核验及缺件说明'):'');
  if(review)body+='<label>复核决定<select name="state"><option>退回</option><option>保留意见</option><option '+(blocks.length?'disabled':'')+'>通过</option></select></label>';
  if(submit||review)body+='<label>处理依据及说明<textarea name="reason" rows="3" maxlength="2000" required></textarea></label><small>意见单独留痕，不改变原件和原始金额。</small>';
  modal(r.seq?'第 '+r.seq+' 笔 · '+r.label:r.kind,'route',body,r.id,submit?'提交复核':review?'登记复核意见':'');
  const draft=claimDrafts.get(r.id);
  if(draft){
    claimDrafts.delete(r.id);
    if(draft.stamp===r.stamp){
      const form=dialog.querySelector('form[data-form=route]');
      for(const [name,value] of draft.fields){
        const field=form.elements.namedItem(name);
        if(field)field.value=value;
      }
    }else say('该笔记录已有更新，请按最新资料重新填写意见。');
  }
  if(submit){
    const choice=dialog.querySelector('[name=action]'),proposal=dialog.querySelector('[name=proposal]');
    choice.onchange=()=>{
      const enabled=choice.value==='建议调整';
      proposal.required=enabled;proposal.disabled=!enabled;proposal.parentElement.hidden=!enabled;
    };
    choice.onchange();
    dialog.querySelectorAll('input[name=principal],input[name=interest],input[name=fee],input[name=proof]').forEach(field=>field.maxLength=500);
  }
  dialog.scrollTop=0;
}
async function pack(path,data){
  const res=await api(path,data,true), link=document.createElement('a');
  link.href=URL.createObjectURL(await res.blob());link.download='申报核对材料-内部草稿.zip';link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),60000);
}
async function checkAction(a,id){
  if(a==='inspect'||a==='claimRelated')return inspect(itemById(id));
  if(a==='makePack'){
    const templates=await api('claim-templates');
    return modal('生成内部申报草稿',a,
    '<label>明细模板<select name="template"><option value="">使用卷内说明书</option>'+templates.items.map(t=>'<option value="'+esc(t.id)+'">'+esc(t.filename)+'</option>').join('')+'</select><small>可在项目资料上传名称带“模板”或“样表”的 Word 或 Excel（5 MiB 内）。按单表列顺序生成草稿，不复制签章或公式。</small></label>'+
    '<p>当前 '+ledger.lines.length+' 笔，已通过 '+ledger.lines.filter(r=>r.state==='通过').length+' 笔，缺少关联证据 '+ledger.lines.filter(r=>r.missing.length).length+' 笔，尚未通过的差异事项 '+ledger.issues.filter(r=>r.state!=='通过').length+' 项。</p><p>打包当前说明书、逐笔核对工作簿、证据目录和数据快照。包含未完成事项和内部意见，不含原件，不会递交或外发。</p>',id,'生成并下载');}
  if(a==='packList'){
    const h=await api('packages');
    return modal('历史材料','',table('at 生成时间|actor 经办账号|digest 文件指纹',h.items,r=>button('下载','getPack','link',r.id)),id,'');
  }
  if(a==='getPack')return pack('packages/'+id);
  if(a==='scan'){
    const h=await api('files/'+id+'/ocr');
    const text=h.pages.map(p=>'<article><b>第 '+p.page+' 页</b><small>建议归档　'+esc((p.suggestion.candidates||[]).map(k=>h.names[k]).join('、')||'请人工确认')+'</small><details><summary>查看识别文字</summary>'+esc(p.text_content)+'</details></article>').join('');
    return modal('查看文字','readScan','<p class="note">文字可能识别错误，请与原件核对。识别稿仅限内部查看，未作脱敏。PDF 每次识别指定一页，图片填 1。</p>'+(text||'<p>尚无单页识别记录。点「核对本版文字与金额」查看整卷识别结果。</p>')+button('核对本版文字与金额','centerFile','link',id)+button('下载原件','download','link',id)+(canEdit()?button('人工归档','category','link',id)+input('page','识别页码','number','required min="1" max="5000" value="1"'):''),id,canEdit()?'读取或识别该页':'');
  }
}
async function checkSave(a,id,d){
  if(a==='readScan'){await api('files/'+id+'/ocr',{page:Number(d.page)});await checkAction('scan',id);return}
  if(a==='makePack'){await pack('packages',{stamp:ledger.stamp,template:d.template||''});dialog.close();return}
  await api('checks/'+id,{...d,stamp:itemById(id).stamp,state:d.state||'送审'});
  const previous=itemById(id);
  claimDrafts.delete(id);
  if(previous.seq&&checkFilter===previous.state)checkFilter=d.state||'送审';
  dialog.close();await nav('checks');say('已登记');
}
var traced;
