const integerFormat = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:0});
const amountParts = ['principal', 'interest', 'costs'];

function cents(value) {
  const match = /^(-?)(\d*)(?:\.(\d{1,2}))?$/.exec(String(value ?? '').trim().replaceAll(',',''));
  if (!match || (!match[2] && !match[3])) return null;
  return BigInt((match[1] || '') + (match[2] || '0') + (match[3] || '').padEnd(2,'0'));
}

function money(value) {
  if (value === null) return '待核';
  const absolute = value < 0n ? -value : value;
  return (value < 0n ? '−' : '') + integerFormat.format(absolute / 100n) + '.' + String(absolute % 100n).padStart(2,'0');
}

export const claimMoney = value => money(cents(value));

function sum(values) {
  return values.includes(null) ? null : values.reduce((total,value) => total + value, 0n);
}

function ledgerModel(claim) {
  const groups = new Map();
  const rows = (claim.items || []).map(item => {
    // The source marks a transferred interest on the row; keep its series and share class intact.
    const name = item.name || '';
    const product = name.replace(/^（受让）/, '') || '产品名称待核';
    const subtotal = cents(item.amount);
    const components = cents(item.componentTotal) ?? sum(amountParts.map(key => cents(item[key])));
    const difference = subtotal === null || components === null ? null :
      (cents(item.difference) ?? (subtotal - components));
    const row = {item, product, subtotal, components, difference};
    if (!groups.has(product)) groups.set(product,[]);
    groups.get(product).push(row);
    return row;
  });
  return {rows, groups, differences:rows.filter(row => row.difference !== null && row.difference !== 0n)};
}

function totalComparison(claim) {
  const body = cents(claim.amount);
  const values = [['正文列示总额',body,null], ['第 1 表 · 各笔申报小计合计',cents(claim.tableTotal),cents(claim.documentVsTable)],
    ['第 2 表 · 本金、利息及其他费用合计',cents(claim.componentTotal),cents(claim.documentVsComponents)]];
  return '<div class="cl-compare" id="cl-compare" hidden><table><caption>说明书三处金额对照（元）</caption>' +
    '<thead><tr><th scope="col">原文位置</th><th scope="col">金额</th><th scope="col">与正文相比</th></tr></thead><tbody>' +
    values.map(([label,value,reportedDifference],index) => {
      const diff = value === null || body === null ? null : -(reportedDifference ?? (body - value));
      const comparison = !index ? '基准' : diff === null ? '待核' : diff === 0n ? '一致' :
        (diff < 0n ? '少 ' : '多 ') + money(diff < 0n ? -diff : diff);
      return '<tr><th scope="row">'+label+'</th><td>'+money(value)+'</td><td>'+comparison+'</td></tr>';
    }).join('')+'</tbody></table><dl class="cf-part-totals" aria-label="第 2 表分项合计（元）">'+
    ['本金','利息','其他费用'].map((label,index)=>'<div><dt>'+label+'合计（元）</dt><dd>'+claimMoney(claim[amountParts[index]])+'</dd></div>').join('')+'</dl></div>';
}

function summary(ctx, claim, internal, statement, resultRows) {
  const toggle = internal ? '<button type="button" class="cl-text" data-cl-totals aria-expanded="false" aria-controls="cl-compare">'+
    ctx.icon('list-checks',14)+(claim.reconciled===false?'核对总额差异':'核对总额')+'</button>' : '';
  const warning=claim.reconciled===false?'正文与表内合计不符，待经办核对':statement.differences.length?'逐笔金额待核对':'';
  const alert = internal && warning ? '<span class="cf-warning">'+warning+'</span>' : '';
  const inspect = internal && statement.differences.length ? '<button type="button" class="cl-text" data-cl-open-differences>查看差异笔次</button>' : '';
  const fallback = internal ? '待取得凭证' : '共享资料尚未列示';
  return '<section class="cl-summary card zr-card"><div class="cl-summary-body"><div class="cl-balance">'+
    '<div class="cf-balance-heading"><h2>说明书列示的申报总额</h2>'+alert+'</div><p><strong>'+money(cents(claim.amount))+'</strong><span>元</span></p>'+
    '<div class="cl-links"><button type="button" class="cl-text" data-cv-doc="'+ctx.esc(claim.doc)+'">'+
    ctx.icon('file-text',15)+'金额说明书</button>'+toggle+inspect+'</div></div>'+
    '<dl class="cl-status">'+(resultRows||'<div><dt>审查确认金额</dt><dd>'+fallback+'</dd></div><div><dt>实际受偿金额</dt><dd>'+fallback+'</dd></div>')+'</dl></div>' +
    (internal ? totalComparison(claim) : '') + '</section>';
}

