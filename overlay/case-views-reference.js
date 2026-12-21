// Local-case renderers from the standalone demo. State comes exclusively from authorized API responses.
import {renderClaimLedger,bindClaimLedger,claimMoney} from "./case-claim-reference";
import {icon} from "./case-icons";
const caseTasks = data => data.tasks;
const caseEvents = data => data.events;
export function opinionSubject(data,ref) {
  if(data.audience!=='team'||!ref)return null;
  if(ref.matter) {
    const event=caseEvents(data).find(e=>e.id===ref.matter&&!e.taskId&&!e.opinionOf);
    return event?{ref:{matter:event.id},title:event.title,docs:event.docs,phase:event.phase,milestone:event.milestone,stage:event.stage}:null;
  }
  const claim=data.localCase?.facts?.claim;
  if(!claim||!ref.line||ref.doc!==claim.doc||!(data.docs||data.localCase.docs||[]).some(d=>d.id===claim.doc))return null;
  const hits=(claim.items||[]).filter(r=>String(r.sequence)===String(ref.line));
  return hits.length===1?{ref:{doc:claim.doc,line:String(hits[0].sequence)},title:hits[0].subjectLabel || '原表第 '+hits[0].sequence+' 笔 · '+hits[0].name,
    docs:[claim.doc],phase:'s3',milestone:'claim-filing',stage:'filing'}:null;
}
export function bindEvidence(ctx,editor,selected) {
  const docs=(ctx.data.docs||ctx.data.localCase.docs||[]),docById=new Map(docs.map(d=>[d.id,d])), {esc}=ctx;
  const query=editor.querySelector('[data-cp-query]'), available=editor.querySelector('[data-cp-choices]'),chosen=editor.querySelector('[data-cp-chosen]');
  function render() {
    const q=query.value.trim().toLowerCase();
    const matches=docs.filter(d=>!selected.has(d.id) && (!q||(d.title+' '+(d.sourcePath||'')).toLowerCase().includes(q)));
    available.innerHTML=matches.slice(0,8).map(d=>'<button type="button" class="cp-picker-link" data-cp-add-doc="'+esc(d.id)+'" title="'+esc(d.sourcePath||d.title)+'">'+esc(d.title)+'</button>').join('')||
      '<small>没有匹配的原件</small>';
    chosen.innerHTML=[...selected].filter(id=>docById.has(id)).map(id=>
      '<button type="button" class="cp-picked" data-cp-remove-doc="'+esc(id)+'" aria-label="移除 '+esc(docById.get(id).title)+'">'+esc(docById.get(id).title)+' ×</button>').join('');
  }
  query.oninput=render;
  editor.querySelector('.cp-picker').onclick=e=>{
    const b=e.target.closest('button');if(!b)return;
    if(b.dataset.cpAddDoc)selected.add(b.dataset.cpAddDoc);
    if(b.dataset.cpRemoveDoc)selected.delete(b.dataset.cpRemoveDoc);
    render();
  };
  render();
}
const pageSize = 8;
const isClient = ctx => ctx.data.audience === 'client';
const catalogue = ctx => ctx.data.localCase;

function amount(value) {
  if (value == null || String(value).trim() === '') return '待核';
  const n = Number(String(value).replaceAll(',', ''));
  return Number.isFinite(n) ? number.format(n) : '待核';
}

function link(ctx, view, label, params = {}, style = 'cv-link') {
  const target = new URLSearchParams(view==='progress'&&ctx.data.publicExample?{...params,work:'legal'}:params).toString();
  return '<a class="' + style + '" href="#/' + view + (target ? '?' + ctx.esc(target) : '') + '">' + ctx.esc(label) + '</a>';
}

function head(ctx, title, meta = '') {
  return '<header class="cv-head"><h2>' + ctx.esc(title) + '</h2>' + (meta ? '<span>' + ctx.esc(meta) + '</span>' : '') + '</header>';
}

function card(ctx, title, body, meta = '') {
  return '<section class="card zr-card cv-card"><div class="card-body">' + head(ctx, title, meta) + body + '</div></section>';
}

function empty(ctx, title, text, action = '') {
  return '<div class="cv-empty"><strong>' + ctx.esc(title) + '</strong>' + (text ? '<p>' + ctx.esc(text) + '</p>' : '') + action + '</div>';
}

function tabs(ctx, view, items, field, chosen) {
  return '<nav class="cv-tabs" aria-label="视图">' + items.map(([key, title]) =>
    '<a ' + (key === chosen ? 'aria-current="page" ' : '') +
    'href="#/' + view + '?' + field + '=' + encodeURIComponent(key) + '">' + ctx.esc(title) + '</a>').join('') + '</nav>';
}

function docRef(ctx, id, label, page) {
  const doc = catalogue(ctx).docs.find(d => d.id === id);
  if (!doc) return '';
  const position = Number.isSafeInteger(page) && page > 0 ? ' data-cv-page="' + page + '"' : '';
  return '<button type="button" class="cv-source" data-cv-doc="' + ctx.esc(id) + '"' + position + '>' +
    ctx.icon('file-search', 15) + '<span>' + ctx.esc(label || doc.filename || doc.title) + '</span></button>';
}

