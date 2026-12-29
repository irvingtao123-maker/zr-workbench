import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {runInNewContext} from 'node:vm';

const source=readFileSync(new URL('../src/desk/11-amounts.js',import.meta.url),'utf8');

function desk(){
  const ui={},calls=[],errors=[];
  const claim=i=>({label:'#'+i,key:'L'+i,kind:'申报',amount:'1.50',flags:[]});
  const claims=Array.from({length:30},(_,i)=>claim(i+1));
  const core={core:true,facts:[...claims,{...claim(0),kind:'总额',key:'S'}],metrics:[]};
  const full={metrics:[],modelCount:10,groupCount:55,facts:[...core.facts,
    ...Array.from({length:55},(_,i)=>({key:'C'+i,kind:'候选组',label:'测试'+i,flags:[],proposals:[i]}))]};
  const ctx={govData:null,govMode:'申报',govPage:0,govQ:'',current:'govern',
    $:id=>ui[id]??={},pageHead:()=>'',button:t=>t,esc:String,displayTerm:String,
    table:(_,rows)=>rows.map(x=>x.key).join('|'),say:message=>errors.push(message),
    api:path=>{
      const deferred=Promise.withResolvers();
      calls.push({path,...deferred});
      return deferred.promise;
    },
    nav:async key=>{
      assert.equal(key,'govern');
      const h=await ctx.api(ctx.governEndpoint());
      for(const k of Object.keys(ui))delete ui[k];
      ctx.renderGovern(h);
    }};
  runInNewContext(source,ctx);
  const change=mode=>{
    ui['#govFilter'].value=mode;
    return ui['#govFilter'].onchange();
  };
  ctx.renderGovern(core);
  return {ctx,ui,calls,errors,core,full,change,results:()=>ui['#govResults'].innerHTML};
}

test('core preserves pagination, lookup beyond the first page and primary ranges without fetching candidates',async()=>{
  const {ctx,ui,results,calls,change}=desk();
  assert.equal(ctx.governEndpoint(),'govern?view=core');
  assert.match(results(),/30 条 · 1 \/ 2/);
  await ctx.govAction('govNext');
  assert.match(results(),/L30/);
  ui['#govSearch'].oninput({target:{value:'#28'}});
  assert.match(results(),/1 条 · 1 \/ 1.*L28$/);
  await change('总额');
  assert.match(results(),/1 条 · 1 \/ 1.*S$/);
  assert.equal(ui['#govSearch'].value,'');
  await change('去账');
  await change('季末运用');
  assert.equal(calls.length,0);
});

function page(full,index){
  const rows=full.facts.filter(x=>x.kind==='候选组');
  return {core:true,metrics:[],candidatePage:index,candidateTotal:rows.length,
    facts:[...full.facts.filter(x=>x.kind!=='候选组'),...rows.slice(index*25,index*25+25)]};
}

test('unfiltered candidates use precise page ranges, with no double slicing and recovery on failure',async()=>{
  const {ctx,ui,calls,full,change,results}=desk();
  const first=change('候选组');
  assert.equal(calls[0].path,'govern?view=candidates&page=0');
  calls[0].resolve(page(full,0));
  await first;
  assert.match(results(),/55 条 · 1 \/ 3.*C0.*C24$/);
  const next=ctx.govAction('govNext');
  assert.equal(calls[1].path,'govern?view=candidates&page=1');
  calls[1].resolve(page(full,1));
  await next;
  assert.match(results(),/55 条 · 2 \/ 3.*C25.*C49$/);
  const failed=ctx.govAction('govNext');
  calls[2].reject(Error('offline'));
  await failed;
  assert.match(results(),/55 条 · 2 \/ 3.*C25.*C49$/);
  assert.equal(ui['#govSearch'].disabled,false);
  const last=ctx.govAction('govNext');
  calls[3].resolve(page(full,2));
  await last;
  assert.match(results(),/55 条 · 3 \/ 3.*C50.*C54$/);
  assert.doesNotMatch(results(),/下一页/);
  await change('申报');
  assert.match(results(),/30 条 · 1 \/ 2/);
  assert.equal(calls.length,4);
});

test('search switches once to global candidates while typing stays local',async()=>{
  const {ctx,ui,calls,full,change,results}=desk();
  const request=change('候选组');
  assert.match(results(),/正在载入/);
  assert.equal(ui['#govSearch'].disabled,true);
  assert.equal(calls[0].path,'govern?view=candidates&page=0');
  calls[0].resolve(page(full,0));
  await request;
  assert.match(results(),/55 条 · 1 \/ 3/);
  const query=ui['#govSearch'].oninput({target:{value:'#'}});
  ui['#govSearch'].oninput({target:{value:'#54'}});
  assert.equal(calls[1].path,'govern');
  assert.equal(ui['#govSearch'].disabled,false);
  calls[1].resolve(full);
  await query;
  assert.match(results(),/1 条 · 1 \/ 1.*C54$/);
  await change('待判读');
  await change('申报');
  assert.match(results(),/30 条 · 1 \/ 2/);
  assert.equal(calls.length,2);
  assert.equal(ctx.governEndpoint(),'govern?view=core');
});

