"use client";

import {useEffect,useRef,useState} from "react";
import type {FormEvent,ReactNode} from "react";
import {ChevronRight,ExternalLink,FileText,Search} from "lucide-react";
import AssetSankey from "./asset-sankey";
import ReconciliationDesk from "./reconciliation-desk";
import {RelationDiagram} from "./investigation-desk";
import {cashKinds,cashPaths,inventoryGroups,inventoryKey,money,previousValuation,scaledAmount,sourceHref,states} from "./asset-agent-model";
import type {AssetSection,Fact,Product,PublicHit,Research,DeskSnapshot as Snapshot,Source} from "./asset-agent-model";
import "./asset-agent.css";
export {isAssetSection} from "./asset-agent-model";

type Request=<T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>;
type Change=(fields:Record<string,string>)=>void;
type Save=(fields:Record<string,unknown>)=>Promise<boolean>;
type Props={projectId:string;actorId:string;section:AssetSection;request:Request;onPosted?:()=>void};
const sections:Record<AssetSection,string>={investigation:"投向关系",asset:"资产处置",valuation:"估值依据",flow:"资金路径"};
const cashLabels:Record<string,string>={income:"实收",expense:"实付",internal:"内部调拨"};
const errorMessage=(err:unknown)=>err instanceof Error?err.message:"请求未完成，请重试。";

function Sources({items,href}:{items:Source[];href:(s:Source)=>string}){
  return <div className="aa-sources">{items.map(s=><article key={JSON.stringify([s.fileId,s.etag,s.location,s.quote])}>
    <a href={href(s)} title={s.path||s.name}><FileText size={15}/><span>{s.name}</span></a><small>{s.location||"文件"} · 当前引用版本</small>
    {s.quote&&<blockquote>{s.quote}</blockquote>}</article>)}</div>;
}

