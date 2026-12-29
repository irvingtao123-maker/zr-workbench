import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';
const read=name=>readFileSync(new URL('../src/desk/'+name+'.js',import.meta.url),'utf8');
const session=read('00-session');
const code=read('00a-idle')+session.slice(session.indexOf('async function api('),session.indexOf('const button='));
const first='govern?view=candidates&page=0',all='govern';
const flush=()=>new Promise(r=>setImmediate(r));
function view(){
  let seq=0;
  const calls=[],timers=new Map(),doc=new EventTarget();
  const plan=(fn,ms)=>{timers.set(++seq,{fn,ms});return seq};
  const tick=ms=>{
    const list=[...timers].filter(([,v])=>v.ms===ms);
    for(const [id,t] of list){timers.delete(id);t.fn()}
    return list.length;
  };
  const ctx={AbortController,FormData,document:doc,navigator:{connection:{}},window:{
    requestIdleCallback:fn=>plan(fn,-1),cancelIdleCallback:id=>timers.delete(id)},
    current:'govern',generation:3,authEpoch:1,selectedProject:'P',signingOut:false,
    user:{level:'lawyer',login:'a',teamWork:true},token:'local',boardData:null,
    canReadFile:()=>['lawyer','operator'].includes(ctx.user.level),canVisit:()=>!ctx.denied,
    $:()=>ctx.notice,deskPrefix:'',projectHeaders:()=>({'X-Desk-Project':ctx.selectedProject}),
    setTimeout:plan,clearTimeout:id=>timers.delete(id),signIn(){ctx.token=''},
    fetch(url,options){
      const {resolve,reject,promise}=Promise.withResolvers();
      calls.push({url,options,reject,reply:(data,status=200)=>resolve({status,ok:status===200,json:async()=>data})});
      return promise;
    }};
  runInNewContext(code,ctx);
  const run=()=>{tick(320);tick(80);tick(-1)};
  return {ctx,tick,calls,run};
}
test('only the active tab, authorized role and listed GET reads can enter the idle queue',()=>{
  for(const block of ['reader','hidden','denied','slow','save','notice','signout','none']){
    const {ctx,run,calls}=view();
    if(block==='reader')ctx.user.level='reader';
    if(block==='hidden')ctx.document.hidden=true;
    if(block==='denied')ctx.denied=true;
    if(block==='slow')ctx.navigator.connection.effectiveType='2g';
    if(block==='save')ctx.navigator.connection.saveData=true;
    if(block==='notice')ctx.notice={};
    if(block==='signout')ctx.signingOut=true;
    for(const name of ['files','board?view=details','investigation','govern?view=action','trace/scope?pick=all'])ctx.queueIdleRead(name);
    if(block!=='none')ctx.queueIdleRead(first);
    run();
    assert.equal(calls.length,0,block);
  }
});
test('first paint and idle precede a single low-priority read; consumer joins, next batch waits',async()=>{
  const {ctx,calls,run,tick}=view();
  [first,first,all].forEach(ctx.queueIdleRead);
  assert.equal(ctx.takeIdleRead(first),null);
  tick(320);
  assert.equal(calls.length,0);
  tick(-1);run();
  assert.equal(calls.length,1);
  const {options}=calls[0];
  assert.equal(options.priority,'low');
  assert.equal(options.method,'GET');
  assert.equal(options.headers['X-Desk-Project'],'P');
  assert.equal(options.cache,'no-store');
  const pending=ctx.takeIdleRead(first);
  calls[0].reply({ok:1});
  assert.equal((await pending).ok,1);
  assert.equal(ctx.peekIdleRead(first).ok,1);
  run();
  assert.equal(calls[1].url,'/api/govern');
  calls[1].reply({ok:2});await flush();
  assert.equal((await ctx.takeIdleRead(all)).ok,2);
  tick(30000);
  assert.equal(ctx.peekIdleRead(first),null);
  assert.equal(ctx.takeIdleRead(all),null);
});
test('hand off to active reads, retry preempted work only once and never duplicate the exact request',async()=>{
  const {ctx,calls,run}=view();
  ctx.queueIdleRead(first);run();
  const action=ctx.api('review');
  assert.ok(calls[0].options.signal.aborted);
  calls[0].reply({stale:1});await flush();run();
  assert.equal(calls.length,2);
  assert.equal(ctx.peekIdleRead(first),null);
  calls[1].reply({});await action;run();
  assert.equal(calls.length,3);
  const next=ctx.api('review');
  calls[2].reply({stale:2});calls[3].reply({});
  await next;await flush();run();
  assert.equal(calls.length,4);
  ctx.queueIdleRead(all);
  const direct=ctx.api(all);
  calls[4].reply({});await direct;run();
  assert.equal(calls.length,5);
});
test('identity, role, visibility, revision notice, navigation, write and timeout discard late rows',async()=>{
  for(const change of ['login','role','scope','project','epoch','generation','hidden','write','notice','timeout','refresh']){
    const {ctx,calls,tick,run}=view();
    ctx.queueIdleRead(first);run();
    const pending=ctx.takeIdleRead(first);
    if(change==='login')ctx.user.login='b';
    if(change==='role')ctx.user.level='operator';
    if(change==='scope')ctx.user.teamWork=false;
    if(change==='project')ctx.selectedProject='new';
    if(change==='epoch')ctx.authEpoch++;
    if(change==='generation')ctx.generation++;
    if(change==='hidden'){ctx.document.hidden=true;ctx.document.dispatchEvent(new Event('visibilitychange'));ctx.document.hidden=false}
    if(change==='notice')ctx.notice={};
    if(change==='write'){const post=ctx.api('submit',{});calls[1].reply({});await post}
    if(change==='timeout')tick(8000);
    if(change==='refresh')ctx.clearIdleReads();
    calls[0].reply({stale:true});
    assert.equal(await pending,null,change);
    assert.equal(ctx.peekIdleRead(first),null);
  }
});
test('no automatic retry on failure; permission denial clears previous rows',async()=>{
  for(const status of [401,403,503,0]){
    const {ctx,calls,run}=view();
    ctx.queueIdleRead(first);ctx.queueIdleRead(all);run();
    calls[0].reply({ok:true});await flush();run();
    const waiting=ctx.takeIdleRead(all);
    if(!status)calls[1].reject(Error('offline'));
    else calls[1].reply({error:'unavailable'},status);
    assert.equal(await waiting,null);
    assert.equal(ctx.takeIdleRead(all),null);
    if(status===401||status===403)assert.equal(ctx.peekIdleRead(first),null);
    run();assert.equal(calls.length,2);
  }
});