function paginate(ctx, view, rows, extra = {}) {
  const count = rows.length;
  const max = Math.max(1, Math.ceil(count / pageSize));
  const raw = Number(ctx.params.page);
  const page = Number.isSafeInteger(raw) && raw > 0 ? Math.min(raw, max) : 1;
  const nav = max < 2 ? '' : '<nav class="cv-pages" aria-label="分页">' +
    (page > 1 ? link(ctx, view, '上一页', {...extra, page: page - 1}) : '') +
    '<span>' + page + ' / ' + max + '</span>' +
    (page < max ? link(ctx, view, '下一页', {...extra, page: page + 1}) : '') + '</nav>';
  return {slice: rows.slice((page - 1) * pageSize, page * pageSize), nav};
}

function docList(ctx, view, docs, params = {}, action = () => '') {
  if (!docs.length) return '<p class="cv-note">暂无相关原件。</p>';
  const {slice, nav} = paginate(ctx, view, docs, params);
  return '<ul class="cv-docs">' + slice.map(d =>
    '<li><div><span class="cv-format">' + ctx.esc(d.ext) + '</span>' +
    docRef(ctx, d.id) + action(d) + '</div><small>' + ctx.esc(d.sourcePath || d.group) + '</small></li>').join('') + '</ul>' + nav;
}

const isActionDoc = d => /起诉状|保全申请|查控申请|执行异议|续封申请|质证意见|答辩意见/.test(d.title);
const isOpinionDoc = d => d.kind==='法律意见'||/类案综述|要点分析|法律意见|法律分析|答辩意见的梳理/.test(d.title);

function shared(ctx, view, title) {
  const tests = {
    ledger: d => ['申报材料', '产品合同', '交易凭证'].includes(d.kind),
    claim: d => ['申报材料', '代理与授权'].includes(d.kind),
    investment: d => ['产品合同', '产品资料'].includes(d.kind),
    flow: d => d.kind === '交易凭证',
    action: isActionDoc, opinion: isOpinionDoc,
    review: d => /复核|审查|核查/.test(d.title)
  };
  const docs = catalogue(ctx).docs.filter(tests[view] || (() => true));
  return card(ctx, title, docs.length ? docList(ctx, view, docs) : empty(ctx, '律师团队尚未共享这类材料', '', link(ctx, 'progress', '查看项目进展')));
}

function claimData(ctx) {
  const c = catalogue(ctx);
  const claim = c.facts?.claim;
  return !isClient(ctx) && claim && (ctx.data.docs || c.docs || []).some(d => d.id === claim.doc) ? claim : null;
}

function isClaimFiling(record) {
  return record.milestone === 'claim-filing' || (!record.milestone && record.stage === 'filing');
}

function claimHead(ctx, events, filings) {
  const client = isClient(ctx), esc = ctx.esc;
  const updates = events.filter(isClaimFiling);
  const latest = updates[0];
  const timing = latest?.kind === '沟通' ? '沟通日' : filings.includes(latest) ? '递交日' : '记录日';
  const record = latest ? '<h3>'+esc(latest.title)+'</h3><p class="cf-dateline">'+esc(timing)+' · <time>'+esc(latest.date)+'</time></p>'+
    (latest.note?'<p class="cf-note">'+esc(latest.note)+'</p>':'')+
    link(ctx,'progress',latest.kind==='沟通'?'查看沟通依据':'查看办理记录',{event:latest.id}) :
    '<h3>'+(client?'尚无已共享的申报进展':'尚未登记申报进展')+'</h3>';
  const open = caseTasks(ctx.data).filter(t => !t.reviewOf && t.status !== '已完成' &&
    (isClaimFiling(t) || (!t.milestone && updates.some(e=>e.id===t.eventId))));
  const next = open[0];
  const node = {phase:'s3',milestone:'claim-filing'};
  const help = next ? '<h3>'+esc(next.title)+'</h3><p class="cf-dateline">'+esc([next.owner,next.due?next.due+' 到期':''].filter(Boolean).join(' · '))+'</p>'+
      link(ctx,'progress',client?'查看配合事项':'打开待办',{task:next.id},'main-btn') :
    '<p class="cf-note">'+(client?'目前没有需要您配合的申报事项。':'暂无待办理事项。')+'</p>';
  const register = client || !ctx.data.canManage ? '' : link(ctx,'progress','登记递交凭证',{...node,create:'event',step:'filing-proof'});
  return '<div class="cf-head"><section class="cf-progress card zr-card"><h2>'+(client?'已共享进展':'最近办理')+'</h2>'+record+'</section>'+
    '<section class="cf-work card zr-card"><h2>'+(client?'需我配合':'下一步')+'</h2>'+help+register+'</section></div>';
}

