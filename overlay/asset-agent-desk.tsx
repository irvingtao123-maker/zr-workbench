"use client";

import {useEffect,useRef,useState} from "react";
import type {FormEvent} from "react";
import {ChevronRight,ExternalLink,FileText,Search} from "lucide-react";
import AssetSankey from "./asset-sankey";
import {RelationDiagram} from "./investigation-desk";
import {cashKinds,cashPaths,money,scaledAmount,sourceHref,states} from "./asset-agent-model";
import type {AssetSection,Fact,Product,PublicHit,Research,Snapshot,Source} from "./asset-agent-model";
import "./asset-agent.css";
export {isAssetSection} from "./asset-agent-model";

type Request=<T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>;
type Change=(fields:Record<string,string>)=>void;
type Save=(fields:Record<string,unknown>)=>Promise<boolean>;
type Props={projectId:string;actorId:string;section:AssetSection;request:Request};
const sections:Record<AssetSection,string>={investigation:"投向关系",asset:"资产处置",valuation:"估值依据",flow:"资金路径"};
const cashLabels:Record<string,string>={income:"实收",expense:"实付",internal:"内部调拨"};
const failedStates=["error","failed","unsupported","skipped"];
const fileStates:Record<string,string>={queued:"等待处理",pending:"等待处理",processing:"读取中",running:"读取中",ready:"已读取",done:"已读取",processed:"已读取",indexed:"已读取",failed:"读取失败",skipped:"已跳过",unsupported:"格式未支持",error:"读取失败"};
const errorMessage=(err:unknown)=>err instanceof Error?err.message:"请求未完成，请重试。";

function Sources({items,href}:{items:Source[];href:(s:Source)=>string}){
  return <div className="aa-sources">{items.map(s=><article key={JSON.stringify([s.fileId,s.etag,s.location,s.quote])}>
    <a href={href(s)}><FileText size={15}/><span>{s.path||s.name}</span></a><small>{s.location||"文件"} · 当前引用版本</small>
    {s.quote&&<blockquote>{s.quote}</blockquote>}</article>)}</div>;
}

