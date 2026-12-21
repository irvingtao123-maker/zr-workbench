"use client";

import {useEffect, useRef, useState} from "react";
import type {FormEvent} from "react";
import "./report-desk.css";
import {TeamReports} from "./workboard-project-work";

type Requester=<T>(path:string,body?:object,signal?:AbortSignal)=>Promise<T>;
type RefInfo={fileId:string;etag:string;location?:string;quote?:string;noteId?:string;counter?:boolean};
type FileRef={fileId:string;etag:string;name:string};
type Total={currency:string;income:string;expense:string;internal:string;contract:string;claim:string};
type ReleasedFlow={payer:string;payee:string;currency:string;amount:string;count:number;depth:number};
function flowSummary(f:ReleasedFlow){return `${f.payer} → ${f.payee}　${f.depth?"已归因":"已核划付"} ${f.amount} ${f.currency}　${f.count} 笔`;}
type Snapshot={title:string;findings:{text:string;status:string;refs:RefInfo[]}[];gaps:string[];totals?:Total[];topicTitle?:string};
const sums=(s:Snapshot)=>(s.totals||[]).map(t=>`${t.currency}　实收 ${t.income}　实付 ${t.expense}　内部调拨 ${t.internal}　合同约定 ${t.contract}　待核余额 ${t.claim}`);
type Status="draft"|"approved"|"published"|"withdrawn"|"superseded";
type Row={id:string;title:string;edition:number;cutoff:string;kind?:string;state?:Status};
type Source={id:string;title:string};
type Choice={id:string;name:string};
type List={items:Row[];notes:{id:string;location:string;note:string}[];recipients:Choice[]};
type ViewItem=Row&{snapshot?:Snapshot;origin?:string;sourceId?:string;topicId?:string;version?:number;text?:string;
  publicTitle?:string;summary?:string;attachments:FileRef[];recipient?:string;discussion?:string;gap?:string;
  shareFlow?:boolean;flow?:ReleasedFlow;
  unit?:string;period?:string;materials?:string;reason?:string;basisStatus?:string;publishedAt?:string|null};
const states={draft:"草稿",approved:"已审定",published:"已发布",withdrawn:"已撤回",superseded:"已修订"};
const templates=["线索清单","调查报告","调查令申请稿"];
const errorText=(e:unknown)=>e instanceof Error?e.message:"操作失败，请重试";
const initial=()=>({title:"",kind:templates[0],cutoff:new Date().toLocaleDateString("sv-SE"),origin:"note",sourceId:"",
  topicId:"",discussion:"",gap:"",unit:"",period:"",materials:"",reason:"",recipient:"",publicTitle:"",summary:""});
type Fields=ReturnType<typeof initial>;

function exportReport(item:ViewItem){
  const snap=item.snapshot;
  const body=[item.title,`第 ${item.edition} 版 · 截至 ${item.cutoff}`];
  if(snap){
    body.push(item.kind||"",snap.title,"",...snap.findings.flatMap((f,i)=>[
      `${i+1}. ${f.text}（${f.status}）`,...f.refs.map(r=>`  ${r.counter?"反证":"依据"}　${r.location||"原件"}　${r.quote||""}　文件 ${r.fileId}　版本 ${r.etag}`)]),
      "",item.basisStatus||"",...sums(snap),item.discussion||"",...snap.gaps,item.gap||"");
    if(item.kind==="调查令申请稿") body.push("拟调取单位　"+(item.unit||"待补"),"期间　"+(item.period||"待补"),"材料　"+(item.materials||"待补"),"调查理由　"+(item.reason||"待补"));
  }else body.push("",item.text||"",...(item.flow?[flowSummary(item.flow)]:[]),"",...item.attachments.map(f=>"附件　"+f.name));
  const url=URL.createObjectURL(new Blob(["\uFEFF"+body.join("\n")],{type:"text/plain;charset=utf-8"}));
  const a=document.createElement("a");a.href=url;a.download=item.title.replace(/[/\\]/g,"_")+"-第"+item.edition+"版.txt";a.click();
  window.setTimeout(()=>URL.revokeObjectURL(url),2000);
}

