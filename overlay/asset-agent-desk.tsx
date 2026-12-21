"use client";

import {useEffect,useRef,useState} from "react";
import type {FormEvent,ReactNode} from "react";
import {ChevronRight,ExternalLink,FileText,Search} from "lucide-react";
import FlowView from "./asset-flow-view";
import CashTrace from "./asset-flow-trace";
import {DispositionView} from "./asset-disposition-view";
import AssetValuationView from "./asset-valuation-view";
import ReconciliationDesk from "./reconciliation-desk";
import {RelationDiagram} from "./investigation-desk";
import RelationNetwork from "./asset-relation-network";
import InvestmentView from "./asset-investment-view";
import {materialGraph} from "./asset-relation-model";
import type {PublicEdge} from "./asset-relation-model";
import {cashKinds,factLabel,money,sourceHref,states} from "./asset-agent-model";
import type {AssetSection,Fact,Product,PublicHit,Research,DeskSnapshot as Snapshot,Source} from "./asset-agent-model";
import "./asset-agent.css";
export {isAssetSection} from "./asset-agent-model";

type Request=<T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>;
type Change=(fields:Record<string,string>)=>void;
type Save=(fields:Record<string,unknown>)=>Promise<boolean>;
type Props={projectId:string;actorId:string;section:AssetSection;request:Request;onPosted?:()=>void};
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
  const contractSource=data.canEdit&&fact.status!=="rejected"&&((fact.kind==="contract"&&fact.label==="合同拟投")||(fact.kind==="relation"&&fact.label==="约定投向"))
    ?fact.sources.find(s=>s.fileId&&s.etag):undefined;
  function assign(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const form=new FormData(e.currentTarget);
    void save({action:"task",factId:fact.id,productId,assigneeId:form.get("assigneeId"),dueDate:form.get("dueDate"),title:form.get("title")}).then(ok=>{if(ok)setTask(false)});
  }
  return <aside className="aa-inspector" aria-label="当前记录与依据">
    <div className="aa-kicker"><span>当前记录</span><span className={"aa-state "+fact.status}>{states[fact.status]||"待核"}</span></div>
    <h3>{factLabel(fact)}</h3>
    {(fact.subject||fact.target)&&<p>{[fact.subject,fact.target].filter(Boolean).join(" → ")}</p>}
    {fact.amount&&<strong className="aa-value">{money(fact.amount)} {fact.currency}</strong>}
    {(fact.date||fact.reference)&&<small>{[fact.date,fact.reference].filter(Boolean).join(" · ")}</small>}
    <Sources items={fact.sources} href={href}/>
    {contractSource&&<a className="pw-button" href={"/workbench/?"+new URLSearchParams({view:"investigation",project,register:"1",
      registerFact:fact.id,registerFile:contractSource.fileId,registerVersion:contractSource.etag,registerLocation:contractSource.location||""})+"#relation-register"}>依据此材料登记合同投向</a>}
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
    {showTask&&!taskId&&<form className="aa-form" onSubmit={assign}><label>待办名称<input name="title" required maxLength={200} defaultValue={fact.kind==="gap"?fact.label:[fact.subject||fact.target,factLabel(fact)+"核对"].filter(Boolean).join(" · ")}/></label><label>经办人<select name="assigneeId" required defaultValue=""><option value="" disabled>请选择</option>{data.assignees.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label><label>办理期限<input name="dueDate" type="date" required/></label><button className="pw-button main" disabled={busy}>建立待办</button></form>}
  </aside>;
}