function claimResults(ctx, events, filings) {
  const missing = isClient(ctx) ? '尚无共享记录' : '待取得凭证';
  const result = (step,emptyText) => {
    const record = events.find(e=>!e.taskId&&e.stepId===step);
    return record ? link(ctx,'progress',record.title,{event:record.id}) : isClient(ctx)?missing:emptyText;
  };
  const filingLink = record => {
    const amount = claimMoney(record.filedAmount);
    const source = record.docs?.[0];
    return link(ctx,'progress',amount==='待核'?'金额待核':amount+' 元',{event:record.id})+
      '<small>'+ctx.esc(record.date)+' · '+ctx.esc(record.title)+'</small>'+
      (source?docRef(ctx,source,'查看递交依据'):'');
  };
  let versions = filings.length ? filingLink(filings[0]) : isClient(ctx)?missing:'待核对提交版本';
  if(filings.length>1)versions+='<details class="cf-versions"><summary>其他递交记录（'+(filings.length-1)+'）</summary>'+
    filings.slice(1).map(e=>'<p>'+filingLink(e)+'</p>').join('')+'</details>';
  return '<div><dt>正式提交金额</dt><dd>'+versions+'</dd></div>'+
    '<div><dt>管理人审查</dt><dd>'+result('feedback-table','待取得债权表或审查意见')+'</dd></div>'+
    '<div><dt>法院确认</dt><dd>'+result('feedback-result','待取得确认文书')+'</dd></div>'+
    '<div><dt>实际受偿</dt><dd>'+result('review-payment','待取得到账凭证')+'</dd></div>';
}

function claimView(ctx, view) {
  const filingPage = view !== 'ledger', client = isClient(ctx);
  const claim = claimData(ctx) || (client ? ctx.data.sharedLedgerClaim : null);
  if(!client&&ctx.params.line!==undefined&&ctx.params.version!==undefined){
    const source=claim&&(ctx.data.docs||catalogue(ctx).docs).find(d=>d.id===claim.doc);
    if(!source||ctx.params.doc!==source.id||!ctx.params.version||ctx.params.version!==source.etag||
      claim.items.filter(r=>String(r.sequence)===ctx.params.line).length!==1){
      return card(ctx,'笔次核对','<p role="alert">说明书版本已变化，或该笔次无法唯一定位。</p>'+
        link(ctx,filingPage?'claim':'ledger','重新查看当前台账'));
    }
  }
  const events = caseEvents(ctx.data).filter(e=>!e.opinionOf && !e.reviewOf);
  const filings = events.filter(e=>!e.taskId && isClaimFiling(e) && e.stepId === 'filing-proof');
  const intro = filingPage ? claimHead(ctx,events,filings) : '';
  const results = claimResults(ctx,events,filings);
  const docs = (ctx.data.docs || catalogue(ctx).docs).filter(d => d.kind==='申报材料' || (client && d.kind==='代理与授权'));
  if (claim) {
    const remaining = filingPage?docs.filter(d=>d.id!==claim.doc):[];
    const attachments = remaining.length ? '<details class="cf-attachments"'+(ctx.params.files==='other'?' open':'')+'><summary>'+
      (client?'其他已共享的申报材料':'其他申报材料')+'（'+remaining.length+'）</summary>'+
      docList(ctx,view,remaining,{files:'other'})+'</details>' : '';
    return intro+renderClaimLedger(ctx,claim,{resultRows:results,filingPage})+attachments;
  }
  const proof = filings.length ? card(ctx,'正式递交记录','<dl class="cl-status">'+results+'</dl>') : '';
  if (client && filingPage && !docs.length) return intro+proof;
  const fallback = client?'暂无已共享的债权材料。':catalogue(ctx).facts?.claimError || '尚无可读取的申报金额明细。';
  return intro+proof+card(ctx,'债权材料',
    ((!client || !docs.length)?'<p class="cv-note">'+ctx.esc(fallback)+'</p>':'')+(docs.length?docList(ctx,view,docs):''));
}

