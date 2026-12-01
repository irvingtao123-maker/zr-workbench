import assert from "node:assert/strict";
import test from "node:test";
import {cashPaths, previousValuation, scaledAmount, sourceHref} from "../../overlay/asset-agent-model.ts";

test("the funding graph counts reviewed transactions once, retaining distinct references and original precision", () => {
  const base={kind:"income",subject:"乙",target:"甲",currency:"CNY",date:"2026-11-28",status:"confirmed",amount:"600000.00"};
  const rows=[{...base,id:"601",sources:[{},{}]},{...base,id:"602",sources:[{}]},
    {...base,kind:"claim",amount:"400000"},{...base,status:"candidate"},{...base,status:"conflict"},{...base,kind:"contract",amount:"10000000"},
    {...base,kind:"expense",subject:"甲",target:"乙",amount:"8000000"},{...base,currency:"KWD",amount:"100000000000000000.123"}];
  const {groups,scale}=cashPaths(rows,"CNY","","");
  assert.equal(groups.length,2);
  assert.deepEqual(groups[0].rows.map(x=>x.id),["601","602"]);
  assert.equal(scaledAmount(groups[0].edge.amount,scale),"1,200,000.00");
  assert.equal(scaledAmount(groups[1].edge.amount,scale),"8,000,000.00");
  assert.equal(cashPaths(rows,"CNY","2026-11-29","").groups.length,0);
  const foreign=cashPaths(rows,"KWD","","");
  assert.equal(scaledAmount(foreign.groups[0].edge.amount,foreign.scale),"100,000,000,000,000,000.123");
});

test("viewing a file preserves its exact version, path selection and active queue", () => {
  const src={fileId:"file",etag:"etag",location:"第 6 段"};
  const params=new URLSearchParams({cashRoute:"path",factId:"601",productId:"prod",flowList:"queue",token:"private"});
  const url=new URL(sourceHref("p","flow",src,params),"https://localhost");
  assert.deepEqual(Object.fromEntries(url.searchParams),{view:"project-files",project:"p",file:"file",etag:"etag",location:"第 6 段",fromAsset:"flow",
    productId:"prod",factId:"601",cashRoute:"path",flowList:"queue"});
});

test("a valuation difference compares two distinct reviewed periods for the same asset and price basis",()=>{
  const before={id:"s1",productId:"p",subject:"K07设备",label:"评估值",kind:"valuation",status:"confirmed",currency:"CNY",amount:"9007199254740993.01",date:"2026-09-30",sources:[{fileId:"A",etag:"v1"}]};
  const after={...before,id:"s2",amount:"9007199254740992.99",date:"2026-10-31"};
  assert.equal(previousValuation(after,[before,after]).change,"减少 0.02 CNY");
  for(const change of [{label:"起拍价"},{currency:"USD"},{productId:"other"},{status:"candidate"},{sources:[]}]){
    assert.equal(previousValuation(after,[{...before,...change},after]),null);
  }
  assert.equal(previousValuation(after,[before,{...before,id:"s3",amount:"11000"},after]),null);
});
