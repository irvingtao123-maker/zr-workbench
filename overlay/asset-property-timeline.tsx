"use client";
import {useEffect,useState} from "react";
import {caseHref,type CaseRequest} from "./asset-case-model";
import {money,states,type Source,type Product} from "./asset-agent-model";
import type {Snapshot} from "./asset-parity-model";
import "./asset-property-timeline.css";

type Event={id:string;label:string;status:string;date:string;amount:string;currency:string;
  sources:Source[];round:string;received:boolean};
type Property={id:string;name:string;verified:boolean;region:string;category:string;products:string[];
  sources:Source[];events:Event[];received:Record<string,string>};
type Projection={actorId:string;products:Product[];properties?:Property[]};
type Props={project:string;actor:string;request:CaseRequest;sale:boolean;data:Snapshot;selected:string};
type Dimension="region"|"category";
const unknown={region:"区域待核",category:"类别待核"};
function distribution(rows:Property[],key:Dimension){
  const groups=new Map<string,number>();
  for(const row of rows){
    const name=row[key]||unknown[key];
    groups.set(name,(groups.get(name)||0)+1);
  }
  return [...groups].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0],"zh-CN"));
}
function Evidence({project,view,sources,selection}:{project:string;view:string;sources:Source[];selection:Record<string,string>}){
  return <>{sources.map((source,i)=><a key={i} className="cv-link"
    href={caseHref(project,"project-files",{file:source.fileId,etag:source.etag,location:source.location,fromAsset:view,...selection})}
    title={source.quote}>{source.name} · {source.location}</a>)}</>;
}