function Finding({fact,productId,data,project,href,save,busy}:{fact:Fact;productId:string;data:Snapshot;project:string;href:(s:Source)=>string;save:Save;busy:boolean}){
  const [showTask,setTask]=useState(false);
  const canPost=data.canPostCash&&["income","expense"].includes(fact.kind)&&fact.currency==="CNY"&&fact.reference&&fact.productId&&["candidate","confirmed"].includes(fact.status)&&!fact.officialEntryId;
  const taskId=data.gapTasks?.[fact.id];
  const needsProduct=!fact.productId&&fact.ownership!=="公司固有";
  function assign(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const form=new FormData(e.currentTarget);
    void save({action:"task",factId:fact.id,productId,assigneeId:form.get("assigneeId"),dueDate:form.get("dueDate"),title:form.get("title")}).then(ok=>{if(ok)setTask(false)});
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
    {needsProduct&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"projects",project,review:"attribution",reviewFact:fact.id})+"#ledger-review"}>查看待确认的产品归属</a>}
    {fact.officialEntryId&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({project,view:"flow",flowBook:"entries",entry:fact.officialEntryId})}>查看正式收付记录</a>}
    {canPost&&<details className="aa-ruler"><summary>核对并登记项目收付</summary><p>按{data.products.find(p=>p.id===productId)?.name}的账户口径，将 {money(fact.amount)} 元记入项目台账，保留原件依据。</p>
      <button className="pw-button main" disabled={busy} onClick={()=>void save({action:"post-cash",factId:fact.id,productId,expectedStatus:fact.status})}>确认登记{cashLabels[fact.kind]}</button></details>}
    {data.canEdit&&!fact.officialEntryId&&!fact.ledgerTransactionId&&<div className="aa-actions">
      {fact.status==="candidate"&&!canPost&&!needsProduct&&<button className="pw-button" disabled={busy} onClick={()=>void save({action:"review",factId:fact.id,productId,expectedStatus:fact.status,decision:"confirmed"})}>确认此项</button>}
      {fact.status!=="rejected"&&<button className="pw-link" disabled={busy} onClick={()=>void save({action:"review",factId:fact.id,productId,expectedStatus:fact.status,decision:"rejected"})}>排除</button>}
      {(fact.status==="confirmed"||fact.status==="rejected")&&<button className="pw-link" disabled={busy} onClick={()=>void save({action:"review",factId:fact.id,productId,expectedStatus:fact.status,decision:"pending"})}>退回待核</button>}
    </div>}
    {fact.status==="conflict"&&<p>材料记载不一致，请对照各份出处。</p>}
    {taskId?<a href={"/workbench/?"+new URLSearchParams({project,view:"followup",task:taskId})}>查看项目待办</a>
      :data.canEdit&&["gap","disposal","valuation"].includes(fact.kind)&&fact.status!=="rejected"&&<button className="pw-button" onClick={()=>setTask(v=>!v)}>{showTask?"收起派工":fact.kind==="gap"?"建补证待办":"建办理待办"}</button>}
    {showTask&&!taskId&&<form className="aa-form" onSubmit={assign}><label>待办名称<input name="title" required maxLength={200} defaultValue={fact.kind==="gap"?fact.label:[fact.subject||fact.target,fact.label+"核对"].filter(Boolean).join(" · ")}/></label><label>经办人<select name="assigneeId" required defaultValue=""><option value="" disabled>请选择</option>{data.assignees.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label><label>办理期限<input name="dueDate" type="date" required/></label><button className="pw-button main" disabled={busy}>建立待办</button></form>}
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
  const [limit,setLimit]=useState(12);
  const setFocus=(id:string)=>{setLimit(12);change({graphFocus:id,graphPage:"",factId:"",productId:product.id});};
  const all=facts.filter(f=>f.status!=="rejected"&&["relation","contract","income","expense","internal","disposal"].includes(f.kind))
    .map(f=>({id:f.id,label:f.label,subject:f.subject||(f.kind==="contract"?product.name:""),target:f.target,status:f.status}))
    .filter(f=>f.subject&&f.target&&f.subject!==f.target);
  const combined=[...all,...external.map(e=>({id:e.id,subject:product.name,target:e.name,label:"披露中提及",status:"candidate"}))];
  const nodes=Array.from(new Set(combined.flatMap(f=>[f.subject,f.target])));
  const centre=focus||product.name;
  const adjacent=combined.filter(f=>f.subject===centre||f.target===centre);
  const neighbor=(f:typeof adjacent[number])=>f.subject===centre?f.target:f.subject;
  const neighbors=[...new Set(adjacent.map(neighbor))];
  const visible=new Set(neighbors.slice(0,limit));
  const grouped=new Map<string,typeof adjacent>();
  for(const f of adjacent){
    if(!visible.has(neighbor(f)))continue;
    const key=JSON.stringify([f.subject,f.target,f.label,f.status]);
    const group=grouped.get(key);
    if(group)group.push(f);else grouped.set(key,[f]);
  }
  const groups=[...grouped.values()],batch=groups.map(group=>group[0]);
  const picked=groups.find(group=>group.some(f=>f.id===selected));
  const names=Array.from(new Set(batch.flatMap(f=>[f.subject,f.target])));
  return <><div className="aa-tools"><h3>投资关系</h3><label>展开主体 <select value={centre} onChange={e=>setFocus(e.target.value===product.name?"":e.target.value)}>
    {Array.from(new Set([product.name,centre,...nodes])).map(name=><option key={name}>{name}</option>)}</select></label></div>
    {batch.length?<RelationDiagram edges={batch.map(f=>({id:f.id,kind:f.label,leftId:f.subject,rightId:f.target,state:states[f.status],stale:false}))}
      root={centre} entities={names.map(name=>({id:name,name,kind:name===product.name?"产品":"主体 / 账户"}))}
      selected={picked?.[0].id||""} pick={select} expand={setFocus}/>:<p className="aa-empty">{nodes.length?"尚无连接此主体的可引用证据。可选择材料中出现的其他主体。":"暂无有来源的投向关系。"}</p>}
    {neighbors.length>limit&&<button className="pw-link" onClick={()=>setLimit(n=>n+12)}>展开更多相邻主体（已显示 {limit} / {neighbors.length}）</button>}
    {picked&&picked.length>1&&<div className="aa-list"><h4>同一关系的材料记录 · {picked.length}</h4>{picked.map(e=>{const f=facts.find(v=>v.id===e.id);return <button key={e.id} aria-pressed={selected===e.id} onClick={()=>select(e.id)}>{[f?.date,f?.reference,f?.sources[0]?.name||e.label].filter(Boolean).join(" · ")}</button>})}</div>}</>;
}

