import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source=readFileSync(new URL('../../practice.js',import.meta.url),'utf8');
test('file lookup keeps its read and registration permissions when changing the search',()=>{
  const q={value:''},list={},more={setAttribute(){}},caption={};
  const elements={'#bizFileQuery':q,'#bizFiles':list,'#bizMoreFiles':more,'#bizFileCount':{querySelector:()=>caption}};
  const ctx={$:s=>elements[s],button:(text,action,cls,id)=>action+'-'+id+' ',
    canEdit:()=>ctx.editable,table:(spec,items,actions)=>items.map(actions).join('')};
  runInNewContext(source,ctx);
  const h={files:Array.from({length:5},(_,i)=>({id:i,title:'管理报告'+i+'.pdf'})).concat({id:5,title:'律师函.pdf'})};
  for(const [edit,available] of [[false,true],[true,false],[true,true]]){
    ctx.editable=edit;q.value='';
    ctx.caseFiles(h,'disposal',available);
    assert.match(caption.textContent,/5 份/);
    assert.doesNotMatch(list.innerHTML,/download-4/);
    more.onclick();
    assert.match(list.innerHTML,/download-4/);
    q.value='律师';q.oninput();
    assert.equal(list.innerHTML,'download-5 '+(edit&&available?'bizWithFile-5 ':''));
    assert.equal(more.hidden,true);
  }
});

test('ZR-25 original transaction reference is kept, only the latest closed version is correctable',async()=>{
  for(const kind of ['到账核销','处置回款','冲正']){
    const parent={kind:'前序',id:'sale',state:'通过',day:'2025-01-01',amount:'2300.00'};
    const row={kind,id:'a',parent:'sale',day:'2025-01-02',file:'f',amount:'2100.00',
      ref:'X01',state:'退回',locator:'第2页',rev:2,title:'收款证明'};
    const h={items:[row,parent],files:[{id:'f',title:'回单',edition:1}],kinds:{[kind]:['前序']},
      amounts:[kind],people:[],principal:'test'};
    const controls=Object.fromEntries('kind ref parent note title file day due amount locator payer payee'
      .split(' ').map(k=>[k,{value:'',setCustomValidity(){},closest:()=>({})}]));
    controls.kind.options=[];
    const form={dataset:{},elements:controls,addEventListener(){},querySelector:()=>({})};
    controls.namedItem=k=>({...controls[k],reportValidity(){}});
    const ctx={h,esc:String,input:()=>'',button:()=>'',modal:()=>{},money:String,canEdit:()=>true,
      current:'log',dialog:{querySelector:()=>form},$:()=>({firstChild:{}})};
    runInNewContext(source+'\nregistry=h;h.book=caseBook(h);',ctx);
    await ctx.practiceAction('bizCorrect',row.id);
    assert.equal(controls.ref.value,row.ref);
    assert.equal(controls.ref.readOnly,true);
    assert.equal(controls.locator.value,'第2页');
    assert.equal(controls.amount.value,'2100.00');
    const corrected=ctx.casePayload(h,{...row},form);
    assert.equal(corrected.supersedes,'a');
    assert.equal(corrected.priorRev,2);
    assert.throws(()=>ctx.casePayload(h,{...row},{...form,dataset:{}}),/补证重报/);
    h.items.unshift({...row,id:'b',supersedes:row.id,state:'待律师复核'});
    await assert.rejects(ctx.practiceAction('bizCorrect',row.id),/已变化/);
    assert.throws(()=>ctx.casePayload(h,{...row},form),/流水已经登记/);
  }
});
