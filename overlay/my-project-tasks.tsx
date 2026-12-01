"use client";

import { useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";

type Project = {id:string; name:string; archived:boolean; managedFiles?:boolean};
type Task = {id:string; kind?:"file"|"action"; title:string; assigneeId:string; dueDate:string; state:string; canSubmit:boolean; canReview:boolean};
type Board = {actorId:string; nodes:{id:string; title:string; tasks:Task[];updates?:{at:string;actorName:string;note:string}[]}[]};
type Item = {project:string; node:string; nodeTitle:string; task:Task};

const taskLink=(project:string,task?:string)=>"/workbench/?"+new URLSearchParams(
  task?{view:"followup",project,task}:{view:"followup",project});

type Update={project:string;node:string;title:string;note:string;at:string;actorName:string};
export default function MyProjectTasks({projects,role,actorId,onSessionChange}:{
  projects:Project[];role:string; actorId:string; onSessionChange:()=>void;
}){
  const ids=JSON.stringify(projects.filter(p=>p.managedFiles&&!p.archived).map(p=>p.id));
  const [rows,setRows]=useState<Item[]|null>(null);
  const [updates,setUpdates]=useState<Update[]>([]),[overdue,setOverdue]=useState<{project:string;count:number}[]>([]);
  const client=role==="client",lead=role==="manager"||role==="admin";
  const day=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai"}).format(new Date());
  const [failed,setFailed]=useState(false);
  const [all,setAll]=useState(false),[allUpdates,setAllUpdates]=useState(false);
  useEffect(()=>{
    const projectsToRead:string[]=JSON.parse(ids);
    if(!projectsToRead.length)return;
    let controller:AbortController|undefined;
    async function refresh(){
      controller?.abort();
      const run=new AbortController(); controller=run;
      try{
        const groups=await Promise.all(projectsToRead.map(async project=>{
          const res=await fetch("/workbench-api/case-nodes?"+new URLSearchParams({projectId:project}),{cache:"no-store",signal:run.signal});
          if(res.status===401){if(!run.signal.aborted)onSessionChange();throw new Error();}
          if(!res.ok)throw new Error();
          const board:Board=await res.json();
          if(board.actorId!==actorId){if(!run.signal.aborted)onSessionChange();throw new Error();}
          const overdueCount=board.nodes.flatMap(n=>n.tasks).filter(t=>t.dueDate&&t.dueDate<day&&t.state!=="done").length;
          return {project,overdueCount,updates:board.nodes.flatMap(n=>(n.updates||[]).map(u=>({...u,project,node:n.id,title:n.title}))),items:board.nodes.flatMap(n=>n.tasks.filter(t=>t.canReview||(t.assigneeId===actorId&&t.canSubmit))
            .map(task=>({project,node:n.id,nodeTitle:n.title,task})))};
        }));
        if(run.signal.aborted)return;
        const priority=(t:Task)=>lead&&t.canReview?0:t.dueDate&&t.dueDate<day?1:t.dueDate===day?2:t.state==="returned"?3:4;
        const items=groups.flatMap(g=>g.items).sort((a,b)=>priority(a.task)-priority(b.task)||(a.task.dueDate||"9999").localeCompare(b.task.dueDate||"9999")||a.task.title.localeCompare(b.task.title,"zh-CN"));
        setUpdates(groups.flatMap(g=>g.updates).sort((a,b)=>b.at.localeCompare(a.at)));
        setOverdue(groups.filter(g=>g.overdueCount).map(g=>({project:g.project,count:g.overdueCount})));
        setRows(items);setFailed(false);
      }catch{if(!run.signal.aborted){setRows(null);setFailed(true);}}
    }
    const focus=()=>{if(!document.hidden)void refresh();};
    void refresh();
    const timer=window.setInterval(focus,30000);
    window.addEventListener("focus",focus);
    return ()=>{controller?.abort();clearInterval(timer);window.removeEventListener("focus",focus);};
  },[ids,actorId,onSessionChange,lead,day]);
  if(ids==="[]")return null;
  return <section className="pw-panel pw-worklist" aria-label="我的项目待办">
    <div className="pw-spread"><h2>{client?"我需要办理的事项":lead?"待我办理与复核":"我的项目待办"}</h2>
      {rows&&projects.length===1&&<a className="pw-link" href={taskLink(projects[0].id)}>项目跟进 →</a>}</div>
    {lead&&rows&&overdue.length>0&&<div className="jr-overdue">{overdue.map(p=><a key={p.project} href={"/workbench/?"+new URLSearchParams({view:"followup",project:p.project,scope:"all",due:"overdue"})}>团队逾期 {p.count} 项 →</a>)}</div>}
    {failed?<p role="alert">待办暂未载入，请刷新工作台。</p>:rows===null?<p role="status">正在读取待办…</p>:rows.length===0?
      <p className="pw-hint">当前范围没有需要你办理或复核的事项。</p>:
      <ul className="pw-queue-list">{(all?rows:rows.slice(0,5)).map(({project,nodeTitle,task})=>
        <li key={project+"/"+task.id}><a className="pw-queue-item" href={taskLink(project,task.id)}>
          <span className={"pw-queue-marker"+(task.dueDate&&task.dueDate<day?" pw-queue-overdue":"")}><time dateTime={task.dueDate}>{task.dueDate?task.dueDate.slice(5).replace("-","/"):"—"}</time><small>{task.dueDate&&task.dueDate<day?"已逾期 · ":task.dueDate===day?"今天到期 · ":""}{task.canReview?"待复核":task.state==="returned"?"待补正":task.kind==="file"?"待交材料":"待办理"}</small></span>
          <span className="pw-queue-copy"><strong>{task.title}</strong><small>{[projects.find(p=>p.id===project)?.name,nodeTitle].filter(Boolean).join(" · ")}</small></span><ChevronRight size={15} aria-hidden="true"/>
        </a></li>)}</ul>}
    {!!rows&&rows.length>5&&<button type="button" className="pw-link" aria-expanded={all} onClick={()=>setAll(!all)}>{all?"收起":"查看全部 "+rows.length+" 项"}</button>}
    {client&&rows&&<section className="jr-published"><h3>已发布进展</h3>
      {updates.length?<ul className="jr-history">{(allUpdates?updates:updates.slice(0,3)).map((u,i)=><li key={u.node+u.at+i}><time>{u.at.slice(0,10)}</time><div><strong>{u.title}</strong><p>{u.note}</p><small>{u.actorName}</small></div><a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"followup",project:u.project,node:u.node})}>查看节点</a></li>)}</ul>:<p className="pw-hint">尚无已发布给你的节点进展。</p>}
      {updates.length>3&&<button className="pw-link" onClick={()=>setAllUpdates(!allUpdates)}>{allUpdates?"收起进展":"查看全部进展"}</button>}</section>}
  </section>;
}
