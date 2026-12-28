import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source=readFileSync(new URL('../src/desk/05-lists-reviews.js',import.meta.url),'utf8');
const session=readFileSync(new URL('../src/desk/00-session.js',import.meta.url),'utf8');
test('only rolled-back lock conflicts replay uploads, within the same user, project and policy',async()=>{
  const calls=[];
  const ctx={FormData,projectHeaders:()=>({}),deskPrefix:'',authEpoch:1,selectedProject:'a',token:'v',
    setTimeout:fn=>fn(),fetch:async(path,opts)=>{
      calls.push(opts);
      return {status:503,ok:false,headers:{get:k=>k==='Retry-After'?'1':ctx.confirm},
        json:async()=>({error:'busy'})}
    }};
  runInNewContext(session.slice(session.indexOf('async function api('),session.indexOf('const button=')),ctx);
  const form=new FormData();
  await assert.rejects(ctx.api('upload',form,false,true),/busy/);assert.equal(calls.length,1);
  ctx.confirm='lock-rollback';calls.length=0;
  await assert.rejects(ctx.api('upload',form,false,true),/busy/);assert.equal(calls.length,3);
  assert.ok(calls.every(o=>o.body===form&&o.headers['X-Desk-Local-Minutes']==='1'));
  calls.length=0;await assert.rejects(ctx.api('projects',{}),/busy/);assert.equal(calls.length,1);
  calls.length=0;ctx.setTimeout=fn=>{ctx.selectedProject='b';fn()};
  await assert.rejects(ctx.api('upload',form),/会话已变化/);assert.equal(calls.length,1);
});
function routing(){
  const focused=[],messages=[],entries=[1,12].map(i=>({
    dataset:{originSeq:String(i),originNumber:'contract-'+i},
    querySelectorAll:()=>[],focus(){focused.push(i)},scrollIntoView(){}
  }));
  const ctx={document:{querySelectorAll:k=>k==='[data-origin-number]'?entries:[]},
    generation:0,current:'review',selectedProject:'A',ledger:{lines:[]},
    say:s=>messages.push(s),user:{independent:true,level:'operator'},
    api:async()=>({rows:[{number:'contract-12',product:'甲',review:{state:'通过'},postedSeq:12}],
      lines:[],issues:[],items:[],nodes:[],facts:[],docs:[]})};
  runInNewContext(source,ctx);
  ctx.nav=async key=>{ctx.current=key;ctx.generation++};
  return {ctx,focused,messages};
}
test('ZR07 legal opinion navigates to the exact posted row or historical line',async()=>{
  const {ctx,focused,messages}=routing();
  await ctx.inspectClaim('12');
  ctx.ledger.lines=[{seq:9}];ctx.inspect=v=>focused.push(v.seq);
  await ctx.inspectClaim('9');
  assert.deepEqual(focused,[12,9]);assert.deepEqual(messages,[]);
  await ctx.inspectClaim('99');assert.equal(messages.length,1);
});
test('ZR08 reviewed origins have sequence search and a read-only landing even without an action',async()=>{
  const {ctx,focused,messages}=routing();
  ctx.reviewRows=(await ctx.getReviews()).rows;
  assert.equal(ctx.reviewRows[0].seq,12);assert.match(ctx.reviewRows[0].title,/#12/);
  await ctx.openReview('0');assert.deepEqual(focused,[12]);assert.deepEqual(messages,[]);
  ctx.current='review';ctx.nav=async()=>{ctx.generation++;ctx.current='checks';ctx.selectedProject='B'};
  await ctx.openReview('0');assert.deepEqual(focused,[12]);
});

const deskSource=name=>readFileSync(new URL('../src/desk/'+name+'.js',import.meta.url),'utf8');
function ledgerFixture(){
  const amounts=deskSource('02-milestones'),ledger=deskSource('03-claims-ledger'),origins=deskSource('13-origins');
  const ctx={money:v=>String(v??'—'),uiIcon:()=>'',user:{level:'operator'},canEdit:()=>ctx.user.level==='operator'};
  runInNewContext([
    session.split('\n').filter(l=>l.startsWith('const esc=')||l.startsWith('const button=')).join('\n'),
    amounts.slice(amounts.indexOf('function ledgerCents('),amounts.indexOf('const ledgerTotal=')),
    ledger,origins.slice(0,origins.indexOf('function bindResearch('))
  ].join('\n'),ctx);
  const row={number:'ABC00000023',owner:'A-8',product:'甲&乙<试用>',source:'份额',principal:'100.12',shares:'100.12',
    interest:'1.23',subtotal:'101.35',days:45,start:'2025-02-01',rate:'4.50',rpage:31,file:'c',page:23,
    proof:'f',accepted:'a',payment:'p',paymentDay:'2025-01-30',trustee:'甲公司',flags:[],review:{state:'待经办'},
    paymentCandidates:[{id:'transfer',file:'p',value:'100.12',locator:'第8页',day:'2025-01-30',eligible:true,payer:'A-8',reason:'同额'}]};
  const data={total:row.principal,rows:[row],templates:{},reports:{}};
  return {ctx,row,data};
}
test('checks retain seven columns, sources and a single review state on compact rows',()=>{
  const {ctx,row,data}=ledgerFixture();
  const html=ctx.originBlock('checks',data);
  assert.equal((html.match(/<td\b/g)||[]).length,7);
  assert.match(html,/data-check-rule/);
  assert.match(html,/data-check-evidence/);
  for(const id of ['c','f','a','p'])assert.ok(html.includes('data-id="'+id+'"'));
  assert.match(html,/待经办/);
  assert.doesNotMatch(html,/<small>待复核<\/small>/);
  row.conflicts=['凭证不一致'];row.flags=['用途待核'];
  const htmlWithConflict=ctx.originBlock('checks',data);
  assert.match(htmlWithConflict,/用途待核/);
  assert.doesNotMatch(htmlWithConflict,/data-origin-review=/);
});
test('compact claims keep live amounts, verification and evidence without changing checks or legacy rows',()=>{
  const {ctx,row,data}=ledgerFixture();
  const html=ctx.originBlock('claims',data);
  assert.match(html,/甲&amp;乙&lt;试用&gt;/);
  assert.match(html,/data-origin-number="ABC00000023"/);
  assert.match(html,/data-origin-review="ABC00000023"/);
  assert.match(html,/data-ledger-toggle aria-expanded="false"/);
  assert.match(html,/可试算 1 笔/);
  assert.match(html,/1\.23 \/ 101\.35/);
  assert.match(html,/第8页/);
  for(const fid of ['c','f','a','p'])assert.ok(html.includes('data-id="'+fid+'"'));
  for(const key of ['checks','claims']){
    const normal=ctx.originBlock(key,{...data,legacy:key==='claims'});
    assert.doesNotMatch(normal,/data-ledger-toggle/);
    assert.match(normal,/1\.23<br>101\.35/);
  }
  row.conflicts=['凭证不一致'];row.flags=['用途待核'];
  const blocked=ctx.originBlock('claims',data);
  assert.doesNotMatch(blocked,/data-origin-review=/);
  assert.match(blocked,/用途待核/);
});
test('claims distinguish signed amounts, new trial values and actual allocations, respecting review permissions',()=>{
  const {ctx,row,data}=ledgerFixture();
  row.review={state:'待律师复核',canReview:false,fields:{owner:'A-8',rate:'4.50',principal:'100.12',
    interest:'2.00',fee:'3.00',amount:'105.12',start:'2025-02-01',until:'2025-04-01',
    allocations:[{id:'transfer',portion:'85.51'}]}};
  const show=(cut='')=>ctx.originBlock('claims',data,cut);
  const signed=show();
  assert.match(signed,/2\.00 \/ 102\.12/);
  assert.match(signed,/本笔 85\.51 元/);
  assert.match(signed,/费用 3\.00/);
  assert.doesNotMatch(signed,/data-origin-review=/);
  assert.match(show('2025-03-18'),/1\.23 \/ 101\.35/);
  ctx.user.level='lawyer';
  assert.doesNotMatch(show(),/data-origin-review=/);
  row.review.canReview=true;
  assert.match(show(),/data-origin-review="ABC00000023"/);
  data.pending=1;
  assert.doesNotMatch(show(),/data-origin-review=/);
  data.pending=0;row.review.state='通过';row.postedSeq=4;
  assert.match(show(),/已入账 #4/);
  assert.doesNotMatch(show(),/data-origin-review=/);
});

test('dual-role member can submit and independently review, never their own origin',()=>{
  for(const level of ['operator','lawyer']){
    const {ctx,row,data}=ledgerFixture();
    ctx.user={level,teamWork:true};
    ctx.canEdit=()=>ctx.user.teamWork;
    const html=()=>ctx.originBlock('checks',data);
    assert.match(html(),/提交复核/);
    row.review={state:'待律师复核',canReview:false,fields:{owner:'A-8',rate:'4.50',principal:'100.12',interest:'2.00',fee:'3.00',amount:'105.12',start:'2025-02-01',until:'2025-04-01',allocations:[]}};
    assert.doesNotMatch(html(),/data-origin-review=/);
    row.review.canReview=true;
    assert.match(html(),/独立复核/);
  }
});
test('evidence gaps, conflicting supplementary amounts and return requests block approval',()=>{
  const text=readFileSync(new URL('../src/desk/08-verification.js',import.meta.url),'utf8');
  const ctx={};
  runInNewContext(text.slice(text.indexOf('function claimBlocks'),text.indexOf('function linkedClaimIssue')),ctx);
  const line={evidence:[],state:'送审',history:[{details:{action:'保留原值'}}]};
  assert.equal(ctx.claimBlocks(line).length,0);
  for(const patch of [{missing:['费用']},{flags:['补充材料金额待核']},{history:[{details:{action:'补证后再核'}}]}])
    assert.equal(ctx.claimBlocks({...line,...patch}).length,1);
});
