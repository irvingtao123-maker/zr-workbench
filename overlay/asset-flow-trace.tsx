"use client";

import {useEffect,useMemo,useState} from "react";
import {ArrowRight,FileText} from "lucide-react";
import type {DeskSnapshot,Fact,Product} from "./asset-agent-model";
import {money,sourceHref} from "./asset-agent-model";
import {accountId,accountTrace} from "./asset-flow-trace-model";
import type {AccountLane,TraceGroup} from "./asset-flow-trace-model";
import FlowView from "./asset-flow-view";
import "./asset-flow-trace.css";

type Props={projectId:string;actorId:string;request:<T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>};
type Scope={id:string;name:string;product:string};
const exceptions="issues";
function status(facts:Fact[]){
  const states=new Set(facts.map(f=>f.ledgerTransactionId?"银行已核":f.officialEntryId?"已登台账":f.status==="confirmed"?"摘录已核":f.status==="conflict"?"有争议":"待核对"));
  return states.size===1?[...states][0]:"核验状态不一";
}
function accountAxis(lanes:AccountLane[],role:"payer"|"payee"){
  const map=new Map<string,Scope>();
  for(const l of lanes){const id=accountId(l.product,l[role]);map.set(id,{id,name:l[role],product:l.product});}
  return [...map.values()].sort((a,b)=>a.name.localeCompare(b.name,"zh-CN")||a.product.localeCompare(b.product));
}
function AccountMatrix({lanes,selected,choose,products}:{lanes:AccountLane[];selected:string;choose:(s:string)=>void;products:Map<string,Product>}){
  const from=accountAxis(lanes,"payer"),to=accountAxis(lanes,"payee");
  const lookup=new Map(lanes.map(l=>[JSON.stringify([accountId(l.product,l.payer),accountId(l.product,l.payee)]),l]));
  const peak=Math.max(...lanes.map(l=>l.groups.length),1);
  const label=(entry:Scope,axis:Scope[])=>axis.some(other=>other.id!==entry.id&&other.name===entry.name)?
    <>{entry.name}<small>{products.get(entry.product)?.name}</small></>:entry.name;
  if(from.length>9||to.length>7)return <div className="ct-pairs">{lanes.map(l=><button key={l.id} aria-pressed={selected===l.id} onClick={()=>choose(l.id)}>
    <span>{l.payer} → {l.payee}<small>{products.get(l.product)?.name}</small></span><strong>{l.groups.length} 组</strong></button>)}</div>;
  return <div className="ct-matrix-wrap" tabIndex={0} role="region" aria-label="付款账户与收款账户矩阵"><table className="ct-matrix">
    <caption>行是付款账户，列是收款账户</caption><thead><tr><th scope="col">付款 ↓<br/>收款 →</th>{to.map(a=><th scope="col" key={a.id}>{label(a,to)}</th>)}</tr></thead>
    <tbody>{from.map(a=><tr key={a.id}><th scope="row">{label(a,from)}</th>{to.map(b=>{
      const lane=lookup.get(JSON.stringify([a.id,b.id]));return <td key={b.id}>{lane?<button type="button" aria-pressed={selected===lane.id}
        aria-label={lane.payer+" 到 "+lane.payee+"，"+lane.groups.length+" 组记录"} data-heat={Math.ceil(lane.groups.length/peak*3)}
        onClick={()=>choose(lane.id)}>{lane.groups.length}</button>:<span aria-label="无记录">·</span>}</td>;
    })}</tr>)}</tbody></table></div>;
}

function Evidence({group,params,project}:{group:TraceGroup;params:URLSearchParams;project:string}){
  const rows=group.facts,first=rows[0];
  return <div className="ct-evidence">
    {group.issue&&<p>{group.issue}</p>}
    {group.issue==="同号记载有差异"&&<ul>{rows.map(x=><li key={x.id}>{x.date||"日期待核"}　{x.subject||"付款方待补"} → {x.target||"收款方待补"}　{money(x.amount)} {x.currency}</li>)}</ul>}
    <ul className="ct-documents">{group.proofs.map(s=><li key={JSON.stringify([s.fileId,s.etag,s.location,s.quote])}>
      <a href={sourceHref(project,"flow",s,params)} title={s.quote}><FileText size={14}/><span>{s.name} · {s.location||"全件"}</span></a></li>)}</ul>
    {first.productId&&<a className="ct-review" href={"/workbench/?"+new URLSearchParams({project,view:"flow",flowBook:"product",productId:first.productId,factId:first.id,flowTab:"review"})}>查看产品核对记录 <ArrowRight size={13}/></a>}
  </div>;
}

