"use client";

import { useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";

type Project = {id:string; name:string; archived:boolean; managedFiles?:boolean};
type Task = {id:string; title:string; assigneeId:string; dueDate:string; state:string; canSubmit:boolean; canReview:boolean};
type Board = {actorId:string; nodes:{id:string; title:string; tasks:Task[]}[]};
type Item = {project:string; node:string; nodeTitle:string; task:Task};

const taskLink=(project:string,task?:string)=>"/workbench/?"+new URLSearchParams(
  task?{view:"followup",project,task}:{view:"followup",project});

export default function MyProjectTasks({projects,actorId,onSessionChange}:{
  projects:Project[]; actorId:string; onSessionChange:()=>void;
}){
  const ids=JSON.stringify(projects.filter(p=>p.managedFiles&&!p.archived).map(p=>p.id));
  const [rows,setRows]=useState<Item[]|null>(null);
  const [failed,setFailed]=useState(false);
  const [all,setAll]=useState(false);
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
          if(res.status===401){if(!run.signal.aborted)onSessionChange();return [];}
          if(!res.ok)throw new Error();
          const board:Board=await res.json();
          if(board.actorId!==actorId){if(!run.signal.aborted)onSessionChange();return [];}
          return board.nodes.flatMap(n=>n.tasks.filter(t=>t.canReview||(t.assigneeId===actorId&&t.canSubmit))
            .map(task=>({project,node:n.id,nodeTitle:n.title,task})));
        }));
        if(run.signal.aborted)return;
        const items=groups.flat().sort((a,b)=>(a.task.dueDate||"9999").localeCompare(b.task.dueDate||"9999")||a.task.title.localeCompare(b.task.title,"zh-CN"));
        setRows(items);setFailed(false);
      }catch{if(!run.signal.aborted){setRows(null);setFailed(true);}}
    }
    const focus=()=>{if(!document.hidden)void refresh();};
    void refresh();
    const timer=window.setInterval(focus,30000);
    window.addEventListener("focus",focus);
    return ()=>{controller?.abort();clearInterval(timer);window.removeEventListener("focus",focus);};
  },[ids,actorId,onSessionChange]);
  if(ids==="[]")return null;
  return <section className="pw-panel pw-worklist" aria-label="我的项目待办">
    <h2>我的项目待办</h2>
    {failed?<p role="alert">待办暂未载入，请刷新工作台。</p>:rows===null?<p role="status">正在读取待办…</p>:rows.length===0?
      <p className="pw-hint">当前范围没有需要你办理或复核的事项。</p>:
      <ul className="pw-queue-list">{(all?rows:rows.slice(0,5)).map(({project,nodeTitle,task})=>
        <li key={project+"/"+task.id}><a className="pw-queue-item" href={taskLink(project,task.id)}>
          <span className="pw-queue-marker"><time dateTime={task.dueDate}>{task.dueDate?task.dueDate.slice(5).replace("-","/"):"—"}</time><small>{task.canReview?"待复核":task.state==="returned"?"待补正":"待办理"}</small></span>
          <span className="pw-queue-copy"><strong>{task.title}</strong><small>{[projects.find(p=>p.id===project)?.name,nodeTitle].filter(Boolean).join(" · ")}</small></span><ChevronRight size={15} aria-hidden="true"/>
        </a></li>)}</ul>}
    {!!rows&&rows.length>5&&<button type="button" className="pw-link" aria-expanded={all} onClick={()=>setAll(!all)}>{all?"收起":"查看全部 "+rows.length+" 项"}</button>}
  </section>;
}
