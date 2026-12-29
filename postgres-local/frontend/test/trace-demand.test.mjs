import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const read=path=>readFileSync(new URL(path,import.meta.url),'utf8');
const origins=read('../src/desk/13-origins.js'),ledger=read('../src/desk/02-milestones.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const rows=['a','b','c'].map((series,i)=>({series,product:'样例'+(i+1)+'号',principal:'11.'+i+'0'}));
const catalog=Object.fromEntries(rows.map(x=>[x.product,x.series.repeat(64)]));
const route=k=>'investigation?view=product&key='+k.repeat(64);
function picker(key){
  return {products:rows.map(x=>({key:x.series,plan:x.product,name:x.product,seqs:[],
    ...(key==='all'||key===x.series?{reason:'核查 '+x.series}:{deferred:true})}))};
}
function result(key){
  const product=rows.find(x=>x.series===key).product;
  return {key:catalog[product],book:{},results:{},sources:{},runs:[
    {id:key,product,started:'2026-03-18',status:'完成'}]};
}
function mount(extra={}){
  const requests=[],handlers={},start={},retry={};
  const traceSankey={isConnected:true,after(){},addEventListener:(event,f)=>handlers[event]=f,
    dispatchEvent:e=>handlers[e.type]?.(e)};
  const productResearch={isConnected:true,replaceChildren(){this.innerHTML=''},
    querySelector:selector=>selector==='#researchRetry'?retry:null};
  const flowResearch={querySelector:()=>start,replaceChildren(){this.innerHTML=''}};
  const flowSelect={},flowBody={},button={setAttribute(){}};
  const targets={traceSankey,productResearch,flowSelect,flowBody,flowResearch,flowMetric:{},viewScope:button,viewFunds:{...button}};
  const model={rows,reports:{},research:{rows,catalog,runs:[],ledger:{lines:3,principal:'33.30'}}};
  const api=(path,data,blob,local,count,signal)=>{
    const deferred=Promise.withResolvers();
    requests.push({...deferred,path,signal});
    return deferred.promise;
  };
  runInNewContext([
    read('../../flow.js'),ledger.slice(ledger.indexOf('function ledgerCents('),ledger.indexOf('const ledgerTotal=')),
    origins.slice(origins.indexOf('function bindResearch(')),
    "renderSankey({plan:{id:'a'},legs:[],reports:[],origin:model,scopeRequest:Promise.resolve(first)},{});bindResearch(model)"
  ].join('\n'),{generation:1,traced:null,api,model,AbortController,first:picker('a'),setInterval(){},
    canReadFile:()=>true,canEdit:()=>true,esc:String,money:String,uiIcon:()=>'',button:()=>'',tdoc:String,
    $:selector=>targets[selector.slice(1)],ResizeObserver:class{observe(){}disconnect(){}},
    CustomEvent:class{constructor(type,{detail}){this.type=type;this.detail=detail}},...extra});
  return {requests,productResearch,flowResearch,flowBody,retry,start,
    select(value){flowSelect.value=value;flowSelect.onchange()}};
}

test('first scope reuses verified prefetch, then only reads its own investigation',async()=>{
  const {requests,productResearch,flowResearch,flowBody,select}=mount();
  await tick();
  assert.deepEqual(requests.map(x=>x.path),[route('a')]);
  assert.match(flowBody.innerHTML,/核查 a/);
  assert.match(flowResearch.innerHTML,/11\.00/);
  requests[0].resolve(result('a'));
  await tick();
  assert.match(productResearch.innerHTML,/当前调查 #a/);
  select('b');
  assert.doesNotMatch(productResearch.innerHTML,/当前调查 #a/);
  assert.match(flowResearch.innerHTML,/11\.10/);
  assert.deepEqual(requests.slice(1).map(x=>x.path),[route('b'),'trace/scope?pick=b']);
  requests[2].resolve(picker('b'));
  requests[1].resolve(result('b'));
  await tick();
  assert.match(productResearch.innerHTML,/当前调查 #b/);
  assert.match(flowBody.innerHTML,/核查 b/);
  assert.equal(requests.length,3);
  select('all');
  assert.equal(requests[3].path,'trace/scope?pick=all');
  requests[3].resolve(picker('all'));
  await tick();
  assert.equal(productResearch.hidden,true);
  assert.match(flowResearch.textContent,/33.30/);
  assert.equal(requests.length,4);
});

test('late contract and investigation replies cannot replace the current selection',async()=>{
  const {requests,productResearch,flowBody,select}=mount();
  await tick();
  select('b');
  select('c');
  assert.ok(requests.slice(0,3).every(x=>x.signal.aborted));
  requests[3].resolve(result('c'));
  requests[4].resolve(picker('c'));
  await tick();
  requests[1].resolve(result('b'));
  requests[2].resolve(picker('b'));
  requests[0].resolve(result('a'));
  await tick();
  assert.match(productResearch.innerHTML,/当前调查 #c/);
  assert.match(flowBody.innerHTML,/核查 c/);
  assert.equal(requests.length,5);
});

test('a mismatched selection cannot show a stale record, retry uses the same scoped route',async()=>{
  const {requests,productResearch,retry}=mount();
  await tick();
  requests[0].resolve(result('b'));
  await tick();
  assert.match(productResearch.innerHTML,/researchRetry/);
  assert.doesNotMatch(productResearch.innerHTML,/当前调查/);
  const done=retry.onclick();
  assert.equal(requests[1].path,route('a'));
  requests[1].resolve(result('a'));
  await done;
  assert.match(productResearch.innerHTML,/当前调查 #a/);
});

test('returning to the current contract cancels an unfinished all-products request',async()=>{
  const {requests,flowBody,select}=mount();
  await tick();
  requests[0].resolve(result('a'));
  await tick();
  select('all');
  assert.equal(requests[1].path,'trace/scope?pick=all');
  select('a');
  assert.ok(requests[1].signal.aborted);
  assert.match(flowBody.innerHTML,/核查 a/);
  requests[1].resolve(picker('all'));
  requests[2].resolve(result('a'));
  await tick();
  assert.equal(requests.length,3);
  assert.match(flowBody.innerHTML,/核查 a/);
});

const allPath='trace/scope?pick=all',batchPath='investigation?view=products';
function warm(){
  const queue=[],ready=new Map(),pending=new Map();
  const win=mount({
    queueIdleRead:path=>queue.push(path),
    peekIdleRead:path=>ready.get(path)??null,
    takeIdleRead:path=>pending.get(path)??null,
  });
  const batch={rows:structuredClone(rows),catalog:{...catalog},products:
    Object.fromEntries(rows.map(x=>[catalog[x.product],result(x.series)]))};
  const all=picker('all');
  return {...win,queue,batch,all,pending,ready,
    async show(){
      await tick();
      assert.deepEqual(queue,[]);
      win.requests[0].resolve(result('a'));
      await tick();
      assert.deepEqual(queue,[allPath,batchPath]);
      assert.match(win.productResearch.innerHTML,/当前调查 #a/);
    },
    finish(){ready.set(batchPath,batch);ready.set(allPath,all)}};
}

test('idle reads wait for a usable page, then serve matching scope and product without new requests',async()=>{
  const w=warm();
  await w.show();
  w.finish();
  w.select('b');
  await tick();
  assert.match(w.flowBody.innerHTML,/核查 b/);
  assert.match(w.productResearch.innerHTML,/当前调查 #b/);
  w.select('all');
  await tick();
  assert.equal(w.productResearch.hidden,true);
  assert.match(w.flowResearch.textContent,/33.30/);
  w.select('c');
  await tick();
  assert.match(w.flowBody.innerHTML,/核查 c/);
  assert.match(w.productResearch.innerHTML,/当前调查 #c/);
  assert.equal(w.requests.length,1);
  assert.deepEqual(w.queue,[allPath,batchPath]);
  w.ready.clear();
  w.select('a');
  assert.deepEqual(w.requests.slice(1).map(r=>r.path),[route('a'),'trace/scope?pick=a']);
});

test('changed selector, pending run and stale batch keys fall back to ordinary selected reads',async()=>{
  for(const change of [
    w=>{w.batch.catalog['样例1号']='different';w.all.products[1].file='different'},
    w=>{w.batch.products['b'.repeat(64)].key='mismatch';w.all.products[0].reason='different'},
    w=>{w.batch.products['b'.repeat(64)].runs[0].status='调查中';w.all.products[0].deferred=true},
    w=>{w.batch.rows[0].principal='0.00';w.all.products.pop()},
  ]){
    const w=warm();
    await w.show();
    change(w);
    w.finish();
    w.select('b');
    assert.deepEqual(w.requests.slice(1).map(r=>r.path),[route('b'),'trace/scope?pick=b']);
    assert.doesNotMatch(w.productResearch.innerHTML,/当前调查/);
    w.requests[1].resolve(result('b'));
    w.requests[2].resolve(picker('b'));
    await tick();
    assert.match(w.productResearch.innerHTML,/当前调查 #b/);
    assert.match(w.flowBody.innerHTML,/核查 b/);
  }
});

test('in-flight all is shared for all, never blocks one product, and failed idle reads are retried on demand',async()=>{
  const w=warm();
  await w.show();
  const d=Promise.withResolvers();
  w.pending.set(allPath,d.promise);
  w.select('all');
  assert.equal(w.requests.length,1);
  w.select('b');
  assert.deepEqual(w.requests.slice(1).map(r=>r.path),[route('b'),'trace/scope?pick=b']);
  w.requests[1].resolve(result('b'));
  w.requests[2].resolve(picker('b'));
  d.resolve(null);
  await tick();
  assert.match(w.flowBody.innerHTML,/核查 b/);
  assert.equal(w.requests.length,3);
  w.select('all');
  await tick();
  assert.equal(w.requests[3].path,allPath);
  assert.equal(w.requests.length,4);
  w.requests[3].resolve(picker('all'));
  await tick();
  assert.match(w.flowResearch.textContent,/33.30/);
});

test('explicit investigation refresh reads live status even when a finished result was preloaded',async()=>{
  const w=warm();
  await w.show();
  w.finish();
  w.select('c');
  await tick();
  const done=w.start.onclick({currentTarget:w.start});
  assert.equal(w.requests[1].path,'investigation');
  w.requests[1].resolve({queued:true});
  await tick();
  assert.equal(w.requests[2].path,route('c'));
  const latest=result('c');
  latest.runs[0].status='调查中';
  w.requests[2].resolve(latest);
  await done;
  assert.match(w.flowResearch.innerHTML,/disabled.*调查中/);
});