const safePublic=(url:string)=>/^https:\/\//i.test(url);
function sourcePage(s:PublicHit,page=s.page){const url=new URL(s.url);if(page)url.hash="page="+page;return url.href;}
function ResearchPane({product,project,canEdit,research,canManage,save,busy}:{product:Product;project:string;canEdit:boolean;research?:Research;canManage:boolean;save:Save;busy:boolean}){
  const [settings,setSettings]=useState(false);
  const query=product.name;
  const [terms,setTerms]=useState<string[]>((research?.terms||[]).filter(t=>t!==product.name));
  const status:Record<string,string>={queued:"等待检索",pending:"等待检索",running:"正在检索",processing:"正在检索",ready:"已检索",done:"已检索",completed:"已检索",success:"已检索",error:"检索未完成",failed:"检索未完成",empty:"未检索到披露",disabled:"未开放检索",off:"未开放检索",retry:"等待重试",partial:"部分来源待补",complete:"检索完成",stale:"来源已换版"};
  const result=research?.results;
  const paused=research?.state==="paused";
  const hits=result?.sources||[];
  const next=result?.nextTerms||[];
  async function authorize(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(await save({action:"authorize-public",productId:product.id,revision:research?.revision||0,query:query.trim(),terms}))setSettings(false);
  }
  return <div className="aa-research">
    <div className="aa-tools"><div><strong>{research?.enabled?(paused?"跟踪已暂停":status[research.state]||"已授权公开检索"):"未开放公开检索"}</strong>
      {research?.checkedAt&&<small>最近检索 {String(research.checkedAt).slice(0,16).replace("T"," ")}</small>}</div>
      <div className="aa-actions">{research?.enabled&&canManage&&<>
        <button className="pw-button" disabled={busy} onClick={()=>void save({action:paused?"resume-public":"pause-public",productId:product.id,revision:research.revision})}>{paused?"恢复跟踪":"暂停跟踪"}</button>
        {!paused&&<button className="pw-button" disabled={busy} onClick={()=>void save({action:"refresh-public",productId:product.id,revision:research?.revision||0})}>重新检索</button>}
      </>}
      {canManage&&<button className="pw-button" onClick={()=>setSettings(v=>!v)}>{settings?"收起":research?.enabled?"检索设置":"设置公开检索"}</button>}</div></div>
    {research?.enabled&&<p>获准检索词　{Array.from(new Set([research.query,...(research.terms||[])].filter(Boolean))).join("、")}</p>}
    {paused&&<p>保留已有公告和检索记录。恢复后将按原授权范围继续检索。</p>}
    {settings&&canManage&&<form className="aa-form aa-research-settings" onSubmit={authorize}>
      <label>允许对外查询的公开产品名称<input required value={query} readOnly/></label>
      {Array.from(new Set([...next.map(t=>t.name),...(research?.terms||[])])).filter(name=>name!==product.name).map(name=><label className="aa-check" key={name}><input type="checkbox" checked={terms.includes(name)} onChange={e=>setTerms(list=>e.target.checked?[...list,name]:list.filter(x=>x!==name))}/>{name}</label>)}
      <div className="aa-actions"><button className="pw-button main" disabled={busy||!query.trim()}>授权所列检索词</button>
        {research?.enabled&&<button className="pw-link" disabled={busy} type="button" onClick={()=>void save({action:"revoke-public",productId:product.id,revision:research?.revision||0}).then(ok=>{if(ok)setSettings(false)})}>停止公开检索</button>}</div></form>}
    {research?.detail&&<p role="status">{research.detail}</p>}
    {Boolean(research?.runs?.length)&&<details className="aa-ruler"><summary>最近检索记录</summary><ol>{research!.runs!.map((r,i)=><li key={r.at+i}><time>{r.at.slice(0,16).replace("T"," ")}</time> · {status[r.state]||r.state}{r.added>0&&" · 新增 "+r.added+" 条"}</li>)}</ol></details>}
    {result?.notices?.map((n,i)=><p key={i}>{n}</p>)}
    {hits.map(s=><article className="aa-public-source" key={s.id}><h4>{s.title}</h4><small>{[s.change==="new"?"本次新增":s.change==="updated"?"原文更新":"",s.publisher,s.publishedAt,s.page?"第 "+s.page+" 页":"",s.matchedTerm].filter(Boolean).join(" · ")}</small><blockquote>{s.quote}</blockquote>
      {safePublic(s.url)&&<a href={sourcePage(s)} target="_blank" rel="noopener noreferrer">查阅公告原文 <ExternalLink size={13}/></a>}
      {s.decision==="accept"&&s.taskId?<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"followup",project,task:s.taskId})}>打开核查待办</a>:
        s.decision==="dismiss"?<small>此版本已排除</small>:canEdit&&s.sha256?<div className="aa-actions">{([["accept","采纳并建立我的待办"],["dismiss","排除此版本"]] as const).map(([decision,label])=><button type="button" className="pw-link" key={decision} disabled={busy}
          onClick={()=>void save({action:"decide-public",productId:product.id,revision:research?.revision||0,sourceId:s.id,digest:s.sha256,decision})}>{label}</button>)}</div>:null}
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
    <span><strong>{factLabel(f)}</strong><small>{[f.subject,f.target].filter(Boolean).join(" → ")||f.sources[0]?.location}{f.reference&&" · "+f.reference}</small></span>
    <span className="aa-number">{f.amount&&money(f.amount)+" "+f.currency}<small>{[f.date,states[f.status]].filter(Boolean).join(" · ")}</small></span>
  </button>)}</div>{facts.length>limit&&<button className="pw-link" onClick={()=>setLimit(n=>n+20)}>再看 20 条（共 {facts.length} 条）</button>}</>;
}

