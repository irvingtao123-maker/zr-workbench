"use client";

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import AssetSankey from "./asset-sankey";
import type { FlowEdge } from "./asset-register";
import "./reconciliation.css";

type FileInfo={id:string;name:string;etag:string};
type Ref={fileId:string;name:string;etag:string;location:string;quote:string};
type BankRow={id:string;observer:string;date:string;payer:string;payee:string;direction:string;currency:string;amount:string;reference:string;version:number};
type Candidate=BankRow&{state:string;stale:boolean;evidence:Ref;transactionId:string|null};
type Transaction=BankRow&{master:string;evidence:Ref[]};
type Edge={payer:string;payee:string;currency:string;direction:string;amount:string};
type Period={id:string;account:string;observer:string;currency:string;start:string;end:string;opening:string|null;closing:string|null;
  income:string;expense:string;expected:string|null;delta:string|null;status:string;fileId:string;etag:string;location:string;missing:string;version:number;overlap:boolean};
type Snapshot={files:FileInfo[];transactions:Transaction[];count:number;candidates:Candidate[];candidateCount:number;edges:Edge[];edgeCount:number;
  topics:{id:string;name:string}[];totals:Record<string,string>[];observer:string;observers:string[];periods:Period[]};
type Props={projectId:string;actorId:string;editable:boolean;periodFor?:string};
type Fields=Record<string,unknown>;
type Post=<T=Record<string,unknown>>(fields:Fields)=>Promise<T>;
const kinds:Record<string,string>={income:"实收",expense:"实付",internal:"内部调拨",contract:"合同约定",claim:"待核余额"};
const columns:Record<string,string>={date:"日期",payer:"付款账户",payee:"收款账户",amount:"金额",credit:"流入",debit:"流出",currency:"币种",reference:"流水号",direction:"收付口径"};
const currencyList=["CNY","HKD","USD","EUR","GBP","JPY","SGD","AUD","CAD","CHF","KRW","KWD"];
const money=(v:string|null)=>v==null?"待补":v.replace(/\B(?=(\d{3})+(?!\d)\b)/g,",");
const base="/workbench-api/reconciliation";
const pairs=(form:HTMLFormElement)=>Object.fromEntries(new FormData(form).entries());
function link(project:string,ref:{fileId:string;etag:string;location:string}){
  return "/workbench/?"+new URLSearchParams({view:"project-files",project,file:ref.fileId,etag:ref.etag,location:ref.location});
}
function Source({project,item}:{project:string;item:Ref}){
  return <a className="rc-source" href={link(project,item)} title={item.quote}>{item.name} · {item.location}</a>;
}
function SelectKind({onChange}:{onChange:(kind:string)=>void}){
  return <select name="direction" onChange={e=>onChange(e.target.value)}>{Object.entries(kinds).map(([v,label])=><option key={v} value={v}>{label}</option>)}</select>;
}
function Currency(){return <select name="currency">{currencyList.map(c=><option key={c}>{c}</option>)}</select>}
function Pager({start,count,change}:{start:number;count:number;change:(n:number)=>void}){
  return <div className="rc-pages"><span>{count?start+1:0}–{Math.min(start+50,count)} / {count}</span>
    <button type="button" disabled={!start} onClick={()=>change(Math.max(0,start-50))}>上一页</button>
    <button type="button" disabled={start+50>=count} onClick={()=>change(start+50)}>下一页</button></div>;
}
type TablePreview={headers:string[];mapping?:Record<string,number>;samples:string[][];count:number;sheets:string[]};
function Intake({project,files,periods,post,onDone}:{project:string;files:FileInfo[];periods:Period[];post:Post;onDone:()=>void}){
  const [mode,setMode]=useState("manual"),[fid,setFid]=useState(files[0]?.id||""),[sheet,setSheet]=useState("");
  const [preview,setPreview]=useState<TablePreview|null>(null),[kind,setKind]=useState("income");
  const cash=kind!=="contract"&&kind!=="claim";
  const [busy,setBusy]=useState(false),[err,setErr]=useState("");
  const file=files.find(f=>f.id===fid);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();if(busy||!file)return;setBusy(true);setErr("");
    const data=pairs(e.currentTarget);
    const fields={...data,fileId:file.id,etag:file.etag,sheet};
    try{
      if(mode==="table"&&!preview){
        const sample=await post<TablePreview>({...fields,action:"sample"});
        setPreview(sample);
      }else{
        const mapping=Object.fromEntries(Object.keys(columns).filter(k=>String(data["map_"+k]||"")!=="").map(k=>[k,Number(data["map_"+k])]));
        const prior=mode==="period"&&periods.find(p=>p.fileId===file.id&&p.etag===file.etag&&p.location===data.location&&p.observer===data.observer&&p.account===data.account&&p.currency===data.currency&&p.start===data.start&&p.end===data.end);
        await post({...fields,action:mode==="table"?"import":mode,mapping,headers:preview?.headers,version:prior?prior.version:undefined});
        onDone();
      }
    }catch(error){setErr(error instanceof Error?error.message:"保存失败")}finally{setBusy(false)}
  }
  return <form className="rc-intake" onSubmit={submit}>
    <div className="rc-toolbar"><label>登记方式<select value={mode} disabled={busy} onChange={e=>{setMode(e.target.value);setPreview(null);setErr("")}}>
      <option value="manual">按原页登记一笔</option><option value="table">映射银行明细表</option><option value="period">登记账户账期</option></select></label>
      <label>项目原件<select required disabled={busy} value={fid} onChange={e=>{setFid(e.target.value);setPreview(null);setSheet("")}}>
        {files.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
      {file&&<a href={link(project,{fileId:file.id,etag:file.etag,location:""})}>查看原件</a>}</div>
    {(mode!=="table"||preview)&&<div className="rc-fields"><label>观察主体<input name="observer" required placeholder="按哪个主体核对收付"/></label>
      <label>币种<Currency/></label>{mode!=="period"&&<label>收付口径<SelectKind onChange={setKind}/></label>}
      {mode!=="table"&&<label>原文位置<input name="location" required placeholder="第 2 页，回单 01"/></label>}</div>}
    {mode==="manual"&&<div className="rc-fields"><label>{cash?"交易日期":"记载日期（选填）"}<input type="date" name="date" required={cash}/></label>
      <label>付款账户<input name="payer" required={cash}/></label><label>收款账户<input name="payee" required={cash}/></label>
      <label>金额<input inputMode="decimal" name="amount" required/></label><label>流水号<input name="reference"/></label>
      <label>原文摘录<input name="quote" required maxLength={1500}/></label></div>}
    {mode==="period"&&<div className="rc-fields">{[["account","对账账户"],["start","期间起"],["end","期间止"],["opening","期初余额"],["closing","期末余额"],["missing","缺页或缺行"]].map(([k,l])=>
      <label key={k}>{l}<input name={k} type={["start","end"].includes(k)?"date":"text"} required={["account","start","end"].includes(k)}/></label>)}</div>}
    {mode==="table"&&preview&&<><strong>明细预览 · {preview.count} 行</strong>{preview.sheets.length>1&&<label>工作表<select disabled={busy} value={sheet||preview.sheets[0]} onChange={e=>{setSheet(e.target.value);setPreview(null)}}>{preview.sheets.map(s=><option key={s}>{s}</option>)}</select></label>}
      <div className="rc-scroll"><table><thead><tr>{preview.headers.map((h,i)=><th key={i}>{h}</th>)}</tr></thead><tbody>{preview.samples.map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table></div>
      <label>日期格式<select name="dateSystem"><option value="">年月日文本</option><option value="1900">Excel 日期序号（1900）</option><option value="1904">Excel 日期序号（1904）</option></select></label>
      <div className="rc-fields">{Object.entries(columns).map(([k,l])=>{const idx=preview.mapping?.[k]??preview.headers.findIndex(h=>h===l||h===k);return <label key={k}>{l}
        <select name={"map_"+k} defaultValue={idx<0?"":String(idx)} required={["date","payer","payee"].includes(k)}>
          <option value="">未映射</option>{preview.headers.map((h,i)=><option key={i} value={i}>{h||"列 "+(i+1)}</option>)}</select></label>})}</div></>}
    {err&&<p role="alert">{err}</p>}<button disabled={busy||!file}>{mode==="table"?(preview?"确认映射并导入":"读取表头和样例"):"登记"}</button>
  </form>;
}

function RouteLedger({edge,projectId,actorId,query,close}:{edge:Edge;projectId:string;actorId:string;query:Record<string,string>;close:()=>void}){
  const [offset,setOffset]=useState(0),[rows,setRows]=useState<Snapshot|null>(null),[error,setError]=useState("");
  useEffect(()=>{
    const ctrl=new AbortController();
    setRows(null);setError("");
    const params=new URLSearchParams({...query,projectId,expectedActorId:actorId,payer:edge.payer,payee:edge.payee,currency:edge.currency,direction:edge.direction,offset:String(offset)});
    fetch(base+"?"+params,{cache:"no-store",signal:ctrl.signal}).then(async r=>{
      const data=await r.json();if(!r.ok)throw Error(data.error||"交易读取失败");if(!ctrl.signal.aborted)setRows(data);
    }).catch(err=>{if(!ctrl.signal.aborted)setError(err.message)});
    return ()=>ctrl.abort();
  },[edge,projectId,actorId,query,offset]);
  return <aside className="rc-route-detail"><header><h3>{edge.payer} → {edge.payee}</h3><button onClick={close}>收起明细</button></header>
    <p>{kinds[edge.direction]} {money(edge.amount)} {edge.currency}</p>
    {error?<p role="alert">{error}</p>:!rows?<p role="status">正在读取交易…</p>:<>
    {rows.transactions.map(r=><article key={r.id}><strong>{money(r.amount)} {r.currency}</strong>　{r.date} · {r.reference||"未载流水号"}
      {r.evidence.map((s,i)=><a className="rc-source" key={i} href={link(projectId,s)} target="_blank" rel="noopener noreferrer">{s.name} · {s.location}（打开原件）</a>)}</article>)}
    <Pager start={offset} count={rows.count} change={setOffset}/></>}</aside>;
}

function Desk({projectId,actorId,editable,periodFor}:Props){
  const [snap,setSnap]=useState<Snapshot|null>(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [query,setQuery]=useState<Record<string,string>>(()=>{const q=new URLSearchParams(window.location.search);return Object.fromEntries(["observer","currency"].flatMap(k=>q.get(k)?[[k,q.get(k)!]]:[]));}),[stamp,refresh]=useState(0),[tab,setTab]=useState("ledger");
  const [focus,setFocus]=useState<Candidate|null>(null),[choice,setChoice]=useState<Candidate|null>(null);
  const [checked,setChecked]=useState<string[]>([]),[note,setNote]=useState(""),[topicName,setTopicName]=useState("");
  const [drawEdge,setDrawEdge]=useState<Edge|null>(null);
  const defaultView=useRef(false);
  const [intake,setIntake]=useState(false),[notice,setNotice]=useState("");
  const keys=useRef(new Map<string,string>());
  useEffect(()=>{
    const url=new URLSearchParams(window.location.search);
    const transactionId=url.get("transactionId"),topicId=url.get("topicId");
    if(periodFor)return;
    if(transactionId){setQuery({transactionId});setExpanded(transactionId);document.getElementById("fund-ledger")?.scrollIntoView({block:"start"});}
    else if(topicId)setQuery({topicId});
  },[]);
  const change=(d:Record<string,string>)=>{setQuery(q=>({...q,offset:"0",candidateOffset:"0",...d}));setDrawEdge(null);};
  const pageBase={projectId,expectedActorId:actorId};
  useEffect(()=>{
    const controller=new AbortController();setSnap(null);setError("");
    const qs=new URLSearchParams({projectId,expectedActorId:actorId,...query});
    fetch(base+"?"+qs,{cache:"no-store",signal:controller.signal}).then(async res=>{
      const body=await res.json();if(!res.ok)throw Error(body.error||"读取失败");return body as Snapshot;
    }).then(data=>{if(!controller.signal.aborted){setSnap(data);if(!defaultView.current){defaultView.current=true;const url=new URLSearchParams(window.location.search);if(periodFor)setTab("period");else if(["graph","review","period"].includes(url.get("flowTab")||""))setTab(url.get("flowTab")!);else if(!data.count&&data.candidateCount&&!url.has("transactionId")&&!url.has("topicId"))setTab("review");}}}).catch(e=>{if(!controller.signal.aborted)setError(e.message)});
    return ()=>controller.abort();
  },[projectId,actorId,query,stamp,periodFor]);
  const post:Post=async(fields)=>{
    const signature=JSON.stringify(fields);const requestId=keys.current.get(signature)||crypto.randomUUID();keys.current.set(signature,requestId);
    const resp=await fetch(base,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...pageBase,...fields,requestId}),cache:"no-store"});
    const data=await resp.json();
    if(!resp.ok)throw Error(data.error||"操作未完成");
    keys.current.delete(signature);return data;
  };
  function reset(){setFocus(null);setChoice(null);setNote("");change({compareId:""});}
  async function run(fields:Fields){
    if(busy)return;setBusy(true);setError("");setNotice("");
    try{await post(fields);reset();setChecked([]);setTopicName("");setNotice("已保存。");refresh(n=>n+1)}
    catch(e){setError(e instanceof Error?e.message:"保存失败")}
    finally{setBusy(false)}
  }
  function decide(action:string,row:Candidate,other?:Candidate|null){
    const all=other?[row,other]:[row];
    void run({action,reason:note,ids:all.map(r=>r.id),versions:Object.fromEntries(all.map(r=>[r.id,r.version]))});
  }
  function compare(r:Candidate){setFocus(r);setChoice(null);setNote("");change({compareId:r.id});setTab("review")}
  const graphCurrency=query.graphCurrency||"";
  const selectedCurrency=snap?.totals.some(t=>t.currency===graphCurrency)?graphCurrency:snap?.totals[0]?.currency||"CNY";
  const paths=(snap?.edges||[]).filter(e=>e.currency===selectedCurrency);
  const chart:FlowEdge[]=paths.map((e,i)=>({id:String(i),from:{id:"p:"+e.payer,label:e.payer,depth:0},to:{id:"q:"+e.payee,label:e.payee,depth:1},
    amount:BigInt(e.amount.replace(".","")),movements:[]}));
  const [expanded,setExpanded]=useState("");
  const [undoRow,setUndoRow]=useState<Transaction|null>(null);
  const periods=periodFor?snap?.periods.filter(row=>row.observer===periodFor)||[]:snap?.periods||[];
  return <section className="rc-desk" id="fund-ledger" aria-label="资金核对">
    {!periodFor&&<header><div><h2>银行凭证登记</h2></div>{editable&&<button onClick={()=>setIntake(v=>!v)}>{intake?"收起登记":"登记凭证 / 导入"}</button>}</header>}
    {error&&<div role="alert">{error} <button onClick={()=>refresh(n=>n+1)}>刷新</button></div>}
    {notice&&<p role="status">{notice}</p>}
    {intake&&snap&&<Intake files={snap.files} periods={snap.periods} project={projectId} post={post} onDone={()=>{setIntake(false);reset();setTab("review");refresh(n=>n+1);setNotice("已登记。")}}/>}
    {!periodFor&&<div className="rc-tabs">{[["ledger","交易明细"],["review","凭证核对"],["graph","资金流向"],["period","账户对账"]].map(([key,title])=>
      <button key={key} type="button" aria-pressed={key===tab} onClick={()=>setTab(key)}>{title}</button>)}</div>}
    {snap&&<>{query.transactionId&&<button className="pw-link" onClick={()=>{setQuery({});setExpanded("");const url=new URL(window.location.href);url.searchParams.delete("transactionId");window.history.replaceState(null,"",url);}}>清除单笔定位，查看全部交易</button>}{(tab==="ledger"||tab==="graph")&&<div className="rc-toolbar"><label>调查专题<select value={query.topicId||""} onChange={e=>{setChecked([]);change({topicId:e.target.value,payer:"",payee:"",observer:"",currency:"",direction:"",start:"",end:"",graphCurrency:""})}}><option value="">全部已核</option>{snap.topics.map(t=><option key={t.id} value={t.id}>{t.name}</option>)}</select></label>
      {query.topicId&&<a href={"/workbench/?"+new URLSearchParams({view:"delivery",project:projectId,origin:"reconciliation",sourceId:query.topicId})}>生成底稿</a>}
      <label>观察主体<select value={snap.observer} onChange={e=>{setChecked([]);change({observer:e.target.value,topicId:"",payer:"",payee:""})}}>{snap.observers.map(o=><option key={o}>{o}</option>)}</select></label>
      <label>币种<select value={query.currency||""} onChange={e=>{change({currency:e.target.value,graphCurrency:""})}}><option value="">全部币种</option>{currencyList.map(c=><option key={c}>{c}</option>)}</select></label>
      <label>收付口径<select value={query.direction||""} onChange={e=>change({direction:e.target.value})}><option value="">全部</option>{Object.entries(kinds).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
      <label>期间起<input type="date" value={query.start||""} onChange={e=>change({start:e.target.value})}/></label><label>期间止<input type="date" value={query.end||""} onChange={e=>change({end:e.target.value})}/></label></div>}
      {(tab==="ledger"||tab==="graph")&&<div className="rc-totals">{snap.totals.map(b=><div key={b.currency}><strong>{b.currency}</strong>{Object.entries(kinds).map(([k,label])=><span key={k}>{label} <b>{money(b[k])}</b></span>)}</div>)}</div>}
      {tab==="graph"&&<><div className="rc-toolbar"><label>图示币种<select value={selectedCurrency} onChange={e=>{change({graphCurrency:e.target.value})}}>{snap.totals.map(b=><option key={b.currency}>{b.currency}</option>)}</select></label></div>
        {paths.length?<><AssetSankey edges={chart} minorDigits={paths[0]?.amount.split(".")[1]?.length||0} selected={String(paths.indexOf(drawEdge!))} onChoose={edge=>setDrawEdge(paths[Number(edge.id)])}/>
        <ol className="rc-routes">{paths.map((e,i)=><li key={i}><button aria-pressed={drawEdge===e} onClick={()=>setDrawEdge(e)}><span>{e.payer} → {e.payee}</span><span>{kinds[e.direction]}　<strong>{money(e.amount)}</strong> {e.currency}</span></button></li>)}</ol>
        {drawEdge&&<RouteLedger key={JSON.stringify(drawEdge)} edge={drawEdge} projectId={projectId} actorId={actorId} query={query} close={()=>setDrawEdge(null)}/>}
        {snap.edgeCount>100&&<p>图中列出前 100 条路径，完整交易可在明细筛选。</p>}</>:<p>暂无该币种的已核实收付。</p>}</>}
      {tab==="ledger"&&<>{(query.payer||query.payee)&&<button onClick={()=>change({payer:"",payee:""})}>{query.payer} → {query.payee} · 清除路径</button>}
        {snap.transactions.length?<div className="rc-scroll"><table><thead><tr><th>选入专题</th><th>日期 / 流水号</th><th>付款 → 收款</th><th>口径</th><th>金额</th><th>凭证</th></tr></thead><tbody>{snap.transactions.map(t=><tr key={t.id}>
          <td><input type="checkbox" aria-label={"选入专题 "+t.reference+" "+t.date} checked={checked.includes(t.id)} onChange={e=>setChecked(prev=>e.target.checked?[...prev,t.id]:prev.filter(i=>i!==t.id))}/></td>
          <td>{t.date}<small>{t.reference}</small></td><td>{t.payer} → {t.payee}<small>{t.observer}</small></td><td>{kinds[t.direction]}</td><td>{money(t.amount)} {t.currency}</td>
          <td><button onClick={()=>setExpanded(expanded===t.id?"":t.id)}>{t.evidence.length} 份依据</button>{expanded===t.id&&<div>{t.evidence.map((e,i)=><Source project={projectId} item={e} key={i}/>)}{editable&&<button onClick={()=>{setUndoRow(t);setNote("")}}>解除核验</button>}</div>}</td></tr>)}</tbody></table></div>:<p>暂无已核交易。</p>}
        <Pager start={Number(query.offset||0)} count={snap.count} change={n=>change({offset:String(n)})}/>
        {editable&&checked.length>0&&<form className="rc-toolbar" onSubmit={e=>{e.preventDefault();void run({action:"topic",ids:checked,name:topicName})}}>
          <label>专题名称<input value={topicName} onChange={e=>setTopicName(e.target.value)} required/></label><button disabled={busy}>保存选中 {checked.length} 笔</button></form>}
        {undoRow&&editable&&<form className="rc-toolbar" onSubmit={e=>{e.preventDefault();void run({action:"undo",ids:[undoRow.master],versions:{[undoRow.master]:undoRow.version},reason:note});setUndoRow(null)}}>
          <label>解除 {undoRow.reference||undoRow.date} 的理由<input required value={note} onChange={e=>setNote(e.target.value)}/></label><button disabled={busy}>解除并退回待核</button><button type="button" onClick={()=>setUndoRow(null)}>取消</button></form>}</>}
      {tab==="review"&&<>{focus&&<div className="rc-match"><div><h3>核对凭证</h3><Details row={focus} project={projectId}/></div><div><h3>比对依据</h3>{choice?<Details row={choice} project={projectId}/>:<p>从下方候选选择另一份凭证。</p>}</div></div>}
        {focus&&<div className="rc-toolbar"><button onClick={reset}>返回待核队列</button>{editable&&<><label>核验理由<input value={note} onChange={e=>setNote(e.target.value)}/></label>
          <button disabled={busy||!note.trim()||!choice||focus.stale||choice.stale} onClick={()=>decide("match",focus,choice)}>确认同笔</button>
          <button disabled={busy||!note.trim()||focus.stale} onClick={()=>decide("independent",focus)}>确认独立交易</button>
          <button disabled={busy||!note.trim()} onClick={()=>decide("hold",focus)}>暂缓</button></>}</div>}
        {snap.candidates.length?<div className="rc-scroll"><table><thead><tr><th>原件位置</th><th>日期 / 流水号</th><th>收付双方</th><th>金额</th><th>核验</th></tr></thead><tbody>{snap.candidates.map(c=><tr key={c.id}><td><Source project={projectId} item={c.evidence}/></td><td>{c.date}<small>{c.reference}</small></td><td>{c.payer} → {c.payee}</td><td>{c.amount} {c.currency}</td><td>{c.stale?"原件已换版":c.transactionId?"已核":c.state==="hold"?"暂缓":"待核"} <button onClick={()=>focus?setChoice(c):compare(c)}>{focus?"对照":"核对"}</button></td></tr>)}</tbody></table></div>:<p>{focus?"没有同额或同流水号的其他凭证。":"暂无待核凭证。"}</p>}
        <Pager start={Number(query.candidateOffset||0)} count={snap.candidateCount} change={n=>change({candidateOffset:String(n)})}/></>}
      {tab==="period"&&<>{periods.length?<div className="rc-scroll"><table><thead><tr>{["账户 / 期间","币种","期初","流入 / 流出","应有期末","单列期末","差额","状态 / 依据"].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{periods.map(p=><tr key={p.id}><td>{p.account}<small>{p.start} 至 {p.end} · {p.observer}</small></td><td>{p.currency}</td><td>{money(p.opening)}</td><td>{money(p.income)} / {money(p.expense)}</td><td>{money(p.expected)}</td><td>{money(p.closing)}</td><td>{money(p.delta)}</td><td>{p.status} {p.missing}{p.overlap?" · 账期重叠":""}<a className="rc-source" href={link(projectId,p)}>原页 · {p.location}</a></td></tr>)}</tbody></table></div>:<p>尚未登记账户对账期间。</p>}</>}
    </>}
    {!snap&&!error&&<p role="status">正在核对原件版本…</p>}
  </section>;
}
function Details({row,project}:{row:Candidate;project:string}){return <><strong>{row.amount} {row.currency} · {kinds[row.direction]}</strong><p>{row.payer} → {row.payee}</p><p>{row.date} · {row.reference||"无流水号"} · {row.observer}</p><Source project={project} item={row.evidence}/><blockquote>{row.evidence.quote}</blockquote></>}
export default function ReconciliationDesk(props:Props){return <Desk key={props.projectId+"/"+props.actorId} {...props}/>}
