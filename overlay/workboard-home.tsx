"use client";

import {useEffect,useRef,useState} from "react";
import MyProjectTasks from "./my-project-tasks";
import WorkCalendar from "./workboard-calendar";
import Milestones from "./workboard-milestones";
import {setViewParams} from "./workboard-model";
import type {Request,Snapshot,Stage,Project,CalendarEntry} from "./workboard-model";
import {useRegister,MilestoneForm} from "./project-register";
import "./workboard-layout.css";

export default function WorkboardHome<E extends CalendarEntry>({projects,projectId,actorId,role,entries,retryEntries,request,inspect}:
  {projects:Project[];projectId:string;actorId:string;role:string;entries:E[]|null;retryEntries:()=>void;request:Request;inspect:(entry:E)=>void}){
  const [edit,setEdit]=useState<{project:Project;value:Stage}|null>(null);
  const [selection,setSelection]=useState(()=>typeof window==="undefined"?"":new URLSearchParams(location.search).get("wbMilestone")||"");
  const [day,setDay]=useState(()=>new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"}));
  const container=useRef<HTMLDivElement>(null);
  const query=new URLSearchParams({expectedActorId:actorId,...(projectId?{projectId}:{})});
  const {data,error,refresh}=useRegister<{projects:Snapshot[]}>(request,"overview?"+query,!!edit);
  const snapshots=data?.projects||null;
  useEffect(()=>{
    const tick=()=>setDay(new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"}));
    const timer=window.setInterval(tick,30000);document.addEventListener("visibilitychange",tick);
    return ()=>{window.clearInterval(timer);document.removeEventListener("visibilitychange",tick);};
  },[]);
  useEffect(()=>{
    const root=container.current;
    if(!root||!snapshots)return;
    const prior=window.history.state?.workboardFocus;
    if(!prior||prior.actor!==actorId)return;
    const target=document.getElementById(prior.id)||document.getElementById(prior.fallback);
    if(target&&root.contains(target)){target.focus({preventScroll:true});window.history.replaceState({...window.history.state,workboardFocus:null},"");}
  },[snapshots,actorId]);
  function selectCase(project:string,id:string){
    setSelection(id);setViewParams({wbMilestone:id});
    const section=document.getElementById("wb-stages-"+project);
    section?.scrollIntoView({block:"nearest"});section?.querySelector<HTMLElement>("h2")?.focus({preventScroll:true});
  }
  return <div className="wb-home" ref={container} onClickCapture={e=>{
    const link=e.target instanceof Element?e.target.closest<HTMLElement>("[data-wb-focus]"):null;
    if(link?.id){const group=link.dataset.wbFocus;window.history.replaceState({...window.history.state,workboardFocus:{actor:actorId,id:link.id,fallback:group==="task"?"wb-inbox-heading":group==="calendar"?"wb-calendar-heading":"wb-milestones-heading"}},"");}
  }}>
    <MyProjectTasks snapshots={snapshots} error={error} reload={()=>void refresh()} role={role} today={day}/>
    <WorkCalendar snapshots={snapshots} entries={entries} retryEntries={retryEntries} today={day} onInspect={inspect} onCase={selectCase} error={error} reload={()=>void refresh()}/>
    {snapshots?snapshots.map(s=>{const p=projects.find(p=>p.id===s.project);return p&&<Milestones key={p.id} project={p} actor={actorId} client={role==="client"} snapshot={s} selection={selection} onSelect={setSelection} request={request} refresh={refresh} onLegacy={value=>setEdit({project:p,value})}/>;}):
      <section className="wb-card wb-milestones"><header className="wb-heading"><h2>项目里程碑</h2></header>{error?<p role="alert">{error} <button className="pw-link" onClick={()=>void refresh()}>重试</button></p>:<p role="status" className="wb-empty">正在读取履约进展…</p>}</section>}
    {role==="client"&&snapshots?.some(s=>s.updates?.length)&&<section className="wb-card wb-updates"><header className="wb-heading"><h2>已发布的节点进展</h2></header>{snapshots.map(s=>s.updates?.map((u,i)=><p key={s.project+u.node+i}><a href={"/workbench/?"+new URLSearchParams({view:"followup",project:s.project,node:u.node})}>{u.title}</a>　{u.note} <small>{u.at.slice(0,10)}</small></p>))}</section>}
    {edit&&<MilestoneForm stage={edit.value} project={edit.project} editable={role!=="client"&&!edit.project.archived&&["editor","manager"].includes(edit.project.access)} onClose={()=>setEdit(null)} save={async(fields)=>{
      await request("overview",{projectId:edit.project.id,expectedActorId:actorId,stage:edit.value.stage,version:edit.value.version,...fields});setEdit(null);await refresh();
    }}/>}
  </div>;
}