function procedure(ctx) {
  const events = caseEvents(ctx.data);
  const progress = link(ctx, 'progress', '查看项目跟进', {tab: 'events'});
  if (!events.length) return card(ctx, '程序记录', empty(ctx,
    isClient(ctx) ? '尚未收到共享的程序记录' : '尚未登记程序记录', '', progress));
  const tasks = caseTasks(ctx.data);
  const rows = events.map(event => {
    const next = tasks.filter(t => t.eventId === event.id || t.id === event.taskId);
    const sources = [...new Set(event.docs || [])].map(id => docRef(ctx, id)).join('');
    const day = event.date ? '<time datetime="' + ctx.esc(event.date) + '">' + ctx.esc(event.date) + '</time>' : '日期待核';
    return '<li><div class="pl-date">' + day + '<small>' + (event.kind === '沟通' ? '沟通日' : '发生日') + '</small></div>' +
      '<article><div class="pl-event-head"><h3>' + link(ctx, 'progress', event.title, {event:event.id}) + '</h3>' +
      '<span>' + ctx.esc([event.kind || '办理', event.owner || '经办人未登记'].join(' · ')) + '</span></div>' +
      (event.note ? '<p>' + ctx.esc(event.note) + '</p>' : '') +
      (event.source ? '<div class="pl-source"><span>来源</span> ' + ctx.esc(event.source) + '</div>' : '') +
      (sources ? '<div class="pl-docs" aria-label="关联原件">' + sources + '</div>' : '') +
      (event.scheduled ? '<div class="pl-source"><span>预定日期</span> ' + ctx.esc(event.scheduled) + '</div>' : '') +
      (next.length ? '<div class="pl-follow"><span>关联办理</span>' + next.map(t => link(ctx, 'progress', t.title, {task:t.id})).join('') + '</div>' : '') +
      '</article></li>';
  }).join('');
  return card(ctx, '程序记录', '<ol class="pl-history">' + rows + '</ol>', events.length + ' 条 · 最近在前') +
    '<div class="cv-foot">' + progress + '</div>';
}

const legalMatters = {
  filing: '债权申报', feedback: '债权审查与补正', meeting: '债权人会议',
  objection: '债权异议', property: '处置核查', distribution: '分配与受偿', followup: '申报后跟进'
};

// The same action may have several tasks and several dated records. File names never establish that it took place.
function matterOf(row) {
  if (row.opinionOf || row.reviewOf) return;
  if (row.milestone === 'claim-filing') return 'filing';
  if (row.milestone === 'claim-feedback') return row.stepId === 'feedback-objection' ? 'objection' : 'feedback';
  if (row.milestone === 'claim-meeting') return 'meeting';
  if (['property-sale','property-question'].includes(row.stepId)) return 'property';
  if (['review-distribution','review-payment'].includes(row.stepId)) return 'distribution';
  if (!row.milestone) return {filing:'filing', followup:'followup', distribution:'distribution'}[row.stage];
}

function actionEvent(ctx, event, compact = false) {
  const dateLabel = event.kind === '沟通' ? '沟通日' : event.taskId ? '办理日' :
    event.stepId === 'meeting-receive' ? '通知收件日' : event.stepId === 'filing-proof' ? '递交日' : '发生日';
  const meta = [dateLabel + ' ' + event.date, event.source, event.owner].filter(Boolean);
  const refs = (event.docs || []).map(id => docRef(ctx, id));
  return '<div class="la-event"><div class="la-event-name">' + link(ctx,'progress', event.title, {event:event.id}) +
    '</div><small>' + ctx.esc(meta.join(' · ')) + '</small>' +
    (event.note ? '<p class="' + (compact ? 'la-excerpt' : 'la-note') + '">' + ctx.esc(event.note) + '</p>' : '') +
    '<div class="la-refs">' + (compact ? refs.slice(0,2) : refs).join('') +
    (compact && refs.length > 2 ? link(ctx,'progress','全部依据（' + refs.length + '）',{event:event.id}) : '') +
    (!isClient(ctx) && !event.taskId ? link(ctx,'opinion','事项意见',{matter:event.id},'la-open') : '') + '</div></div>';
}

function actionTasks(ctx, tasks, showMatter) {
  if (!tasks.length) return '<p class="cv-note">' + (isClient(ctx) ? '目前没有需要您配合的事项。' : '暂无在办事项。') + '</p>';
  const entries = rows => '<ul class="la-tasks">' + rows.map(t => '<li>' + link(ctx,'progress',t.title,{task:t.id}) +
    '<small>' + (showMatter ? link(ctx,'action',legalMatters[matterOf(t)],{matter:matterOf(t)},'la-open') + ' · ' : '') +
    ctx.esc([t.owner, t.status,
      t.due ? '期限 ' + t.due : ''].filter(Boolean).join(' · ')) + '</small></li>').join('') + '</ul>';
  return entries(tasks.slice(0,4)) + (tasks.length > 4 ? '<details class="la-more"><summary>其余 ' +
    (tasks.length - 4) + ' 项</summary>' + entries(tasks.slice(4)) + '</details>' : '');
}

function actionConditions(ctx, events, tasks) {
  const used = new Set([...events,...tasks].map(r => r.stepId));
  const choices = [
    ['claim-meeting','meeting-vote','会议表决','收到表决事项后，核对本户表决资格及参会授权。'],
    ['claim-feedback','feedback-objection','债权表异议','取得审查材料且就具体笔次存在异议时，由律师核对依据与程序。'],
    ['property-evidence','property-question','处置价格疑问','取得具体标的和价格披露后，由律师核查是否提出书面意见。']
  ].filter(([,step]) => !used.has(step));
  if (!choices.length) return '';
  return '<details class="la-fold"><summary>有条件办理的行动</summary><ul class="la-guide">' + choices.map(([milestone,,name,condition]) =>
    '<li><div><strong>' + name + '</strong><p>' + condition + '</p></div>' +
    link(ctx,'progress','查看办理步骤',{phase:'s3',milestone}) + '</li>').join('') + '</ul></details>';
}

