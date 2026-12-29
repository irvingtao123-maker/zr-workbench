import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source=name=>readFileSync(new URL('../src/desk/'+name+'.js',import.meta.url),'utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function element(id){
  const attributes=new Map();
  return {dataset:{id},textContent:'',attributes,html:[],
    setAttribute:(key,value)=>attributes.set(key,value),removeAttribute:key=>attributes.delete(key),
    querySelector(){return this},insertAdjacentHTML(_,html){this.html.push(html)}};
}
function desk(level='operator'){
  const calls=[],renders=[],main=element('main'),status=element('progress');
  const buttons=['home','claims','checks','valuation','trace','review','tasks'].map(element);
  const ctx={AbortController,filters:new Map(),selectedProject:'',current:'tasks',token:'test',generation:0,
    user:{level,teamWork:level!=='reader'},catalog:{primaryAutomation:true},casePages:{valuation:[]},
    passwordEntry:false,shell(){},views:{shares:[]},canVisit:key=>level!=='reader'||key!=='review',
    projectTitle:key=>key,sectionOf:key=>key,canReadFile:()=>level!=='reader',
    $:key=>key==='main'?main:key==='#navProgress'?status:null,
    document:{hidden:false,querySelectorAll:q=>q==='aside button'?buttons:[]},
    window:{scrollTo(){}},esc:String,button:()=>'',refreshDrive(){},
    originBlock:()=>'',bindOrigin(){},bindResearch(){},movePageAlerts(){},routedTasks(){},
    clearTimeout(){},cloudTimer:null,reviewRows:[],dialog:{open:false},
    api(path,data,blob,local,retry,signal){
      assert.equal(data,undefined);
      const pending=Promise.withResolvers();
      calls.push({path,signal,...pending});
      return pending.promise;
    }};
  runInNewContext(source('05-lists-reviews'),ctx);
  const render=()=>renders.push(ctx.current);
  Object.assign(ctx,{renderChecks:render,renderTrace:render,renderPractice:render,
    renderList:render,renderReviews:render});
  const resolve=call=>call.resolve({items:[],lines:[],issues:[],nodes:[],docs:[],facts:[],rows:[]});
  return {ctx,calls,main,status,renders,buttons,resolve,paths:()=>calls.map(c=>c.path)};
}

test('a new user action immediately owns feedback and supersedes a late response',async()=>{
  const {ctx,calls,main,status,renders,buttons,resolve,paths}=desk();
  const first=ctx.nav('trace');
  assert.deepEqual(paths(),['trace?view=overview','origins','investigation?view=summary']);
  assert.match(status.textContent,/trace/);
  assert.equal(main.attributes.get('aria-busy'),'true');
  assert.equal(ctx.current,'tasks');
  const second=ctx.nav('valuation');
  assert.ok(calls.slice(0,3).every(c=>c.signal.aborted));
  assert.deepEqual(paths().slice(3),['procedure','incoming?view=valuation']);
  assert.deepEqual(buttons.filter(b=>b.attributes.has('data-loading')).map(b=>b.dataset.id),['valuation']);
  calls.slice(0,3).forEach(resolve);
  assert.equal(await first,false);
  assert.match(status.textContent,/valuation/);
  assert.equal(calls.length,5);
  calls.slice(3).forEach(resolve);
  await second;
  assert.deepEqual(renders,['valuation']);
  assert.equal(status.textContent,'');
  assert.equal(main.attributes.has('aria-busy'),false);
});

test('check header failures stay visible without dropping successful results',async()=>{
  const {ctx,calls,main,renders,paths,resolve}=desk('lawyer');
  const pending=ctx.nav('checks');
  assert.deepEqual(paths(),['checks','origins']);
  calls.forEach(resolve);
  await tick();
  assert.deepEqual(paths().slice(2),['incoming?view=checks','list/tasks?area=checks']);
  calls[2].reject(Error('busy'));
  resolve(calls[3]);
  await pending;
  assert.deepEqual(renders,['checks']);
  assert.ok(main.html.some(html=>html.includes('补充材料未能载入')));
  assert.ok(!main.html.some(html=>html.includes('待处理事项未能载入')));
});

test('read-only users never prefetch worker endpoints or the review queue',async()=>{
  const {ctx,calls,resolve,paths}=desk('reader');
  for(const view of ['trace','checks','claims']){
    const pending=ctx.nav(view);
    resolve(calls.at(-1));
    await pending;
  }
  await assert.rejects(ctx.nav('review'),/无权/);
  assert.deepEqual(paths(),['trace?view=overview','checks','list/claims']);
});

