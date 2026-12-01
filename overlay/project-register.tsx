"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import "./register.css";

type Request = <T>(path:string, body?:object, signal?:AbortSignal)=>Promise<T>;
type Task = {id:string; title:string; state:string; dueDate:string; nodeTitle:string; assigneeId:string; origin?:string; originNote?:string};
type Log = {id:string; actor:string; actorName:string; team:string; day:string; minutes:number; description:string; task:string|null; version:number};
type Activity = {action:string; at:string; actorName:string; entityId:string; label:string; subject:string; noteFile:string|null};
type Ledger = {logs:Log[]; activity:Activity[]; tasks:Task[]};
type Stage = {stage:string; status:string; note:string; day:string; published:number; version:number};
type Snapshot = {project:string; stages:Stage[]; tasks:Task[]};
type Project = {id:string; name:string; archived:boolean; access:string};
type CalendarEntry = {id:string; projectId:string; title:string; dueDate:string; type:string; status:string};
const stageNames = ["签约","付款","债权申报","合同交付"];
const taskStates:Record<string,string> = {pending:"待办理",submitted:"待复核",returned:"需补正",done:"已完成"};
const fail = (error:unknown)=>error instanceof Error?error.message:"读取失败";
const duration = (minutes:number)=>[Math.floor(minutes/60)?Math.floor(minutes/60)+"小时":"",minutes%60?minutes%60+"分":""].filter(Boolean).join("")||"0小时";
const taskHref = (project:string,id:string)=>"/workbench/?"+new URLSearchParams({view:"followup",project,task:id});
const chinaDate = (when:Date)=>when.toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
function offsetDay(day:string,offset:number){
  const date=new Date(day+"T00:00:00Z");
  date.setUTCDate(date.getUTCDate()+offset);
  return date.toISOString().slice(0,10);
}
function monday(day:string){return offsetDay(day,-((new Date(day+"T00:00:00Z").getUTCDay()+6)%7));}

function useRegister<T>(request:Request, path:string, pause:boolean){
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
      {shown.length?<div className="pw-table-wrap"><table className="pw-table"><thead><tr>{["日期","经办人 / 团队","事项","投入",""].map((t,i)=><th key={i}>{t}</th>)}</tr></thead><tbody>{shown.map(row=><tr key={row.id}><td>{row.day}</td><td>{row.actorName}<small>{row.team}</small></td><td className="wrap">{row.description}{row.task&&<small><a href={taskHref(project.id,row.task)}>查看关联待办</a></small>}</td><td>{duration(row.minutes)}</td><td>{editable&&row.actor===actorId&&<button className="pw-link" onClick={()=>setForm(row)}>更正</button>}</td></tr>)}</tbody></table></div>:<p className="jr-empty">暂无符合条件的工时记录。</p>}
    </>:<><small className="pw-hint">最近 60 条</small>{data.activity.length?<ol className="jr-history">{data.activity.map((a,i)=><li key={i}><time>{new Date(a.at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false})}</time><strong>{a.actorName}</strong><span>{a.label}{a.subject&&" · "+a.subject}</span>{a.noteFile&&<a href={"/workbench/?"+new URLSearchParams({view:"project-files",project:project.id,file:a.noteFile,note:a.entityId})}>查看备注</a>}{(a.action==="review.task"||["node.submit","node.confirm","node.reassign","node.return"].includes(a.action))&&<a href={taskHref(project.id,a.entityId)}>打开待办</a>}{a.action==="cloud.upload"&&<a href={"/workbench/?"+new URLSearchParams({view:"project-files",project:project.id,file:a.entityId})}>查看文件</a>}</li>)}</ol>:<p className="jr-empty">暂无办理记录。</p>}</>}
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

