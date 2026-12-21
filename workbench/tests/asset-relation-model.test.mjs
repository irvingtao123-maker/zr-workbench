import assert from "node:assert/strict";
import test from "node:test";
import {linksAround,materialGraph,networkIndex,materialTerms,withEvidence} from "../../overlay/asset-relation-model.ts";

const products=[{id:"a",name:"一期"},{id:"b",name:"二期"}];
const fact=(id,productId,props={})=>({id,productId,subject:products.find(p=>p.id===productId)?.name,target:"甲公司",
  kind:"relation",label:"约定投向",status:"candidate",sources:[{fileId:id,etag:"v1"}],...props});

test("same-name mentions remain distinct and are collected for review across products only",()=>{
  const facts=[fact("a1","a"),fact("a2","a"),fact("b1","b"),fact("b2","b",{kind:"internal"}),
    fact("b3","b",{status:"rejected"}),fact("c","b",{sources:[]})];
  const {nodes,edges}=materialGraph(products[0],facts,[]);
  assert.equal(nodes.size,3);
  assert.deepEqual(edges.map(e=>e.leftId),["a","a"]);
  assert.notEqual(edges[0].rightId,edges[1].rightId);
  const mentions=materialTerms(products,facts);
  assert.equal(mentions.length,1);
  assert.deepEqual(mentions[0][1].get("b").map(f=>f.id),["b1"]);
  assert.equal(materialTerms(products,facts.slice(0,2))[0][1].size,1);
  const contract=fact("k","a",{kind:"contract",subject:"",amount:"1000000"});
  const graph=materialGraph(products[0],[contract,fact("p","a",{kind:"expense"})],[]);
  assert.deepEqual(graph.edges.map(e=>e.kind),["合同载明标的"]);
});

test("共用财产只保留一个节点，每个产品的证据独立，失去依据后不残留",()=>{
  const network={entities:[],edges:[],cards:{}};
  const same={label:"抵押物",targetKey:"certificate",status:"confirmed"};
  const rows=[fact("1","a",same),fact("2","a",same),fact("3","b",same),
    fact("4","b",{...same,targetKey:"other",status:"candidate"})];
  const data=withEvidence(network,products,rows),index=networkIndex(data,false);
  assert.equal(index.edges.length,2);
  assert.deepEqual(index.shared,["material-certificate"]);
  assert.deepEqual(index.edges[0].support.map(id=>data.cards[id].fileId),["1","2"]);
  assert.equal(networkIndex(data,true).edges.length,3);
  const reduced=withEvidence(network,products,rows.slice(2));
  assert.equal(Object.keys(reduced.cards).length,2);
  assert.deepEqual(networkIndex(reduced,false).shared,[]);
  assert.equal(network.edges.length,0);
});

test("the two-step neighborhood shows splits and reconvergence without duplicating the destination",()=>{
  const edges=[["a","b"],["a","c"],["b","x"],["c","x"],["x","y"],["y","z"]]
    .map(([leftId,rightId],i)=>({id:String(i),leftId,rightId}));
  assert.deepEqual(linksAround(edges,"a",2).map(e=>e.id),["0","1","2","3"]);
  assert.deepEqual(linksAround(edges,"a",1).map(e=>e.id),["0","1"]);
});

test("only separate verified products with the same typed target count towards a shared destination",()=>{
  const nodes=[["a","产品"],["b","产品"],["c","资产"],["d","资产"]];
  const entities=nodes.map(([id,kind])=>({id,canonical:id,name:"同名",kind}));
  const edge=(id,leftId,rightId,kind="合同拟投",extra={})=>({id,leftId,rightId,kind,state:"已核",stale:false,...extra});
  const edges=[edge("e1","a","c"),edge("e2","b","d"),edge("e3","a","b"),edge("e4","b","a"),
    edge("e5","b","c","担保"),edge("e6","b","c","合同拟投",{stale:true}),edge("e7","a","c")];
  const verified=networkIndex({entities,edges},false);
  assert.deepEqual(verified.shared,[]);
  assert.deepEqual(verified.direct.map(e=>e.id),["e3","e4"]);
  assert.deepEqual(networkIndex({entities,edges},true).shared,["c"]);
  assert.deepEqual(networkIndex({entities,edges:[...edges,edge("e8","b","c")]},false).shared,["c"]);
});
