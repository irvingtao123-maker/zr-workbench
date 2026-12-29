import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';
const source=name=>readFileSync(new URL('../src/desk/'+name+'.js',import.meta.url),'utf8');
const session=source('00-session');
const code=[session.slice(session.indexOf('async function api('),session.indexOf('const button=')),
  source('00a-idle'),source('00b-home')].join('\n');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const guard='revision?view=warm',trace='trace?view=overview',core='govern?view=core',board='board?view=summary';
const key='f'.repeat(64),stamp={rev:'7',stamp:'1'.repeat(64)};
const payload=path=>{
 if(path===guard)return stamp;
 if(path==='investigation?view=summary')return {catalog:{sample:key}};
 if(path==='trace/scope?pick=primary')return {products:[{key:'x'}]};
 return {path};
};
function fixture(){
 let serial=0;
 const actions=[],timers=new Map(),doc=new EventTarget();
 const plan=(fn,ms)=>{timers.set(++serial,{fn,ms});return serial};
 async function step(){
   const entry=[...timers].find(([,t])=>t.ms<1000);
   if(!entry)return false;
   timers.delete(entry[0]);entry[1].fn();
   await tick();
   return true;
 }
 const ctx={AbortController,FormData,document:doc,navigator:{connection:{}},
   window:{requestIdleCallback:f=>plan(f,-1),cancelIdleCallback:id=>timers.delete(id)},
   setTimeout:plan,clearTimeout:id=>timers.delete(id),$:()=>ctx.notice,deskPrefix:'',projectHeaders:()=>({}),
   token:'test',generation:2,authEpoch:1,current:'home',user:{level:'operator',teamWork:true,login:'sample'},
   selectedProject:'',catalog:{primaryAutomation:true},navigationCount:0,liveRevision:'7',signingOut:false,
   filters:new Map(),canReadFile:()=>['lawyer','operator','admin'].includes(ctx.user.level),
   canVisit:k=>ctx.denied!==k,signIn:()=>{ctx.token=''},researchProduct:()=>'sample',
   fetch:(url,opts)=>{
     const req=Promise.withResolvers(),path=url.split('/api/')[1];
     actions.push({path,opts,reply:(value=payload(path),status=200)=>req.resolve({
       ok:status===200,status,json:async()=>value})});
     return req.promise;
   }};
 runInNewContext(code,ctx);
 async function drain(){
   for(let n=0;n<40;n++){
     const count=actions.length;
     if(!await step())break;
     if(actions.length!==count){actions.at(-1).reply();await tick()}
   }
 }
 const start=async()=>{ctx.scheduleHomeReads();await drain();ctx.stopHomeQueue()};
 const take=(key,path,signal=new AbortController().signal)=>ctx.takeHomeReads(key,path,signal);
 return {ctx,actions,step,drain,start,take};
}
test('home allows a single idle request after paint, serializes first screens and never downloads originals or extra pages',async()=>{
 const {ctx,actions,step,drain}=fixture();
 ctx.scheduleHomeReads();
 assert.equal(actions.length,0);
 await step();assert.equal(actions.length,0);
 await step();assert.deepEqual(actions.map(x=>x.path),[guard]);
 assert.equal(await step(),false);
 actions[0].reply();await tick();await drain();
 assert.deepEqual(actions.map(x=>x.path),[guard,core,trace,board,'origins','investigation?view=summary',
  'trace/scope?pick=primary','investigation?view=product&key='+key,'list/tasks?area=trace','incoming?view=trace']);
 assert.ok(actions.every(x=>x.opts.method==='GET'&&x.opts.priority==='low'&&x.opts.cache==='no-store'));
});
test('one-use reads cross a parent screen only after per-click authorization; reload goes live',async()=>{
 const {ctx,actions,start,take}=fixture();
 await start();
 for(const [view,path] of [['trace',trace],['govern',core],['board',board]]){
   ctx.clearIdleReads(true);ctx.current=view==='trace'?'home':view==='govern'?'checks':'claims';
   ctx.generation++;
   let ready=false;
   const pending=take(view,path).then(result=>{ready=true;return result});
   await tick();assert.equal(ready,false);
   assert.equal(actions.at(-1).path,guard);
   actions.at(-1).reply();
   assert.equal((await pending).get(path).path,path);
   assert.equal(take(view,path),null);
 }
});
test('readers, guests, shadow projects, hidden tabs and metered connections never prepare home data',async()=>{
 for(const setting of ['reader','guest','shadow','hidden','save','offline','no-team']){
   const {ctx,start,actions}=fixture();
   if(setting==='shadow')ctx.selectedProject='elsewhere';
   if(setting==='hidden')ctx.document.hidden=true;
   if(setting==='save')ctx.navigator.connection.saveData=true;
   if(setting==='offline')ctx.token='';
   if(setting==='reader'||setting==='guest')ctx.user.level=setting;
   if(setting==='no-team')Object.assign(ctx.user,{level:'lawyer',teamWork:false});
   await start();
   assert.equal(actions.length,0,setting);
 }
});
test('revocation, changed revisions, session and project switches, hiding and writes defeat pending hits',async()=>{
 for(const why of ['401','403','stamp','rev','owner','team','login','epoch','project','change','hidden','post','abort','ttl']){
   const {ctx,actions,start,take}=fixture();
   await start();
   const ac=new AbortController(),pending=take('board',board,ac.signal),check=actions.at(-1);
   if(why==='owner')ctx.user={...ctx.user};
   if(why==='login')ctx.user.login='other';
   if(why==='team')ctx.user.teamWork=false;
   if(why==='epoch')ctx.authEpoch++;
   if(why==='project')ctx.selectedProject='other';
   if(why==='change')ctx.liveRevision='8';
   if(why==='hidden'){ctx.document.hidden=true;ctx.document.dispatchEvent(new Event('visibilitychange'));ctx.document.hidden=false}
   if(why==='post'){const post=ctx.api('save',{});actions.at(-1).reply();await post}
   if(why==='abort')ac.abort();
   if(why==='ttl')runInNewContext('homeReads.until=0',ctx);
   const data=why==='stamp'?{...stamp,stamp:'2'.repeat(64)}:why==='rev'?{...stamp,rev:'42'}:stamp;
   check.reply(data,Number(why)||200);
   assert.equal(await pending,null,why);
 }
});
test('unfinished low priority reads are stopped and late results cannot prime another session',async()=>{
 const {ctx,actions,step,take}=fixture();
 ctx.scheduleHomeReads();await step();await step();actions[0].reply();await tick();
 await step();await step();
 assert.equal(actions.at(-1).path,core);
 ctx.stopHomeQueue();
 assert.ok(actions.at(-1).opts.signal.aborted);
 actions.at(-1).reply();await tick();
 assert.equal(take('govern',core),null);
 assert.equal(await step(),false);
});
test('failed permission and view reads stay cold; a search and a different trace selection use live routes',async()=>{
 for(const scenario of ['guard','miss','search','switch','reload']){
   const {ctx,actions,step,drain,take}=fixture();
   ctx.scheduleHomeReads();await step();await step();
   actions[0].reply(scenario==='guard'?{rev:'7'}:stamp);await tick();
   if(scenario==='miss'){
     await step();await step();actions[1].reply({error:'busy'},503);await tick();
   }
   await drain();
   if(scenario==='switch')ctx.filters.set('traceView',{product:'other'});
   if(scenario==='reload')ctx.current='govern';
   const from=scenario==='switch'?take('trace',trace):take('govern',scenario==='search'?'govern':core);
   assert.ok(!from,scenario);
 }
});