test('first login cannot fetch optional origins before the project is confirmed',async()=>{
  const {ctx,calls,paths}=desk();
  ctx.user=null;ctx.catalog=null;
  const pending=ctx.nav('home');
  assert.deepEqual(paths(),['home']);
  calls[0].resolve({unified:true,user:{level:'operator',cloud:true}});
  await tick();
  assert.deepEqual(paths(),['home','projects']);
  ctx.generation++;
  ctx.selectedProject='different';
  calls[1].resolve({primaryAutomation:true,primary:'previous'});
  assert.equal(await pending,false);
  assert.equal(ctx.catalog,null);
  assert.equal(ctx.user,null);
  assert.equal(ctx.selectedProject,'different');
  assert.equal(calls.length,2);
});

test('review keeps one audited request and does not overlap the header batch',async()=>{
  const {ctx,calls,resolve,paths}=desk('lawyer');
  const pending=ctx.nav('review');
  assert.equal(calls.length,8);
  assert.equal(paths().filter(p=>p==='releases').length,1);
  calls.slice(1).forEach(resolve);
  await tick();
  assert.equal(calls.length,8);
  resolve(calls[0]);
  await tick();
  assert.deepEqual(paths().slice(8),['incoming?view=review','list/tasks?area=review']);
  calls.slice(8).forEach(resolve);
  await pending;
  assert.equal(calls.length,10);
});

test('automatic refresh defers to editing and a hidden page',async()=>{
  const {ctx,calls,resolve,status,renders}=desk();
  let notices=0;
  ctx.liveNotice=()=>notices++;
  ctx.holdLiveView=()=>true;
  const pending=ctx.nav('claims',false,true);
  assert.equal(status.textContent,'');
  calls.forEach(resolve);
  assert.equal(await pending,false);
  assert.equal(notices,1);
  const other=ctx.nav('checks',false,true);
  ctx.document.hidden=true;
  calls.slice(2).forEach(resolve);
  assert.equal(await other,false);
  assert.equal(calls.length,4);
  assert.deepEqual(renders,[]);
});

test('hidden and logging-out sessions do not poll. Visibility resumes the revision check',async()=>{
  const events={},requests=[];
  const ctx={token:'test',selectedProject:'',generation:2,current:'home',navigationCount:0,
    catalog:{primaryAutomation:true},user:{level:'operator',roster:{}},setInterval(){},dialog:{open:false},
    document:{hidden:true,addEventListener:(name,fn)=>{events[name]=fn}},
    api:async path=>{requests.push(path);return {rev:'1'}},say:assert.fail};
  runInNewContext(source('14-live')+"\nliveRevision='1';liveProject='';",ctx);
  await ctx.pollBusiness();await ctx.refreshDirectory();
  ctx.document.hidden=false;
  runInNewContext('signingOut=true',ctx);
  await ctx.pollBusiness();await ctx.refreshDirectory();
  assert.deepEqual(requests,[]);
  runInNewContext('signingOut=false',ctx);
  events.visibilitychange();
  await tick();
  assert.deepEqual(requests,['revision']);
});

test('cancelled GETs do not replay a busy response and a real 401 still signs out',async()=>{
  const session=source('00-session'),controller=new AbortController();
  let count=0,expired=false;
  const ctx={FormData,token:'test',selectedProject:'',authEpoch:0,deskPrefix:'',projectHeaders:()=>({}),
    setTimeout:fn=>{controller.abort();fn()},signIn:()=>{expired=true},
    fetch:async(_,opts)=>{
      count++;
      assert.equal(opts.method,'GET');
      if(count===1)assert.equal(opts.signal,controller.signal);
      return {status:count===1?503:401,ok:false,headers:{get:()=> '1'},json:async()=>({error:'expired'})}
    }};
  runInNewContext(session.slice(session.indexOf('async function api('),session.indexOf('const button=')),ctx);
  await assert.rejects(ctx.api('home',undefined,false,false,2,controller.signal),{name:'AbortError'});
  assert.equal(count,1);
  await assert.rejects(ctx.api('home'),/expired/);
  assert.equal(expired,true);
});

test('contract, tasks and research use released slots without waiting for payment proofs',async()=>{
  const {ctx,calls,paths,resolve}=desk();
  const nav=ctx.nav('trace');
  ctx.researchProduct=()=> 'sample';
  calls[1].resolve({rows:[{product:'sample'}]});
  calls[2].resolve({catalog:{sample:'k'},rows:[]});
  await tick();
  assert.deepEqual(paths().slice(3),['trace/scope?pick=primary','list/tasks?area=trace']);
  calls[3].resolve({products:[{key:'primary',plan:'sample'}]});
  resolve(calls[4]);
  await tick();
  assert.deepEqual(paths().slice(5).sort(),['incoming?view=trace','investigation?view=product&key=k']);
  assert.equal(ctx.current,'tasks');
  calls.slice(5).forEach(resolve);
  resolve(calls[0]);
  await nav;
  assert.equal(ctx.current,'trace');
  assert.equal(calls.length,7);
});
