import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source=readFileSync(new URL('../../practice.js',import.meta.url),'utf8');
function desk(extra={}){
  const dialog=new EventTarget(),main={},requests=[];
  dialog.close=()=>{dialog.open=false;dialog.dispatchEvent(new Event('close'))};
  dialog.querySelector=selector=>{
    assert.equal(selector,'[data-board-pending]');
    return dialog.pending;
  };
  const ctx={current:'board',generation:1,dialog,AbortController,esc:String,
    user:{level:'lawyer',login:'sample'},authEpoch:2,selectedProject:'a',canReadFile:()=>ctx.user.level==='lawyer',
    $:key=>key==='main'?main:ctx.notice,button:text=>text,pageHead:()=>'',
    table:(labels,data)=>JSON.stringify(data),
    modal(title,action,content){
      if(dialog.pending)dialog.pending.isConnected=false;
      dialog.open=true;dialog.title=title;dialog.content=content;
      dialog.pending={isConnected:true,setAttribute(key,value){this[key]=value}};
    },
    api(path,data,blob,local,retry,signal){
      const pending=Promise.withResolvers();
      requests.push({path,signal,...pending});
      return pending.promise;
    }};
  Object.assign(ctx,extra);
  runInNewContext(source,ctx);
  ctx.summary={quality:{},body:{metrics:[],collections:{}},digest:'displayed',snapshots:[]};
  ctx.renderBoard(ctx.summary);
  return {ctx,dialog,main,requests};
}

const details={digest:'displayed',body:{products:[{seq:['3','5']}],contributions:[
  {key:'L3',source:'sample-source',amount:'102.10'}]}};

test('idle details are verified before either dialog and never freeze or submit',async()=>{
  const paths=[];
  for(const action of ['bizLines','bizProduct']){
    const {ctx,dialog,requests}=desk({queueIdleRead:p=>paths.push(p),
      takeIdleRead:p=>p==='board?view=details'?Promise.resolve(details):null});
    assert.equal(dialog.open,undefined);
    await ctx.practiceAction(action);
    assert.match(dialog.pending.outerHTML,action==='bizLines'?/sample-source/:/3、5/);
    assert.equal(requests.length,0);
  }
  assert.deepEqual(paths,['board?view=details','board?view=details']);
});

test('a dismissed dialog never reissues a failed prefetch and a changed digest is refused',async()=>{
  const pending=Promise.withResolvers();
  const {ctx,dialog,requests}=desk({takeIdleRead:()=>pending.promise});
  const opening=ctx.practiceAction('bizProduct');
  dialog.close();
  pending.resolve(null);
  await opening;
  assert.equal(requests.length,0);
  ctx.takeIdleRead=()=>Promise.resolve({...details,digest:'other'});
  await ctx.practiceAction('bizLines');
  assert.equal(dialog.pending.role,'alert');
  assert.equal(dialog.pending.outerHTML,undefined);
  ctx.takeIdleRead=()=>Promise.resolve(null);
  const next=ctx.practiceAction('bizLines');
  await new Promise(resolve=>setImmediate(resolve));
  requests[0].resolve(details);
  await next;
  assert.match(dialog.pending.outerHTML,/sample-source/);
});

test('both statement dialogs share a single verified projection on first use',async()=>{
  const {ctx,dialog,main,requests}=desk();
  assert.match(main.innerHTML,/冻结内部核对表/);
  await ctx.practiceAction('bizQuestions');
  assert.equal(requests.length,0);
  const lines=ctx.practiceAction('bizLines');
  assert.equal(requests[0].path,'board?view=details');
  assert.match(dialog.content,/正在核对/);
  requests[0].resolve(details);
  await lines;
  assert.match(dialog.pending.outerHTML,/sample-source/);
  assert.match(dialog.pending.outerHTML,/102\.10/);
  dialog.close();
  await ctx.practiceAction('bizProduct');
  assert.equal(requests.length,1);
  assert.match(dialog.pending.outerHTML,/3、5/);
});

test('a changed statement is never mixed into the displayed summary',async()=>{
  const {ctx,dialog,requests}=desk();
  const open=ctx.practiceAction('bizLines');
  requests[0].resolve({digest:'changed',body:{contributions:[{amount:'123'}]}});
  await open;
  assert.equal(dialog.pending.outerHTML,undefined);
  assert.equal(dialog.pending.role,'alert');
  assert.match(dialog.pending.textContent,/刷新交付材料/);
});

test('closed, superseded and signed-out dialogs ignore late responses',async()=>{
  for(const leave of ['close','refresh','signout']){
    const {ctx,dialog,requests}=desk();
    const open=ctx.practiceAction('bizLines');
    if(leave==='close'){
      dialog.close();
      assert.equal(requests[0].signal.aborted,true);
    }else if(leave==='refresh')ctx.generation++;
    else ctx.clearPractice();
    requests[0].resolve({digest:'displayed',body:{contributions:[{amount:'123'}]}});
    await open;
    assert.equal(dialog.pending.outerHTML,undefined);
    assert.equal(dialog.pending.textContent,undefined);
  }
});

test('permission failures leave no old detail visible',async()=>{
  const {ctx,dialog,requests}=desk();
  const open=ctx.practiceAction('bizProduct');
  requests[0].reject(Error('当前账号无权查看'));
  await open;
  assert.equal(dialog.pending.role,'alert');
  assert.equal(dialog.pending.textContent,'当前账号无权查看');
  assert.equal(dialog.pending.outerHTML,undefined);
});

test('refresh, navigation, authentication, project and account changes cannot reuse rows',async()=>{
  for(const change of ['refresh','navigate','auth','project','account','notice']){
    const {ctx,dialog,requests}=desk();
    const open=ctx.practiceAction('bizProduct');
    requests[0].resolve(details);
    await open;
    assert.match(dialog.pending.outerHTML,/3、5/);
    dialog.close();
    if(change==='refresh')ctx.renderBoard(ctx.summary);
    if(change==='navigate')ctx.generation++;
    if(change==='auth')ctx.authEpoch++;
    if(change==='project')ctx.selectedProject='b';
    if(change==='account')ctx.user.login='other';
    if(change==='notice')ctx.notice={};
    const next=ctx.practiceAction('bizLines');
    assert.equal(requests.length,2,change);
    requests[1].reject(Error('已撤权'));
    await next;
    assert.equal(dialog.pending.outerHTML,undefined);
    assert.equal(dialog.pending.textContent,'已撤权');
  }
});

test('a denied role or a failed check cannot reveal or reuse old detail rows',async()=>{
  const {ctx,dialog,requests}=desk();
  const first=ctx.practiceAction('bizLines');
  requests[0].resolve(details);
  await first;
  dialog.close();
  ctx.user.level='reader';
  await assert.rejects(ctx.practiceAction('bizProduct'),/无权查看/);
  assert.equal(dialog.open,false);
  ctx.user.level='lawyer';
  const second=ctx.practiceAction('bizProduct');
  assert.equal(requests.length,2);
  requests[1].resolve({digest:'displayed',body:{products:[]}});
  await second;
  assert.equal(dialog.pending.role,'alert');
  dialog.close();
  const third=ctx.practiceAction('bizLines');
  assert.equal(requests.length,3);
  requests[2].resolve(details);
  await third;
  assert.match(dialog.pending.outerHTML,/sample-source/);
});
