"use client";

import {useCallback, useEffect, useRef, useState} from "react";
import type {FormEvent, ReactNode} from "react";
import {money} from "./asset-agent-model";
import type {Fact, Product} from "./asset-agent-model";

type Attribution = {
  actorId:string;
  canEdit:boolean;
  facts:Fact[];
  products:Pick<Product,"id"|"name"|"issuer"|"term"|"code">[];
};
type Request = <T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>;

export function ledgerSource(project:string,file:string,etag:string,location="",attribution=false){
  const q=new URLSearchParams({view:"project-files",project,file,etag,location,fromLedger:"1"});
  if(attribution)q.set("review","attribution");
  return "/workbench/?"+q;
}

export default function LedgerReview({project,actor,managed,draftCount,children,request}:{
  project:string;actor:string;managed:boolean;draftCount:number;children:ReactNode;request:Request;
}){
  const [tab,setTab]=useState<"entries"|"attribution">(()=>managed&&typeof window!=="undefined"&&
    new URLSearchParams(window.location.search).get("review")==="attribution"?"attribution":"entries");
  const [data,setData]=useState<Attribution|null>(null),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const [active,setActive]=useState(()=>typeof window!=="undefined"?new URLSearchParams(window.location.search).get("reviewFact")||"":"");
  const [busy,setBusy]=useState(false),[limit,setLimit]=useState(10);
  const abort=useRef<AbortController|null>(null),session=useRef<AbortController|null>(null),writing=useRef(false);
  const panel=useRef<HTMLElement>(null);
  const reload=useCallback(async()=>{
    if(!managed)return;
    abort.current?.abort();
    const ac=new AbortController();abort.current=ac;
    try{
      const res=await request<Attribution>("asset-agent?"+new URLSearchParams({projectId:project,expectedActorId:actor,view:"attribution"}),undefined,ac.signal);
      if(res.actorId!==actor||!Array.isArray(res.facts)||!Array.isArray(res.products))throw Error("归属记录响应不完整，请重试。");
      if(!ac.signal.aborted){setData(res);setError("");}
    }catch(e){if(!ac.signal.aborted){setData(null);setError(e instanceof Error?e.message:"归属记录读取失败。");}}
  },[request,project,actor,managed]);
  useEffect(()=>{
    session.current=new AbortController();
    const refresh=()=>{if(!document.hidden&&!writing.current)void reload();};
    refresh();
    document.addEventListener("visibilitychange",refresh);
    if(location.hash==="#ledger-review")panel.current?.scrollIntoView({block:"start"});
    return ()=>{abort.current?.abort();session.current?.abort();document.removeEventListener("visibilitychange",refresh);};
  },[reload]);
  function choose(next:typeof tab){
    setTab(next);
    const url=new URL(window.location.href);
    if(next==="attribution")url.searchParams.set("review","attribution");else url.searchParams.delete("review");
    url.searchParams.delete("reviewFact");
    history.replaceState(history.state,"",url);
    if(next==="attribution")void reload();
  }
  const selected=data?.facts.find(f=>f.id===active);
  const visible=data?.facts.slice(0,limit)??[];
  if(selected&&!visible.includes(selected))visible.unshift(selected);
  async function assign(event:FormEvent<HTMLFormElement>,fact:Fact){
    event.preventDefault();
    const controller=session.current;
    if(writing.current||!data?.canEdit||!controller)return;
    const fields=new FormData(event.currentTarget);
    const reason=String(fields.get("reason")||"").trim();
    if(!reason){setNotice("请填写支持产品归属的条款或凭证。");return;}
    writing.current=true;setBusy(true);setNotice("");
    try{
      await request("asset-agent",{action:"assign-product",projectId:project,expectedActorId:actor,
        factId:fact.id,productId:fields.get("product"),reason},controller.signal);
      if(!controller.signal.aborted){setActive("");setNotice("已确认产品归属。");}
    }catch(e){if(!controller.signal.aborted)setNotice(e instanceof Error?e.message:"归属未能保存。");}
    finally{
      if(!controller.signal.aborted){await reload();writing.current=false;setBusy(false);}
    }
  }
  return <section className="pw-panel lr-review" id="ledger-review" ref={panel} aria-label="待核事项">
    <h2>待核事项</h2>
    <div className="pw-queue-tabs" role="group" aria-label="待核类别">
      <button type="button" aria-pressed={tab==="entries"} disabled={busy} onClick={()=>choose("entries")}>业务记录 <span>{draftCount}</span></button>
      {managed&&<button type="button" aria-pressed={tab==="attribution"} disabled={busy} onClick={()=>choose("attribution")}>产品归属待确认 {data&&<span>{data.facts.length}</span>}</button>}
    </div>
    {tab==="entries"?children:<>
      {notice&&<p role="status" className="pw-status">{notice}</p>}
      {error?<p role="alert">{error} <button className="pw-link" onClick={()=>void reload()}>重试</button></p>:
        !data?<p role="status" className="pw-hint">正在读取归属记录…</p>:
        !data.facts.length?<p className="pw-empty">暂无需要确认产品归属的事项。</p>:
        <><ul className="lr-list">{visible.map(f=>{
          const open=active===f.id;
          const desc=[f.subject,f.target].filter(Boolean).join(" → ");
          return <li key={f.id}><button className="lr-row" aria-expanded={open} disabled={busy} onClick={()=>{setActive(open?"":f.id);setNotice("");}}>
            <span><strong>{f.label}</strong><small>{[desc,f.reference,f.date].filter(Boolean).join(" · ")||f.sources[0]?.name}</small></span>
            <span className="lr-value">{f.amount&&money(f.amount)+" "+f.currency}</span><span className="lr-action">{open?"收起":"核对归属"}</span>
          </button>{open&&<div className="lr-detail">
            {f.sources.map(s=><div key={JSON.stringify([s.fileId,s.etag,s.location,s.quote])}>
              <a className="pw-link" target="_blank" rel="noopener noreferrer" href={ledgerSource(project,s.fileId,s.etag,s.location,true)}>{s.name} · {s.location||"查看原件"}</a>
              <blockquote className="pw-draft-quote">{s.quote}</blockquote>
            </div>)}
            {data.canEdit&&(f.attributionBlocked?<p>产品名称或期次有歧义，请在项目资料中补充能辨明产品的原件。</p>:
              !data.products.length?<p>尚无可确认归属的产品，请先补充产品识别材料。</p>:
              <form onSubmit={e=>void assign(e,f)}><label>所属产品<select name="product" required defaultValue="" disabled={busy}>
                <option value="" disabled>选择产品</option>{data.products.map(p=><option key={p.id} value={p.id}>{[p.name,p.issuer,p.term,p.code].filter(Boolean).join(" · ")}</option>)}
              </select></label><label>归属依据<input name="reason" required maxLength={600} disabled={busy} placeholder="条款、流水号或凭证位置"/></label>
                <button type="submit" className="pw-button main" disabled={busy}>{busy?"正在保存…":"确认归属"}</button></form>)}
          </div>}</li>;
        })}</ul>{data.facts.length>limit&&<button className="pw-link" onClick={()=>setLimit(v=>v+10)}>再显示 10 条</button>}</>}
    </>}
  </section>;
}