function Finding({fact,productId,data,project,href,save,busy}:{fact:Fact;productId:string;data:Snapshot;project:string;href:(s:Source)=>string;save:Save;busy:boolean}){
  const [showTask,setTask]=useState(false);
  const taskId=data.gapTasks?.[fact.id];
  function assign(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const form=new FormData(e.currentTarget);
    void save({action:"task",factId:fact.id,productId,assigneeId:form.get("assigneeId"),dueDate:form.get("dueDate")}).then(ok=>{if(ok)setTask(false)});
  }
  return <aside className="aa-inspector" aria-label="当前记录与依据">
    <div className="aa-kicker"><span>当前记录</span><span className={"aa-state "+fact.status}>{states[fact.status]||"待核"}</span></div>
    <h3>{fact.label}</h3>
    {(fact.subject||fact.target)&&<p>{[fact.subject,fact.target].filter(Boolean).join(" → ")}</p>}
    {fact.amount&&<strong className="aa-value">{money(fact.amount)} {fact.currency}</strong>}
    {(fact.date||fact.reference)&&<small>{[fact.date,fact.reference].filter(Boolean).join(" · ")}</small>}
    <Sources items={fact.sources} href={href}/>
    {Boolean(fact.attributionSources?.length)&&<details><summary>产品归属依据</summary><Sources items={fact.attributionSources!} href={href}/></details>}
    {Boolean(fact.supplementSources?.length)&&<div className="aa-ruler"><h4>新到补件 · 待复核</h4><Sources items={fact.supplementSources!} href={href}/></div>}
    {fact.ownership&&<p>材料所载归属　{fact.ownership}</p>}
    {fact.reviewedBy&&<small>复核人　{fact.reviewedBy}</small>}
    {fact.ledgerTransactionId&&<div className="aa-ruler"><strong>已由资金核对台账核验</strong><a href={"/workbench/?"+new URLSearchParams({project,view:"flow",productId,factId:fact.id,transactionId:fact.ledgerTransactionId})+"#fund-ledger"}>查看原交易与凭证</a></div>}
    {data.canEdit&&!fact.ledgerTransactionId&&<div className="aa-actions">
      {fact.status==="candidate"&&<button className="pw-button" disabled={busy} onClick={()=>void save({action:"review",factId:fact.id,productId,expectedStatus:fact.status,decision:"confirmed"})}>确认此项</button>}
      {fact.status!=="rejected"&&<button className="pw-link" disabled={busy} onClick={()=>void save({action:"review",factId:fact.id,productId,expectedStatus:fact.status,decision:"rejected"})}>排除</button>}
      {(fact.status==="confirmed"||fact.status==="rejected")&&<button className="pw-link" disabled={busy} onClick={()=>void save({action:"review",factId:fact.id,productId,expectedStatus:fact.status,decision:"pending"})}>退回待核</button>}
    </div>}
    {fact.status==="conflict"&&<p>材料记载不一致，请对照各份出处。</p>}
    {taskId?<a href={"/workbench/?"+new URLSearchParams({project,view:"followup",task:taskId})}>查看补证待办</a>
      :data.canEdit&&fact.kind==="gap"&&<button className="pw-button" onClick={()=>setTask(v=>!v)}>{showTask?"收起派工":"建补证待办"}</button>}
    {showTask&&!taskId&&<form className="aa-form" onSubmit={assign}><label>经办人<select name="assigneeId" required defaultValue=""><option value="" disabled>请选择</option>{data.assignees.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label><label>办理期限<input name="dueDate" type="date" defaultValue={fact.date||""} required/></label><button className="pw-button main" disabled={busy}>建立待办</button></form>}
  </aside>;
}

const safePublic=(url:string)=>/^https:\/\//i.test(url);
function sourcePage(s:PublicHit,page=s.page){const url=new URL(s.url);if(page)url.hash="page="+page;return url.href;}
function ResearchPane({product,research,canManage,save,busy}:{product:Product;research?:Research;canManage:boolean;save:Save;busy:boolean}){
  const [settings,setSettings]=useState(false);
  const query=product.name;
  const [terms,setTerms]=useState<string[]>((research?.terms||[]).filter(t=>t!==product.name));
  const status:Record<string,string>={queued:"等待检索",pending:"等待检索",running:"正在检索",processing:"正在检索",ready:"已检索",done:"已检索",completed:"已检索",success:"已检索",error:"检索未完成",failed:"检索未完成",empty:"未检索到披露",disabled:"未开放检索",off:"未开放检索",retry:"等待重试",partial:"部分来源待补",complete:"检索完成",stale:"来源已换版"};
  const result=research?.results;
  const hits=result?.sources||[];
  const next=result?.nextTerms||[];
  async function authorize(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(await save({action:"authorize-public",productId:product.id,revision:research?.revision||0,query:query.trim(),terms}))setSettings(false);
  }
  return <div className="aa-research">
    <div className="aa-tools"><div><strong>{research?.enabled?(status[research.state]||"已授权公开检索"):"未开放公开检索"}</strong>
      {research?.checkedAt&&<small>最近检索 {String(research.checkedAt).slice(0,16).replace("T"," ")}</small>}</div>
      <div className="aa-actions">{research?.enabled&&canManage&&<button className="pw-button" disabled={busy} onClick={()=>void save({action:"refresh-public",productId:product.id,revision:research?.revision||0})}>重新检索</button>}
      {canManage&&<button className="pw-button" onClick={()=>setSettings(v=>!v)}>{settings?"收起":research?.enabled?"检索设置":"设置公开检索"}</button>}</div></div>
    {research?.enabled&&<p>获准检索词　{Array.from(new Set([research.query,...(research.terms||[])].filter(Boolean))).join("、")}</p>}
    {settings&&canManage&&<form className="aa-form aa-research-settings" onSubmit={authorize}>
      <label>允许对外查询的公开产品名称<input required value={query} readOnly/></label>
      {Array.from(new Set([...next.map(t=>t.name),...(research?.terms||[])])).filter(name=>name!==product.name).map(name=><label className="aa-check" key={name}><input type="checkbox" checked={terms.includes(name)} onChange={e=>setTerms(list=>e.target.checked?[...list,name]:list.filter(x=>x!==name))}/>{name}</label>)}
      <div className="aa-actions"><button className="pw-button main" disabled={busy||!query.trim()}>授权所列检索词</button>
        {research?.enabled&&<button className="pw-link" disabled={busy} type="button" onClick={()=>void save({action:"revoke-public",productId:product.id,revision:research?.revision||0}).then(ok=>{if(ok)setSettings(false)})}>停止公开检索</button>}</div></form>}
    {research?.detail&&<p role="status">{research.detail}</p>}
    {result?.notices?.map((n,i)=><p key={i}>{n}</p>)}
    {hits.map(s=><article className="aa-public-source" key={s.id}><h4>{s.title}</h4><small>{[s.change==="new"?"本次新增":s.change==="updated"?"原文更新":"",s.publisher,s.publishedAt,s.page?"第 "+s.page+" 页":"",s.matchedTerm].filter(Boolean).join(" · ")}</small><blockquote>{s.quote}</blockquote>
      {safePublic(s.url)&&<a href={sourcePage(s)} target="_blank" rel="noopener noreferrer">查阅公告原文 <ExternalLink size={13}/></a>}
      {s.contribution&&<p>公告涉及　{s.contribution}</p>}
      {Boolean(s.findings?.length)&&<details><summary>原文摘录 · {s.findings!.length} 处</summary>{s.findings!.map((f,i)=><section key={i}><strong>{f.kind}</strong>　{safePublic(s.url)&&<a href={sourcePage(s,f.page)} target="_blank" rel="noopener noreferrer">第 {f.page} 页</a>}<blockquote>{f.quote}</blockquote></section>)}</details>}
      {next.filter(t=>t.sourceId===s.id).map(t=><p key={t.name}>后续线索　{t.name} · {t.reason}</p>)}</article>)}
    {!hits.length&&<p className="aa-empty">尚无可引用的公开披露。</p>}
  </div>;
}

function FactList({facts,chosen,select,empty}:{facts:Fact[];chosen:string;select:(id:string)=>void;empty:string}){
  const [limit,setLimit]=useState(20);
  if(!facts.length)return <p className="aa-empty">{empty}</p>;
  return <><div className="aa-list">{facts.slice(0,limit).map(f=><button key={f.id} type="button" aria-pressed={chosen===f.id} onClick={()=>select(f.id)}>
    <span><strong>{f.label}</strong><small>{[f.subject,f.target].filter(Boolean).join(" → ")||f.sources[0]?.location}{f.reference&&" · "+f.reference}</small></span>
    <span className="aa-number">{f.amount&&money(f.amount)+" "+f.currency}<small>{[f.date,states[f.status]].filter(Boolean).join(" · ")}</small></span>
  </button>)}</div>{facts.length>limit&&<button className="pw-link" onClick={()=>setLimit(n=>n+20)}>再看 20 条（共 {facts.length} 条）</button>}</>;
}

type PublicEdge={id:string;name:string;reason:string;source:PublicHit};
function Relations({product,facts,external,selected,select,params,change}:{product:Product;facts:Fact[];external:PublicEdge[];selected:string;select:(id:string)=>void;params:URLSearchParams;change:Change}){
  const focus=params.get("graphFocus")||"";
  const setFocus=(id:string)=>change({graphFocus:id,graphPage:"",factId:"",productId:product.id});
  const all=facts.filter(f=>f.status!=="rejected"&&["relation","contract","income","expense","internal","disposal"].includes(f.kind))
    .map(f=>({id:f.id,label:f.label,subject:f.subject||(f.kind==="contract"?product.name:""),target:f.target,status:f.status}))
    .filter(f=>f.subject&&f.target&&f.subject!==f.target);
  const combined=[...all,...external.map(e=>({id:e.id,subject:product.name,target:e.name,label:"披露中提及",status:"candidate"}))];
  const choices=focus?combined.filter(f=>f.subject===focus||f.target===focus):combined;
  const page=Math.min(Math.max(0,Math.floor(Number(params.get("graphPage"))||0)),Math.max(0,Math.ceil(choices.length/8)-1));
  const setPage=(n:number)=>change({graphPage:String(n),factId:"",productId:product.id});
  const batch=choices.slice(8*page,8*page+8);
  const names=Array.from(new Set(batch.flatMap(f=>[f.subject,f.target])));
  return <><div className="aa-tools"><h3>{focus?focus+"的关系":"投资关系"}</h3>{focus&&<button className="pw-link" onClick={()=>setFocus("")}>全部关系</button>}</div>
    {batch.length?<RelationDiagram edges={batch.map(f=>({id:f.id,kind:f.label,leftId:f.subject,rightId:f.target,state:states[f.status],stale:false}))}
      root={focus||product.name} entities={names.map(name=>({id:name,name,kind:name===product.name?"产品":"主体 / 账户"}))}
      selected={selected} pick={select} expand={setFocus}/>:<p className="aa-empty">暂无有来源的投向关系。</p>}
    {choices.length>8&&<div className="aa-page"><button disabled={!page} onClick={()=>setPage(page-1)}>上一组</button><span>{page+1} / {Math.ceil(choices.length/8)}</span><button disabled={(page+1)*8>=choices.length} onClick={()=>setPage(page+1)}>下一组</button></div>}</>;
}

function Funding({facts,params,change,select,chosen}:{facts:Fact[];params:URLSearchParams;change:Change;select:(id:string)=>void;chosen:string}){
  const currencies=Array.from(new Set(facts.filter(f=>cashKinds.includes(f.kind)).map(f=>f.currency).filter(Boolean)));
  const preferred=params.get("flowCurrency")||"CNY",currency=currencies.includes(preferred)?preferred:currencies[0]||"CNY";
  const start=params.get("flowStart")||"",end=params.get("flowEnd")||"";
  const {groups,scale}=cashPaths(facts,currency,start,end);
  const route=groups.find(g=>g.edge.id===params.get("cashRoute"));
  const inScope=facts.filter(f=>f.currency===currency&&(!start||f.date&&f.date>=start)&&(!end||f.date&&f.date<=end));
  const ledger=params.get("flowList")==="queue"?"queue":"verified";
  function choose(id:string){change({flowList:"",cashRoute:id,factId:groups.find(g=>g.edge.id===id)?.rows[0]?.id||""});}
  return <><div className="aa-tools"><h3>已核资金流</h3><div className="aa-inline"><label>币种 <select value={currency} onChange={e=>change({flowCurrency:e.target.value,cashRoute:"",factId:""})}>{(currencies.length?currencies:[currency]).map(c=><option key={c}>{c}</option>)}</select></label>
    <details><summary>期间</summary><label>从 <input type="date" value={start} max={end||undefined} onChange={e=>change({flowStart:e.target.value,cashRoute:"",factId:""})}/></label><label>至 <input type="date" min={start||undefined} value={end} onChange={e=>change({flowEnd:e.target.value,cashRoute:"",factId:""})}/></label></details></div></div>
    {groups.length?<><AssetSankey edges={groups.map(g=>g.edge)} selected={route?.edge.id||""} minorDigits={scale} onChoose={edge=>choose(edge.id)}/>
      <div className="aa-list">{groups.map(g=><button type="button" aria-pressed={g===route} key={g.edge.id} onClick={()=>choose(g.edge.id)}><span>{g.edge.from.label} → {g.edge.to.label}<small>{cashLabels[g.rows[0].kind]} · {g.rows.length} 笔</small></span><strong>{scaledAmount(g.edge.amount,scale)} {currency}</strong></button>)}</div></>:<p className="aa-empty">暂无已核实收付。</p>}
    <div className="aa-tools aa-ruler"><h3>交易核对</h3><div className="aa-tabs">
      <button aria-pressed={ledger==="verified"} onClick={()=>change({flowList:"",factId:""})}>已核交易</button><button aria-pressed={ledger==="queue"} onClick={()=>change({flowList:"queue",cashRoute:"",factId:""})}>待核凭证</button></div></div>
    <FactList facts={ledger==="queue"?inScope.filter(f=>cashKinds.includes(f.kind)&&["candidate","conflict"].includes(f.status)):route?.rows||groups.flatMap(g=>g.rows)} chosen={chosen} select={select} empty={ledger==="verified"?"本期暂无已核交易。":"本期暂无待核凭证。"}/>
    {inScope.some(f=>["claim","contract"].includes(f.kind))&&<details className="aa-ruler"><summary>合同约定与申报余额</summary><FactList facts={inScope.filter(f=>["claim","contract"].includes(f.kind))} chosen={chosen} select={select} empty="暂无记录。"/></details>}
  </>;
}

export default function AssetAgentDesk({projectId,actorId,section,request}:Props){
  const [data,setData]=useState<Snapshot|null>(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [refresh,setRefresh]=useState(0),[notice,setNotice]=useState("");
  const [search,setSearch]=useState(""),[listPreference,setShowProducts]=useState<boolean|null>(null);
  const [params,setParams]=useState(()=>new URLSearchParams(typeof window==="undefined"?"":window.location.search));
  const writing=useRef(false),alive=useRef(true);
  useEffect(()=>{
    alive.current=true;
    const back=()=>setParams(new URLSearchParams(window.location.search));
    window.addEventListener("popstate",back);
    return ()=>{alive.current=false;window.removeEventListener("popstate",back);};
  },[]);
  useEffect(()=>{
    const abort=new AbortController();
    let timer=0,loading=false;
    async function load(){
      if(loading||document.visibilityState==="hidden"||writing.current)return;
      loading=true;
      try{
        const q=new URLSearchParams({projectId,expectedActorId:actorId});
        const v=await request<Snapshot>("asset-agent?"+q,undefined,abort.signal);
        if(!abort.signal.aborted){setData(v);setError("");}
      }catch(err){if(!abort.signal.aborted){setError(errorMessage(err));setData(null);}}
      finally{loading=false;}
    }
    void load();
    timer=window.setInterval(()=>void load(),20000);
    document.addEventListener("visibilitychange",load);
    return ()=>{abort.abort();window.clearInterval(timer);document.removeEventListener("visibilitychange",load);};
  },[projectId,actorId,request,refresh]);
  function change(fields:Record<string,string>){
    const next=new URL(window.location.href);
    for(const [k,v] of Object.entries(fields)){if(v)next.searchParams.set(k,v);else next.searchParams.delete(k);}
    history.replaceState(history.state,"",next);
    setParams(new URLSearchParams(next.search));
    setNotice("");
  }
  const save:Save=async fields=>{
    if(writing.current)return false;
    writing.current=true;setBusy(true);setError("");setNotice("");
    try{
      await request("asset-agent",{projectId,expectedActorId:actorId,requestId:crypto.randomUUID(),...fields});
      if(alive.current){setNotice("操作已保存。");setRefresh(n=>n+1);}
      return true;
    }catch(err){if(alive.current){setNotice(errorMessage(err));setRefresh(n=>n+1);}return false;}
    finally{writing.current=false;if(alive.current)setBusy(false);}
  };
  const productId=params.get("productId")||data?.products[0]?.id||"";
  const product=data?.products.find(p=>p.id===productId);
  const showProducts=listPreference??Boolean(section==="investigation"&&(data?.products.length||0)>1);
  const inventory=section==="asset"||section==="valuation";
  const assetRows=inventory?(data?.facts||[]).filter(f=>f.kind===(section==="asset"?"disposal":"valuation")):[];
  const requested=params.get("assetScope");
  const scope=requested||(product?"product":assetRows.some(f=>f.ownership==="公司固有")?"company":"unknown");
  const portfolio=inventory&&scope!=="product";
  const showDesk=product||portfolio;
  const tab=params.get("assetTab")==="public"&&section==="investigation"?"public":"local";
  const facts=data?.facts.filter(f=>f.productId===productId)||[];
  const records=inventory?assetRows.filter(f=>scope==="company"?f.ownership==="公司固有":scope==="unknown"?(!f.productId&&f.ownership!=="公司固有"):f.productId===productId&&f.ownership!=="公司固有"):facts;
  const selection=records.find(f=>f.id===params.get("factId"));
  function selectFact(id:string){change({productId,factId:id});}
  function href(src:Source){
    const context=new URLSearchParams(params);context.set("productId",productId);
    return sourceHref(projectId,section,src,context);
  }
  function openProduct(id:string){
    change({productId:id,factId:"",assetScope:"",graphFocus:"",graphPage:"",cashRoute:"",flowList:"",flowCurrency:"",assetTab:"",flowStart:"",flowEnd:""});
    setShowProducts(false);setSearch("");
  }
  const issues=(data?.files||[]).filter(f=>f.error||failedStates.includes(f.status));
  const gaps=facts.filter(f=>f.kind==="gap"&&f.status!=="rejected");
  const gapCounts=new Map<string,number>();
  for(const f of data?.facts||[])if(f.kind==="gap"&&f.status!=="rejected")gapCounts.set(f.productId,(gapCounts.get(f.productId)||0)+1);
  const research=data?.publicResearch?.[productId];
  const publicEdges=(research?.results?.nextTerms||[]).flatMap(t=>{
    const source=research?.results?.sources?.find(s=>s.id===t.sourceId);
    const passage=source?.findings?.find(f=>f.page===t.page&&f.quote.includes(t.name));
    return source?[{id:"web:"+JSON.stringify([t.sourceId,t.name]),name:t.name,reason:t.reason,source:{...source,page:t.page||source.page,quote:passage?.quote||source.quote}}]:[];
  });
  const publicPick=publicEdges.find(e=>e.id===params.get("factId"));
  return <section className="aa-desk" aria-label="产品资料调查">
    {error&&<p className="aa-alert" role="alert">{error} <button className="pw-link" onClick={()=>setRefresh(n=>n+1)}>重试</button></p>}
    {notice&&<p className="aa-notice" role="status">{notice}</p>}
    {!data&&!error&&<p className="aa-empty" role="status">正在读取项目调查资料…</p>}
    {data&&<>
      <div className="aa-top"><div><span className="aa-kicker">信托产品调查</span><h2>{portfolio?(scope==="company"?"公司固有资产":"归属待核资产"):product?.name||"项目产品"}</h2></div>
        {!!data.products.length&&<button type="button" className="pw-button" aria-expanded={showProducts} onClick={()=>setShowProducts(!showProducts)}>产品清单 · {data.products.length}</button>}</div>
      {showProducts&&data.products.length>0&&<div className="aa-products"><label><Search size={15}/><input aria-label="查找信托产品" type="search" placeholder="查找信托产品" value={search} onChange={e=>setSearch(e.target.value)}/></label>
        <div className="aa-list">{data.products.filter(p=>p.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())).map(p=><button type="button" aria-pressed={productId===p.id} key={p.id} onClick={()=>openProduct(p.id)}><span>{p.name}<small>{new Set(p.sources.map(s=>s.fileId)).size} 份来源{gapCounts.has(p.id)?" · "+gapCounts.get(p.id)+" 项补证":""}{[p.issuer,p.term,p.code,p.ambiguous?"身份待核":""].filter(Boolean).map(v=><span key={v}> · {v}</span>)}</small></span><ChevronRight size={15}/></button>)}</div>
        {!data.products.some(p=>p.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))&&<p>没有匹配的产品。</p>}</div>}
      {inventory&&<div className="aa-tabs" aria-label="财产归属">{[["product","信托产品项下"],["company","公司固有"],["unknown","归属待核"]].map(([key,label])=><button type="button" disabled={key==="product"&&!product} aria-pressed={key===scope} key={key} onClick={()=>change({assetScope:key,factId:""})}>{label}</button>)}</div>}
      {!showDesk&&<div className="aa-empty"><h3>{data.products.length?"所选产品已不可用":"尚未发现信托产品"}</h3><p>{data.products.length?"请从产品清单重新选择。":"可在项目资料中上传含产品全称的合同、协议或披露材料。"}</p><a href={"/workbench/?"+new URLSearchParams({project:projectId,view:"project-files"})}>打开项目资料</a></div>}
      {showDesk&&<><nav className="aa-tabs" aria-label="产品资料视角">
        <button aria-pressed={tab==="local"} onClick={()=>change({assetTab:""})}>{sections[section]}</button>
        {section==="investigation"&&<button aria-pressed={tab==="public"} onClick={()=>change({assetTab:"public",productId})}>公开披露{data.publicResearch?.[productId]?.results?.sources?.length?" · "+data.publicResearch[productId].results?.sources?.length:""}</button>}
        {section==="investigation"&&<a className="aa-flow-link" href={"/workbench/?"+new URLSearchParams({project:projectId,view:"flow",productId})}>查看资金穿透 <ChevronRight size={14}/></a>}
        {section==="flow"&&<a className="aa-flow-link" href={"/workbench/?"+new URLSearchParams({project:projectId,view:"investigation",productId})}>查看产品投向 <ChevronRight size={14}/></a>}
      </nav>
      {tab==="public"&&product?<ResearchPane key={productId} product={product} research={data.publicResearch?.[productId]} canManage={data.canManageResearch} save={save} busy={busy}/>:
      <div className="aa-layout"><div className="aa-main">
        {section==="investigation"&&product&&<>
          <Relations key={productId} product={product} facts={facts} external={publicEdges} params={params} change={change} selected={selection?.id||publicPick?.id||""} select={selectFact}/>
          {gaps.length>0&&<div className="aa-gaps"><h3>待补材料</h3>{gaps.map(f=><button type="button" aria-pressed={selection?.id===f.id} key={f.id} onClick={()=>selectFact(f.id)}>{f.sources[0]?.quote||f.label} <ChevronRight size={14}/></button>)}</div>}
          <details className="aa-ruler"><summary>全部资料记录 · {facts.length}</summary><FactList facts={facts} chosen={selection?.id||""} select={selectFact} empty="暂无提取记录。"/></details></>}
        {section==="flow"&&<Funding key={productId} facts={facts} params={params} change={fields=>change({productId,...fields})} select={selectFact} chosen={selection?.id||""}/>}
        {(section==="asset"||section==="valuation")&&<><div className="aa-tools"><h3>{section==="asset"?"处置经过":"各期估值"}</h3><label>截至 <input type="date" value={params.get("assetDate")||""} onChange={e=>change({assetDate:e.target.value,factId:""})}/></label></div>
          <AssetTable records={records} day={params.get("assetDate")||""} select={selectFact} selected={selection?.id||""}/></>}
      </div>
      {publicPick&&section==="investigation"?<aside className="aa-inspector"><div className="aa-kicker">公开线索 · 角色待核</div><h3>{publicPick.name}</h3><p>{publicPick.reason}</p>
        <article className="aa-public-source"><h4>{publicPick.source.title}</h4><small>{[publicPick.source.publisher,publicPick.source.publishedAt,publicPick.source.page?"第 "+publicPick.source.page+" 页":""].filter(Boolean).join(" · ")}</small><blockquote>{publicPick.source.quote}</blockquote>{safePublic(publicPick.source.url)&&<a href={sourcePage(publicPick.source)} target="_blank" rel="noopener noreferrer">打开披露原文</a>}</article></aside>
      :selection?<Finding key={selection.id} fact={selection} productId={selection.productId} data={data} project={projectId} href={href} save={save} busy={busy}/>:
        product&&!portfolio?<aside className="aa-inspector"><div className="aa-kicker">产品识别依据</div><h3>{product.name}</h3><Sources items={product.sources} href={href}/></aside>:<aside className="aa-inspector"><h3>原件依据</h3><p>选择一条资产记录可核对出处。</p></aside>}
      </div>}</>}
      <details className="aa-files"><summary>资料处理记录 · {data.files.length} 份{issues.length?" · "+issues.length+" 份需处理":""}{data.unassigned?" · "+data.unassigned+" 条待归属":""}</summary>
        {!data.files.length&&<p>尚无资料。</p>}{data.files.map(f=><article key={f.fileId}><div><strong>{f.path||f.name}</strong><small>{fileStates[f.status]||f.status}{f.error?" · "+f.error:""}</small>{f.warnings?.map((w,i)=><small key={i}>{w}</small>)}</div>
          {data.canManageResearch&&<ModelGrant key={f.fileId+f.etag} file={f} grant={data.modelFiles?.[f.fileId]} save={save} busy={busy}/>}</article>)}
        {data.unassigned>0&&<details><summary>核对未归属的材料</summary>
          {data.facts.filter(f=>!f.productId).map(f=><article key={f.id}><div><strong>{f.label}</strong><small>{f.ownership||"产品身份或归属待核"}</small><Sources items={f.sources} href={href}/>
            {f.ownership!=="公司固有"&&data.canEdit&&<form className="aa-form" onSubmit={e=>{e.preventDefault();const fields=new FormData(e.currentTarget);void save({action:"assign-product",factId:f.id,productId:fields.get("productId"),reason:fields.get("reason")});}}>
              <label>产品归属<select required name="productId" defaultValue=""><option value="" disabled>选取已识别产品</option>{data.products.filter(p=>!p.ambiguous).map(p=><option key={p.id} value={p.id}>{[p.name,p.issuer,p.term,p.code].filter(Boolean).join(" · ")}</option>)}</select></label>
              <label>归属依据<input name="reason" maxLength={500} required placeholder="支持此归属的条款或凭证"/></label><button disabled={busy||!data.products.some(p=>!p.ambiguous)} className="pw-button">确认归属</button></form>}
          </div></article>)}</details>}</details>
    </>}
  </section>;
}