function Funding({facts,params,change,select,chosen,projectId,actorId,product}:{facts:Fact[];params:URLSearchParams;change:Change;select:(id:string)=>void;chosen:string;projectId:string;actorId:string;product:Product}){
  const cash=facts.filter(f=>cashKinds.includes(f.kind));
  const currencies=Array.from(new Set(cash.map(f=>f.currency).filter(Boolean)));
  const preferred=params.get("flowCurrency")||"CNY",currency=currencies.includes(preferred)?preferred:currencies[0]||"CNY";
  const start=params.get("flowStart")||"",end=params.get("flowEnd")||"";
  const {groups,scale}=cashPaths(cash,currency,start,end);
  const route=groups.find(g=>g.edge.id===params.get("cashRoute"));
  const inScope=cash.filter(f=>f.currency===currency&&(!start||f.date&&f.date>=start)&&(!end||f.date&&f.date<=end));
  const queue=inScope.filter(f=>["candidate","conflict"].includes(f.status));
  const verified=groups.flatMap(g=>g.rows);
  const defaultTab=params.get("cashRoute")?"graph":params.get("flowList")==="queue"||(!verified.length&&queue.length)?"review":"ledger";
  const active=params.get("flowTab")||defaultTab;
  const views=[["ledger","交易明细"],["review","凭证核对"],["graph","资金流向"],["period","账户对账"]];
  function choose(id:string){change({flowTab:"graph",cashRoute:id,factId:""});}
  return <><nav className="aa-tabs" aria-label="资金视图">{views.map(([key,title])=><button key={key} aria-pressed={key===active} onClick={()=>change({flowTab:key,factId:"",cashRoute:"",flowList:""})}>{title}{key==="review"&&queue.length>0?" · "+queue.length:""}</button>)}</nav>
    {active==="period"?<ReconciliationDesk projectId={projectId} actorId={actorId} editable={false} periodFor={product.name}/>:<>
    <div className="aa-tools"><h3>{active==="graph"?"已核资金流向":active==="review"?"待核凭证":"已核交易"}</h3><div className="aa-inline"><label>币种 <select value={currency} onChange={e=>change({flowCurrency:e.target.value,cashRoute:"",factId:""})}>{(currencies.length?currencies:[currency]).map(c=><option key={c}>{c}</option>)}</select></label>
    <details><summary>期间</summary><label>从 <input type="date" value={start} max={end||undefined} onChange={e=>change({flowStart:e.target.value,cashRoute:"",factId:""})}/></label><label>至 <input type="date" min={start||undefined} value={end} onChange={e=>change({flowEnd:e.target.value,cashRoute:"",factId:""})}/></label></details></div></div>
    {active==="graph"?<>{groups.length?<><AssetSankey edges={groups.map(g=>g.edge)} selected={route?.edge.id||""} minorDigits={scale} onChoose={edge=>choose(edge.id)}/>
      <div className="aa-list">{groups.map(g=><button type="button" aria-pressed={g===route} key={g.edge.id} onClick={()=>choose(g.edge.id)}><span>{g.edge.from.label} → {g.edge.to.label}<small>{cashLabels[g.rows[0].kind]} · {g.rows.length} 笔</small></span><strong>{scaledAmount(g.edge.amount,scale)} {currency}</strong></button>)}</div>
      {route&&<><h3>构成这条流向的交易</h3><FactList facts={route.rows} chosen={chosen} select={select} empty="没有匹配记录。"/></>}</>:<div className="aw-flow-empty"><strong>尚无已核资金流向</strong>{queue.length>0&&<button className="pw-link" onClick={()=>change({flowTab:"review"})}>核对 {queue.length} 项凭证</button>}</div>}</>:
    <FactList facts={active==="review"?queue:verified} chosen={chosen} select={select} empty={active==="review"?"当前范围没有待核凭证。":"当前范围尚无已核交易。"}/>}</>}
  </>;
}

