import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source = path => readFileSync(new URL(path, import.meta.url), 'utf8');
const origins = source('../src/desk/13-origins.js');
const flow = source('../../flow.js');
const amounts = source('../src/desk/02-milestones.js');
const observe = {observe(){},disconnect(){}};
function mount(rows,entries){
  const listener=new Map(),start={},trace={isConnected:true,
    addEventListener:(event,f)=>listener.set(event,f),dispatchEvent:e=>listener.get(e.type)?.(e),after(){}};
  const research={isConnected:true,querySelector:()=>null,replaceChildren(){this.innerHTML=''}};
  const flowResearch={querySelector:id=>id==='#researchStart'?start:null,replaceChildren(){this.innerHTML=''}};
  const flowBody={},targets={traceSankey:trace,productResearch:research,flowSelect:{},flowBody,flowResearch,flowMetric:{},viewScope:{setAttribute(){}},viewFunds:{setAttribute(){}}};
  const posted=[];
  const api=async (endpoint,arg)=>{
    if(endpoint==='trace/scope?pick=first')return {products:entries};
    if(arg)posted.push(arg.product);
    return model.research;
  };
  const model={rows,reports:{'样例1号':['报告甲'],'样例11号':['报告乙']},research:{
    rows:[],book:{},results:{},sources:{},runs:[{id:'71',product:'样例1号',started:'2026-01-03',status:'调查中'}]}};
  const context={generation:1,traced:null,api,model,AbortController,setInterval(){},uiIcon:()=>'',canReadFile:()=>true,canEdit:()=>true,esc:String,
    money:String,tdoc:id=>id,table:()=>"",button:(t,a,c,id)=>t+' '+id,say(){},$:(id)=>targets[id.slice(1)],ResizeObserver:class{constructor(){return observe}},
    CustomEvent:class{constructor(type,{detail}){this.type=type;this.detail=detail}}};
  runInNewContext([
    flow,amounts.slice(amounts.indexOf('function ledgerCents('),amounts.indexOf('const ledgerTotal=')),
    origins.slice(origins.indexOf('function bindResearch(')),
    "renderSankey({plan:{id:null},scopeOnly:true,origin:model,legs:[],reports:[]},{});bindResearch(model)"
  ].join('\n'),context);
  return {research,flowBody,start,posted,targets};
}

test('one selection binds the contract, principal, report, and active investigation',async()=>{
  const rows=[{product:'样例1号',file:'aa',principal:'88.08'},{product:'样例11号',file:'bb',principal:'999.02'},
              {product:'样例11号',file:'cc',principal:'104.00'}];
  const entries=rows.map(r=>({key:r.file,name:r.product,file:r.file,plan:r.product,reason:'无范围摘录'+r.file,seqs:[]}));
  const {research,flowBody,start,posted,targets}=mount(rows,entries);
  await new Promise(setImmediate);
  assert.equal(targets.flowSelect.value,'aa');
  assert.match(targets.flowResearch.innerHTML,/88\.08/);
  assert.match(targets.flowResearch.innerHTML,/disabled.*调查中/);
  assert.match(research.innerHTML,/报告甲/);
  assert.match(research.innerHTML,/当前调查 #71/);
  assert.doesNotMatch(research.innerHTML,/报告乙|researchProduct/);
  targets.flowSelect.value='bb';
  targets.flowSelect.onchange();
  assert.match(flowBody.innerHTML,/无范围摘录bb/);
  assert.match(targets.flowResearch.innerHTML,/999\.02/);
  assert.doesNotMatch(targets.flowResearch.innerHTML,/104\.00|88\.08|disabled/);
  assert.doesNotMatch(research.innerHTML,/104\.00|88\.08|报告甲|#71/);
  assert.match(research.innerHTML,/报告乙/);
  await start.onclick({currentTarget:start,target:{}});
  assert.equal(start.disabled,true);
  assert.deepEqual(posted,['样例11号']);
  targets.flowSelect.value='all';targets.flowSelect.onchange();
  assert.equal(research.hidden,true);
  assert.equal(targets.flowResearch.innerHTML,'');
});

test('unresolved candidate is never drawn as a verified payment',async()=>{
  const rows=[{product:'样例1号',file:'aa',principal:'999.10',paymentCandidates:[{id:'p',eligible:false,value:'999.10'}]}];
  const {targets,flowBody}=mount(rows,[{key:'aa',file:'aa',plan:'样例1号',name:'样例1号'}]);
  await new Promise(setImmediate);
  targets.viewFunds.onclick();
  assert.match(flowBody.innerHTML,/未确定唯一付款/);
  assert.doesNotMatch(flowBody.innerHTML,/付款已核对/);
});

test('one contract presents equal-width classes and links to its own evidence page',()=>{
  const src=flow.slice(0,flow.indexOf('return function renderSankey'))+
    'return {scopeGraph,edgeEvidence,plot};})();renderSankey;';
  const {scopeGraph,edgeEvidence,plot}=runInNewContext(src,{
    uiIcon:()=>'',tdoc:()=>'',button:()=>'',esc:String,canEdit:()=>false,money:String,ledgerFixed:String
  });
  const product={name:'样例15号 · 00001983',key:'ee',seqs:[],clause:{
    label:'合同条款',scope:'本笔合同',edition:3,page:29,status:'原件摘录 · 待核',
    quote:'投资范围为：银行存款；股权、收益权；货币市场基金。'
  }};
  const g=scopeGraph([product],product.key);
  assert.equal(g.paths.length,4);
  const e=g.paths.find(x=>x.to==='股权投资');
  const detail=edgeEvidence(e,true,true);
  assert.match(detail,/“<mark>股权<\/mark>、收益权”/);
  assert.match(detail,/第 3 版/);
  assert.match(detail,/查看原页 · 第 29 页/);
  assert.ok(detail.includes('展开上下文'));
  assert.doesNotMatch(detail,/批注此页/);
  const host={getBoundingClientRect:()=>({width:532}),querySelectorAll:()=>[]};
  const widths=()=>[...host.innerHTML.matchAll(/<path d="[^"]+?v([.\d]+)C/g)].map(x=>Number(x[1]));
  plot(g,host,()=>{});
  assert.equal(widths().length,4);
  assert.equal(new Set(widths()).size,1);
  assert.match(host.innerHTML,/>00001983<\/text>/);
  plot({paths:[1n,3n].map((value,i)=>({value,from:'付款',to:'本金',left:i,right:'one'})),cols:['付款','本金']},host,()=>{});
  assert.equal(widths().length,2);
  assert.equal(widths()[1],widths()[0]*3);
});

test('an ambiguous product keeps the contract visible but clears the investigation toolbar',async()=>{
  const rows=[{product:'样例1号',file:'aa',principal:'88.08'}];
  const entries=[{key:'aa',name:'样例1号',file:'aa',plan:'样例1号'},
    {key:'bb',name:'样例1号补件',file:'bb',plan:'样例1号补件',reason:'合同待补证'}];
  const {targets,flowBody,research}=mount(rows,entries);
  await new Promise(setImmediate);
  assert.match(targets.flowResearch.innerHTML,/88\.08/);
  targets.flowSelect.value='bb';
  targets.flowSelect.onchange();
  assert.match(flowBody.innerHTML,/合同待补证/);
  assert.equal(targets.flowResearch.innerHTML,'');
  assert.equal(research.hidden,true);
});