type Slot = {key:string; project:string; title:string; due:string; status:string; source?:string; open:()=>void};
const terminal = new Set(["已完成","已办结","已关闭","已结束","已撤销","已取消","办结"]);
export function OperationsOverview<E extends CalendarEntry>({projects,projectId,actorId,client,today,entries,request,inspect}:
  {projects:Project[];projectId:string;actorId:string;client:boolean;today:string;entries:E[]|null;request:Request;inspect:(entry:E)=>void}){
  const [edit,setEdit]=useState<{project:Project;value:Stage}|null>(null);
  const [choice,setChoice]=useState("period");
  const [date,setDate]=useState("");
  const [expanded,setExpanded]=useState(false);
  const query=new URLSearchParams({expectedActorId:actorId,...(projectId?{projectId}:{})});
  const {data,error,refresh}=useRegister<{projects:Snapshot[]}>(request,"overview?"+query,!!edit);
  const dates=Array.from({length:14},(_,i)=>offsetDay(today,i));
  const allTasks:Slot[]=[], calendar:Slot[]=[];
  const validIds=new Set((data?.projects||[]).map(p=>p.project));
  (data?.projects||[]).forEach(s=>s.tasks.forEach(task=>{
    const item={key:task.id,project:s.project,title:task.title,due:task.dueDate,status:task.state,source:task.origin&&task.originNote?"/workbench/?"+new URLSearchParams({view:"project-files",project:s.project,file:task.origin,note:task.originNote,fromTask:task.id}):undefined,open:()=>location.assign(taskHref(s.project,task.id))};
    allTasks.push(item);if(task.state!=="done")calendar.push(item);
  }));
  entries?.filter(e=>validIds.has(e.projectId)&&e.dueDate&&(e.type==="event"||e.type==="followup")&&!terminal.has(e.status)).forEach(e=>
    calendar.push({key:e.id,project:e.projectId,title:e.title,due:e.dueDate,status:e.status,open:()=>inspect(e)}));
  const overdue=calendar.filter(t=>t.due&&t.due<today);
  const due=calendar.filter(t=>t.due>=today&&t.due<=dates[13]);
  const selected=choice==="period"?due.filter(t=>!date||t.due===date):choice==="overdue"?overdue:allTasks.filter(t=>t.status===choice);
  const list=selected.slice().sort((a,b)=>a.due.localeCompare(b.due)||a.title.localeCompare(b.title,"zh-CN"));
  const pick=(next:string,day="")=>{setChoice(next);setDate(day);setExpanded(false);};
  const projectName=(id:string)=>projects.find(p=>p.id===id)?.name||id;
  return <section className="pw-stack ops-board" aria-label="工作安排">
    {error?<div className="pw-panel" role="alert">{error} <button className="pw-link" onClick={()=>void refresh()}>重新载入</button></div>:!data?<div className="pw-panel" role="status">正在读取工作安排…</div>:<>
      <div className="pw-panel"><div className="pw-spread"><h2>项目里程碑</h2><small className="pw-hint">{projectId?projectName(projectId):"在办项目"}</small></div>
        {data.projects.length?<div className="jr-milestones">{data.projects.map(s=>{
          const p=projects.find(p=>p.id===s.project);
          if(!p)return null;
          const stages=(client?s.stages.map(t=>t.stage):stageNames).map(name=>s.stages.find(t=>t.stage===name)||{stage:name,status:"未登记",day:"",note:"",published:0,version:0});
          return <div className="jr-milestone-row" key={p.id}>{!projectId&&<h3>{p.name}</h3>}{stages.length?<ol>{stages.map(st=><li key={st.stage} data-state={st.status}>
            <button type="button" onClick={()=>setEdit({project:p,value:st})}><i aria-hidden="true"/><strong>{st.stage}</strong><span>{st.status}</span>{st.day&&<small>{st.day}</small>}</button></li>)}</ol>:<p className="jr-empty">暂无已发布的里程碑。</p>}</div>;
        })}</div>:<p className="jr-empty">当前范围暂无在办项目。</p>}</div>
      <div className="pw-panel ops-schedule"><div className="pw-spread"><h2>办事日历</h2><span className="pw-hint">{today} 起 · 14 天</span></div>
        {entries===null?<p className="jr-empty">台账载入后显示到期事项。</p>:<>
        <div className="jr-calendar" aria-label="未来十四天的期限">{dates.map(d=>{
          const count=due.filter(t=>t.due===d).length;
          return <button key={d} className={count?"has-due":""} aria-label={d+"，"+count+"项"} aria-pressed={choice==="period"&&date===d} onClick={()=>pick("period",d)}>
            <small>{d===today?"今天":"日一二三四五六"[new Date(d+"T00:00:00Z").getUTCDay()]}</small><strong>{d.slice(8)}</strong><span>{count?count+"项":"—"}</span></button>;
        })}</div>
        <div className="jr-week-list"><button aria-pressed={choice==="period"&&!date} onClick={()=>pick("period")}>期内 {due.length}</button><button aria-pressed={choice==="overdue"} onClick={()=>pick("overdue")}>已逾期 {overdue.length}</button>
          {Object.entries(taskStates).map(([status,label])=><button key={status} aria-pressed={choice===status} onClick={()=>pick(status)}>{label} {allTasks.filter(t=>t.status===status).length}</button>)}</div>
        {list.length?<ul className="ops-due">{(expanded?list:list.slice(0,6)).map(t=><li key={t.project+t.key}><button onClick={t.open}><time>{t.due}</time><strong>{t.title}</strong><span>{!projectId&&projectName(t.project)+" · "}{taskStates[t.status]||t.status}</span></button>{t.source&&<a className="pw-link" href={t.source}>对应原件</a>}</li>)}</ul>:<p className="jr-empty">{date&&choice==="period"?date+" 无到期事项。":"当前筛选下暂无事项。"}</p>}
        {list.length>6&&<button className="pw-link" onClick={()=>setExpanded(!expanded)}>{expanded?"收起":"全部 "+list.length+" 项"}</button>}
        </>}
      </div>
    </>}
    {edit&&<MilestoneForm stage={edit.value} project={edit.project} editable={!client&&!edit.project.archived&&["editor","manager"].includes(edit.project.access)} onClose={()=>setEdit(null)} save={async(fields)=>{
      await request("overview",{projectId:edit.project.id,expectedActorId:actorId,stage:edit.value.stage,version:edit.value.version,...fields});
      setEdit(null);await refresh();
    }}/>}
  </section>;
}

function MilestoneForm({stage,project,editable,onClose,save}:{stage:Stage;project:Project;editable:boolean;onClose:()=>void;save:(fields:object)=>Promise<void>}){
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
      <label className="pw-wide"><input type="checkbox" name="published" defaultChecked={!!stage.published}/> 对项目委托人发布本条进展</label>
      {error&&<p className="pw-status pw-wide" role="alert">{error}</p>}<button className="pw-button main" disabled={busy}>{busy?"保存中":"保存进展"}</button></form>:
      <div className="jr-read"><strong>{stage.status}</strong><time>{stage.day}</time><p>{stage.note||"暂无进展说明。"}</p></div>}
  </dialog>;
}