export function FundingBooks({product,bank,entries,entryGraph,entryReview,registered,pending}:{product:ReactNode;bank:ReactNode;entries:ReactNode;entryGraph:ReactNode;entryReview:ReactNode;registered:number;pending:number}){
  const read=()=>{const q=new URLSearchParams(window.location.search);return q.get("transactionId")||q.get("topicId")?"bank":q.get("flowBook")||(q.get("productId")?"product":"entries");};
  const initial=()=>{const view=new URLSearchParams(window.location.search).get("flowTab");return view==="graph"||view==="review"||view==="ledger"?view:!registered&&pending?"review":"ledger";};
  const [entryTab,setEntryTab]=useState(()=>typeof window==="undefined"?"ledger":initial());
  const [book,setBook]=useState(()=>typeof window==="undefined"?"product":read());
  useEffect(()=>{const update=()=>{setBook(read());setEntryTab(initial());};window.addEventListener("popstate",update);return ()=>window.removeEventListener("popstate",update);},[]);
  function choose(value:string){
    const url=new URL(window.location.href);
    for(const key of ["transactionId","topicId","factId","cashRoute","flowList","flowTab"])url.searchParams.delete(key);
    url.searchParams.set("flowBook",value); history.replaceState(history.state,"",url); setBook(value);setEntryTab(!registered&&pending?"review":"ledger");
  }
  return <div className="pw-stack"><div className="aa-book"><label>查阅范围 <select value={book} onChange={e=>choose(e.target.value)}>
    <option value="entries">项目台账登记</option><option value="product">按信托产品查阅</option><option value="bank">银行凭证登记</option>
  </select></label></div>{book==="entries"?<><nav className="aa-tabs" aria-label="项目收付视图">
    {[["ledger","交易明细"],["review","待核线索"],["graph","资金流向"]].map(([key,label])=><button aria-pressed={entryTab===key} key={key} onClick={()=>{
      const url=new URL(window.location.href);url.searchParams.set("flowTab",key);history.replaceState(history.state,"",url);setEntryTab(key);
    }}>{label}{key==="review"&&pending?" · "+pending:""}</button>)}</nav>
    {entryTab==="graph"?entryGraph:entryTab==="review"?entryReview:entries}</>:book==="bank"?bank:product}</div>;
}

