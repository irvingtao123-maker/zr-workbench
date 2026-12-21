"use client";

import {useEffect,useRef,useState,type FormEvent} from "react";
import {useRegister} from "./project-register";
import {fail,sourceHref,taskHref,taskStates,type Request,type Source} from "./workboard-model";
import {caseHref,type CaseCatalog} from "./asset-case-model";
import type {ClaimSnapshot} from "./workboard-claim-progress";
import "./workboard-project-work.css";

type Context = {projectId:string;actorId:string;request:Request};
type Options = Context & {catalog:CaseCatalog|null;feed:ClaimSnapshot};
type Person = {id:string;name:string};
type Movement = {id:string;task:string;title:string;day:string;at:string;actor:string;actorName:string;label:string;note:string;evidence:Source[]};
type Progress = {id:string;day:string;at:string;actorName:string;title:string;kind:string;source:string;note:string;
  taskIds:string[];evidence:Source[]};
type Task = {id:string;title:string;state:string;note:string;reviewerName?:string;assigneeName:string;assigneeId:string;reviewerId?:string;dueDate:string;dueBasis:string;
  overdue?:boolean;evidence:Source[];events:Movement[];gaps:string[]};
export type Work = {id:string;version:number;actor:string;actorName:string;createdAt:string;changedAt:string;description:string;day:string;
  outcome:string;blocker:string;nextStep:string;collaborators:string[];collaboratorNames:string[];task:string;file:string;etag:string;timeId:string;
  product:string;stepId:string;evidence:Source[];history?:Work[]};
const noticeKinds={new:"新增",updated:"变更",expired:"失效"};
type LeadNotice = {id:string;kind:keyof typeof noticeKinds;at:string;day:string;title:string;productId:string;product:string;
  taskId:string;sourceCount:number;evidence:Source[];superseded:boolean};
type Page = {items:Work[];total:number;nextOffset:number|null;tasks:Task[];members?:Person[];sourceUnavailable?:boolean;alerts?:LeadNotice[];progress?:Progress[]};
type WorkPage = Page & {members:Person[];canWrite:boolean};
type Approved = {id:string;reviewerName:string;reviewedAt:string;version:number};
const labels={records:"工作记录",completed:"办结",active:"在办",overdue:"逾期",outcomes:"成果",blockers:"阻碍",nextSteps:"下一步",leads:"新线索"};
const moneyLabels={income:"实收",expense:"实付",refundIn:"收到退款",refundOut:"退回款项",internal:"内部调拨",net:"收付净额",attributed:"下游已归因"};
type CurrencyLine = {currency:string;count:number;pendingCount:number;totals:Record<keyof typeof moneyLabels,string>|null};
type Funds = {start:string;end:string;currencies:CurrencyLine[]};
type Report = Page & {period:string;from:string;to:string;cutoff:string;events:Movement[];summary:Record<keyof typeof labels,number>;
  fingerprint:string;canReview:boolean;versions:Approved[];funds?:Funds|null};