function actionPage(ctx, view) {
  const client = isClient(ctx);
  const events = caseEvents(ctx.data).filter(matterOf);
  const tasks = caseTasks(ctx.data).filter(t => t.status !== '已完成' && matterOf(t));
  const occurred = [...new Set(events.map(matterOf))];
  const selected = ctx.params.matter;
  if (selected && [...occurred,...tasks.map(matterOf)].includes(selected)) {
    const updates = events.filter(e => matterOf(e) === selected);
    const next = tasks.filter(t => matterOf(t) === selected);
    const back = link(ctx,view,'返回全部法律行动');
    const entries = updates.length ? '<ul class="la-updates">' + updates.map(e => '<li>'+actionEvent(ctx,e)+'</li>').join('') + '</ul>' :
      '<p class="cv-note">' + (client ? '暂无已共享的办理记录。' : '尚无办理记录。') + '</p>';
    const entry = updates[0] || next[0];
    const params = {create:'event'};
    for (const field of ['stage','phase','milestone']) if (entry[field]) params[field] = entry[field];
    if (selected === 'objection') params.step = 'feedback-objection';
    const register = client || !ctx.data.canManage ? '' : link(ctx,'progress','登记办理进展',params,'soft-btn');
    return '<div class="la-index"><div class="la-back">' + back + register + '</div><div class="la-grid">' +
      card(ctx,legalMatters[selected],entries) + card(ctx,client ? '需我配合' : '待跟进',actionTasks(ctx,next,false)) + '</div></div>';
  }
  const index = occurred.length ? '<ul class="la-matters">' + occurred.map(key => {
    const records = events.filter(e => matterOf(e) === key);
    return '<li><header><h3>' + link(ctx,view,legalMatters[key],{matter:key}) + '</h3>' +
      link(ctx,view,'事项详情（' + records.length + ' 条）',{matter:key},'la-open') + '</header>' +
      actionEvent(ctx,records[0],true) + '</li>';
  }).join('') + '</ul>' : empty(ctx,client?'尚无已共享的行动记录':'尚无已登记的法律行动','');
  let body = '<div class="la-grid">' + card(ctx, client ? '已共享的办理事项' : '已登记的办理事项',index) +
    card(ctx,client ? '需我配合' : '待跟进',actionTasks(ctx,tasks,true)) + '</div>';
  if (!client) body += actionConditions(ctx,events,tasks);
  const docs = (ctx.data.docs || catalogue(ctx).docs).filter(isActionDoc);
  if (docs.length) body += '<details class="la-fold"' + (ctx.params.files==='history' ? ' open' : '') +
    '><summary>' + (client ? '已共享的诉讼与申请材料' : '卷内诉讼与申请材料') + '<small>' + docs.length + ' 份</small></summary>' +
    docList(ctx,view,docs,{files:'history'}) + '</details>';
  return '<div class="la-index">' + body + '</div>';
}

