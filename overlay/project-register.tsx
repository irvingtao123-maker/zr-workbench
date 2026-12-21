"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import "./register.css";
import {sourceHref} from "./workboard-model";
import type {Source,Stage} from "./workboard-model";

type Request = <T>(path:string, body?:object, signal?:AbortSignal)=>Promise<T>;
type Task = {id:string; title:string; state:string; dueDate:string; nodeTitle:string; assigneeId:string; origin?:string; originNote?:string};
type Log = {id:string; actor:string; actorName:string; team:string; day:string; minutes:number; description:string; task:string|null; version:number; outcomes?:{id:string;title:string;stage:string;evidence:Source[]}[]};
type Activity = {action:string; at:string; actorName:string; entityId:string; label:string; subject:string; noteFile:string|null};
type Ledger = {logs:Log[]; activity:Activity[]; tasks:Task[]};
type Project = {id:string; name:string; archived:boolean; access:string};
const fail = (error:unknown)=>error instanceof Error?error.message:"读取失败";
const duration = (minutes:number)=>[Math.floor(minutes/60)?Math.floor(minutes/60)+"小时":"",minutes%60?minutes%60+"分":""].filter(Boolean).join("")||"0小时";
const taskHref = (project:string,id:string)=>"/workbench/?"+new URLSearchParams({view:"followup",project,task:id});
const outcomeHref = (project:string,id:string)=>"/workbench/?"+new URLSearchParams({view:"overview",project,wbMilestone:id,wbDetail:id});
const chinaDate = (when:Date)=>when.toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
function offsetDay(day:string,offset:number){
  const date=new Date(day+"T00:00:00Z");
  date.setUTCDate(date.getUTCDate()+offset);
  return date.toISOString().slice(0,10);
}
function monday(day:string){return offsetDay(day,-((new Date(day+"T00:00:00Z").getUTCDay()+6)%7));}

export function useRegister<T>(request:Request, path:string, pause:boolean){
  const [data,setData]=useState<T|null>(null),[error,setError]=useState("");
  const sequence=useRef(0);
  const pending=useRef<AbortController|null>(null);
  const refresh=useCallback(async()=>{
    pending.current?.abort();
    const run=++sequence.current, controller=new AbortController();
    pending.current=controller;
    try{
      const next=await request<T>(path,undefined,controller.signal);
      if(run===sequence.current){setData(next);setError("");}
    }catch(err){if(run===sequence.current&&!controller.signal.aborted){setData(null);setError(fail(err));}}
  },[request,path]);
  useEffect(()=>{setData(null);void refresh();return ()=>{++sequence.current;pending.current?.abort();};},[refresh]);
  useEffect(()=>{
    if(pause)return;
    const update=()=>{if(!document.hidden)void refresh();};
    const timer=window.setInterval(update,30000); window.addEventListener("focus",update);
    return ()=>{window.clearInterval(timer);window.removeEventListener("focus",update);};
  },[refresh,pause]);
  return {data,error,refresh};
}