export default function AssetAgentDesk({projectId,actorId,section,request,onPosted}:Props){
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
        const q=new URLSearchParams({projectId,expectedActorId:actorId,view:"desk"});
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
      if(alive.current){setNotice(fields.action==="post-cash"?"已登记至项目台账。":"操作已保存。");setRefresh(n=>n+1);if(fields.action==="post-cash")onPosted?.();}
      return true;
    }catch(err){if(alive.current){setNotice(errorMessage(err));setRefresh(n=>n+1);}return false;}
    finally{writing.current=false;if(alive.current)setBusy(false);}
  };
  const productId=params.get("productId")||data?.products[0]?.id||"";
  const product=data?.products.find(p=>p.id===productId);
  const showProducts=listPreference??false;
  const inventory=section==="asset"||section==="valuation";
  const assetRows=inventory?(data?.facts||[]).filter(f=>section==="asset"?f.kind==="disposal":
    f.kind==="valuation"||f.kind==="disposal"&&["起拍价","挂牌价","成交价"].includes(f.label)):[];
  const requested=params.get("assetScope");
  const scope=requested||(params.has("productId")?"product":"all");
  const showDesk=product||inventory;
  const tab=params.get("assetTab")==="public"&&section==="investigation"?"public":"local";
  const facts=data?.facts.filter(f=>f.productId===productId)||[];
  const records=inventory?assetRows.filter(f=>f.status!=="rejected"&&(scope==="all"||(scope==="company"?f.ownership==="公司固有":scope==="unknown"?(!f.productId&&f.ownership!=="公司固有"):f.productId===productId&&f.ownership!=="公司固有"))):facts;
  const assetDate=params.get("assetDate")||"";
  const visibleRecords=inventory?records.filter(f=>!assetDate||f.date&&f.date<=assetDate).sort((a,b)=>b.date.localeCompare(a.date)):records;
  const selection=visibleRecords.find(f=>f.id===params.get("factId"));
  function selectFact(id:string){change(inventory?{assetScope:scope,factId:id}:{productId,factId:id});}
  function href(src:Source){
    const context=new URLSearchParams(params);if(!inventory)context.set("productId",productId);
    return sourceHref(projectId,section,src,context);
  }
  function openProduct(id:string){
    change({productId:id,factId:"",assetScope:inventory?"product":"",graphFocus:"",graphPage:"",cashRoute:"",flowList:"",flowCurrency:"",assetTab:"",flowStart:"",flowEnd:""});
    setShowProducts(false);setSearch("");
  }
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
      <div className="aa-top"><div>{section==="investigation"&&<span className="aa-kicker">产品调查 Agent</span>}<h2>{inventory?(section==="asset"?"处置标的":"资产估值明细"):product?.name||"项目产品"}</h2>
        {section==="investigation"&&product&&<p className="aa-agent-status">{new Set(product.sources.map(s=>s.fileId)).size} 份识别依据 · {gaps.length} 项补证 · {research?.enabled?(research.results?.sources?.length||0)+" 份公开披露":"公开检索未授权"}</p>}</div>
        {!inventory&&!!data.products.length&&<button type="button" className="pw-button" aria-expanded={showProducts} onClick={()=>setShowProducts(!showProducts)}>产品清单 · {data.products.length}</button>}</div>
      {section==="investigation"&&product&&product.sources.length>0&&<details key={product.id} className="aa-name-sources">
        <summary>产品名称出处 · {new Set(product.sources.map(s=>s.fileId)).size} 份原件</summary>
        <Sources items={product.sources} href={href}/>
      </details>}
      {showProducts&&data.products.length>0&&<div className="aa-products"><label><Search size={15}/><input aria-label="查找信托产品" type="search" placeholder="查找信托产品" value={search} onChange={e=>setSearch(e.target.value)}/></label>
        <div className="aa-list">{data.products.filter(p=>p.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())).map(p=><button type="button" aria-pressed={productId===p.id} key={p.id} onClick={()=>openProduct(p.id)}><span>{p.name}<small>{new Set(p.sources.map(s=>s.fileId)).size} 份来源{gapCounts.has(p.id)?" · "+gapCounts.get(p.id)+" 项补证":""}{[p.issuer,p.term,p.code,p.ambiguous?"身份待核":""].filter(Boolean).map(v=><span key={v}> · {v}</span>)}</small></span><ChevronRight size={15}/></button>)}</div>
        {!data.products.some(p=>p.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))&&<p>没有匹配的产品。</p>}</div>}
      {inventory&&<div className="aa-tabs" aria-label="财产归属">{[["all","全部标的"],["product","信托产品项下"],["company","公司固有"],["unknown","归属待核"]].map(([key,label])=><button type="button" disabled={key==="product"&&!product} aria-pressed={key===scope} key={key} onClick={()=>change({assetScope:key,factId:""})}>{label}</button>)}</div>}
      {inventory&&scope==="product"&&product&&<label className="aa-filter">信托产品 <select value={product.id} onChange={e=>openProduct(e.target.value)}>{data.products.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select></label>}
      {!showDesk&&<div className="aa-empty"><h3>{data.products.length?"所选产品已不可用":"尚未发现信托产品"}</h3><p>{data.products.length?"请从产品清单重新选择。":"可在项目资料中上传含产品全称的合同、协议或披露材料。"}</p><a href={"/workbench/?"+new URLSearchParams({project:projectId,view:"project-files"})}>打开项目资料</a></div>}
      {showDesk&&<>{section==="investigation"&&<nav className="aa-tabs" aria-label="产品资料视角">
        <button aria-pressed={tab==="local"} onClick={()=>change({assetTab:""})}>{sections[section]}</button>
        {section==="investigation"&&<button aria-pressed={tab==="public"} onClick={()=>change({assetTab:"public",productId})}>公开披露{data.publicResearch?.[productId]?.results?.sources?.length?" · "+data.publicResearch[productId].results?.sources?.length:""}</button>}
        {section==="investigation"&&<a className="aa-flow-link" href={"/workbench/?"+new URLSearchParams({project:projectId,view:"flow",productId})}>查看资金穿透 <ChevronRight size={14}/></a>}
      </nav>}
      {tab==="public"&&product?<ResearchPane key={productId} product={product} research={data.publicResearch?.[productId]} canManage={data.canManageResearch} save={save} busy={busy}/>:
      <div className={"aa-layout"+(selection||publicPick?"":" aa-full")}><div className="aa-main">
        {section==="investigation"&&product&&<>
          <Relations key={productId} product={product} facts={facts} external={publicEdges} params={params} change={change} selected={selection?.id||publicPick?.id||""} select={selectFact}/>
          {gaps.length>0&&<div className="aa-gaps"><h3>待补材料</h3>{gaps.map(f=><button type="button" aria-pressed={selection?.id===f.id} key={f.id} onClick={()=>selectFact(f.id)}>{f.sources[0]?.quote||f.label} <ChevronRight size={14}/></button>)}</div>}
          <details className="aa-ruler"><summary>全部资料记录 · {facts.length}</summary><FactList facts={facts} chosen={selection?.id||""} select={selectFact} empty="暂无提取记录。"/></details></>}
        {section==="flow"&&product&&<Funding projectId={projectId} actorId={actorId} product={product} key={productId} facts={facts} params={params} change={fields=>change({productId,...fields})} select={selectFact} chosen={selection?.id||""}/>}
        {(section==="asset"||section==="valuation")&&<><div className="aa-tools"><h3>{section==="asset"?"处置进度":"估值依据"}</h3><label>截至 <input type="date" value={params.get("assetDate")||""} onChange={e=>change({assetDate:e.target.value,factId:""})}/></label></div>
          <AssetTable section={section} records={visibleRecords} data={data} select={selectFact} selected={selection} href={href}/></>}
      </div>
      {publicPick&&section==="investigation"?<aside className="aa-inspector"><div className="aa-kicker">公开线索 · 角色待核</div><h3>{publicPick.name}</h3><p>{publicPick.reason}</p>
        <article className="aa-public-source"><h4>{publicPick.source.title}</h4><small>{[publicPick.source.publisher,publicPick.source.publishedAt,publicPick.source.page?"第 "+publicPick.source.page+" 页":""].filter(Boolean).join(" · ")}</small><blockquote>{publicPick.source.quote}</blockquote>{safePublic(publicPick.source.url)&&<a href={sourcePage(publicPick.source)} target="_blank" rel="noopener noreferrer">打开披露原文</a>}</article></aside>
      :selection?<Finding key={selection.id} fact={selection} productId={selection.productId} data={data} project={projectId} href={href} save={save} busy={busy}/>:null}
      </div>}</>}
    </>}
  </section>;
}