function groupList(ctx, model, state, internal) {
  const normalize = text => text.normalize('NFKC').toLocaleLowerCase().replace(/\s+/g,'');
  const query = normalize(state.query);
  const parts = [];
  let count = 0;
  for (const [product, group] of model.groups) {
    const matchesName = normalize(product).includes(query);
    const visible = group.filter(row =>
      (!state.onlyDifferences || (row.difference !== null && row.difference !== 0n)) &&
      (matchesName || normalize(row.item.name || '').includes(query) ||
        [String(row.item.sequence),'第'+row.item.sequence+'笔'].includes(query)));
    if (!visible.length) continue;
    count += visible.length;
    const open = state.expanded.has(product) || state.onlyDifferences || Boolean(query);
    const filtered = visible.length < group.length;
    parts.push('<details class="cl-group" data-cl-group="'+ctx.esc(product)+'"'+(open?' open':'')+'><summary>'+
      '<span class="cl-product">'+ctx.icon('chevron-right',14)+'<strong>'+ctx.esc(product)+'</strong></span>'+
      '<span class="cl-group-count">'+(filtered?visible.length+' / '+group.length:group.length)+' 笔</span>'+
      '<span class="cl-product-amount">'+money(sum(visible.map(row=>row.subtotal)))+'</span></summary>'+
      '<div class="cl-rows">'+visible.map(row=>{
        const {sequence,name} = row.item;
        const transferred = (name || '').startsWith('（受让）') ? ' · 受让' : '';
        const warning = internal && row.difference !== null && row.difference !== 0n ? '<small class="cl-diff-label">有差异</small>' : '';
        const label = '<span>第 '+ctx.esc(sequence)+' 笔'+transferred+'</span>'+warning+'<b>'+money(row.subtotal)+'</b>';
        return internal ? '<button type="button" data-cl-row="'+ctx.esc(sequence)+'" aria-controls="cl-inspector" aria-pressed="'+
          (state.selected === row)+'">'+label+ctx.icon('chevron-right',14)+'</button>' :
          '<div class="cl-read-row">'+label+'</div>';
      }).join('')+'</div></details>');
  }
  return {html:parts.join('') || '<p class="cl-empty">没有符合条件的笔次。</p>', count};
}

function initialState(model, claim, params = {}) {
  let row = model.rows[0];
  if (params.line !== undefined) {
    row = model.rows.find(r => (!params.doc || params.doc === claim.doc) && String(r.item.sequence) === String(params.line));
  }
  return {query:'', onlyDifferences:false, selected:row || null, expanded:new Set(row ? [row.product] : [])};
}

function inspector(ctx, row) {
  if (!row) return '<h3>笔次核对</h3><p class="cl-empty">未选中笔次。</p>';
  const {item,subtotal,components,difference} = row;
  const section = (table,kind,label,value) => '<div class="cl-evidence-sum"><span>'+label+'</span><strong>'+money(value)+'</strong></div>'+
    '<button type="button" class="cl-text" data-cl-source="'+kind+'">'+ctx.icon('file-search',14)+
    '第 '+table+' 表 · 序号 '+ctx.esc(item.sequence)+'</button>';
  const status = difference === null ? '分项待核' : difference === 0n ? '两表金额一致' : '第 1 表比第 2 表'+
    (difference > 0n ? '多 ' : '少 ')+money(difference > 0n ? difference : -difference)+' 元';
  const productIndex = (ctx.data.localCase.products || []).findIndex(p => p.name === row.product);
  const sourceId=ctx.data.localCase.facts?.claim?.doc;
  const opinion=sourceId?'<a class="cl-product-link" href="#/opinion?line='+encodeURIComponent(item.sequence)+'&amp;doc='+encodeURIComponent(sourceId)+'">本笔法律意见与复核</a>':'';
  return '<div class="cl-inspector-heading"><span>笔次核对</span><small>人民币元</small></div>'+
    '<h3>原表第 '+ctx.esc(item.sequence)+' 笔</h3><p class="cl-source-name">'+ctx.esc(item.name)+'</p>'+
    '<div class="cl-evidence">'+section(1,'amount','申报小计',subtotal)+'</div>'+
    '<div class="cl-evidence">'+section(2,'components','分项合计',components)+'<dl class="cl-breakdown">'+
    ['本金','利息','其他费用'].map((label,i)=>'<div><dt>'+label+'</dt><dd>'+money(cents(item[amountParts[i]]))+'</dd></div>').join('')+'</dl></div>'+
    '<p class="cl-result'+(difference !== null && difference !== 0n?' has-difference':'')+'">'+status+'</p>'+
    opinion+
    (productIndex < 0 ? '' : '<a class="cl-product-link" href="#/investment?product='+productIndex+'">查看该产品投向</a>')+
    '<button type="button" class="cl-text cl-return" data-cl-return>返回当前笔次</button>';
}

