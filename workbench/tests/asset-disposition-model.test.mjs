import test from "node:test";
import assert from "node:assert/strict";
import {dispositionDockets,dispositionSources} from "../../overlay/asset-disposition-model.ts";

const products=[{id:"a",name:"甲信托",sources:[]},{id:"b",name:"乙信托",sources:[]}];
const source=(id,location)=>({fileId:id,name:id+".pdf",etag:"v1",location,quote:"合同原文"});
const note=(id,extra={})=>({id,kind:"disposal",label:"交验",subject:"设备组",target:"",productId:"a",date:"2026-11-11",sources:[source("合同","第 6 页")],status:"confirmed",...extra});
const task=(id,due)=>({task:id,title:id,state:"pending",dueDate:due,assigneeId:"u"});

test("日历按事件分组，未知日期单列，共用原件和任务各计一次",()=>{
  const f=note("a",{sources:[source("合同","第 6 页"),source("合同","第 6 页"),source("合同","第 8 页")]});
  const rows=[f,f,note("b"),note("c",{date:"",status:"candidate"}),note("d",{date:"2026-11-09",status:"conflict"}),note("e",{status:"rejected"})];
  const [group]=dispositionDockets(rows,products,{a:task("备件",""),b:task("交接","2026-12-09"),c:task("备件","")});
  assert.deepEqual(group.days.map(x=>[x.day,x.events.length]),[["2026-11-11",2],["2026-11-09",1],["",1]]);
  assert.equal(group.documents,1);assert.deepEqual(dispositionSources(f).map(x=>x.location),["第 6 页","第 8 页"]);
  assert.deepEqual(group.openTasks.map(t=>t.task),["交接","备件"]);
});

test("多产品同名资产、同产品未匹配记录和无归属不同原件各自保留",()=>{
  const unassigned1=note("u1",{subject:"",target:""}),unassigned2=note("u2",{subject:"标的待核"});
  const rows=[note("a"),note("b",{productId:"b"}),unassigned1,unassigned2,
    note("unknown-1",{productId:"",sources:[source("甲","第一页")]}),note("unknown-2",{productId:"",sources:[source("乙","第一页")]})];
  const groups=dispositionDockets(rows,products);
  assert.equal(groups.length,6);assert.equal(groups.filter(g=>!g.identified).length,2);
  assert.ok(groups.every(g=>g.rows.length===1));
  assert.deepEqual(groups.slice(-2).map(g=>g.identified),[false,false]);
  assert.deepEqual(dispositionDockets([],products),[]);
});