function opinionForm(ctx,subject,row) {
  const esc=ctx.esc;
  return '<form class="mr-form" data-mr-form="opinion" data-opinion-id="'+esc(row?.id||'')+'" data-rev="'+(row?.rev||0)+'"><h3>'+
    (row?'修改意见':'写法律意见')+'</h3><label>具体问题<input name="title" required maxlength="160" value="'+esc(row?.title||'')+'"></label>'+
    '<label>初步意见<textarea name="note" required maxlength="1500" rows="3">'+esc(row?.note||'')+'</textarea></label>'+
    '<label>待补依据（选填）<input name="gap" maxlength="800" value="'+esc(row?.gap||'')+'"></label>'+
    '<fieldset class="cp-picker"><legend>引用原件</legend><input type="search" data-cp-query aria-label="搜索原件" placeholder="按文件名搜索">'+
    '<div data-cp-chosen></div><div data-cp-choices></div></fieldset>'+
    '<label class="mr-check"><input name="public" type="checkbox" '+(row?.public?'checked':'')+'>向委托人共享本条意见</label>'+
    '<footer><button class="main-btn" type="submit">保存意见</button>'+link(ctx,'opinion','取消',subject.ref)+
    '<span role="alert"></span></footer></form>';
}
function requestReviewForm(ctx,row) {
  const lawyers=ctx.data.lawyers,owner=lawyers.find(p=>p.id!==ctx.data.actorId);
  return '<form class="mr-form" data-mr-form="review" data-opinion-id="'+ctx.esc(row.id)+'" data-version="'+ctx.esc(row.opinionVersion)+'"><h3>交内部复核</h3>'+
    '<p class="cv-note">'+ctx.esc(row.title)+' · 第 '+ctx.esc(row.opinionVersion)+' 版</p>'+
    '<label>要核的问题<textarea name="note" required maxlength="1500" rows="2">'+ctx.esc(row.title)+'</textarea></label>'+
    '<div class="mr-fields"><label>复核人<select name="owner">'+lawyers.map(r=>'<option value="'+ctx.esc(r.id)+'"'+(r===owner?' selected':'')+'>'+ctx.esc(r.name)+'</option>').join('')+
    '</select></label><label>期限（选填）<input name="due" type="date"></label></div><footer><button class="main-btn" type="submit">交复核</button>'+
    link(ctx,'opinion','取消',row.opinionOf)+'<span role="alert"></span></footer></form>';
}
function subjectLink(ctx,subject) {
  return subject.ref.matter?link(ctx,'progress',subject.title,{event:subject.ref.matter}):
    link(ctx,'ledger',subject.title,{book:'claims',doc:subject.ref.doc,line:subject.ref.line});
}
function opinionEntry(ctx,row,subject,tasks) {
  const related=tasks.filter(t=>t.reviewOf===row.id);
  const open=related.find(t=>t.status!=='已完成');
  return '<article class="mr-entry"><header><div><small>'+ctx.esc([row.owner,row.date,'第 '+ctx.esc(row.opinionVersion)+' 版'].join(' · '))+'</small><h3>'+
    ctx.esc(row.title)+'</h3></div><small>'+ctx.esc(row.public?'已共享意见':'团队内部')+'</small></header>'+
    (subject?'<p class="mr-under">'+subjectLink(ctx,subject)+'</p>':'')+
    '<p class="mr-note">'+ctx.esc(row.note)+'</p>'+(row.gap?'<p class="mr-under">待补依据　'+ctx.esc(row.gap)+'</p>':'')+
    '<div class="mr-docs">'+row.docs.map(id=>docRef(ctx,id)).join('')+'</div>'+
    related.map(task=>{
      const result=(task.history||[]).at(-1);
      return '<div class="mr-result">'+link(ctx,'progress','第 '+ctx.esc(task.reviewVersion)+' 版复核 · '+task.owner+' · '+task.status,{task:task.id})+
        (result?'<p>'+ctx.esc(result.note)+'</p>':'')+'</div>';
    }).join('')+
    '<footer>'+(!ctx.data.canWrite?'':!open&&subject?link(ctx,'opinion','编辑意见',{...row.opinionOf,edit:row.id}):'')+
    (open?link(ctx,'progress','查看复核待办',{task:open.id}):!ctx.data.canWrite||related.some(t=>String(t.reviewVersion)===String(row.opinionVersion))?'':link(ctx,'opinion','交内部复核',{...row.opinionOf,review:row.id}))+'</footer></article>';
}
function opinionPage(ctx, view) {
  if (isClient(ctx)) return shared(ctx, view, '已共享的法律判断');
  const {params,data}=ctx, requested=Boolean(params.line||params.doc||params.matter);
  const subject=opinionSubject(data,params),tasks=caseTasks(data);
  if(requested&&!subject)return card(ctx,'关联事项不可用',link(ctx,'opinion','返回法律意见'));
  const records=caseEvents(data).filter(row=>row.opinionOf&&(!subject||(subject.ref.matter?row.opinionOf.matter===subject.ref.matter:
    row.opinionOf.doc===subject.ref.doc&&row.opinionOf.line===subject.ref.line)));
  const review=records.find(row=>row.id===params.review),edit=records.find(row=>row.id===params.edit);
  const docs=catalogue(ctx).docs.filter(isOpinionDoc);
  const source=subject?'<div class="mr-subject"><span>关联事项</span>'+subjectLink(ctx,subject)+'</div>':'';
  const blocked=edit&&tasks.some(t=>t.reviewOf===edit.id&&t.status!=='已完成');
  const form=!ctx.data.canWrite?'':subject&&(edit||params.compose==='1')&&!blocked?opinionForm(ctx,subject,edit):
    review?requestReviewForm(ctx,review):'';
  const entries=records.map(row=>opinionEntry(ctx,row,subject||opinionSubject(data,row.opinionOf),tasks)).join('');
  const actions=!ctx.data.canWrite?'':subject?link(ctx,'opinion','写法律意见',{...subject.ref,compose:'1'},'main-btn'):
    link(ctx,'ledger','选择申报笔次',{book:'claims'})+link(ctx,'action','选择办理事项');
  return card(ctx,subject?'事项法律意见':'已登记意见',source+(form||'<div class="cv-foot">'+actions+'</div>')+
    (blocked?'<p class="cv-note">这版意见正在复核。</p>':'')+
    (entries||(!form?'<p class="cv-note">尚无已登记意见。</p>':'')),records.length+' 条')+
    '<details class="mr-archive"'+(params.page?' open':'')+'><summary>案卷内的分析与研究 · '+docs.length+' 份</summary>'+docList(ctx,view,docs,subject?.ref||{})+'</details>';
}

