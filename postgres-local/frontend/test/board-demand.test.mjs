import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source=readFileSync(new URL('../../practice.js',import.meta.url),'utf8');
function desk(){
  const dialog=new EventTarget(),main={},requests=[];
  dialog.close=()=>{dialog.open=false;dialog.dispatchEvent(new Event('close'))};
  dialog.querySelector=selector=>{
    assert.equal(selector,'[data-board-pending]');
    return dialog.pending;
  };
  const ctx={current:'board',generation:1,dialog,AbortController,esc:String,
    user:{level:'lawyer'},$:()=>main,button:text=>text,pageHead:()=>'',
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
  runInNewContext(source,ctx);
  ctx.renderBoard({quality:{},body:{metrics:[],collections:{}},digest:'displayed',snapshots:[]});
  return {ctx,dialog,main,requests};
}

test('statement views read only the requested detail and keep source links and amounts',async()=>{
  const {ctx,dialog,main,requests}=desk();
  assert.match(main.innerHTML,/冻结内部核对表/);
  await ctx.practiceAction('bizQuestions');
  assert.equal(requests.length,0);
  const lines=ctx.practiceAction('bizLines');
  assert.equal(requests[0].path,'board?view=lines');
  assert.match(dialog.content,/正在核对/);
  requests[0].resolve({digest:'displayed',body:{contributions:[
    {key:'L3',source:'sample-source',amount:'102.10'}]}});
  await lines;
  assert.match(dialog.pending.outerHTML,/sample-source/);
  assert.match(dialog.pending.outerHTML,/102\.10/);
  dialog.close();
  const products=ctx.practiceAction('bizProduct');
  assert.equal(requests[1].path,'board?view=products');
  requests[1].resolve({digest:'displayed',body:{products:[{seq:['3','5']}]}});
  await products;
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