export default function CashTrace({projectId,actorId,request}:Props){
  const [snap,setSnap]=useState<DeskSnapshot|null>(null),[error,setError]=useState(""),[refresh,reload]=useState(0);
  const [search,setSearch]=useState(()=>typeof window==="undefined"?"":window.location.search);
  const params=useMemo(()=>new URLSearchParams(search),[search]);
  const filter=params.get("productId")||"",laneId=params.get("flowEdge")||"",fact=params.get("factId")||"";
  useEffect(()=>{
    const stop=new AbortController();let loading=false;
    async function read(){
      if(loading||document.hidden)return;
      loading=true;
      try{const q=new URLSearchParams({projectId,expectedActorId:actorId,view:"desk"});const value=await request<DeskSnapshot&{actorId:string}>("asset-agent?"+q,undefined,stop.signal);
        if(value.actorId!==actorId)throw Error("账号已切换，请刷新。");
        if(!stop.signal.aborted){setSnap(value);setError("");}
      }catch(e){if(!stop.signal.aborted){setSnap(null);setError(e instanceof Error?e.message:"无法读取收付材料。");}}finally{loading=false;}
    }
    const route=()=>setSearch(window.location.search);
    void read();const timer=window.setInterval(read,20000);document.addEventListener("visibilitychange",read);window.addEventListener("popstate",route);
    return ()=>{stop.abort();window.clearInterval(timer);document.removeEventListener("visibilitychange",read);window.removeEventListener("popstate",route);};
  },[request,projectId,actorId,refresh]);
  const model=useMemo(()=>accountTrace(snap?.facts||[],snap?.products||[],filter),[snap,filter]);
  const [limit,setLimit]=useState(12);
  function choose(lane:string,record="",product=filter){
    const url=new URL(window.location.href);url.searchParams.set("flowBook","trace");
    for(const [k,v] of Object.entries({flowEdge:lane,factId:record,productId:product})){if(v)url.searchParams.set(k,v);else url.searchParams.delete(k);}
    window.history.replaceState(window.history.state,"",url);setSearch(url.search);if(lane!==laneId||product!==filter)setLimit(12);
  }
  if(error)return <p role="alert">{error} <button className="pw-link" onClick={()=>reload(i=>i+1)}>重新读取</button></p>;
  if(!snap)return <p role="status">正在读取账户与凭证…</p>;
  if(!filter&&!model.groups.size)return <FlowView projectId={projectId} actorId={actorId} book="bank"/>;
  const products=new Map(snap.products.map(p=>[p.id,p])),lanes=model.lanes;
  const lane=laneId?lanes.find(l=>l.id===laneId):lanes[0];
  const showIssues=laneId===exceptions||!laneId&&!lanes.length;
  const active=showIssues?model.unresolved:lane?.groups||[];
  const group=fact?active.find(g=>g.facts.some(x=>x.id===fact)):active[0];
  const scopeParams=new URLSearchParams(params);scopeParams.set("flowBook","trace");
  if(lane||showIssues)scopeParams.set("flowEdge",showIssues?exceptions:lane!.id);
  if(group)scopeParams.set("factId",group.facts[0].id);
  const visible=active.slice(0,limit);if(group&&!visible.includes(group))visible.push(group);
  return <section className="ct-work" aria-label="账户追踪">
    <header className="ct-header"><div><h2>账户往来</h2><p>原件按流水号归组 · {model.groups.size} 组记录</p></div>
      {snap.products.length>0&&<label>产品<select aria-label="账户追踪产品" value={filter} onChange={e=>choose("","",e.target.value)}>
        <option value="">全部产品</option>{filter&&!products.has(filter)&&<option value={filter}>原产品已不可见</option>}
        {snap.products.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>}</header>
    {model.groups.size>0?<div className="ct-layout">
      <div className="ct-ledger">{lanes.length>0&&<AccountMatrix lanes={lanes} selected={lane?.id||""} choose={id=>choose(id)} products={products}/>}
        {model.unresolved.length>0&&<button type="button" className="ct-exceptions" aria-pressed={showIssues} onClick={()=>choose(exceptions)}>待补账户与分歧记录 <strong>{model.unresolved.length} 组</strong></button>}
      </div>
      <section className="ct-records" aria-label="往来记录">
        {lane||showIssues?<><header><h3>{showIssues?"待核记录":<>{lane!.payer}<ArrowRight size={15}/>{lane!.payee}</>}</h3><span>{active.length} 组</span></header>
          {lane&&<p className="ct-owner">{products.get(lane.product)?.name}</p>}
          {visible.map(g=>{const f=g.facts[0],conflict=g.issue==="同号记载有差异";
            return <article key={g.id} data-chosen={g.id===group?.id}><button className="ct-row" aria-expanded={g.id===group?.id} onClick={()=>choose(showIssues?exceptions:lane!.id,f.id)}>
              <span><strong>{g.reference||"流水号待补"}</strong><small>{f.date||"日期待核"} · {g.issue||status(g.facts)}</small></span>
              <span>{conflict?"金额待核":f.amount?money(f.amount)+" "+(f.currency||"币种待核"):"金额待核"}<small>{g.proofs.length} 处依据</small></span></button>
              {g.id===group?.id&&<Evidence group={g} project={projectId} params={scopeParams}/>}</article>;})}
          {fact&&!group&&<p role="status">原记录已不可见。</p>}
          {visible.length<active.length&&<button className="pw-link" onClick={()=>setLimit(n=>n+24)}>更多记录</button>}</>:
          <p>原路径已不可见。 <button className="pw-link" onClick={()=>choose("")}>查看当前账户</button></p>}</section>
    </div>:<p>该产品没有可见的收付材料。 <button className="pw-link" onClick={()=>choose("","","")}>查看全部产品</button></p>}
  </section>;
}
