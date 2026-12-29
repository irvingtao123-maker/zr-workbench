import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source=['05-lists-reviews','09-trace'].map(name=>
  readFileSync(new URL('../src/desk/'+name+'.js',import.meta.url),'utf8')).join('\n');

test('verification failure after review clears stale records and keeps a usable retry',async()=>{
  const main={dataset:{},innerHTML:'上次复核'};
  const ctx={current:'review',user:{level:'operator'},generation:2,token:'t',canVisit:()=>true,
    casePages:{},cloudTimer:null,clearTimeout(){},reviewRows:[],$:s=>s==='main'?main:null,
    AbortController,catalog:null,selectedProject:'',
    esc:s=>s.replaceAll('<','&lt;'),button:(label,a,cls,id)=>label+id,
    api:async()=>{throw Error('需核对专户<测试>')}};
  runInNewContext(source,ctx);
  await assert.rejects(ctx.nav('trace'),/需核对专户/);
  assert.equal(main.dataset.view,'unavailable');
  assert.match(main.innerHTML,/需核对专户&lt;测试>/);
  assert.match(main.innerHTML,/重新载入trace/);
  assert.doesNotMatch(main.innerHTML,/正在加载|上次复核/);
  ctx.api=async()=>{ctx.generation++;main.innerHTML='已切换';throw Error('旧请求')};
  await assert.rejects(ctx.nav('trace'),/旧请求/);
  assert.equal(main.innerHTML,'已切换');
});

async function inbox(state,extra={}){
  const row={id:'node1',author:'经办',label:'合成登记',state,selection:null,stale:true,
    closeout:{ref:'R1',archived:true,kind:'专户入账',day:'2026-01-01',amount:'100',canAct:true,...extra}};
  const ctx={current:'review',selectedProject:'',catalog:null,user:{level:'lawyer',login:'律师',independent:true},
    esc:String,displayTerm:String,say(){},dialog:{close(){ctx.closed=true}},
    modal:(title,action,html,id,save)=>{ctx.form={title,action,html,id,save}},
    api:async(path,data)=>{
      if(data){ctx.post={path,data};return}
      return {lines:[],issues:[],items:[],nodes:[row],facts:[],docs:[]};
    }};
  runInNewContext(source,ctx);
  ctx.nav=key=>{ctx.current=key};
  ctx.reviewRows=(await ctx.getReviews()).rows;
  await ctx.openReview(0);
  return ctx;
}

test('the review desk closes missing lots without opening an inactive file or product',async()=>{
  for(const [state,decision] of [['待复核','退回'],['认可','撤销']]){
    const ctx=await inbox(state);
    assert.equal(ctx.current,'review');
    assert.equal(ctx.reviewRows[0].canAct,true);
    assert.equal(ctx.reviewRows[0].state,'需重核');
    const {html,save,id,action}=ctx.form;
    assert.equal(save,decision+'记录');
    assert.match(html,/批次已归档/);
    assert.ok(html.includes('name="state" value="'+decision+'"'));
    assert.doesNotMatch(html,/download|history|<option>认可/);
    await ctx.traceSave(action,id,{state:decision,reason:'复核合成记录'});
    assert.equal(ctx.post.path,'trace/node1');
    assert.equal(ctx.post.data.staleOnly,true);
    assert.equal(ctx.post.data.state,decision);
    assert.equal(ctx.closed,true);
    assert.equal(ctx.current,'review');
  }
});

test('downstream records block withdrawal and closed records retain their decision',async()=>{
  const parent=await inbox('认可',{hasChildren:true,canAct:false});
  assert.equal(parent.form.save,'');
  assert.match(parent.form.html,/先在复核中心处理下游/);
  for(const state of ['退回','撤销']){
    const closed=await inbox(state,{canAct:false,actor:'律师',opinion:'已核实'});
    assert.equal(closed.reviewRows[0].state,state);
    assert.equal(closed.form.save,'');
    assert.match(closed.form.html,/已核实/);
  }
});
