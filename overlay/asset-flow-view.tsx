"use client";

import {useEffect,useMemo,useRef,useState} from "react";
import {ArrowRight,FileText,GitFork} from "lucide-react";
import AssetSankey from "./asset-sankey";
import {money} from "./asset-agent-model";
import {bookNames,diagramEdges,directionNames,flowQuery,sourceLink} from "./asset-flow-model";
import type {FlowBook,FlowSnapshot} from "./asset-flow-model";
import {flowRead,GapAction,RevokeAllocation} from "./asset-flow-actions";
import type {FlowPost} from "./asset-flow-actions";
import "./asset-flow-view.css";

type Props={projectId:string;actorId:string;book:FlowBook;productId?:string;ledger?:boolean;onFact?:(id:string)=>void;onReview?:()=>void;onEntry?:(id:string)=>void;selectProduct?:(id:string)=>void};
type Fields=Record<string,string>;
const locationFields=()=>typeof window==="undefined"?"":window.location.search;
const describe=(err:unknown)=>err instanceof Error?err.message:"无法读取资金记录。";

export default function FlowView(props:Props){
  return <FlowCanvas key={[props.projectId,props.actorId,props.book,props.productId].join("/")} {...props}/>;
}

function FlowCanvas({projectId,actorId,book,productId="",ledger=false,onFact,onReview,onEntry,selectProduct}:Props){
  const [search,setSearch]=useState(locationFields),[stamp,refresh]=useState(0);
  const [result,setResult]=useState<{query:string;data:FlowSnapshot}|null>(null),[failure,setFailure]=useState<{query:string;message:string}|null>(null);
  const [message,setMessage]=useState(""),[edit,setEdit]=useState<{id:string;mode:"allocate"|"task"|"revoke"}|null>(null);
  const [expanded,setExpanded]=useState(false),[graphLimit,setGraphLimit]=useState(24);
  const keys=useRef(new Map<string,string>()),heading=useRef<HTMLHeadingElement>(null),restore=useRef(false),returnFocus=useRef("");
  const params=useMemo(()=>new URLSearchParams(search),[search]);
  const qs=flowQuery(projectId,actorId,book,productId,params).toString();
  const error=failure?.query===qs?failure.message:"";
  const snap=result?.query===qs?result.data:null;
  const selected=params.get("flowEdge")||"",account=params.get("flowAccount")||"";
  function change(fields:Fields){
    const url=new URL(window.location.href);
    if(!selectProduct){url.searchParams.set("flowBook",book);url.searchParams.set("flowTab",ledger?"ledger":"graph");}
    for(const [key,v] of Object.entries(fields)){if(v)url.searchParams.set(key,v);else url.searchParams.delete(key);}
    history.replaceState(history.state,"",url);setSearch(url.search);setEdit(null);setExpanded(false);
  }
  function filter(fields:Fields){change({flowEdge:"",flowAccount:"",flowOffset:"",...fields});}
  function clearSelection(){returnFocus.current=selected?"ff-edge-"+selected:"";restore.current=true;filter({});}
  function chooseEdge(id:string){returnFocus.current="";restore.current=true;change({flowEdge:id,flowAccount:"",flowOffset:""});}
  function chooseAccount(id:string){returnFocus.current="";restore.current=true;change({flowEdge:"",flowAccount:id,flowOffset:""});}
  useEffect(()=>{
    const back=()=>{setSearch(locationFields());setEdit(null);};
    const reload=()=>{if(!document.hidden){setResult(null);setEdit(null);refresh(i=>i+1);}};
    const pageShow=(e:PageTransitionEvent)=>{if(e.persisted)reload();};
    restore.current=new URLSearchParams(locationFields()).has("flowEdge")||new URLSearchParams(locationFields()).has("flowAccount");
    window.addEventListener("popstate",back);window.addEventListener("pageshow",pageShow);document.addEventListener("visibilitychange",reload);
    return ()=>{window.removeEventListener("popstate",back);window.removeEventListener("pageshow",pageShow);document.removeEventListener("visibilitychange",reload);};
  },[]);
  useEffect(()=>{
    const ctrl=new AbortController();setFailure(null);
    flowRead(new URLSearchParams(qs),ctrl.signal).then(data=>{
      if(!ctrl.signal.aborted)setResult({query:qs,data});
    }).catch(err=>{if(!ctrl.signal.aborted){setResult(null);setFailure({query:qs,message:describe(err)});}});
    return ()=>ctrl.abort();
  },[qs,stamp]);
  useEffect(()=>{
    if(!snap||!restore.current)return;
    restore.current=false;
    const target=selected?"ff-edge-"+selected:account?"ff-account-"+account:returnFocus.current;
    const row=target?document.getElementById(target):null;
    returnFocus.current="";
    (row||heading.current)?.focus({preventScroll:true});
  },[selected,account,snap]);
  useEffect(()=>{
    const legacy=params.get("cashRoute");
    if(!snap||!legacy||selected||account||book!=="product")return;
    const match=snap.edges.find(row=>JSON.stringify([row.direction,row.payer,row.payee,row.currency])===legacy);
    if(match)change({flowEdge:match.id,cashRoute:""});
  },[snap,params,selected,account,book]);
  const graphRoutes=useMemo(()=>{
    const all=snap?.edges||[];
    const inView=account?all.filter(row=>row.payer===account||row.payee===account):all;
    const visible=inView.slice(0,graphLimit);
    const chosen=inView.find(row=>row.id===selected);
    if(chosen&&!visible.includes(chosen))visible.push(chosen);
    return visible;
  },[snap,graphLimit,account,selected]);
  const graph=useMemo(()=>diagramEdges(graphRoutes),[graphRoutes]);
  const route=snap?.edges.find(item=>item.id===selected);
  const activeAccount=account&&snap?.edges.some(e=>e.payer===account||e.payee===account)?account:"";
  const context=snap?.products.find(p=>p.id===snap.productId)?.name||bookNames[book];
  const dates={from:params.get("flowStart")||"",to:params.get("flowEnd")||""};
  const post:FlowPost=async fields=>{
    const k=JSON.stringify(fields);
    const requestId=keys.current.get(k)||crypto.randomUUID();keys.current.set(k,requestId);
    const r=await fetch("/workbench-api/reconciliation",{method:"POST",cache:"no-store",credentials:"same-origin",
      headers:{"Content-Type":"application/json"},body:JSON.stringify({...fields,projectId,expectedActorId:actorId,requestId})});
    const out=await r.json();if(!r.ok)throw Error(out.error||"操作未完成");
    keys.current.delete(k);return out;
  };
  function done(text:string){setEdit(null);setMessage(text);setResult(null);refresh(i=>i+1);}
  const pathRows=snap?.edges||[];
  const scopedRows=activeAccount?pathRows.filter(e=>e.payer===activeAccount||e.payee===activeAccount):pathRows;
  const rowCount=scopedRows.length;
  return <section className="ff-workspace" aria-label="已核资金流向">
    <header className="ff-heading"><div><h2 ref={heading} tabIndex={-1}>{ledger?"已核交易明细":"已核资金流向"}</h2><small>{context}</small></div>
    {snap&&snap.edges.length>0&&<dl>{(book==="product"||book==="project"?[["原始投入",snap.totals.source],["后续已归因流出",snap.totals.attributed]]:[["实收",snap.totals.income],["实付",snap.totals.expense]]).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{money(value)} <small>{snap.currency}</small></dd></div>)}</dl>}</header>
    {snap&&book!=="product"&&[snap.totals.refundIn,snap.totals.refundOut,snap.totals.internal].some(v=>v&&Number(v)>0)&&<p className="ff-pages">收到退款 {money(snap.totals.refundIn||"0")} · 退回款项 {money(snap.totals.refundOut||"0")} · 内部调拨 {money(snap.totals.internal)}{snap.totals.net!==undefined&&" · 外部净流入 "+money(snap.totals.net)} {snap.currency}</p>}
    {message&&<p role="status" className="ff-notice">{message}</p>}
    <div className="ff-filters">
      {selectProduct&&<label>产品范围<select value={productId||"project"} onChange={e=>selectProduct(e.target.value)}>
        <option value="project">全项目</option>
        {snap?.products.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
      </select></label>}
      {book==="bank"&&<label>观察主体<select value={params.get("flowObserver")||snap?.observer||""} onChange={e=>filter({flowObserver:e.target.value})}>
        {!snap?.observer&&<option value="">选择账户范围</option>}{(snap?.observers||[]).map(a=><option key={a}>{a}</option>)}</select></label>}
      <label>{ledger?"交易币种":"图示币种"}<select value={params.get("flowCurrency")||snap?.currency||"CNY"} onChange={e=>filter({flowCurrency:e.target.value})}>{Array.from(new Set([params.get("flowCurrency")||snap?.currency||"CNY",...(snap?.currencies||[])])).map(c=><option key={c}>{c}</option>)}</select></label>
      <label>期间起<input type="date" value={dates.from} max={dates.to||undefined} onChange={e=>filter({flowStart:e.target.value})}/></label>
      <label>期间止<input type="date" value={dates.to} min={dates.from||undefined} onChange={e=>filter({flowEnd:e.target.value})}/></label>
      {(dates.from||dates.to)&&<button type="button" className="pw-link" onClick={()=>filter({flowStart:"",flowEnd:""})}>全部日期</button>}
    </div>
    {error?<p role="alert" className="ff-notice">{error} <button className="pw-link" onClick={()=>refresh(i=>i+1)}>重新读取</button></p>:!snap?<p role="status">正在核对流水和凭证…</p>:<>
      {!ledger&&(pathRows.length>0?<div className="ff-layout"><div className="ff-card ff-diagram"><header><h3>资金路径</h3><small>{book==="product"?"带宽按本产品已核金额":"带宽按已核收付金额"} · {snap.currency}</small></header>
        <div className="ff-columns"><span>{book==="product"?"资金来源":"付款账户"}</span>{graph.edges.some(e=>e.to.depth>1)&&<span>中间账户</span>}<span>{book==="product"?"已核去向":"收款账户"}</span></div>
        <AssetSankey edges={graph.edges} selected={route?.id||""} minorDigits={graph.digits} onChoose={edge=>chooseEdge(edge.id)} onNode={node=>chooseAccount(node.label)}/>
        {rowCount>graphRoutes.length&&<p className="ff-pages">图示 {graphRoutes.length} / {rowCount} 条路径 <button type="button" className="pw-link" onClick={()=>setGraphLimit(n=>n+24)}>展开更多路径</button></p>}
        {book==="product"&&snap.gaps.length>0&&<a className="ff-gap-link" href="#ff-gaps">下游归属待核 · {snap.gaps.length} 项</a>}
      </div><aside className="ff-card ff-detail" aria-label="路径详情"><header><h3>{activeAccount?"账户详情":"路径详情"}</h3>{(route||activeAccount)&&<button className="pw-link" onClick={clearSelection}>清除选择</button>}</header>
        {route?<><p className="ff-pair">{route.payer} <ArrowRight size={16}/> {route.payee}</p><strong className="ff-amount">{money(route.amount)} <small>{snap.currency}</small></strong><p>{directionNames[route.direction]||"已核划付"} · {route.count} 笔</p><a href="#ff-transactions">查看逐笔依据</a>{route.reportSourceId&&<p><a href={"/workbench/?"+new URLSearchParams({view:"delivery",project:projectId,origin:"fund-flow",sourceId:route.reportSourceId})}>生成路径底稿</a></p>}</>:
          activeAccount?<><strong tabIndex={-1} id={"ff-account-"+activeAccount}>{activeAccount}</strong><p>流入 {scopedRows.filter(e=>e.payee===activeAccount).length} 条路径 · 流出 {scopedRows.filter(e=>e.payer===activeAccount).length} 条路径</p>{snap.accountTotals&&<p>流入 {money(snap.accountTotals.income)} · 流出 {money(snap.accountTotals.expense)} · 净额 {money(snap.accountTotals.net)} {snap.currency}</p>}<a href="#ff-transactions">查阅关联交易</a></>:<p>选择一条资金带核对交易，或选择账户查看全部来路与去向。</p>}</aside></div>:
        <div className="ff-card ff-empty" role="status"><GitFork size={35} strokeWidth={1.3}/><h3>{dates.from||dates.to?"所选期间暂无已核资金流向":"暂无已核资金流向"}</h3>
          {onReview?<button type="button" className="pw-link" onClick={onReview}>查看待核凭证</button>:<a href={"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId})}>打开项目资料</a>}</div>)}
      {!ledger&&rowCount>0&&<section className="ff-card ff-paths"><header><h3>路径明细</h3><small>{rowCount} 条 · {snap.currency}</small></header>
        <table><thead><tr><th>付款账户</th><th>收款账户</th><th>金额</th><th>交易</th></tr></thead><tbody>{scopedRows.slice(0,expanded?undefined:15).map(row=><tr key={row.id} data-selected={row.id===selected}>
          <td><button onClick={()=>chooseAccount(row.payer)}>{row.payer}</button></td><td><button onClick={()=>chooseAccount(row.payee)}>{row.payee}</button></td>
          <td><button id={"ff-edge-"+row.id} aria-pressed={row.id===selected} aria-label={"核对"+row.payer+"到"+row.payee+"的"+row.amount+row.currency} onClick={()=>chooseEdge(row.id)}>{money(row.amount)}</button></td><td>{row.count} 笔</td></tr>)}</tbody></table>
        {rowCount>15&&<button className="pw-link" onClick={()=>setExpanded(!expanded)}>{expanded?"收起路径":"查看全部 "+rowCount+" 条路径"}</button>}</section>}
      {(ledger||route||activeAccount)&&<section className="ff-card" id="ff-transactions"><header><h3>交易与凭证</h3><small>{snap.count} 笔</small></header>
        {!snap.count&&<p>当前范围暂无已核交易。</p>}{ledger&&(selected||account)&&<button className="pw-link" onClick={()=>filter({})}>清除路径筛选</button>}
        {snap.transactions.map(t=><article className="ff-transaction" key={t.id+":"+t.edgeId}><div><strong>{t.payer} → {t.payee}</strong><b>{money(t.amount)} {t.currency}</b></div>
          <small>{[t.date,t.reference,directionNames[t.direction]].filter(Boolean).join(" · ")}</small>
          {!!t.productNames?.length&&<small>关联产品　{t.productNames.join("、")}</small>}
          {t.books&&t.books.length>1&&<small>同笔登记　{t.books.map(b=>bookNames[b]).join("、")}</small>}
          {t.bankAmount&&t.bankAmount!==t.amount&&<p>银行实际划付 {money(t.bankAmount)} {t.currency}，{book==="project"?"项目合计归因":"本产品归因"} {money(t.amount)} {t.currency}。</p>}
          {!!t.allocationInputs?.length&&<details className="ff-origin"><summary>查看归因来源 · {t.allocationInputs.length} 笔上游</summary>
            <ol>{t.allocationInputs.map(input=><li key={input.id}><div><strong>{input.payer} → {input.payee}</strong><small>{[input.date,input.reference].filter(Boolean).join(" · ")}</small></div>
              <div><span>归入本笔 {money(input.amount)} {t.currency}</span><a href={sourceLink(projectId,input.proof,params,book,productId)} title={input.proof.quote}>{input.proof.name} · {input.proof.location}</a></div></li>)}</ol></details>}
          {t.evidence.map((ref,i)=><a key={ref.fileId+ref.location+i} href={sourceLink(projectId,ref,params,book,productId)} title={ref.quote}><FileText size={14}/>{ref.name} · {ref.location}</a>)}
          {book==="product"&&onFact&&t.factId&&<button className="pw-link" onClick={()=>onFact(t.factId!)}>查看产品登记</button>}
          {book==="entries"&&onEntry&&<button className="pw-link" onClick={()=>onEntry(t.entryId||t.id)}>查看台账登记</button>}
        </article>)}
        {snap.count>snap.limit&&<div className="ff-pages"><button disabled={!snap.offset} onClick={()=>change({flowOffset:String(Math.max(0,snap.offset-snap.limit))})}>上一页</button><span>{snap.offset+1}–{Math.min(snap.offset+snap.limit,snap.count)} / {snap.count}</span><button disabled={snap.offset+snap.limit>=snap.count} onClick={()=>change({flowOffset:String(snap.offset+snap.limit)})}>下一页</button></div>}</section>}
      {book==="project"&&!!snap.downstream?.length&&<section className="ff-card ff-unassigned">
        <header><h3>收款账户后续划付</h3><small>按银行流水逐笔核对 · {snap.currency}</small></header>
        <p>同一账户的后续付款未必使用本项目资金。仅有归因依据的份额计入路径，待核金额不计入项目投入。</p>
        {snap.downstream.map(tx=><article key={tx.id} className="ff-transaction">
          <div><strong>{tx.payer} → {tx.payee}</strong><b>{money(tx.amount)} {snap.currency}</b></div>
          <small>{[tx.date,tx.reference].filter(Boolean).join(" · ")}</small>
          <p>已有依据 {money(tx.assigned)} · 归属待核 {money(tx.unresolved)} {snap.currency}</p>
          {tx.evidence.map((ref,i)=><a key={i} href={sourceLink(projectId,ref,params,book,productId)} title={ref.quote}>
            <FileText size={14}/>{ref.name} · {ref.location}</a>)}
        </article>)}
      </section>}
      {book==="product"&&snap.gaps.length>0&&<section id="ff-gaps" className="ff-card"><header><h3>下游归属待核</h3></header>{snap.gaps.map(gap=><article className="ff-gap" key={gap.upstreamId}><div><strong>{gap.account}</strong><span>待查去向 {money(gap.amount)} {gap.currency}</span></div>
        {gap.evidence.map((ref,i)=><a key={i} href={sourceLink(projectId,ref,params,book,productId)}>{ref.name} · {ref.location}</a>)}
        {snap.canEdit&&!gap.bankTransactionId&&<small>该笔收付尚待匹配银行流水，匹配后可核对下游归因。</small>}
        <div className="ff-actions">{snap.canEdit&&gap.bankTransactionId&&<button className="pw-link" onClick={()=>setEdit({id:gap.upstreamId,mode:"allocate"})}>核对归因</button>}
          {gap.taskId?<a href={"/workbench/?"+new URLSearchParams({view:"followup",project:projectId,task:gap.taskId})}>查看补证待办</a>:snap.canEdit&&<button className="pw-link" onClick={()=>setEdit({id:gap.upstreamId,mode:"task"})}>建立补证待办</button>}</div>
        {edit?.id===gap.upstreamId&&edit.mode!=="revoke"&&<GapAction key={gap.upstreamId+edit.mode} projectId={projectId} actorId={actorId} snap={snap} gap={gap} mode={edit.mode} post={post} close={()=>setEdit(null)} done={done}/>}</article>)}</section>}
      {book==="product"&&snap.allocations.length>0&&<details className="ff-card"><summary>归因记录 · {snap.allocations.length}</summary>{snap.allocations.map(a=><article className="ff-gap" key={a.id}><div><b>{money(a.amount)} {a.currency}</b><span>{a.active?(a.current===false?"依据已换版，待核对":"已核归因"):"已撤回"}</span></div>
        <small>{[a.reviewer,a.created].filter(Boolean).join(" · ")}</small>
        <a href={sourceLink(projectId,{fileId:a.fileId,etag:a.etag,location:a.location,quote:a.quote,name:"归因依据"},params,book,productId)}>归因依据 · {a.location}</a>
        {a.reason&&<p>{a.reason}</p>}{a.active&&snap.canEdit&&<button className="pw-link" onClick={()=>setEdit({id:a.id,mode:"revoke"})}>撤回归因</button>}
        {edit?.id===a.id&&edit.mode==="revoke"&&<RevokeAllocation allocation={a} post={post} done={done} close={()=>setEdit(null)}/>}</article>)}</details>}
    </>}
  </section>;
}