export function renderClaimLedger(ctx, claim, {resultRows = '', filingPage = false} = {}) {
  const model = ledgerModel(claim), state = initialState(model,claim,ctx.params);
  const internal = ctx.data.audience === 'team';
  const list = groupList(ctx,model,state,internal);
  const review = internal ? '<button type="button" class="cl-filter" data-cl-differences aria-pressed="false"'+
    (model.differences.length?'':' disabled')+'>'+ctx.icon('circle-alert',15)+'逐笔差异 <b>'+model.differences.length+'</b></button>' : '';
  return '<div class="cl-ledger">'+summary(ctx,claim,internal,model,resultRows)+
    '<section class="cl-book card zr-card"><header class="cl-book-head"><div><h2>'+(internal?'按产品核账':'申报产品明细')+'</h2>'+
    '<span>'+model.groups.size+' 个产品及期类 · '+model.rows.length+' 笔申报明细</span></div>'+
    '<div class="cl-controls"><label class="cl-search">'+ctx.icon('search',15)+
    '<input type="search" data-cl-query aria-label="查产品或原表笔次" placeholder="查产品或原表笔次" autocomplete="off"></label>'+review+'</div></header>'+
    '<div class="cl-work'+(internal?'':' cl-shared')+'"><div class="cl-list"><div class="cl-columns"><span>产品 / 原表笔次</span>'+
    '<span>笔数</span><span data-cl-column>申报小计（元）</span></div><div data-cl-list>'+list.html+'</div>'+
    '<p class="cl-match" data-cl-count aria-live="polite"></p></div>'+
    (internal?'<aside id="cl-inspector" class="cl-inspector" data-cl-inspector tabindex="-1" aria-label="所选笔次的原表依据">'+inspector(ctx,state.selected)+'</aside>':'')+
    '</div></section><nav class="cv-foot" aria-label="相关办理">'+
    (internal?'<a class="cv-link" href="#/progress?phase=s3&amp;milestone=claim-filing">申报办理节点</a>':'<a class="cv-link" href="#/files">查看共享资料</a>')+
    (filingPage?'<a class="cv-link" href="#/ledger?book=claims">查看项目债权台账</a>':'<a class="cv-link" href="#/claim">查看债权申报</a>')+'</nav></div>';
}

export function bindClaimLedger(root,ctx,claim) {
  if (!claim) return;
  const model = ledgerModel(claim), state = initialState(model,claim,ctx.params);
  const internal = ctx.data.audience === 'team';
  const query = root.querySelector('[data-cl-query]'), list = root.querySelector('[data-cl-list]');
  const aside = root.querySelector('[data-cl-inspector]'), differences = root.querySelector('[data-cl-differences]');
  function updateList() {
    const result = groupList(ctx,model,state,internal);
    list.innerHTML = result.html;
    const buttons = [...list.querySelectorAll('[data-cl-row]')];
    if (internal && !buttons.some(b=>b.dataset.clRow === String(state.selected?.item.sequence))) {
      select(buttons[0],false);
    }
    const filtered = state.onlyDifferences || state.query.trim();
    root.querySelector('[data-cl-column]').textContent = filtered ? '所示笔次小计（元）' : '申报小计（元）';
    root.querySelector('[data-cl-count]').textContent = filtered ? '符合条件 '+result.count+' 笔' : '';
    differences?.setAttribute('aria-pressed',String(state.onlyDifferences));
  }
  function select(button, mobileFocus) {
    state.selected = button ? model.rows.find(row=>String(row.item.sequence) === button.dataset.clRow) : null;
    if (!aside) return;
    list.querySelectorAll('[data-cl-row]').forEach(b => b.setAttribute('aria-pressed',String(b === button)));
    aside.innerHTML = inspector(ctx,state.selected);
    if (button) button.closest('details').open = true;
    if (mobileFocus && window.matchMedia('(max-width: 880px)').matches) aside.focus();
  }
  query.oninput = () => {state.query=query.value;updateList();};
  list.addEventListener('toggle',event=>{
    const el = event.target;
    if (!el.isConnected || !el.matches('.cl-group') || state.onlyDifferences || state.query.trim()) return;
    if (el.open) state.expanded.add(el.dataset.clGroup);
    else state.expanded.delete(el.dataset.clGroup);
  },true);
  list.addEventListener('click',event=>{
    const button = event.target.closest('[data-cl-row]');
    if (button) select(button,true);
  });
  differences?.addEventListener('click',()=>{
    state.onlyDifferences=!state.onlyDifferences;
    if (state.onlyDifferences) {state.query='';query.value='';}
    updateList();
    if (state.onlyDifferences && window.matchMedia('(max-width: 880px)').matches) aside.focus();
  });
  root.querySelector('[data-cl-open-differences]')?.addEventListener('click',()=>{
    state.onlyDifferences=true;state.query='';query.value='';
    updateList();
    const first=list.querySelector('[data-cl-row]');
    if(first){select(first,false);first.focus();}
  });
  const toggle = root.querySelector('[data-cl-totals]');
  toggle?.addEventListener('click',()=>{
    const table=root.querySelector('#cl-compare');
    table.hidden=!table.hidden;
    toggle.setAttribute('aria-expanded',String(!table.hidden));
  });
  aside?.addEventListener('click',event=>{
    const button = event.target.closest('button');
    if (!button || !state.selected) return;
    if (button.hasAttribute('data-cl-source')) {
      ctx.openDoc(claim.doc,undefined,{table:button.dataset.clSource==='amount'?1:2,sequence:state.selected.item.sequence});
    } else if (button.hasAttribute('data-cl-return')) {
      const current=list.querySelector('[aria-pressed="true"]');
      if(current){current.closest('details').open=true;current.focus();}
    }
  });
}