function AssetTable({records,section,data,select,selected,href}:{records:Fact[];section:"asset"|"valuation";data:Snapshot;select:(id:string)=>void;selected?:Fact;href:(s:Source)=>string}){
  if(!records.length)return <p className="aa-empty">当前范围尚无对应的资产依据。</p>;
  const valuations=section==="valuation";
  const names=new Map(data.products.map(p=>[p.id,p.name]));
  const units=inventoryGroups(records);
  const comparison=valuations&&selected?previousValuation(selected,records):null;
  function priceCell(rows:Fact[],labels:string[]){
    const matching=rows.filter(f=>labels.includes(f.label));
    if(!matching.length)return <td className="aa-unlisted" key={labels[0]}>未载明</td>;
    const shown=matching.slice(0,2);
    return <td className="aa-number" key={labels[0]}>{shown.map(f=><button key={f.id} className="pw-link aa-price" onClick={()=>select(f.id)}>
      {f.amount?money(f.amount)+" "+f.currency:"未列金额"}<small>{[labels.length>1?f.label:"",f.date||"日期待核",states[f.status]].filter(Boolean).join(" · ")}</small></button>)}
      {matching.length>2&&<button className="pw-link" onClick={()=>select(matching[0].id)}>共 {matching.length} 项</button>}</td>;
  }
  return <><div className="aa-asset-table"><table><thead><tr><th>标的 / 归属</th>{valuations?<><th>账面价值</th><th>评估值</th><th>挂牌 / 起拍价</th><th>成交价</th></>:<><th>最近处置记录</th><th>下一项办理</th><th>经办 / 期限</th></>}</tr></thead><tbody>
    {units.map(group=>{
      const f=group[0],task=group.map(row=>data.linkedTasks?.[row.id]).filter(t=>t&&t.state!=="done").sort((a,b)=>a!.dueDate.localeCompare(b!.dueDate))[0];
      return <tr key={inventoryKey(f)} aria-selected={selected&&inventoryKey(selected)===inventoryKey(f)}><td><button className="pw-link" onClick={()=>select(f.id)}>{f.subject||f.target||"标的待核"}</button><small>{names.get(f.productId)||f.ownership||"归属待核"}</small></td>
       {valuations?[["账面价值"],["评估值"],["起拍价","挂牌价"],["成交价"]].map(labels=>priceCell(group,labels)):
       <><td>{f.label}<small>{[f.date,states[f.status]].filter(Boolean).join(" · ")}</small></td><td>{task?.title||"尚未登记"}</td><td>{task?(data.assignees.find(a=>a.id===task.assigneeId)?.name||"经办人待核"):"—"}<small>{task?.dueDate}</small></td></>}</tr>;
    })}</tbody></table></div>
    {selected&&comparison&&<ValuationComparison key={[selected.id,selected.amount,comparison.previous.id,comparison.previous.amount,selected.sources[0].etag,comparison.previous.sources[0].etag].join("|")} current={selected} previous={comparison.previous} change={comparison.change} href={href}/>}
    {selected&&<section className="aa-ruler"><h3>{valuations?"历次估值与口径":"处置经过"}</h3><FactList facts={records.filter(f=>inventoryKey(f)===inventoryKey(selected))} chosen={selected.id} select={select} empty="暂无记录。"/></section>}</>;
}

function ValuationComparison({current,previous,change,href}:{current:Fact;previous:Fact;change:string;href:(s:Source)=>string}){
  const [confirmed,setConfirmed]=useState(false);
  return <section className="aa-period-compare"><h3>两期{current.label}对照</h3>
    <div className="aa-period-pair">{[previous,current].map(f=><div key={f.id}><time>{f.date}</time><strong>{money(f.amount)} {f.currency}</strong>
      <a href={href(f.sources[0])} target="_blank" rel="noopener noreferrer">{f.sources[0].name} · {f.sources[0].location||"查看原件"}</a></div>)}</div>
    <label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> 已核对两期原件，标的范围及计价口径一致</label>
    {confirmed&&<p role="status">本期较上期{change}</p>}
  </section>;
}