function Relations({product,facts,external,selected,select,params,change}:{product:Product;facts:Fact[];external:PublicEdge[];selected:string;select:(id:string)=>void;params:URLSearchParams;change:Change}){
  const {nodes,edges}=materialGraph(product,facts,external);
  const [limit,setLimit]=useState(12);
  const focus=params.get("graphFocus")||product.id;
  const centre=nodes.has(focus)?focus:product.id;
  const adjacent=edges.filter(e=>e.leftId===centre||e.rightId===centre);
  const visible=adjacent.slice(0,limit);
  function expand(id:string){
    setLimit(12);
    const row=id===product.id?undefined:edges.find(e=>e.leftId===id||e.rightId===id);
    change({productId:product.id,graphFocus:id===product.id?"":id,factId:row?.id||""});
  }
  return <><div className="aa-tools"><h3>材料记载的关系</h3>{centre!==product.id&&<button className="pw-link" onClick={()=>expand(product.id)}>返回产品</button>}</div>
    {visible.length?<RelationDiagram edges={visible} root={centre} entities={[...nodes.values()]} selected={selected} pick={select} expand={expand}/>:<p className="aa-empty">暂无可定位原文的产品关系。</p>}
    {adjacent.length>limit&&<button className="pw-link" onClick={()=>setLimit(n=>n+12)}>查看更多关系（{visible.length} / {adjacent.length}）</button>}
    {edges.length>0&&<details className="aa-ruler"><summary>关系明细 · {edges.length}</summary><div className="aa-list">{edges.map(e=><button key={e.id} aria-pressed={selected===e.id} onClick={()=>select(e.id)}><span>{nodes.get(e.leftId)?.name} → {nodes.get(e.rightId)?.name}<small>{e.kind} · {e.state}</small></span><ChevronRight size={15}/></button>)}</div></details>}</>;
}

function Funding({facts,params,change,select,chosen,projectId,actorId,product}:{facts:Fact[];params:URLSearchParams;change:Change;select:(id:string)=>void;chosen:string;projectId:string;actorId:string;product:Product}){
  const cash=facts.filter(f=>cashKinds.includes(f.kind));
  const currencies=Array.from(new Set(cash.map(f=>f.currency).filter(Boolean)));
  const preferred=params.get("flowCurrency")||"CNY",currency=currencies.includes(preferred)?preferred:currencies[0]||"CNY";
  const start=params.get("flowStart")||"",end=params.get("flowEnd")||"";
  const inScope=cash.filter(f=>f.currency===currency&&(!start||f.date&&f.date>=start)&&(!end||f.date&&f.date<=end));
  const queue=inScope.filter(f=>["candidate","conflict"].includes(f.status));
  const defaultTab=params.get("flowList")==="queue"?"review":params.has("factId")?"ledger":"graph";
  const active=params.get("flowTab")||defaultTab;
  const views=[["ledger","交易明细"],["review","凭证核对"],["graph","资金流向"],["period","账户对账"]];
  return <><nav className="aa-tabs" aria-label="资金视图">{views.map(([key,title])=><button key={key} aria-pressed={key===active} onClick={()=>change({flowTab:key,factId:"",cashRoute:"",flowList:""})}>{title}{key==="review"&&queue.length>0?" · "+queue.length:""}</button>)}</nav>
    {active==="period"?<ReconciliationDesk projectId={projectId} actorId={actorId} editable={false} periodFor={product.name}/>:<>
    {active==="review"&&<div className="aa-tools"><h3>待核凭证</h3><div className="aa-inline"><label>币种 <select value={currency} onChange={e=>change({flowCurrency:e.target.value,cashRoute:"",factId:""})}>{(currencies.length?currencies:[currency]).map(c=><option key={c}>{c}</option>)}</select></label>
    <details><summary>期间</summary><label>从 <input type="date" value={start} max={end||undefined} onChange={e=>change({flowStart:e.target.value,cashRoute:"",factId:""})}/></label><label>至 <input type="date" min={start||undefined} value={end} onChange={e=>change({flowEnd:e.target.value,cashRoute:"",factId:""})}/></label></details></div></div>}
    {active==="graph"?<FlowView book="product" projectId={projectId} actorId={actorId} productId={product.id} onReview={()=>change({flowTab:"review"})}/>:active==="ledger"?<FlowView book="product" ledger projectId={projectId} actorId={actorId} productId={product.id} onFact={select}/>:
    <FactList facts={queue} chosen={chosen} select={select} empty={active==="review"?"当前范围没有待核凭证。":"当前范围尚无已核交易。"}/>}</>}
  </>;
}

