"use client";

import {useMemo,useState} from "react";
import {ChevronRight,FileText} from "lucide-react";
import {money,states} from "./asset-agent-model";
import type {DeskSnapshot,Fact,Product,Source} from "./asset-agent-model";
import {dispositionDockets,dispositionSources} from "./asset-disposition-model";
import "./asset-disposition-view.css";

type Props={
  records:Fact[];products:Product[];tasks:DeskSnapshot["linkedTasks"];assignees:DeskSnapshot["assignees"];
  project:string;selectedId?:string;select:(id:string)=>void;clearSelection?:()=>void;href:(s:Source,factId:string)=>string;
  focusId?:string;focusAsset?:(factId:string)=>void;
};

function EvidenceLinks({fact,href}:{fact:Fact;href:Props["href"]}){
  const sources=dispositionSources(fact);
  if(!sources.length)return null;
  const link=(s:Source)=><a key={JSON.stringify([s.fileId,s.etag,s.location,s.quote])} href={href(s,fact.id)}><FileText size={13} aria-hidden="true"/>{s.name}{s.location&&" · "+s.location}</a>;
  return <div className="dp-sources">{link(sources[0])}{sources.length>1&&<details>
    <summary>其他引用 {sources.length-1}</summary>{sources.slice(1).map(link)}
  </details>}</div>;
}

export function DispositionView({records,products,tasks,assignees,project,selectedId,select,clearSelection,focusId,focusAsset,href}:Props){
  const dockets=useMemo(()=>dispositionDockets(records,products,tasks),[records,products,tasks]);
  const [openId,setOpenId]=useState("");
  const choice=dockets.find(d=>selectedId&&d.rows.some(f=>f.id===selectedId))
    ||dockets.find(d=>focusId&&d.rows.some(f=>f.id===focusId))||dockets.find(d=>d.id===openId)||dockets[0];
  if(!choice)return <p className="aa-empty">当前范围暂无处置记录。</p>;
  const named=dockets.filter(d=>d.identified),loose=dockets.filter(d=>!d.identified);
  function open(id:string,factId:string){
    setOpenId(id);
    if(focusAsset)focusAsset(factId);
    else if(selectedId)clearSelection?.();
  }
  const taskHref=(id:string)=>"/workbench/?"+new URLSearchParams({view:"followup",project,task:id});
  return <section className="dp-docket" aria-label="按标的查看处置">
    <nav className="dp-index" aria-label="处置标的目录">
      {named.length>0&&<div className="dp-index-group"><h3>标的 <span>{named.length}</span></h3>
        {named.map(d=><button type="button" key={d.id} aria-pressed={choice.id===d.id} onClick={()=>open(d.id,d.rows[0].id)}>
          <strong>{d.name}</strong><small>{d.owner}</small><span>{d.rows.length} 条记录</span>
        </button>)}</div>}
      {loose.length>0&&<div className="dp-index-group dp-unassigned"><h3>待匹配记录 <span>{loose.length}</span></h3>
        {loose.map(d=><button type="button" key={d.id} aria-pressed={choice.id===d.id} onClick={()=>open(d.id,d.rows[0].id)}>
          <strong>{d.rows[0].label}</strong><small>{d.rows[0].sources[0]?.name||d.owner}</small></button>)}</div>}
    </nav>
    <section className="dp-case" aria-label="处置经过">
      <header className="dp-case-heading">
        <h3>{choice.identified?choice.name:"标的待核"}</h3>
        <p>{choice.owner}{choice.documents>0&&" · "+choice.documents+" 份原件"}</p>
      </header>
      {choice.openTasks.length>0&&<section className="dp-next" aria-label="待办理"><h4>待办理</h4>
        <ul>{choice.openTasks.map(t=><li key={t.task}><a href={taskHref(t.task)}>{t.title}<ChevronRight size={13}/></a>
          <small>{[assignees.find(a=>a.id===t.assigneeId)?.name,t.dueDate&&t.dueDate+" 到期",t.state==="submitted"?"待复核":t.state==="returned"?"已退回":""].filter(Boolean).join(" · ")}</small>
        </li>)}</ul></section>}
      <ol className="dp-timeline">
        {choice.days.map(({day,events})=><li key={day||"undated"} className={!day?"dp-undated":undefined}>
          <div className="dp-day">{day?<time dateTime={day}>{day}</time>:<span>日期待核</span>}</div>
          <div className="dp-day-events">{events.map(f=><article key={f.id} data-status={f.status} data-selected={f.id===selectedId}>
            <header><div><button type="button" className="dp-event" aria-pressed={f.id===selectedId} onClick={()=>select(f.id)}>{f.label}</button>
              <span className="dp-status">{states[f.status]||"待核"}</span></div>
              {f.amount&&<strong className="dp-amount">{money(f.amount)} <small>{f.currency==="CNY"?"元":f.currency||"币种待核"}</small></strong>}
            </header>
            <EvidenceLinks fact={f} href={href}/>
            {tasks?.[f.id]?.state==="done"&&<a className="dp-finished" href={taskHref(tasks[f.id].task)}>已办结 · {tasks[f.id].title}</a>}
          </article>)}</div>
        </li>)}
      </ol>
    </section>
  </section>;
}