test('candidate failure restores previous search and page, without claiming an empty result',async()=>{
  const {ctx,ui,errors,calls,change,results}=desk();
  ui['#govSearch'].oninput({target:{value:'1.50'}});
  await ctx.govAction('govNext');
  const request=change('候选组');
  calls[0].reject(Error('temporarily unavailable'));
  await request;
  assert.equal(ui['#govFilter'].value,'申报');
  assert.equal(ui['#govSearch'].value,'1.50');
  assert.equal(ui['#govFilter'].disabled,false);
  assert.match(results(),/30 条 · 2 \/ 2/);
  assert.deepEqual(errors,['temporarily unavailable']);
});

test('analysis counts are lazy, retryable and cannot repaint a newer page',async()=>{
  const {ctx,ui,calls,full}=desk();
  const metrics=ui['#govMetrics'],analysis=ui['#govAnalysis'];
  await metrics.ontoggle();
  assert.equal(calls.length,0);
  metrics.open=true;
  const first=metrics.ontoggle();
  await metrics.ontoggle();
  assert.equal(calls.length,1);
  assert.equal(calls[0].path,'govern?view=counts');
  calls[0].reject(Error('busy'));
  await first;
  assert.match(analysis.textContent,/重试/);
  const second=metrics.ontoggle();
  ctx.renderGovern(full);
  calls[1].resolve({modelCount:15,groupCount:34});
  await second;
  assert.doesNotMatch(analysis.textContent,/15/);
  assert.match(ui.main.innerHTML,/10 \/ 55/);
});

test('a detail response from a previous governance page never opens a dialog',async()=>{
  const {ctx,calls,full}=desk();
  const detail=ctx.govAction('govDetail','L28');
  assert.equal(calls[0].path,'govern/L28');
  ctx.renderGovern(full);
  calls[0].resolve({});
  await detail;
});

const firstPage='govern?view=candidates&page=0';
function idleDesk(){
  const d=desk(),{ctx,ui}=d;
  const queue=[],ready=new Map(),pending=new Map();
  // Local renders replace the same controls as a full navigation.
  let html='';
  Object.defineProperty(ui.main,'innerHTML',{
    set(value){
      html=value;
      for(const key of Object.keys(ui))if(key!=='main')delete ui[key];
    },
    get(){return html}
  });
  Object.assign(ctx,{
    generation:1,
    $:id=>id==='.returnReview'?ui[id]:(ui[id]??={}),
    pageHead:(_key,tools)=>tools,
    queueIdleRead:path=>queue.push(path),
    peekIdleRead:path=>ready.get(path)||null,
    takeIdleRead:path=>ready.has(path)?Promise.resolve(ready.get(path)):pending.get(path)?.then(data=>{
      if(data)ready.set(path,data);
      return data;
    })||null
  });
  ctx.renderGovern(d.core);
  return {...d,queue,ready,pending};
}

test('only the first page and a single full list are scheduled after core, never a detail',async()=>{
  const {ctx,ui,calls,queue,full,change,results,pending}=idleDesk();
  assert.deepEqual(queue,[firstPage,'govern']);
  assert.equal(calls.length,0);
  assert.match(results(),/30 条 · 1 \/ 2/);
  const request=Promise.withResolvers();
  pending.set(firstPage,request.promise);
  ui['.returnReview']={};
  const open=change('候选组');
  assert.equal(calls.length,0);
  request.resolve(page(full,0));
  await open;
  assert.match(results(),/55 条 · 1 \/ 3.*C0.*C24$/);
  assert.match(ui.main.innerHTML,/返回复核清单/);
  assert.deepEqual(queue,[firstPage,'govern']);
  ctx.renderGovern(page(full,1));
  assert.deepEqual(queue,[firstPage,'govern','govern']);
  ctx.renderGovern(full);
  assert.equal(queue.length,3);
});