function AssetTable({records,day,select,selected}:{records:Fact[];day:string;select:(id:string)=>void;selected:string}){
  const filtered=records.filter(f=>!day||(f.date&&f.date<=day)).sort((a,b)=>b.date.localeCompare(a.date));
  if(!filtered.length)return <p className="aa-empty">当前范围尚无对应的资产依据。</p>;
  return <div className="aa-asset-table"><table><thead><tr><th>资产 / 日期</th><th>金额口径</th><th>材料金额</th><th>核验</th></tr></thead><tbody>
    {filtered.map(f=><tr key={f.id} aria-selected={f.id===selected}><td><button className="pw-link" onClick={()=>select(f.id)}>{f.subject||f.target||"标的待核"}</button><small>{f.date||"日期待核"}</small></td>
      <td>{f.label}<small>{f.ownership||"权属待核"}</small></td><td>{f.amount?money(f.amount)+" "+f.currency:"待核"}</td><td>{states[f.status]}</td></tr>)}</tbody></table></div>;
}

function ModelGrant({file,grant,save,busy}:{file:Snapshot["files"][number];grant?:{enabled:boolean;state:string;model:string;revision?:number;error?:string};save:Save;busy:boolean}){
  const [open,setOpen]=useState(false);
  return <div><button className="pw-link" type="button" onClick={()=>setOpen(v=>!v)} aria-expanded={open}>{grant?.enabled?"模型提取已授权":"模型提取授权"}</button>
    {open&&<div className="aa-model"><p>{grant?.error&&"最近处理："+grant.error+" "}{grant?.enabled?"本版已获准使用模型提取。":"授权后，本版文件的可提取文字可发送至配置的模型，用于提取资产调查记录。"}{grant?.model?" 模型："+grant.model:" 尚未配置可用模型。"}</p>
      <button className="pw-button" disabled={busy||!grant?.model} onClick={()=>void save({action:grant?.enabled?"revoke-model":"authorize-model",fileId:file.fileId,etag:file.etag,model:grant?.model,revision:grant?.revision||0}).then(ok=>{if(ok)setOpen(false)})}>{grant?.enabled?"停用本版模型提取":"允许模型提取本版"}</button></div>}</div>;
}