const today=()=>new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
const stamp=(at:string)=>new Date(at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
const pageSize=15;
const identity=({projectId,actorId}:Context)=>({projectId,expectedActorId:actorId});
function query(ctx:Context,values:Record<string,string>,offset=0){
  const params=new URLSearchParams({...identity(ctx),offset:String(offset),limit:String(pageSize)});
  for(const [k,v] of Object.entries(values))if(v)params.set(k,v);
  return "journal?"+params;
}

function useClaimRefresh({projectId,actorId}:Context,refresh:()=>Promise<void>,paused=false){
  useEffect(()=>{
    if(paused)return;
    const update=(e:Event)=>{
      const detail=(e as CustomEvent).detail;
      if(detail?.projectId===projectId&&detail.actorId===actorId)void refresh();
    };
    window.addEventListener("wb:claim-update",update);
    window.addEventListener("wb:evidence-update",update);
    return ()=>{
      window.removeEventListener("wb:claim-update",update);
      window.removeEventListener("wb:evidence-update",update);
    };
  },[refresh,projectId,actorId,paused]);
}

function Sources({project,items}:{project:string;items:Source[]}){
  return <>{items?.map((s,i)=><a className="jw-source" key={i} href={sourceHref(project,s)}>
    {s.name||"查看依据"} · 版本 {s.etag}{s.location&&" · "+s.location}</a>)}</>;
}

function WorkForm({ctx,page,row,finished,cancel}:{ctx:Options;page:WorkPage;row?:Work;finished:(day:string)=>void;cancel:()=>void}){
  const [day,setDay]=useState(row?.day||today());
  const docs=ctx.catalog?.docs||[];
  const oldSource=row?.file&&!docs.some(d=>d.id===row.file&&d.etag===row.etag);
  const [selected,setSelected]=useState(oldSource?"_stale_":row?.file||"");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const last=useRef({body:"",id:""});
  const {data:time}=useRegister<{logs:{id:string;day:string;actor:string;description:string;minutes:number}[]}>(
    ctx.request,"journal?"+new URLSearchParams(identity(ctx)),true);
  const logs=(time?.logs||[]).filter(l=>l.actor===ctx.actorId&&l.day===day);
  const collaborators=page.members.filter(m=>m.id!==ctx.actorId);
  const missing=(row?.collaborators||[]).filter(id=>!collaborators.some(m=>m.id===id));
  async function save(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(busy)return;
    const data=new FormData(e.currentTarget);
    const value=(key:string)=>String(data.get(key)||"").trim();
    if(!value("description")){setError("请填写工作内容。");return;}
    const file=docs.find(d=>d.id===selected);
    if(selected&&!file){setError("请重新选择可用的资料版本。");return;}
    const body={action:"work",...identity(ctx),...(row?{id:row.id,version:row.version}:{}),
      day,description:value("description"),collaborators:data.getAll("collaborators"),outcome:value("outcome"),
      blocker:value("blocker"),nextStep:value("nextStep"),task:value("task"),stepId:value("stepId"),
      product:value("product"),timeId:value("timeId"),file:file?.id||"",etag:file?.etag||""};
    const fingerprint=JSON.stringify(body);
    if(fingerprint!==last.current.body)last.current={body:fingerprint,id:crypto.randomUUID()};
    setBusy(true);setError("");
    try{
      const saved=await ctx.request<{id:string;version:number}>("journal",{...body,requestId:last.current.id});
      if(!saved.id||!saved.version)throw Error("未能确认登记结果，请重试。");
      finished(day);
    }catch(e){setError(fail(e));setBusy(false);}
  }
  return <form onSubmit={save} className="jw-form" aria-label={row?"更正工作":"登记工作"}>
    <fieldset disabled={busy}>
      <div className="jw-row"><label>工作日期<input type="date" value={day} required max={today()} onChange={e=>setDay(e.target.value)}/></label>
        <small>由本人署名，项目团队内部可见</small></div>
      <label>工作内容<textarea name="description" maxLength={2000} rows={2} required autoFocus placeholder="例如，讨论本周待核对的材料和律师分工" defaultValue={row?.description}/></label>
      <details open={!!row}>
        <summary>补充协作人、成果和关联资料（选填）</summary>
        {collaborators.length>0&&<div className="jw-people"><span>协作人</span>{collaborators.map(m=><label key={m.id}>
          <input type="checkbox" name="collaborators" value={m.id} defaultChecked={row?.collaborators.includes(m.id)}/>{m.name}</label>)}</div>}
        {missing.length>0&&<small>部分原协作人已无法选择，历史版本仍保留原记录。</small>}
        <div className="jw-grid">
          <label>工作成果<textarea name="outcome" rows={2} defaultValue={row?.outcome}/></label>
          <label>阻碍与需协调事项<textarea name="blocker" rows={2} defaultValue={row?.blocker}/></label>
          <label>下一步<textarea name="nextStep" rows={2} defaultValue={row?.nextStep}/></label>
          <label>关联待办<select name="task" defaultValue={row?.task}><option value="">不关联</option>
            {page.tasks.map(t=><option key={t.id} value={t.id}>{t.title} · {t.assigneeName}</option>)}</select></label>
          <label>程序节点<select name="stepId" defaultValue={row?.stepId}><option value="">不关联</option>
            {ctx.feed.nodes?.map(n=><optgroup key={n.id} label={n.name}>{n.steps.map(s=><option key={s.id} value={s.id}>{s.title}</option>)}</optgroup>)}</select></label>
          <label>信托产品<input name="product" defaultValue={row?.product} list="jw-products" placeholder="产品名称或期次"/></label>
          <datalist id="jw-products">{ctx.catalog?.products?.map((p,i)=><option key={i} value={p.name}/>)}</datalist>
          <label>关联资料<select value={selected} onChange={e=>setSelected(e.target.value)}>
            <option value="">不关联</option>
            {oldSource&&<option value="_stale_" disabled>原版本失效，请重新选择</option>}
            {docs.map(d=><option key={d.id} value={d.id}>{d.filename||d.title} · {d.etag}</option>)}
          </select></label>
          <label>本人当日工时<select name="timeId" key={day+String(!!time)} defaultValue={row?.day===day?row?.timeId:""}>
            <option value="">不关联</option>
            {row?.timeId&&row.day===day&&!logs.some(l=>l.id===row.timeId)&&<option value={row.timeId}>原工时记录</option>}
            {logs.map(l=><option key={l.id} value={l.id}>{l.minutes} 分钟 · {l.description}</option>)}
          </select></label>
        </div>
      </details>
      <div className="jw-row"><button className="jw-main">{busy?"正在保存…":row?"保存更正":"保存工作"}</button>
        <button type="button" onClick={cancel}>取消</button>{error&&<span role="alert">{error}</span>}</div>
    </fieldset>
  </form>;
}

function WorkDetail({row,page,project}:{row:Work;page:Page;project:string}){
  const task=page.tasks.find(t=>t.id===row.task);
  return <>
    {row.collaborators?.length>0&&<p>协作人　{row.collaborators.map((id,i)=>row.collaboratorNames?.[i]||page.members?.find(m=>m.id===id)?.name||"历史成员").join("、")}</p>}
    {row.outcome&&<p>成果　{row.outcome}</p>}
    {row.blocker&&<p className="jw-risk">需协调　{row.blocker}</p>}
    {row.nextStep&&<p>下一步　{row.nextStep}</p>}
    {row.product&&<p>信托产品　{row.product}</p>}
    {row.timeId&&<a className="jw-source" href={caseHref(project,"projects")+"#work-journal"}>查看工时台账</a>}
    {row.task&&<a className="jw-source" href={taskHref(project,row.task)}>{task?.title||"查看关联待办"}</a>}
    <Sources items={row.evidence} project={project}/>
  </>;
}

function Records({project,page,actorId,edit}:{project:string;page:Page;actorId?:string;edit?:(row:Work)=>void}){
  return <ol className="jw-list">{page.items.map(r=><li key={r.id}>
    <div className="jw-by"><strong>{r.actorName}</strong><time>{r.day}</time></div>
    <div><p>{r.description}</p><WorkDetail row={r} project={project} page={page}/>
      <small>登记于 {stamp(r.createdAt)}{r.version>1&&" · 更正于 "+stamp(r.changedAt)}</small>
      {!!r.history?.length&&<details><summary>历史版本</summary>{r.history.map(h=><section key={h.version}>
        <small>第 {h.version} 版 · {h.day} · {stamp(h.changedAt)}</small>
        <p>{h.description}</p><WorkDetail row={h} page={page} project={project}/></section>)}</details>}
    </div>
    {edit&&r.actor===actorId&&<button onClick={()=>edit(r)}>更正</button>}
  </li>)}</ol>;
}

function Changes({project,events}:{project:string;events:Movement[]}){
  return <ol className="jw-list">{events.map(e=><li key={e.id}>
    <div className="jw-by"><strong>{e.actorName}</strong><time>{stamp(e.at)}</time></div>
    <div><a href={taskHref(project,e.task)}>{e.label} · {e.title}</a>
      {e.note&&<p>{e.note}</p>}<Sources items={e.evidence} project={project}/></div>
  </li>)}</ol>;
}

function ProgressList({project,rows}:{project:string;rows?:Progress[]}){
  if(!rows?.length)return null;
  return <details open={rows.length<=3}>
    <summary>项目进展 · {rows.length} 条</summary>
    <ol className="jw-list">{rows.map(e=><li key={e.id}>
      <div className="jw-by"><strong>{e.actorName||"署名待核"}</strong><time>{e.day}</time></div>
      <div><a href={caseHref(project,"followup",{tab:"events",phase:"all",event:e.id})}>{e.kind} · {e.title}</a>
        {e.note&&<p>{e.note}</p>}<small>{e.source} · 最近登记于 {stamp(e.at)}</small>
        <Sources items={e.evidence} project={project}/></div>
    </li>)}</ol>
  </details>;
}

function LeadNotices({project,page,report=false}:{project:string;page:Page;report?:boolean}){
  if(!page.alerts?.length)return null;
  const tasks=new Map(page.tasks.map(t=>[t.id,t]));
  return <details className="jw-notices"><summary>{report?"期间线索":"财产线索提醒"} · {page.alerts.length} 条</summary>
    <ol className="jw-list">{page.alerts.map(a=>{
      const task=tasks.get(a.taskId);
      const result=task?.state==="done"?[...task.events].reverse().find(e=>e.note&&["办结","提交办理"].includes(e.label)):null;
      return <li key={a.id}><div className="jw-by"><strong>{noticeKinds[a.kind]}</strong><time>{stamp(a.at)}</time></div>
        <div><a href={caseHref(project,"investigation",{caseDesk:"work",assetTab:"public",productId:a.productId,caseProduct:a.product})}>
          {a.product} · {a.title}</a> · {a.sourceCount} 个出处{a.superseded&&" · 已换版"}
          {task?<p><a href={taskHref(project,task.id)}>{task.assigneeName} · {taskStates[task.state]||task.state}</a>
            {result&&" · "+result.note}</p>:<p>待核查</p>}
          <Sources items={task?.evidence||a.evidence} project={project}/>
        </div></li>;
    })}</ol>
  </details>;
}

function TaskSummary({project,task,link=true}:{project:string;task:Task;link?:boolean}){
  return <div className="jw-task">
    <div className="jw-row">{link?<a href={taskHref(project,task.id)}>{task.title}</a>:<strong>{task.title}</strong>}
      <span>{taskStates[task.state]||task.state} · {task.assigneeName}{task.reviewerName&&" · 复核人 "+task.reviewerName}</span>
      <span className={task.overdue?"jw-risk":""}>{task.dueDate?"期限 "+task.dueDate:"期限待核"}{task.dueBasis&&" · "+task.dueBasis}</span></div>
    {task.note&&<p>{task.note}</p>}
    {task.gaps?.length>0&&<p className="jw-risk">{task.gaps.join(" · ")}</p>}
    <Sources items={task.evidence} project={project}/>
  </div>;
}

function Pager({page,offset,go}:{page:Page;offset:number;go:(n:number)=>void}){
  return <footer className="jw-row">
    <span>共 {page.total} 条{page.total>0&&" · 第 "+(Math.floor(offset/pageSize)+1)+" 页"}</span>
    {offset>0&&<button onClick={()=>go(Math.max(0,offset-pageSize))}>上一页</button>}
    {page.nextOffset!=null&&<button onClick={()=>go(page.nextOffset!)}>下一页</button>}
  </footer>;
}

function moneyLine(line:CurrencyLine){
  const totals=line.totals;
  return [line.currency,...(totals?["已核 "+line.count+" 笔",...Object.entries(moneyLabels).map(([key,label])=>
    label+" "+totals[key as keyof typeof moneyLabels])]:[]),line.pendingCount?"待核 "+line.pendingCount+" 条":""].filter(Boolean).join(" · ");
}

function ReportFunds({funds,project}:{funds:Funds;project:string}){
  return <section className="jw-funds" aria-label="项目资金核对">
    <h4>项目资金核对</h4>
    {funds.currencies.length?<><small>按交易日及币种列示，内部调拨与下游归因单列，不计入收付净额。</small>
      {funds.currencies.map(line=><p key={line.currency}>{moneyLine(line)}　<a href={caseHref(project,"investigation",{
        tab:"flow",verifiedScope:"project",flowCurrency:line.currency,flowStart:funds.start,flowEnd:funds.end
      })}>核对{line.currency}图表和明细</a></p>)}</>:<small>本期无可见资金记录。</small>}
  </section>;
}

function saveText(data:Report){
  const values=[data.from+" 至 "+data.to+" · 团队内部汇报","截至 "+stamp(data.cutoff),
    ...Object.entries(labels).map(([key,label])=>label+" "+data.summary[key as keyof typeof labels]),
    ...(data.funds?["","项目资金核对 · "+data.funds.start+" 至 "+data.funds.end,
      ...(data.funds.currencies.length?data.funds.currencies.map(moneyLine):["本期无可见资金记录。"])]:[]),
    ...(data.alerts?.length?["","期间线索",...data.alerts.map(a=>[stamp(a.at),noticeKinds[a.kind],a.product,a.title,a.sourceCount+" 个出处",
        ...a.evidence.map(e=>(e.name||e.fileId)+" · "+e.etag+" · "+e.location)].join("　"))]:[]),
    "","期间工作",...data.items.flatMap(r=>[
      r.day+"　"+r.actorName+"　"+r.description,
      r.outcome&&"成果　"+r.outcome,r.blocker&&"需协调　"+r.blocker,r.nextStep&&"下一步　"+r.nextStep,
      ...r.evidence.map(e=>"依据　"+(e.name||e.fileId)+" · "+e.etag+" · "+e.location)
    ].filter(Boolean)),
    ...(data.progress?["","项目进展 · "+data.progress.length+" 条",...data.progress.flatMap(e=>[
      [e.day,e.actorName,e.kind,e.title,e.note,e.source].filter(Boolean).join("　"),
      ...e.evidence.map(s=>"依据　"+(s.name||s.fileId)+" · "+s.etag+" · "+s.location)
    ])]:[]),
    "","截至期末的待办",...data.tasks.map(t=>[t.title,t.assigneeName,taskStates[t.state]||t.state,t.dueDate||"期限待核",t.note].filter(Boolean).join("　")),
    "","期间流转",...data.events.map(e=>[stamp(e.at),e.actorName,e.title,e.label,e.note].join("　"))];
  const url=URL.createObjectURL(new Blob(["\uFEFF"+values.join("\n")],{type:"text/plain;charset=utf-8"}));
  const a=document.createElement("a");a.href=url;a.download="项目内部汇报-"+data.from+"-"+data.to+".txt";a.click();
  window.setTimeout(()=>URL.revokeObjectURL(url),2000);
}

function ReportBody({ctx}:{ctx:Context}){
  const [period,setPeriod]=useState("week");
  const [day,setDay]=useState(today);
  const [from,setFrom]=useState(today);
  const [to,setTo]=useState(today);
  const [offset,setOffset]=useState(0);
  const [reportId,setVersion]=useState("");
  const [busy,setBusy]=useState(false),[message,setMessage]=useState("");
  const periodQuery:Record<string,string>=period==="range"?{period,from,to}:{period,day};
  const {data,error,refresh}=useRegister<Report>(ctx.request,query(ctx,reportId?{view:"report",reportId}:{view:"report",...periodQuery},offset),busy);
  useClaimRefresh(ctx,refresh,busy);
  function reset(){setOffset(0);setMessage("");setVersion("");}
  async function act(){
    if(busy||!data?.canReview)return;
    setBusy(true);setMessage("");
    try{
      if(reportId){
        const result=await ctx.request<Report>("journal",{...identity(ctx),action:"export-report",reportId});
        saveText(result);
      }else{
        const result=await ctx.request<{id:string;version:number}>("journal",
          {...identity(ctx),action:"approve-report",...periodQuery,fingerprint:data.fingerprint});
        setOffset(0);setVersion(result.id);setMessage("已审定第 "+result.version+" 版，仅供团队内部查阅。");
      }
    }catch(e){setMessage(fail(e));await refresh();}
    finally{setBusy(false);}
  }
  return <section className="jw-report" aria-label="团队内部汇报">
    <fieldset className="jw-row" disabled={busy} onChange={reset}>
      <label>汇报范围<select value={period} onChange={e=>setPeriod(e.target.value)}>
        <option value="week">周报</option><option value="month">月报</option><option value="range">阶段汇报</option>
      </select></label>
      {period==="range"?<>
        <label>起始日期<input type="date" required max={to} value={from} onChange={e=>setFrom(e.target.value)}/></label>
        <label>结束日期<input type="date" required min={from} max={today()} value={to} onChange={e=>setTo(e.target.value)}/></label>
      </>:<label>{period==="week"?"所在周":"所在月"}<input type="date" max={today()} value={day} onChange={e=>setDay(e.target.value)}/></label>}
      <button type="button" onClick={()=>{reset();void refresh();}}>刷新草稿</button>
    </fieldset>
    {reportId&&<button disabled={busy} onClick={reset}>返回当前草稿</button>}
    {message&&<p role="status">{message}</p>}
    {error?<p role="alert">{error}</p>:!data?<p role="status">正在读取团队汇报…</p>:!data.summary?<p role="alert">暂时无法读取汇报。</p>:<>
      <h3>{data.from} 至 {data.to} · {reportId?"已审定":"内部草稿"}</h3>
      <small>全项目 · 截至 {stamp(data.cutoff)}（北京时间） · 团队内部可见。按工作或进展发生日统计，任务流转单列。</small>
      {data.sourceUnavailable&&<p role="alert">暂无法核对全部资料，以下汇总可能不完整。</p>}
      <div className="jw-counts">{Object.entries(labels).map(([key,label])=>
        <span key={key}>{label}<b>{data.summary[key as keyof typeof labels]}</b></span>)}
        {data.progress&&<span>项目进展<b>{data.progress.length}</b></span>}</div>
      <div className="jw-row">
        {data.canReview&&!data.sourceUnavailable&&<button className="jw-main" disabled={busy} onClick={()=>void act()}>{reportId?"导出已审版":"审定内部汇报"}</button>}
        {!reportId&&data.versions?.map(v=><button key={v.id} disabled={busy} onClick={()=>{setVersion(v.id);setOffset(0);setMessage("");}}>
          第 {v.version} 版 · {v.reviewerName} · {stamp(v.reviewedAt)}</button>)}
      </div>
      <LeadNotices project={ctx.projectId} page={data} report/>
      {data.funds&&<ReportFunds project={ctx.projectId} funds={data.funds}/>}
      <h4>期间工作、成果及需协调事项</h4>
      <Records project={ctx.projectId} page={data}/>
      <Pager page={data} offset={offset} go={setOffset}/>
      <ProgressList project={ctx.projectId} rows={data.progress}/>
      <details><summary>截至期末的待办 · {data.tasks.length} 项</summary>
        {data.tasks.map(t=><TaskSummary key={t.id} project={ctx.projectId} task={t}/>)}
      </details>
      <details><summary>期间任务流转 · {data.events.length} 条</summary>
        <Changes project={ctx.projectId} events={data.events}/>
      </details>
    </>}
  </section>;
}

// Keep internal summaries outside the client preview and publication forms.
export function TeamReports(ctx:Context){
  const [open,setOpen]=useState(false);
  return <section className="jw-panel"><header>
    <h2>团队汇报</h2>
    <button aria-expanded={open} onClick={()=>setOpen(!open)}>{open?"收起汇报":"查看周报、月报和阶段汇报"}</button>
  </header>{open&&<ReportBody ctx={ctx}/>}</section>;
}

const unfiltered={from:"",to:"",member:"",task:"",state:""};
export default function ProjectWork(ctx:Options){
  const [filter,setFilter]=useState(unfiltered);
  const [offset,setOffset]=useState(0);
  const [mode,setMode]=useState<"form"|"list"|"report"|"">("");
  const [editing,setEditing]=useState<Work>();
  const [notice,setNotice]=useState("");
  const {request,projectId,actorId}=ctx;
  const {data,error,refresh}=useRegister<WorkPage>(request,query(ctx,{view:"work",...filter},offset),mode==="form");
  const taskId=new URLSearchParams(window.location.search).get("task");
  useClaimRefresh(ctx,refresh,mode==="form");
  function search(values:Partial<typeof filter>){setFilter({...filter,...values});setOffset(0);setNotice("");}
  function form(row?:Work){setNotice("");setMode("form");setEditing(row);}
  function complete(day:string){
    setMode("list");setEditing(undefined);
    setFilter({...unfiltered,from:day,to:day,member:actorId});setOffset(0);
    setNotice(editing?"已保存更正。":"已登记工作。");
    window.dispatchEvent(new CustomEvent("wb:claim-update",{detail:{projectId,actorId}}));
    void refresh();
  }
  const selected=data?.tasks?.find(t=>t.id===taskId);
  const events=(data?.tasks||[]).filter(t=>(!filter.task||t.id===filter.task)&&(!filter.state||t.state===filter.state))
    .flatMap(t=>t.events.filter(e=>(!filter.from||e.day>=filter.from)&&(!filter.to||e.day<=filter.to)&&
      (!filter.member||e.actor===filter.member||t.assigneeId===filter.member||t.reviewerId===filter.member)))
    .sort((a,b)=>b.at.localeCompare(a.at));
  const latest=data?.items?.[0],progress=data?.progress?.[0];
  const latestProgress=progress&&(!latest||progress.day>latest.day||
    (progress.day===latest.day&&progress.at>latest.changedAt));
  useEffect(()=>{
    function show(e:Event){
      const detail=(e as CustomEvent).detail;
      if(detail?.projectId!==projectId||detail?.actorId!==actorId)return;
      if(mode!=="form"){
        setMode("list");setFilter({...unfiltered,member:detail.mine?actorId:""});setOffset(0);setNotice("");
      }
      requestAnimationFrame(()=>document.getElementById("project-work-records")?.scrollIntoView({block:"start"}));
    }
    window.addEventListener("wb:show-work",show);
    return ()=>window.removeEventListener("wb:show-work",show);
  },[projectId,actorId,mode]);
  return <section id="project-work-records" className="jw-panel" aria-label="项目工作记录">
    <header><div>
      <h2>工作记录</h2>
      {!mode&&(progress&&latestProgress?<p className="jw-latest">{progress.day}　{progress.actorName}　进展 · {progress.title}</p>
        :latest&&<p className="jw-latest">{latest.day}　{latest.actorName}　{latest.description}</p>)}
    </div>
    <div className="jw-row">
      {mode!=="form"&&<>
        <button aria-expanded={mode==="list"} onClick={()=>{setMode(mode==="list"?"":"list");search(unfiltered);}}>{mode==="list"?"收起动态":"团队动态"}</button>
        <button aria-expanded={mode==="report"} onClick={()=>{setMode(mode==="report"?"":"report");search(unfiltered);}}>{mode==="report"?"收起汇报":"团队汇报"}</button>
        {data?.canWrite&&<button className="jw-main" onClick={()=>form()}>登记工作</button>}
      </>}
    </div></header>
    {error?<p role="alert">{error} <button onClick={()=>void refresh()}>重试</button><button onClick={()=>search(unfiltered)}>清除筛选</button></p>:!data?<small>正在读取工作记录…</small>:
      !Array.isArray(data.items)?<p role="alert">暂时无法读取工作记录。</p>:<>
      {data.sourceUnavailable&&<p role="alert">资料暂时无法核对，与资料关联的记录可能不完整。</p>}
      {(!mode||mode==="list")&&<LeadNotices project={projectId} page={data}/>}
      {mode==="form"&&data.canWrite&&<WorkForm ctx={ctx} page={data} row={editing}
        cancel={()=>setMode(editing?"list":"")} finished={complete}/>}
      {mode==="list"&&<>
        <div className="jw-row jw-filters">
          <button aria-pressed={filter.member===actorId} onClick={()=>search({member:filter.member===actorId?"":actorId})}>本人工作</button>
          <label>参与人<select value={filter.member} onChange={e=>search({member:e.target.value})}>
            <option value="">全部成员</option>{data.members.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select></label>
          <label>开始日期<input type="date" max={filter.to||today()} value={filter.from} onChange={e=>search({from:e.target.value})}/></label>
          <label>结束日期<input type="date" min={filter.from} max={today()} value={filter.to} onChange={e=>search({to:e.target.value})}/></label>
          <label>待办事项<select value={filter.task} onChange={e=>search({task:e.target.value})}>
            <option value="">全部事项</option>{data.tasks.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select></label>
          <label>事项状态<select value={filter.state} onChange={e=>search({state:e.target.value})}>
            <option value="">全部状态</option>{Object.entries(taskStates).map(([k,label])=><option key={k} value={k}>{label}</option>)}</select></label>
          <button onClick={()=>search(unfiltered)}>清除筛选</button>
        </div>
        {notice&&<p role="status">{notice}</p>}
        {data.items.length?<Records project={projectId} page={data} actorId={actorId} edit={data.canWrite?form:undefined}/>:<p>当前范围内暂无工作记录。</p>}
        <Pager page={data} offset={offset} go={setOffset}/>
        <ProgressList project={projectId} rows={data.progress}/>
        <details><summary>任务流转 · {events.length} 条</summary><Changes project={projectId} events={events}/></details>
      </>}
      {mode==="report"&&<ReportBody ctx={ctx}/>}
      {selected&&!mode&&<TaskSummary task={selected} link={false} project={projectId}/>}
    </>}
  </section>;
}