test('ready full list wins over older page, powers every page, search and counts',async()=>{
  const {ctx,ui,ready,calls,full,change,results}=idleDesk();
  ready.set(firstPage,{...page(full,0),candidateTotal:54});
  ready.set('govern',full);
  await change('候选组');
  assert.match(results(),/55 条 · 1 \/ 3.*C0.*C24$/);
  assert.doesNotMatch(ui.main.innerHTML,/返回复核清单/);
  await ctx.govAction('govNext');
  assert.match(results(),/55 条 · 2 \/ 3.*C25.*C49$/);
  await ctx.govAction('govNext');
  assert.match(results(),/55 条 · 3 \/ 3.*C50.*C54$/);
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.govData)),page(full,2));
  const metrics=ui['#govMetrics'];
  metrics.open=true;
  await metrics.ontoggle();
  assert.match(ui['#govAnalysis'].textContent,/10 \/ 55/);
  await ui['#govSearch'].oninput({target:{value:'#19'}});
  assert.match(results(),/1 条 · 1 \/ 1.*C19$/);
  assert.equal(calls.length,0);
  assert.equal(full.facts.length,86);
  const detail=ctx.govAction('govDetail','C19');
  assert.equal(calls[0].path,'govern/C19');
  ctx.current='home';
  calls[0].resolve({});
  await detail;
});

test('typing joins the current list request and uses the latest local search',async()=>{
  const {ui,ready,pending,full,change,results,calls}=idleDesk();
  ready.set(firstPage,page(full,0));
  const request=Promise.withResolvers();
  pending.set('govern',request.promise);
  await change('候选组');
  await change('申报');
  await change('候选组');
  assert.match(results(),/55 条 · 1 \/ 3.*C0.*C24$/);
  const search=ui['#govSearch'];
  const open=search.oninput({target:{value:'#1'}});
  search.oninput({target:{value:'#52'}});
  request.resolve(full);
  await open;
  assert.match(results(),/1 条 · 1 \/ 1.*C52$/);
  assert.equal(calls.length,0);
});

test('expired candidates take the original foreground route, failed prefetch retries once',async()=>{
  const {ctx,ready,pending,calls,full,change,results}=idleDesk();
  ready.set('govern',full);
  await change('候选组');
  ready.clear();
  const second=ctx.govAction('govNext');
  assert.equal(calls[0].path,'govern?view=candidates&page=1');
  calls[0].resolve(page(full,1));
  await second;
  pending.set('govern',Promise.resolve(null));
  const next=ctx.govAction('govNext');
  await new Promise(setImmediate);
  assert.equal(calls[1].path,'govern?view=candidates&page=2');
  calls[1].resolve(page(full,2));
  await next;
  assert.match(results(),/55 条 · 3 \/ 3.*C50.*C54$/);
  assert.equal(calls.length,2);
});

test('leaving the view discards pending results and suppressed reads do not retry elsewhere',async()=>{
  for(const success of [true,false]){
    const {ctx,ui,core,pending,calls,full,change,results,errors}=idleDesk();
    const request=Promise.withResolvers();
    pending.set('govern',request.promise);
    const metrics=ui['#govMetrics'];
    metrics.open=true;
    const count=metrics.ontoggle(),global=change('跨文档');
    ctx.generation++;
    request.resolve(success?full:null);
    await Promise.all([count,global]);
    assert.equal(ctx.govData,core);
    assert.match(results(),/30 条 · 1 \/ 2/);
    assert.doesNotMatch(ui['#govAnalysis'].textContent,/10 \/ 55/);
    assert.deepEqual(errors,[]);
    assert.equal(calls.length,0);
  }
});

test('expired global search, clearing a query and paging require renewed authorization',async()=>{
  for(const action of ['clear','next','filter']){
    const {ctx,ui,ready,calls,full,change,results,errors}=idleDesk();
    ready.set('govern',full);
    await change('候选组');
    await ui['#govSearch'].oninput({target:{value:'测试'}});
    assert.match(results(),/55 条 · 1 \/ 3.*C0.*C24$/);
    assert.equal(calls.length,0);
    ready.clear();
    const retry=action==='clear'?ui['#govSearch'].oninput({target:{value:''}}):
      action==='next'?ctx.govAction('govNext'):change('待判读');
    assert.equal(calls[0].path,action==='clear'?firstPage:'govern');
    assert.doesNotMatch(results(),/C0|C25/);
    calls[0].reject(Error('无权读取'));
    await retry;
    assert.deepEqual(errors,['无权读取']);
    assert.match(results(),/请刷新/);
    assert.doesNotMatch(results(),/C0|C25/);
  }
});

test('a displayed first page also obeys expiry before changing back to claims or searching',async()=>{
  for(const source of [firstPage,'govern'])for(const mode of ['claims','search']){
    const {ui,ready,calls,core,full,change,results}=idleDesk();
    ready.set(source,source===firstPage?page(full,0):full);
    await change('候选组');
    ready.clear();
    const claims=mode==='claims';
    const request=claims?change('申报'):ui['#govSearch'].oninput({target:{value:'#48'}});
    assert.equal(calls[0].path,claims?'govern?view=core':'govern');
    calls[0].resolve(claims?core:full);
    await request;
    assert.match(results(),claims?/30 条 · 1 \/ 2/:/1 条 · 1 \/ 1.*C48$/);
  }
});