export default function ReportDesk({projectId,actorId,client,editable,manager,request}:{projectId:string;actorId:string;client:boolean;editable:boolean;manager:boolean;request:Requester}){
  const [list,setList]=useState<List>({items:[],notes:[],recipients:[]});
  const [options,setOptions]=useState<Record<string,Source[]>>({});
  const [active,setActive]=useState<ViewItem|null>(null), [base,setBase]=useState<ViewItem|null>(null);
  const [fields,setFields]=useState<Fields>(initial), [form,setForm]=useState(false),[preview,setPreview]=useState(false);
  const [sourceRefs,setSourceRefs]=useState<RefInfo[]>([]),[chosen,setChosen]=useState<string[]>([]);
  const [shareFlow,setShareFlow]=useState(false);
  const [error,setError]=useState(""),[busy,setBusy]=useState(false);
  const latest=useRef(0), identity=useRef(crypto.randomUUID()), lock=useRef(false);
  const params=(extra:Record<string,string>={})=>new URLSearchParams({projectId,expectedActorId:actorId,...extra}).toString();
  const day=base?.cutoff||fields.cutoff;
  async function refresh(){const data=await request<List>("deliveries?"+params());setList(data);}
  useEffect(()=>{
    const controller=new AbortController();
    const read=<T,>(path:string)=>request<T>(path+"?"+params(),undefined,controller.signal);
    void read<List>("deliveries").then(data=>{if(!controller.signal.aborted){setList(data);}}).catch(e=>{if(!controller.signal.aborted)setError(errorText(e));});
    if(!client){
      const q=new URLSearchParams(window.location.search), origin=q.get("origin"), sourceId=q.get("sourceId");
      if(editable&&sourceId&&origin==="fund-flow"){
        setFields({...initial(),origin,sourceId});setForm(true);setShareFlow(false);
      }
      void Promise.all([read<{views?:Source[]}>("investigation"),read<{topics?:Choice[]}>("reconciliation")]).then(([g,c])=>{
        if(controller.signal.aborted)return;
        setOptions({investigation:g.views||[],reconciliation:(c.topics||[]).map(t=>({id:t.id,title:t.name}))});
        const q=new URLSearchParams(window.location.search), o=q.get("origin"), id=q.get("sourceId");
        if(editable&&id&&(o==="investigation"||o==="reconciliation")){setFields({...initial(),origin:o,sourceId:id});setForm(true);}
      }).catch(e=>{if(!controller.signal.aborted)setError(errorText(e));});
    }
    return ()=>{controller.abort();latest.current++;};
  },[projectId,actorId,client,editable,request]);
  useEffect(()=>{
    const controller=new AbortController();
    setSourceRefs([]);
    if(form&&fields.sourceId){
      void request<{refs:RefInfo[]}>("deliveries?"+params({sources:"1",origin:fields.origin,sourceId:fields.sourceId,topicId:fields.topicId}),undefined,controller.signal)
        .then(r=>{if(!controller.signal.aborted)setSourceRefs(r.refs);}).catch(e=>{if(!controller.signal.aborted)setError(errorText(e));});
    }
    return ()=>controller.abort();
  },[form,fields.origin,fields.sourceId,fields.topicId,request,projectId,actorId]);
  async function open(id:string,asClient=false){
    const step=++latest.current;
    setError("");setActive(null);setForm(false);setPreview(asClient);
    try{const r=await request<{item:ViewItem}>("deliveries?"+params({id,...(asClient?{preview:"1"}:{})}));
      if(latest.current===step)setActive(r.item);}catch(e){if(latest.current===step)setError(errorText(e));}
  }
  function edit(item:ViewItem|null){
    ++latest.current;
    const f=initial();if(item) for(const key of Object.keys(f) as (keyof Fields)[]){const value=item[key as keyof ViewItem];if(typeof value==="string")f[key]=value;}
    setFields(f);setBase(item);setChosen(item?.attachments.map(f=>f.fileId)||[]);setShareFlow(item?.shareFlow===true);setActive(null);setPreview(false);setForm(true);setError("");identity.current=crypto.randomUUID();
  }
  async function act(action:string,opts:object){
    if(lock.current)return;lock.current=true;setBusy(true);setError("");
    try{const reply=await request<{id:string}>("deliveries",{projectId,expectedActorId:actorId,requestId:identity.current,action,...opts});
      identity.current=crypto.randomUUID();await refresh();await open(reply.id);
    }catch(e){setError(errorText(e));}finally{lock.current=false;setBusy(false);}
  }
  function save(e:FormEvent){e.preventDefault();void act(base?"revise":"create",{...fields,shareFlow:fields.origin==="fund-flow"&&!!fields.recipient&&shareFlow,attachments:chosen,...(base?{id:base.id,version:base.version}:{})});}
  async function download(){if(!active)return;try{const data=await request<{item:ViewItem}>("deliveries",{action:"export",projectId,expectedActorId:actorId,id:active.id,preview});exportReport(data.item);}catch(e){setError(errorText(e));}}
  const choices=(fields.origin==="note"?list.notes.map(n=>({id:n.id,title:[n.location,n.note].filter(Boolean).join(" · ").slice(0,100)})):options[fields.origin])||[];
  function field(key:keyof Fields,label:string,large=false,required=false){return <label>{label}{large?<textarea value={fields[key]} rows={3} required={required} onChange={e=>setFields({...fields,[key]:e.target.value})}/>:<input value={fields[key]} required={required} onChange={e=>setFields({...fields,[key]:e.target.value})}/>}</label>;}
  const fileLink=(ref:RefInfo)=>"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId,file:ref.fileId,etag:ref.etag,location:ref.location||"",...(ref.noteId?{note:ref.noteId}:{})});
  const deskLink=(view:string,key:string,id:string)=>"/workbench/?"+new URLSearchParams({view,project:projectId,[key]:id});
  const internal=!!active?.snapshot;
  return <>{!client&&!preview&&!form&&<TeamReports projectId={projectId} actorId={actorId} request={request}/>}
  <section className="pw-panel report-desk">
    <header className="pw-spread"><h2>{(client||preview)?"收到的通报":"调查底稿"}</h2>{editable&&!client&&!preview&&<button className="pw-button main" onClick={()=>edit(null)}>新建底稿</button>}</header>
    {error&&<p role="alert" className="pw-status">{error}</p>}
    <div className={preview?"report-preview":"report-columns"}>{!preview&&<nav aria-label={client?"已收通报":"底稿版本"}>
      {list.items.map(i=><button key={i.id} aria-current={active?.id===i.id?"page":undefined} onClick={()=>void open(i.id)}><strong>{i.title}</strong><small>第 {i.edition} 版　{i.state?states[i.state]:i.cutoff}</small></button>)}
      {!list.items.length&&<p className="pw-hint">{client?"暂无发给你的通报。":"暂无调查底稿。"}</p>}</nav>}
    <div>{form?<form onSubmit={save} className="report-form"><h3>{base?"修订底稿":"编制底稿"}</h3>
      <label>文书<select value={fields.kind} onChange={e=>setFields({...fields,kind:e.target.value})}>{templates.map(t=><option key={t}>{t}</option>)}</select></label>
      {field("title","内部标题",false,true)}<label>截至日期<input type="date" required value={fields.cutoff} onChange={e=>setFields({...fields,cutoff:e.target.value})}/></label>
      <label>取材范围<select value={fields.origin} onChange={e=>{setFields({...fields,origin:e.target.value,sourceId:"",topicId:""});setChosen([]);setShareFlow(false);}}><option value="note">阅卷意见</option><option value="investigation">调查视角</option><option value="reconciliation">交易专题</option>{fields.origin==="fund-flow"&&<option value="fund-flow">选中的资金流向</option>}</select></label>
      {fields.origin!=="fund-flow"&&<label>调查依据<select required value={fields.sourceId} onChange={e=>{setFields({...fields,sourceId:e.target.value});setChosen([]);}}><option value="">选择已保存的记录</option>{choices.map(x=><option key={x.id} value={x.id}>{x.title}</option>)}</select></label>}
      {field("discussion","内部意见与反证",true)}{field("gap","待补材料与经办建议",true)}
      {fields.origin==="investigation"&&<label>附交易专题<select value={fields.topicId} onChange={e=>{setFields({...fields,topicId:e.target.value});setChosen([]);}}><option value="">无</option>{(options.reconciliation||[]).map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select></label>}
      {fields.kind==="调查令申请稿"&&<>{field("unit","拟调取单位")}{field("period","期间")}{field("materials","拟调取材料",true)}{field("reason","调查理由",true)}</>}
      <fieldset><legend>客户披露稿</legend><label>接收人<select value={fields.recipient} onChange={e=>setFields({...fields,recipient:e.target.value})}><option value="">仅存内部草稿</option>{list.recipients.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
        {field("publicTitle","对外标题")}{field("summary","获准披露的摘要",true)}
        {fields.origin==="fund-flow"&&fields.recipient&&<label className="report-check"><input type="checkbox" checked={shareFlow} onChange={e=>setShareFlow(e.target.checked)}/>向此人披露选中路径的收付账户、金额及笔数</label>}
        {Array.from(new Map(sourceRefs.map(r=>[r.fileId,r])).values()).map(r=><label key={r.fileId} className="report-check"><input type="checkbox" checked={chosen.includes(r.fileId)} onChange={e=>setChosen(e.target.checked?[...chosen,r.fileId]:chosen.filter(id=>id!==r.fileId))}/>{r.location||r.fileId} · {r.quote?.slice(0,45)||"原件附件"}</label>)}</fieldset>
      <div className="pw-actions"><button className="pw-button main" disabled={busy}>保存底稿</button><button type="button" className="pw-button" onClick={()=>setForm(false)}>取消</button></div>
    </form>:active?<article className="report-paper"><small>{internal?active.kind:"客户通报"}　·　第 {active.edition} 版　·　截至 {active.cutoff||day}</small><h3>{active.title}</h3>
      {active.snapshot?<><h4>{active.snapshot.title}</h4><small>{active.basisStatus}</small>{active.snapshot.findings.map((f,i)=><section key={i}><b>{i+1}. {f.text}</b><small>{f.status}</small>{f.refs.map((r,n)=><a key={n} href={fileLink(r)}>{r.counter?"反证　":""}{r.location||"回看原件"}　{r.quote?.slice(0,80)}</a>)}</section>)}
        {sums(active.snapshot).map(t=><p key={t}>{t}</p>)}
        {active.origin==="investigation"&&<a href={deskLink("investigation","viewId",active.sourceId!)}>打开调查视角</a>}
        {(active.topicId||active.origin==="reconciliation")&&<a href={deskLink("flow","topicId",active.topicId||active.sourceId!)}>打开交易专题</a>}
        <p>{active.discussion}</p>{[...active.snapshot.gaps,active.gap].filter(Boolean).map((g,i)=><p key={i}>待补　{g}</p>)}
        {active.kind==="调查令申请稿"&&<dl>{[["拟调取单位",active.unit],["期间",active.period],["材料",active.materials],["调查理由",active.reason]].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v||"待补"}</dd></div>)}</dl>}
      </>:<><p>{active.text}</p>{active.flow&&<p>{flowSummary(active.flow)}</p>}{active.attachments.map(f=><a key={f.fileId} href={"/workbench-api/managed-source?"+new URLSearchParams({id:f.fileId,etag:f.etag,projectId,expectedActorId:actorId})}>{f.name} · 下载原件（未脱敏）</a>)}</>}
      <div className="pw-actions">{internal&&editable&&<button className="pw-button" onClick={()=>edit(active)}>生成修订版</button>}
        {internal&&active.recipient&&<button className="pw-button" onClick={()=>void open(active.id,true)}>按接收人预览</button>}
        {preview&&!client&&<button className="pw-button" onClick={()=>void open(active.id)}>返回内部稿</button>}
        {internal&&manager&&(active.state!=="approved"||active.recipient)&&(["draft","approved","published"] as Status[]).includes(active.state!)&&<button className="pw-button main" disabled={busy} onClick={()=>void act(active.state==="draft"?"approve":active.state==="approved"?"publish":"withdraw",{id:active.id,version:active.version})}>{active.state==="draft"?"审定此版":active.state==="approved"?"发布给接收人":"撤回通报"}</button>}
        {(!preview||active.publishedAt)&&<button className="pw-button" onClick={()=>void download()}>导出文本</button>}</div></article>:null}</div></div></section></>;
}
