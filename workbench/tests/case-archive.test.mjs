import assert from "node:assert/strict";
import test from "node:test";
import {archiveCounts,archiveMethod,archiveState,needsReview} from "../../overlay/case-archive.ts";

const base={code:"",revision:1,tags:[],manual:false,reason:"",label:""};
const records=[
  {...base,code:"0202",status:"classified",method:"document"},
  {...base,code:"0202",method:"model"},
  {...base,code:"0201",method:"metadata"},
  {...base,code:"0102",manual:true,status:"classified",method:"manual"},
  {...base,status:"provisional",candidates:["0202","0102"]},
  {...base,status:"unclassified",candidates:["0201"]},
  undefined
];
const groups=[{code:"01",children:[{code:"0102"}]},{code:"02",children:[{code:"0201"},{code:"0202"}]}];
test("以已保存目录为准，名称建议和缺少依据只进入待核对，未读取的不派给人工",()=>{
  assert.deepEqual(records.map(r=>archiveState(r)),["auto","auto","auto","manual","suggested","missing","waiting"]);
  assert.deepEqual(records.slice(0,4).map(archiveMethod),["正文识别","模型识别","文件信息","人工确认"]);
  assert.deepEqual(records.filter(r=>needsReview(archiveState(r))),records.slice(4,6));
  assert.equal(archiveState({...base,status:"pending",revision:1}),"waiting");
  assert.equal(archiveState({...base,revision:0}),"waiting");
  assert.equal(archiveState({...base,code:"0102",manual:true}),"manual");
  assert.equal(archiveState({...base,code:"0102",method:"manual",status:"provisional"}),"manual");
  assert.equal(archiveState(base,["0102"]),"suggested");
});
test("大目录一次汇总，候选项不计入所在目录，人工纠错后只归入更正目录",()=>{
  const docs=Array.from({length:14000},(_,i)=>({archive:records[i%7]}));
  const counts=archiveCounts(docs,groups);
  assert.deepEqual(["","filed","auto","manual","pending","waiting","01","02","0201","0202"].map(counts),
    [14000,8000,6000,2000,4000,2000,2000,6000,2000,4000]);
  docs[0].archive=records[3];docs[4].archive=records[3];
  const after=archiveCounts(docs,groups);
  assert.deepEqual(["","filed","auto","manual","pending","waiting","01","02"].map(after),
    [14000,8001,5999,2002,3999,2000,2002,5999]);
});