function reviewPage(ctx, view) {
  if (isClient(ctx)) return shared(ctx, view, '已共享的复核成果');
  const scope=['mine','team','done'].includes(ctx.params.scope)?ctx.params.scope:'mine';
  const tasks=caseTasks(ctx.data).filter(t=>scope==='done'?t.reviewOf&&t.status==='已完成':
    (t.status==='待复核'||(t.reviewOf&&t.status!=='已完成'))&&(scope==='team'||t.assigneeId===ctx.data.actorId));
  const links=tabs(ctx,view,[['mine','待我复核'],['team','团队在办'],['done','已办结']],'scope',scope);
  const opinions=new Map(caseEvents(ctx.data).filter(e=>e.opinionOf).map(e=>[e.id,e]));
  const rows=tasks.map(t=>{
    const opinion=opinions.get(t.reviewOf), result=t.status==='已完成'&&t.history?.at(-1);
    return '<article class="mr-entry"><header><div><small>'+ctx.esc([t.owner,t.due?'期限 '+t.due:'期限未定'].join(' · '))+
      '</small><h3>'+link(ctx,'progress',t.title,{task:t.id})+'</h3></div><small>'+ctx.esc(t.status)+'</small></header>'+
      (opinion?'<p class="mr-under">'+link(ctx,'opinion','关联法律意见',opinion.opinionOf)+' · 复核第 '+ctx.esc(t.reviewVersion)+' 版</p>':'')+
      '<p class="mr-note">'+ctx.esc(result?.note||t.note||'')+'</p><footer>'+link(ctx,'progress',result?'查看办理记录':'打开复核待办',{task:t.id})+'</footer></article>';
  }).join('');
  return card(ctx,'律师团队内部复核',links+(rows||empty(ctx,scope==='mine'?'目前没有分给你的复核任务。':'当前没有对应的复核记录。','')),tasks.length+' 项');
}


