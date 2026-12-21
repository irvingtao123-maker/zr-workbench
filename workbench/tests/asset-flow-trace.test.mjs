import test from "node:test";
import assert from "node:assert/strict";
import {accountTrace} from "../../overlay/asset-flow-trace-model.ts";
const products=[{id:"p",name:"一期"},{id:"q",name:"二期"}];
const source=(file)=>({fileId:file,etag:"v1",location:"行 4",quote:file,name:file});
const row=(id,extra={})=>({id,productId:"p",kind:"expense",label:"支出",subject:"A",target:"B",amount:"400000.00",currency:"CNY",date:"2026-11-30",reference:"T1",status:"candidate",sources:[source(id)],...extra});

test("同一流水与回单归一组，同日等额的不同流水保持独立，返款方向单列",()=>{
 const first=row("statement");
 const view=accountTrace([first,first,row("receipt",{amount:"400000.0"}),row("next",{reference:"T2"}),row("return",{kind:"income",reference:"T3",target:"A",subject:"B"})],products);
 assert.equal(view.groups.size,3);assert.equal(view.lanes.length,2);assert.equal(view.lanes[0].groups.length,2);
 assert.equal(view.lanes[0].groups.find(g=>g.reference==="T1").proofs.length,2);
});
test("复用流水号的不同账户、日期、币种、金额和有争议的记录单独处理",()=>{
 for(const extra of [{subject:"C"},{target:"D"},{date:"2026-11-01"},{amount:"500000"},{currency:"USD"},{kind:"income"}]){
   const view=accountTrace([row("a"),row("b",extra)],products);
   assert.equal(view.lanes.length,0);assert.equal(view.unresolved[0].issue,"同号记载有差异");assert.equal(view.unresolved[0].proofs.length,2);
 }
 const view=accountTrace([row("a",{target:""}),row("b",{reference:"T2",attributionBlocked:true}),row("c",{reference:"T3",status:"conflict"})],products);
 assert.equal(view.lanes.length,0);assert.equal(view.unresolved.length,3);
});
test("材料来源和产品边界；合同上限、余额、已排除行不进入账户矩阵",()=>{
 const items=[row("a"),row("b",{productId:"q"}),row("c",{reference:""}),row("d",{reference:""}),row("ceiling",{kind:"contract"}),row("claim",{kind:"claim"}),row("r",{status:"rejected"}),row("empty",{sources:[]})];
 const view=accountTrace(items,products);assert.equal(view.groups.size,4);assert.equal(view.lanes.length,2);assert.equal(accountTrace(items,products,"q").groups.size,1);assert.equal(accountTrace(items,products,"unknown").groups.size,0);
 assert.equal(accountTrace([row("a",{productId:"missing"})],products).unresolved[0].issue,"产品归属待核");
});