export function ProjectJournal({project,actorId,editable,request}:{project:Project;actorId:string;editable:boolean;request:Request}){
  const [form,setForm]=useState<Log|"new"|null>(null);
  const [initialTask,setInitialTask]=useState("");
  const [week,setWeek]=useState(""),[team,setTeam]=useState(""),[person,setPerson]=useState("");
  const [mode,setMode]=useState<"time"|"history">("time");
  const query=new URLSearchParams({projectId:project.id,expectedActorId:actorId});
  const {data,error,refresh}=useRegister<Ledger>(request,"journal?"+query,form!==null);
  useEffect(()=>{
    const qs=new URLSearchParams(location.search), task=qs.get("timeTask");
    if(!task||!editable||!data)return;
    if(data.tasks.some(t=>t.id===task)){setInitialTask(task);setForm("new");}
    qs.delete("timeTask");window.history.replaceState(null,"",location.pathname+"?"+qs+"#work-journal");
  },[editable,data]);
  const rows=data?.logs||[];
  const staff=Array.from(new Map(rows.map(r=>[r.actor,r.actorName])).entries());
  const teams=Array.from(new Set(rows.map(r=>r.team))).sort();
  const filtered=rows.filter(r=>(!team||r.team===team)&&(!person||r.actor===person));
  const weeks=Array.from(new Set(filtered.map(r=>monday(r.day)))).sort().reverse();
  const weekly=new Map<string,number>();
  filtered.forEach(r=>{const w=monday(r.day);weekly.set(w,(weekly.get(w)||0)+r.minutes);});
  const recentWeeks=weeks.slice(0,8).reverse();
  const peak=Math.max(1,...recentWeeks.map(w=>weekly.get(w)||0));
  const shown=filtered.filter(r=>!week||monday(r.day)===week);
  const breakdown=new Map<string,number>();
  shown.forEach(r=>breakdown.set(r.team,(breakdown.get(r.team)||0)+r.minutes));
  const largest=Math.max(1,...breakdown.values());
  return <section className="pw-panel jr" id="work-journal" aria-label="工时与办理记录">
    <div className="pw-spread"><h2>工时与办理记录</h2>{editable&&<button className="pw-button main" onClick={()=>{setInitialTask("");setForm("new");}}>登记工时</button>}</div>
    <div className="jr-tabs"><button aria-pressed={mode==="time"} onClick={()=>setMode("time")}>工时明细</button><button aria-pressed={mode==="history"} onClick={()=>setMode("history")}>办理记录</button></div>
    {error?<p role="alert">{error} <button className="pw-link" onClick={()=>void refresh()}>重新载入</button></p>:!data?<p role="status">正在读取台账…</p>:mode==="time"?<>
      <div className="pw-filters"><label>工作周 <select value={week} onChange={e=>setWeek(e.target.value)}><option value="">全部日期</option>{weeks.map(w=><option key={w} value={w}>{w} 至 {offsetDay(w,6).slice(5)}</option>)}</select></label>
        <label>团队 <select value={team} onChange={e=>{setTeam(e.target.value);setWeek("");}}><option value="">全部团队</option>{teams.map(t=><option key={t}>{t}</option>)}</select></label>
        <label>经办人 <select value={person} onChange={e=>{setPerson(e.target.value);setWeek("");}}><option value="">全部人员</option>{staff.map(([id,name])=><option value={id} key={id}>{name}</option>)}</select></label></div>
      {shown.length>0&&<div className="jr-time-summary"><div><span>累计投入</span><strong>{duration(shown.reduce((sum,r)=>sum+r.minutes,0))}</strong></div><div className="jr-team-bars">{Array.from(breakdown).sort((a,b)=>b[1]-a[1]).map(([t,m])=><button key={t} onClick={()=>setTeam(t)}><span>{t}</span><i><b style={{width:(m/largest*100)+"%"}}/></i><em>{duration(m)}</em></button>)}</div></div>}
      {recentWeeks.length>0&&<div className="jr-trend"><div className="pw-spread"><h3>每周投入</h3>{week&&<button className="pw-link" onClick={()=>setWeek("")}>查看全部日期</button>}</div><div className="jr-week-bars">
        {recentWeeks.map(w=><button key={w} aria-pressed={w===week} onClick={()=>setWeek(w===week?"":w)}><em>{duration(weekly.get(w)||0)}</em><i><b style={{height:((weekly.get(w)||0)/peak*100)+"%"}}/></i><span>{w.slice(5)} 当周</span></button>)}</div></div>}
      {shown.length?<div className="pw-table-wrap"><table className="pw-table"><thead><tr>{["日期","经办人 / 团队","事项","投入",""].map((t,i)=><th key={i}>{t}</th>)}</tr></thead><tbody>{shown.map(row=><tr key={row.id}><td>{row.day}</td><td>{row.actorName}<small>{row.team}</small></td><td className="wrap">{row.description}{row.task&&<small><a href={taskHref(project.id,row.task)}>查看关联待办</a></small>}{row.outcomes?.map(outcome=><small key={outcome.id} className="jr-outcomes"><a href={outcomeHref(project.id,outcome.id)}>{outcome.stage} · {outcome.title}</a>{outcome.evidence.map((source,index)=><a key={source.fileId+index} href={sourceHref(project.id,source)}>{source.name||"查看办理凭据"}{source.location&&" · "+source.location}</a>)}</small>)}</td><td>{duration(row.minutes)}</td><td>{editable&&row.actor===actorId&&<button className="pw-link" onClick={()=>setForm(row)}>更正</button>}</td></tr>)}</tbody></table></div>:<p className="jr-empty">暂无符合条件的工时记录。</p>}
    </>:<><small className="pw-hint">最近 60 条</small>{data.activity.length?<ol className="jr-history">{data.activity.map((a,i)=><li key={i}><time>{new Date(a.at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false})}</time><strong>{a.actorName}</strong><span>{a.label}{a.subject&&" · "+a.subject}</span>{a.action.startsWith("milestone.")&&a.entityId&&<a href={outcomeHref(project.id,a.entityId)}>查看履约事项</a>}{a.noteFile&&<a href={"/workbench/?"+new URLSearchParams({view:"project-files",project:project.id,file:a.noteFile,note:a.entityId})}>查看备注</a>}{(a.action==="review.task"||["node.submit","node.confirm","node.reassign","node.return"].includes(a.action))&&<a href={taskHref(project.id,a.entityId)}>打开待办</a>}{a.action==="cloud.upload"&&<a href={"/workbench/?"+new URLSearchParams({view:"project-files",project:project.id,file:a.entityId})}>查看文件</a>}</li>)}</ol>:<p className="jr-empty">暂无办理记录。</p>}</>}
    {form&&data&&<TimeForm key={form==="new"?"new":form.id} log={form==="new"?undefined:form} tasks={data.tasks} initialTask={initialTask} initialTeam={rows.find(r=>r.actor===actorId)?.team||""} onClose={()=>setForm(null)} save={async(fields)=>{
      await request("journal",{projectId:project.id,expectedActorId:actorId,...fields});
      setForm(null);setMode("time");setTeam("");setPerson("");setWeek("");await refresh();
    }}/>}
  </section>;
}

