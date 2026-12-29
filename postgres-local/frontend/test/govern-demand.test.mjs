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