const esc = value=>String(value??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const stateNames={pending:'待办理',working:'办理中',submitted:'待复核',done:'已完成',returned:'退回补正'};
function attachments(entry) {
  try { return JSON.parse(entry.legalDetails.caseEvidence || '[]'); } catch { return []; }
}
function caseData({catalog,client,canAdvise,actor,rows},feed) {
  const events=(feed.events||[]).map(event=>({...event,owner:event.actorName,docs:(event.evidence||[]).map(x=>x.fileId)}));
  const reviews=[...(feed.reviews||[])];
  if(!client)for(const r of rows){
    const d=r.legalDetails||{};
    if(r.type==='opinion'&&(d.caseDoc||d.caseEvent)){
      const opinionOf=d.caseDoc?{doc:d.caseDoc,line:d.caseLine}:{matter:d.caseEvent};
      events.push({...r,opinionOf,opinionVersion:r.version,rev:r.version,kind:'办理',owner:r.assignee,
        source:r.source,note:d.assessment,gap:d.openQuestions,docs:attachments(r).map(x=>x.id),public:!!d.sharedOpinion});
    }
    if(r.type==='review'&&d.opinionId&&d.reviewerId&&!reviews.some(t=>t.review?.id===r.id)){
      reviews.push({id:'legal-review-'+r.id,assigneeId:d.reviewerId,assigneeName:r.assignee,
        title:'复核 · '+r.title,note:d.reviewNote,dueDate:r.dueDate,state:r.status==='待审查'?'submitted':'done',
        review:{id:r.id,opinionId:d.opinionId,version:d.submittedVersion,decision:d.decision}});
    }
  }
  events.sort((a,b)=>(b.date||'').localeCompare(a.date||''));
  const tasks=[...(feed.tasks||[]),...reviews].map(t=>({...t,
    owner:t.assigneeName,due:t.dueDate,status:stateNames[t.displayState]||stateNames[t.state]||t.state,
    reviewOf:t.review?.opinionId,reviewVersion:t.review?.version,history:t.review?.decision?[{note:t.review.decision}]:[]
  }));
  return {actorId:actor,docs:catalog.docs,localCase:catalog,audience:client?'client':'team',events,tasks,
    canManage:!client&&feed.canManage,canWrite:!client&&canAdvise,sharedLedgerClaim:catalog.sharedClaim,
    lawyers:(feed.people||[]).filter(p=>p.canReview&&['admin','lawyer'].includes(p.role))};
}

function bindOpinion(ctx,editor,request) {
  const {data,project,params,href}=ctx;
  const subject=opinionSubject(data,params);
  const prior=data.events.find(e=>e.opinionOf&&e.id===editor.dataset.opinionId);
  const review=editor.dataset.mrForm==='review';
  const selected=new Set(prior?.docs||subject?.docs||[]);
  if(!review)bindEvidence(ctx,editor,selected);
  editor.onsubmit=async event=>{
    event.preventDefault();
    const submit=editor.querySelector('[type=submit]');
    if(submit.disabled||!data.canWrite)return;
    submit.disabled=true;
    try{
      const fd=new FormData(editor);
      const form=Object.fromEntries(fd);
      const date=new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'});
      let body;
      if(review){
        const member=data.lawyers.find(p=>p.id===form.owner);
        if(!member||!prior)throw Error('请选择项目内可办理复核的成员。');
        body={type:'review',projectId:project,title:prior.title,date,status:'待审查',assignee:member.name,dueDate:form.due,
          legalDetails:{opinionId:prior.id,submittedVersion:String(prior.version),reviewerId:member.id,reviewNote:form.note}};
      }else{
        if(!subject)throw Error('关联事项不可用。');
        const refs=[...selected].map(id=>{
          const doc=data.docs.find(d=>d.id===id);
          if(!doc||prior&&attachments(prior).some(r=>r.id===id&&r.etag!==doc.etag))throw Error('引用原件或版本已变化，请重新核对。');
          return {id,etag:doc.etag};
        });
        if(!refs.length)throw Error('请选择本次判断所依据的原件。');
        const ref=subject.ref;
        const relation=ref.matter?{caseEvent:ref.matter}:{caseDoc:ref.doc,caseLine:ref.line,caseEtag:data.docs.find(d=>d.id===ref.doc).etag};
        body={...(prior?{id:prior.id,version:prior.version}:{type:'opinion',status:'研判中'}),
          title:form.title,source:prior?.source||'律师工作意见',date:prior?.date||date,projectId:project,
          legalDetails:{...(prior?.legalDetails||{}),...relation,assessment:form.note,openQuestions:form.gap,
            sharedOpinion:fd.has('public')?form.note:'',caseEvidence:JSON.stringify(refs)}};
      }
      const {entry}=await request('entries',body);
      if(editor.isConnected)window.location.assign(review?href('progress',{task:'legal-review-'+entry.id}):href('opinion',subject.ref));
    }catch(error){editor.querySelector('[role=alert]').textContent=error.message;submit.disabled=false;}
  };
}

export function mountCasePage(root,options,feed) {
  const {project,catalog,view,request,client}=options;
  const data=caseData(options,feed);
  const params=Object.fromEntries(options.args);
  if(params.event&&!params.matter)params.matter=params.event;
  const href=(page,extra={})=>{
    const target=({ledger:'projects',progress:'followup',files:'project-files',investment:'investigation'})[page]||page;
    const fields={...extra};
    if(fields.book){fields.caseBook=fields.book;delete fields.book;}
    if(page==='investment'&&fields.product!=null){
      fields.caseProduct=catalog.products[Number(fields.product)]?.name||'';delete fields.product;
    }
    return '/workbench/?'+new URLSearchParams({...fields,project,view:target});
  };
  const openDoc=(id,page,locator)=>{
    const doc=catalog.docs.find(d=>d.id===id);
    const shared=client&&catalog.sharedClaim?.readingCopy;
    const q=doc?{file:doc.id,etag:doc.etag}:shared&&!id?{readingCopy:shared}:null;
    if(!q)return;
    if(locator){
      q.caseTable=String(locator.table);q.caseSequence=String(locator.sequence);
      q.location='申报金额说明书 · 表 '+locator.table+' 序号 '+locator.sequence;
      if(doc&&!client&&(view==='projects'||view==='claim')){
        q.caseOrigin=view;
        const previous=new URL(window.location.href);
        previous.searchParams.set('doc',doc.id);
        previous.searchParams.set('version',doc.etag);
        previous.searchParams.set('line',q.caseSequence);
        window.history.replaceState(window.history.state,'',previous);
      }
    }else if(page)q.location='第 '+page+' 页';
    window.location.assign(href('files',q));
  };
  const ctx={esc,icon,params,data,project,href,openDoc};
  const html=view==='projects'?(params.caseBook==='procedure'?procedure(ctx):claimView(ctx,'ledger')):
    view==='action'?actionPage(ctx,'action'):view==='opinion'?opinionPage(ctx,'opinion'):
    view==='review'?reviewPage(ctx,'review'):claimView(ctx,'claim');
  root.innerHTML=html;
  const ledger=root.querySelector('.cl-ledger');
  if(ledger)bindClaimLedger(ledger,ctx,claimData(ctx)||data.sharedLedgerClaim);
  const form=root.querySelector('[data-mr-form]');
  if(form)bindOpinion(ctx,form,request);
  const relink=()=>{
    root.querySelectorAll('a[href^="#/"]').forEach(a=>{
      const [page,query]=a.getAttribute('href').slice(2).split('?');
      a.href=href(page,Object.fromEntries(new URLSearchParams(query)));
    });
  };
  relink();
  const observer=new MutationObserver(relink);
  observer.observe(root,{subtree:true,childList:true});
  root.onclick=event=>{
    const doc=event.target.closest('button[data-cv-doc]');
    if(doc)openDoc(doc.dataset.cvDoc,Number(doc.dataset.cvPage));
  };
  return ()=>{observer.disconnect();root.onclick=null;root.replaceChildren();};
}