export function FundingBooks({projectId,actorId,request,product,bank,entries,entryGraph,entryReview,pending}:{projectId:string;actorId:string;request:Request;product:ReactNode;bank:ReactNode;entries:ReactNode;entryGraph:ReactNode;entryReview:ReactNode;pending:number}){
  const books=[["trace","账户追踪"],["product","产品穿透"],["bank","银行核对"],["entries","收付登记"]];
  function read(){const q=new URLSearchParams(window.location.search);
    if(q.get("transactionId")||q.get("topicId"))return "bank";
    const book=q.get("flowBook");
    if(books.some(([k])=>k===book))return book!;
    if(q.get("productId"))return "product";
    return q.has("flowTab")||q.has("flowEdge")||q.has("flowObserver")?"entries":"trace";
  }
  const initial=()=>{const tab=new URLSearchParams(window.location.search).get("flowTab");return tab==="ledger"||tab==="review"?tab:"graph";};
  const [book,setBook]=useState(()=>typeof window==="undefined"?"trace":read());
  const [entryTab,setEntryTab]=useState(()=>typeof window==="undefined"?"graph":initial());
  useEffect(()=>{const update=()=>{setBook(read());setEntryTab(initial());};window.addEventListener("popstate",update);return ()=>window.removeEventListener("popstate",update);},[]);
  function choose(value:string){
    if(value===book)return;
    const url=new URL(window.location.href);
    for(const key of ["transactionId","topicId","factId","cashRoute","flowList","flowTab","flowEdge","flowAccount","flowOffset","flowObserver","flowCurrency","flowStart","flowEnd"])url.searchParams.delete(key);
    if(value!=="product"&&value!=="trace")url.searchParams.delete("productId");
    url.searchParams.set("flowBook",value);history.replaceState(history.state,"",url);setBook(value);setEntryTab("graph");
  }
  return <div className="pw-stack"><nav className="ct-navigation" aria-label="资金查阅范围">{books.map(([value,label])=>
    <button type="button" aria-pressed={book===value} key={value} onClick={()=>choose(value)}>{label}</button>)}</nav>
    {book==="trace"?<CashTrace key={projectId+"|"+actorId} projectId={projectId} actorId={actorId} request={request}/>:book==="entries"?<><nav className="aa-tabs" aria-label="项目收付视图">
    {[["graph","资金流向"],["ledger","交易明细"],["review","待核线索"]].map(([key,label])=><button aria-pressed={entryTab===key} key={key} onClick={()=>{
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
  const inventoryHost=useRef<HTMLElement>(null),returnFocus=useRef<HTMLElement|null>(null),focusAfterPick=useRef(false);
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
    if(Object.hasOwn(fields,"caseProduct"))window.dispatchEvent(new Event("workbench-case-product"));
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
  const caseName=params.get("caseProduct"), caseFile=params.get("caseSource");
  const candidates=caseName&&caseFile?data?.products.filter(p=>p.name===caseName&&!p.ambiguous&&p.sources.some(s=>s.fileId===caseFile)):undefined;
  const productId=candidates?(candidates.length===1?candidates[0].id:""):params.get("productId")||data?.products[0]?.id||"";
  const product=data?.products.find(p=>p.id===productId);
  const showProducts=listPreference??false;
  const inventory=section==="asset"||section==="valuation";
  const assetRows=inventory?(data?.facts||[]).filter(f=>section==="asset"?f.kind==="disposal":
    f.kind==="valuation"||f.kind==="disposal"&&["起拍价","挂牌价","成交价"].includes(f.label)):[];
  const requested=params.get("assetScope");
  const inventoryProduct=params.get("productId")||"";
  const scope=requested&&["all","product","company","unknown"].includes(requested)?requested:inventoryProduct?"product":"all";
  const requestedTab=params.get("assetTab");
  const legacyMaterialLink=!requestedTab&&["factId","productId","graphFocus","assetState"].some(key=>params.has(key));
  let tab:"local"|"network"|"public"|"distribution"="local";
  if(section==="investigation"){
    if(requestedTab==="network")tab="network";
    else if(requestedTab==="public")tab=product?"public":"local";
    else if(requestedTab!=="local"&&!legacyMaterialLink)tab="distribution";
  }
  const productContext=tab==="local"||tab==="public";
  const showDesk=product||inventory||!productContext;
  const facts=data?.facts.filter(f=>f.productId===productId)||[];
  const records=inventory?assetRows.filter(f=>{
    if(f.status==="rejected")return false;
    if(scope==="all")return true;
    if(scope==="company")return f.ownership==="公司固有";
    if(scope==="unknown")return (!f.productId||!!f.attributionBlocked)&&f.ownership!=="公司固有";
    return !!f.productId&&!f.attributionBlocked&&f.ownership!=="公司固有"&&(!inventoryProduct||f.productId===inventoryProduct);
  }):facts;
  const assetDate=params.get("assetDate")||"";
  const visibleRecords=inventory?records.filter(f=>!assetDate||f.date&&f.date<=assetDate).sort((a,b)=>b.date.localeCompare(a.date)):records;
  const selection=visibleRecords.find(f=>f.id===params.get("factId"));
  function focusInventoryDetail(){
    const panel=inventoryHost.current?.querySelector<HTMLElement>(".av-comparison, .aa-inventory-inspector");
    if(!panel)return;
    panel.tabIndex=-1;
    panel.focus({preventScroll:true});
    panel.scrollIntoView({block:"nearest"});
  }
  useEffect(()=>{
    if(selection&&focusAfterPick.current){focusAfterPick.current=false;focusInventoryDetail();}
  },[selection?.id]);
  function selectFact(id:string){
    if(inventory){
      returnFocus.current=document.activeElement instanceof HTMLElement?document.activeElement:null;
      if(selection?.id===id)focusInventoryDetail();else focusAfterPick.current=true;
    }
    change(inventory?{assetScope:scope,assetFocus:id,factId:id}:{productId,factId:id});
  }
  function href(src:Source,factId?:string){
    const context=new URLSearchParams(params);
    if(!inventory&&productContext)context.set("productId",productId);
    if(factId){context.set("factId",factId);if(inventory)context.set("assetFocus",factId);}
    return sourceHref(projectId,section,src,context);
  }
  function openProduct(id:string){
    const match=caseFile&&data?.products.find(p=>p.id===id&&!p.ambiguous&&p.sources.some(s=>s.fileId===caseFile));
    change({productId:id,factId:"",caseProduct:match?match.name:"",caseSource:match?caseFile!:"",assetScope:inventory?"product":"",graphFocus:"",graphPage:"",cashRoute:"",flowList:"",flowCurrency:"",assetTab:section==="investigation"?"local":"",flowStart:"",flowEnd:"",flowEdge:"",flowAccount:"",flowOffset:"",flowObserver:""});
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
  if(inventory){
    const clearSelection=()=>{
      change({factId:""});
      requestAnimationFrame(()=>{if(returnFocus.current?.isConnected)returnFocus.current.focus();});
    };
    return <section ref={inventoryHost} className="aa-desk aa-inventory" aria-label={section==="asset"?"资产处置工作区":"资产估值工作区"}>
      {error&&<p role="alert" className="aa-alert">{error} <button className="pw-link" onClick={()=>setRefresh(n=>n+1)}>重试</button></p>}
      {notice&&<p role="status" className="aa-notice">{notice}</p>}
      {!data&&!error&&<p role="status">正在读取资产记录…</p>}
      {data&&<>
        <div className="aa-inventory-filters" role="group" aria-label="资产筛选">
          <label>归属 <select value={scope} onChange={e=>change({assetScope:e.target.value,productId:"",factId:""})}>
            <option value="all">全部标的</option><option value="product">信托产品项下</option><option value="company">公司固有</option><option value="unknown">归属待核</option>
          </select></label>
          {scope==="product"&&<label>信托产品 <select value={inventoryProduct} onChange={e=>change({assetScope:"product",productId:e.target.value,factId:""})}>
            <option value="">全部信托产品</option>{inventoryProduct&&!data.products.some(p=>p.id===inventoryProduct)&&<option value={inventoryProduct}>所选产品不可用</option>}
            {data.products.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>}
          <label>截至 <input type="date" value={assetDate} onChange={e=>change({assetDate:e.target.value,factId:""})}/></label>
          {(scope!=="all"||assetDate)&&<button className="pw-link" onClick={()=>change({assetScope:"all",productId:"",assetDate:"",factId:""})}>清除筛选</button>}
        </div>
        {section==="asset"?<DispositionView project={projectId} records={visibleRecords} products={data.products} tasks={data.linkedTasks} assignees={data.assignees} selectedId={selection?.id} select={selectFact} clearSelection={clearSelection} focusId={params.get("assetFocus")||""} focusAsset={id=>change({assetFocus:id,factId:""})} href={href}/>:
          <AssetValuationView records={visibleRecords} products={data.products} selected={selection} select={selectFact} clearSelection={clearSelection} focusId={params.get("assetFocus")||""} focusAsset={id=>change({assetFocus:id,factId:""})} href={href}/>}
        {selection&&<div className="aa-inventory-inspector"><button type="button" className="pw-link" onClick={clearSelection}>收起核对详情</button>
          <Finding key={selection.id} fact={selection} productId={selection.productId} data={data} project={projectId} href={href} save={save} busy={busy}/></div>}
      </>}
    </section>;
  }
  return <section className="aa-desk" aria-label="产品资料调查">
    {error&&<p className="aa-alert" role="alert">{error} <button className="pw-link" onClick={()=>setRefresh(n=>n+1)}>重试</button></p>}
    {notice&&<p className="aa-notice" role="status">{notice}</p>}
    {!data&&!error&&<p className="aa-empty" role="status">正在读取项目调查资料…</p>}
    {data&&<>
      <div className="aa-top"><div>{section==="investigation"&&productContext&&<span className="aa-kicker">产品调查 Agent</span>}<h2>{tab==="distribution"?"投向分布":tab==="network"?"跨产品关系":product?.name||"项目产品"}</h2>
        {section==="investigation"&&productContext&&product&&<p className="aa-agent-status">{new Set(product.sources.map(s=>s.fileId)).size} 份识别依据 · {gaps.length} 项补证 · {research?.enabled?(research.results?.sources?.length||0)+" 份公开披露":"公开检索未授权"}</p>}</div>
        {!inventory&&tab!=="distribution"&&!!data.products.length&&<button type="button" className="pw-button" aria-expanded={showProducts} onClick={()=>setShowProducts(!showProducts)}>产品清单 · {data.products.length}</button>}</div>
      {section==="investigation"&&productContext&&product&&product.sources.length>0&&<details key={product.id} className="aa-name-sources">
        <summary>产品名称出处 · {new Set(product.sources.map(s=>s.fileId)).size} 份原件</summary>
        <Sources items={product.sources} href={href}/>
      </details>}
      {showProducts&&tab!=="distribution"&&data.products.length>0&&<div className="aa-products"><label><Search size={15}/><input aria-label="查找信托产品" type="search" placeholder="查找信托产品" value={search} onChange={e=>setSearch(e.target.value)}/></label>
        <div className="aa-list">{data.products.filter(p=>p.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())).map(p=><button type="button" aria-pressed={productId===p.id} key={p.id} onClick={()=>openProduct(p.id)}><span>{p.name}<small>{new Set(p.sources.map(s=>s.fileId)).size} 份来源{gapCounts.has(p.id)?" · "+gapCounts.get(p.id)+" 项补证":""}{[p.issuer,p.term,p.code,p.ambiguous?"身份待核":""].filter(Boolean).map(v=><span key={v}> · {v}</span>)}</small></span><ChevronRight size={15}/></button>)}</div>
        {!data.products.some(p=>p.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))&&<p>没有匹配的产品。</p>}</div>}
      {!showDesk&&section==="flow"&&(caseName&&caseFile?<p>该产品的资金材料尚待关联。</p>:<FlowView book="product" projectId={projectId} actorId={actorId} productId={productId}/>)}
      {!showDesk&&section!=="flow"&&<div className="aa-empty"><h3>{data.products.length?"所选产品已不可用":"尚未发现信托产品"}</h3><p>{data.products.length?"请从产品清单重新选择。":"可在项目资料中上传含产品全称的合同、协议或披露材料。"}</p><a href={"/workbench/?"+new URLSearchParams({project:projectId,view:"project-files"})}>打开项目资料</a></div>}
      {section==="investigation"&&<nav className="aa-tabs" aria-label="产品资料视角">
        <button aria-pressed={tab==="distribution"} onClick={()=>change({assetTab:"distribution",graphFocus:"",factId:""})}>投向分布</button>
        <button aria-pressed={tab==="network"} onClick={()=>change({assetTab:"network",graphFocus:"",factId:"",assetState:""})}>跨产品关系</button>
        <button disabled={!product} aria-pressed={tab==="local"} onClick={()=>change({assetTab:"local",graphFocus:"",factId:"",assetState:""})}>产品材料</button>
        <button disabled={!product} aria-pressed={tab==="public"} onClick={()=>change({assetTab:"public",productId})}>公开披露{productContext&&data.publicResearch?.[productId]?.results?.sources?.length?" · "+data.publicResearch[productId].results?.sources?.length:""}</button>
        {productContext&&product&&<a className="aa-flow-link" href={"/workbench/?"+new URLSearchParams({project:projectId,view:"flow",flowBook:"product",productId,...(caseName&&caseFile?{caseProduct:caseName,caseSource:caseFile}:{})})}>查看资金穿透 <ChevronRight size={14}/></a>}
      </nav>}
      {showDesk&&<>{tab==="distribution"?<InvestmentView canEdit={data.canEdit} key={projectId+"|"+actorId} project={projectId} actorId={actorId} products={data.products} facts={data.facts} params={params} request={request} change={change}/>:tab==="network"?<RelationNetwork key={projectId+"|"+actorId} project={projectId} actorId={actorId} products={data.products} facts={data.facts} request={request} params={params} change={change}/>:tab==="public"&&product?<ResearchPane key={productId} product={product} project={projectId} canEdit={data.canEdit} research={data.publicResearch?.[productId]} canManage={data.canManageResearch} save={save} busy={busy}/>:
      <div className={"aa-layout"+(selection||publicPick?"":" aa-full")}><div className="aa-main">
        {section==="investigation"&&product&&<>
          <Relations key={productId} product={product} facts={facts} external={publicEdges} params={params} change={change} selected={selection?.id||publicPick?.id||""} select={selectFact}/>
          {gaps.length>0&&<div className="aa-gaps"><h3>待补材料</h3>{gaps.map(f=><button type="button" aria-pressed={selection?.id===f.id} key={f.id} onClick={()=>selectFact(f.id)}>{f.sources[0]?.quote||f.label} <ChevronRight size={14}/></button>)}</div>}
          <details className="aa-ruler"><summary>全部资料记录 · {facts.length}</summary><FactList facts={facts} chosen={selection?.id||""} select={selectFact} empty="暂无提取记录。"/></details></>}
        {section==="flow"&&product&&<Funding projectId={projectId} actorId={actorId} product={product} key={productId} facts={facts} params={params} change={fields=>change({productId,...fields})} select={selectFact} chosen={selection?.id||""}/>}
      </div>
      {publicPick&&section==="investigation"?<aside className="aa-inspector"><div className="aa-kicker">公开线索 · 角色待核</div><h3>{publicPick.name}</h3><p>{publicPick.reason}</p>
        <article className="aa-public-source"><h4>{publicPick.source.title}</h4><small>{[publicPick.source.publisher,publicPick.source.publishedAt,publicPick.source.page?"第 "+publicPick.source.page+" 页":""].filter(Boolean).join(" · ")}</small><blockquote>{publicPick.source.quote}</blockquote>{safePublic(publicPick.source.url)&&<a href={sourcePage(publicPick.source)} target="_blank" rel="noopener noreferrer">打开披露原文</a>}</article></aside>
      :selection?<Finding key={selection.id} fact={selection} productId={selection.productId} data={data} project={projectId} href={href} save={save} busy={busy}/>:null}
      </div>}</>}
    </>}
  </section>;
}