function TimeForm({log,tasks,initialTask,initialTeam,onClose,save}:{log?:Log;tasks:Task[];initialTask:string;initialTeam:string;onClose:()=>void;save:(fields:object)=>Promise<void>}){
  const day=chinaDate(new Date()), dialog=useRef<HTMLDialogElement>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const [key]=useState(()=>crypto.randomUUID());
  useEffect(()=>{dialog.current?.showModal();},[]);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();if(busy)return;
    const data=new FormData(e.currentTarget);
    const minutes=Number(data.get("hours"))*60+Number(data.get("minutes"));
    if(minutes<=0){setError("请输入工时。");return;}
    setBusy(true);setError("");
    try{await save({day:data.get("day"),minutes,team:data.get("team"),task:data.get("task"),description:data.get("description"),...(log?{id:log.id,version:log.version}:{requestId:key})});}
    catch(err){setError(fail(err));}finally{setBusy(false);}
  }
  return <dialog ref={dialog} className="pw-dialog" aria-label={log?"更正工时":"登记工时"} onCancel={e=>{e.preventDefault();if(!busy)onClose();}}>
    <div className="pw-spread"><h2>{log?"更正工时":"登记工时"}</h2><button className="pw-link" disabled={busy} onClick={onClose}>关闭</button></div>
    <form className="pw-form" onSubmit={submit}><label className="pw-field">工作日期<input type="date" required max={day} name="day" defaultValue={log?.day||day}/></label>
    <label className="pw-field">所属团队<input required name="team" maxLength={80} defaultValue={log?.team||initialTeam}/></label>
    <label className="pw-field">小时<input type="number" min="0" max="24" name="hours" required defaultValue={log?Math.floor(log.minutes/60):0}/></label>
    <label className="pw-field">分钟<input type="number" min="0" max="59" name="minutes" required defaultValue={log?log.minutes%60:0}/></label>
    <label className="pw-field pw-wide">工作内容<textarea name="description" maxLength={1000} required defaultValue={log?.description}/></label>
    <label className="pw-field pw-wide">关联待办<select name="task" defaultValue={log?.task??initialTask}><option value="">无</option>{tasks.map(t=><option key={t.id} value={t.id}>{t.nodeTitle} · {t.title}</option>)}</select></label>
    {error&&<p role="alert" className="pw-status pw-wide">{error}</p>}<button disabled={busy} className="pw-button main">{busy?"保存中":"保存工时"}</button></form>
  </dialog>;
}


export function MilestoneForm({stage,project,editable,onClose,save}:{stage:Stage;project:Project;editable:boolean;onClose:()=>void;save:(fields:object)=>Promise<void>}){
  const dialog=useRef<HTMLDialogElement>(null); const [busy,setBusy]=useState(false),[error,setError]=useState("");
  useEffect(()=>{dialog.current?.showModal();},[]);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();if(busy)return;
    const f=new FormData(e.currentTarget);setBusy(true);setError("");
    try{await save({status:f.get("status"),day:f.get("day"),note:f.get("note"),published:f.has("published")});}
    catch(err){setError(fail(err));}finally{setBusy(false);}
  }
  return <dialog ref={dialog} className="pw-dialog" aria-label={stage.stage+"进展"} onCancel={e=>{e.preventDefault();if(!busy)onClose();}}>
    <div className="pw-spread"><h2>{stage.stage}进展</h2><button className="pw-link" disabled={busy} onClick={onClose}>关闭</button></div><p className="pw-hint">{project.name}</p>
    {editable?<form className="pw-form" onSubmit={submit}><label className="pw-field">办理状态<select name="status" defaultValue={stage.status==="未登记"?"未开始":stage.status}>{["未开始","办理中","待确认","已完成"].map(s=><option key={s}>{s}</option>)}</select></label>
      <label className="pw-field">节点日期<input type="date" name="day" defaultValue={stage.day}/></label><label className="pw-field pw-wide">进展说明<textarea name="note" maxLength={600} defaultValue={stage.note}/></label>
      <label className="pw-wide"><input type="checkbox" name="published" defaultChecked={!!stage.published}/> 对本项目全体委托人发布本条历史进展</label>
      {error&&<p className="pw-status pw-wide" role="alert">{error}</p>}<button className="pw-button main" disabled={busy}>{busy?"保存中":"保存进展"}</button></form>:
      <div className="jr-read"><strong>{stage.status}</strong><time>{stage.day}</time><p>{stage.note||"暂无进展说明。"}</p></div>}
    {!!stage.history?.length&&<details className="wb-case-details"><summary>历史登记 · {stage.history.length} 个版本</summary><ol className="wb-case-history">{stage.history.map(row=><li key={row.version}><time>{row.day||"日期未登记"}</time><strong>{row.status}</strong><span>{row.note}</span><small>{row.actorName} · 版本 {row.version}</small></li>)}</ol></details>}
  </dialog>;
}
