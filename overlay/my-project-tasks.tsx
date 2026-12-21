"use client";

import {useState} from "react";
import {ChevronRight} from "lucide-react";
import {rankTasks, setViewParams, taskHref} from "./workboard-model";
import type {Snapshot} from "./workboard-model";

export default function MyProjectTasks({snapshots,role,today,error,reload}:{snapshots:Snapshot[]|null;role:string;today:string;error:string;reload:()=>void}){
  const [all,setAll]=useState(()=>typeof window!=="undefined"&&new URLSearchParams(location.search).get("wbAll")==="1");
  const [team,setTeam]=useState(()=>typeof window!=="undefined"&&new URLSearchParams(location.search).get("wbScope")==="team");
  const lead=role==="manager"||role==="admin";
  const teamView=lead&&team;
  const rows=rankTasks((snapshots||[]).flatMap(s=>(teamView?s.tasks.filter(t=>t.state!=="done"):s.personal.items).map(task=>({project:s.project,task}))));
  const incomplete=snapshots?.some(s=>s.sourceUnavailable);
  const expired=rows.filter(r=>r.task.dueDate&&r.task.dueDate<today).length;
  const title=teamView?"团队待办":role==="client"?"我需要办理的事项":"我的待办";
  function toggle(){setAll(!all);setViewParams({wbAll:!all?"1":""});}
  return <section className="wb-card wb-inbox" aria-labelledby="wb-inbox-heading">
    <header className="wb-heading"><h2 id="wb-inbox-heading" tabIndex={-1}>{title}</h2>{lead?<label className="wb-scope">范围 <select aria-label="待办范围" value={teamView?"team":"me"} onChange={e=>{setTeam(e.target.value==="team");setAll(false);setViewParams({wbScope:e.target.value,wbAll:""});}}><option value="me">本人</option><option value="team">团队</option></select></label>:<small>{role==="client"?"委托人":"经办律师"}</small>}</header>
    {error?<div role="alert" className="wb-empty">{error} <button className="pw-link" onClick={reload}>重试</button></div>:!snapshots?<p role="status" className="wb-empty">正在读取待办…</p>:<>
      {incomplete&&<p className="wb-notice" role="status">部分关联原件暂未载入，以下为当前可核对的事项。 <button className="pw-link" onClick={reload}>重试</button></p>}
      <div className="wb-inbox-body">
        <div className="wb-total"><span>{teamView?"待办理事项":role==="client"?"待提交与补正":"待办理与复核"}</span>
          <button className="wb-number" aria-controls="wb-task-rows" aria-expanded={all} aria-label={"查看全部 "+rows.length+" 项"} onClick={toggle}>{incomplete&&!rows.length?"—":rows.length}<small>项</small></button>
          {expired>0&&<span className="wb-overdue">逾期 {expired} 项</span>}
          {rows.length>0&&<button className="pw-link wb-all" onClick={toggle} aria-expanded={all} aria-controls="wb-task-rows">{all?"收起列表":"查看全部 "+rows.length+" 项"} <ChevronRight size={14}/></button>}
        </div>
        <ul className="wb-task-list" id="wb-task-rows">{(all?rows:rows.slice(0,5)).map(({project,task:t})=>{
          const due=t.dueDate, label=due?(due<today?"逾期":due===today?"今天":"到期"):"期限待定";
          const action=t.canReview?"待复核":t.state==="returned"?"待补正":t.kind==="file"?"待交材料":"待办理";
          return <li key={project+"/"+t.id}><a id={"wb-task-"+t.id} data-wb-focus="task" href={taskHref(project,t.id)}><span><strong>{t.title}</strong><small>{[t.nodeTitle,action].filter(Boolean).join(" · ")}</small></span><time dateTime={due||undefined} data-late={!!due&&due<today}>{due&&due.slice(5).replace("-","/")+" · "}{label}</time><ChevronRight size={15}/></a></li>;
        })}{rows.length===0&&<li className="wb-empty">{incomplete?"部分待办暂未载入。":teamView?"团队当前没有待办。":"当前没有需要你办理的事项。"}</li>}</ul>
      </div>
    </>}
  </section>;
}