export default function PropertyTimeline({project,actor,request,sale,data,selected}:Props){
  const [response,set]=useState<Projection|null>(null),[fail,error]=useState(false);
  const [reload,refresh]=useState(0);
  const search=()=>new URLSearchParams(typeof window==="undefined"?"":window.location.search);
  const [region,setRegion]=useState(()=>search().get("propertyRegion")||"");
  const [category,setCategory]=useState(()=>search().get("propertyCategory")||"");
  const [focus,setFocus]=useState(()=>search().get("propertyId")||"");
  const [product,setProduct]=useState(()=>search().get("propertyProduct")||"");
  useEffect(()=>{
    const controller=new AbortController();
    error(false);set(null);
    void request<Projection>("asset-agent?"+new URLSearchParams({projectId:project,expectedActorId:actor,view:"desk"}),
      undefined,controller.signal).then(result=>{
        if(result.actorId!==actor||!Array.isArray(result.products))throw Error();
        if(!controller.signal.aborted)set(result);
      }).catch(()=>{if(!controller.signal.aborted)error(true);});
    const check=()=>{if(document.visibilityState==="visible")refresh(v=>v+1);};
    window.addEventListener("focus",check);
    return ()=>{controller.abort();window.removeEventListener("focus",check);};
  },[project,actor,request,data,reload]);
  function pick(key:string,value:string,update:(v:string)=>void){
    const url=new URL(location.href);
    if(value)url.searchParams.set(key,value);else url.searchParams.delete(key);
    if(key==="propertyProduct"){
      url.searchParams.delete("propertyRegion");setRegion("");
      url.searchParams.delete("propertyCategory");setCategory("");
    }
    if(key!=="propertyId"){url.searchParams.delete("propertyId");setFocus("");}
    history.replaceState(history.state,"",url);update(value);
  }
  const reset=()=>{
    const url=new URL(location.href);
    for(const k of ["propertyRegion","propertyCategory","propertyProduct","propertyId"])url.searchParams.delete(k);
    history.replaceState(history.state,"",url);
    setRegion("");setCategory("");setProduct("");setFocus("");
  };
  if(fail)return <p className="cv-note" role="alert">暂时无法核对处置和估值记录。 <button type="button" className="cv-link" onClick={()=>refresh(v=>v+1)}>重试</button></p>;
  if(!response)return <p className="cv-note" role="status">正在核对标的及收款依据…</p>;
  if(!response.properties?.length)return null;
  const all=response.properties;
  const scope=all.filter(item=>!product||item.products.includes(product));
  const byRegion=scope.filter(item=>!region||region===(item.region||unknown.region));
  const filtered=byRegion.filter(item=>!category||category===(item.category||unknown.category));
  const display=filtered.find(item=>item.id===(focus||selected))||(focus?undefined:filtered[0]);
  const view=sale?"asset":"valuation";
  const labels=new Map(response.products.map(p=>[p.id,p.name]));
  const productIds=new Set(all.flatMap(a=>a.products));
  const key=display?.id||"";
  const paid=Object.entries(display?.received||{});
  const selection={propertyRegion:region,propertyCategory:category,propertyId:key,propertyProduct:product};
  return <section aria-label="标的与处置时间线" className="card zr-card cv-card property-history"><div className="card-body">
    <header className="cv-head"><h2>标的与处置时间线</h2><span>{filtered.filter(a=>a.verified).length} 个已核 · {filtered.filter(a=>!a.verified).length} 条待核</span></header>
    <div className="property-filters">
      <label>关联产品<select value={product} onChange={e=>pick("propertyProduct",e.target.value,setProduct)}>
        <option value="">全部产品</option>{response.products.filter(p=>productIds.has(p.id)).map(p=>
          <option key={p.id} value={p.id}>{p.name} {p.term}</option>)}</select></label>
      <label>资产区域<select value={region} onChange={e=>{pick("propertyRegion",e.target.value,setRegion);pick("propertyCategory","",setCategory);}}>
        <option value="">全部区域</option>{distribution(scope,"region").map(([name,count])=>
          <option key={name} value={name}>{name}（{count}）</option>)}</select></label>
      <label>资产类别<select value={category} onChange={e=>pick("propertyCategory",e.target.value,setCategory)}>
        <option value="">全部类别</option>{distribution(byRegion,"category").map(([name,count])=>
          <option key={name} value={name}>{name}（{count}）</option>)}</select></label>
      <label>查看标的<select value={key} onChange={e=>pick("propertyId",e.target.value,setFocus)}>
        {!key&&<option value="">标的不可用</option>}
        {filtered.map(a=><option key={a.id} value={a.id}>{a.name} · {a.verified?"已核":"待核"} {a.products.map(p=>labels.get(p)).join("、")}</option>)}</select></label>
      <button type="button" className="cv-link" onClick={reset}>重置筛选</button>
    </div>
    {!display?<p className="cv-note">{focus?"原标的不可用，请重新选择或重置筛选。":"当前范围内无可见标的。"}</p>:<>
      <div className="property-current"><strong>{display.name} · {display.verified?"已核标的":"标的待核"}</strong>
        <span>{[display.region||unknown.region,display.category||unknown.category].join(" · ")}</span>
        <a className="cv-link" href={caseHref(project,sale?"valuation":"asset",selection)}>{sale?"核对估值依据":"核对处置进程"}</a></div>
      {!!display.products.length&&<p className="cv-note">关联产品　{display.products.map(p=>labels.get(p)).join("、")}。同一资产按标的展示，未按产品分摊。</p>}
      <p className="property-received">已核实收　<strong>{paid.length?paid.map(([ccy,value])=>money(value)+" "+ccy).join("、"):"暂无已核入账凭证"}</strong></p>
      <p className="cv-note">实收仅统计已关联本标的且通过资金核对或正式入账的收款凭证。估值、公告和成交金额分别列示。</p>
      {display.events.length?<ol className="property-events">{display.events.map(event=>
        <li key={event.id}><span>{event.date||"日期待核"}{event.round&&" · "+event.round}</span>
          <span>{event.label==="处置回款"?"材料记载回款":event.label}{event.amount&&"　"+money(event.amount)+" "+(event.currency||"币种待核")}</span>
          <span data-verified={event.status==="confirmed"}>{event.received?"已计入实收":states[event.status]||"待核"}</span>
          <div><Evidence project={project} view={view} sources={event.sources} selection={selection}/></div></li>)}</ol>:
        <p className="cv-note">尚无可核对的估值或处置事件。</p>}
      {display.sources.length>0&&<details><summary>标的及归属依据（{display.sources.length}）</summary>
        <Evidence project={project} view={view} sources={display.sources} selection={selection}/></details>}
    </>}
  </div></section>;
}
