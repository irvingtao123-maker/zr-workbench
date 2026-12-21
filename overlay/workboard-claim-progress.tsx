"use client";

import {useEffect,useRef,type ReactNode} from "react";
import {useRegister} from "./project-register";
import {type Request,type Source,validDay} from "./workboard-model";
import type {Position,Milestone} from "./workboard-phase";
import {mountReference} from "./workboard-reference";
import {progressContext} from "./workboard-phase";
import ProjectWork,{type Work} from "./workboard-project-work";
import ProjectOverview from "./workboard-project-overview";
import type {CaseCatalog} from "./asset-case-model";
import type {ProgressScope} from "./workboard-progress-scope";
import ProjectFollow,{shouldUseProjectFollow} from "./project-follow";

type FileOption={id:string;etag:string;name:string;sourcePath?:string};
export type ProgressEvent=Position&{id:string;title:string;stage:string;kind:string;date:string;source:string;note:string;
  currentPhase:string;filedAmount:string;revisions?:ProgressEvent[];at?:string;
  scheduled:string;currentStage:string;actorName:string;disclosed:boolean;evidence:Source[];taskIds:string[];
  revision?:number;editable:boolean};
export type ClaimTask=Position&{claimTask?:boolean;id:string;node:string;title:string;stage:string;state:string;displayState:string;version:number;kind:string;reviewerId:string|null;editable:boolean;disclosed:boolean;needsClient:boolean;note:string;dueDate:string;autoAssigned?:boolean;
  review?:{id:string;opinionId:string;version:string;text:string;status:string;decision:string};
  doneDate?:string;lastDate?:string;lastUpdate?:string;nextStep?:string;products?:string[];reviewerName?:string;scopeItemIds?:string[];
  dueBasis:string;assigneeId:string;assigneeName:string;eventId:string;evidence:Source[];canOpenBoard:boolean;canSubmit:boolean;canReview:boolean};
export type ClaimSnapshot={actorName?:string;project:string;currentStage:string;stages:Record<string,string>;canManage:boolean;client:boolean;
  canAdvise?:boolean;reviews?:ClaimTask[];
  progressScope?:ProgressScope;workRecords?:Work[];workUnavailable?:boolean;
  currentPhase:string;phases:Record<string,string>;nodes:Milestone[];
  actorId:string;events:ProgressEvent[];tasks:ClaimTask[];people:{id:string;name:string;role:string;canReview?:boolean}[];files:FileOption[]};
type Props={projectId:string;actorId:string;request:Request;home?:boolean;children?:ReactNode};


export default function ClaimProgress({projectId,actorId,request,home=false,children}:Props){
  const search=typeof window==="undefined"?"":window.location.search;
  const params=new URLSearchParams(search);
  const editing=!home&&params.has("create");
  const legacy=!home&&(params.has("node")||params.get("legacy")==="1"||params.has("file")&&!editing||
    params.has("scope")&&!["mine","all","open","done"].includes(params.get("scope")||""));
  const host=useRef<HTMLDivElement>(null);
  const query=new URLSearchParams({projectId,expectedActorId:actorId});
  const {data:feed,error,refresh}=useRegister<ClaimSnapshot>(request,"claim-progress?"+query+(editing?"&includeFiles=1":""),editing);
  const catalog=useRegister<CaseCatalog>(request,"case-catalog?"+query,!home||editing);
  const refreshSources=catalog.refresh;
  useEffect(()=>{
    const update=(e:Event)=>{
      const detail=(e as CustomEvent).detail;
      if(!editing&&detail?.projectId===projectId&&detail.actorId===actorId)void refreshSources();
    };
    window.addEventListener("wb:evidence-update",update);
    return ()=>window.removeEventListener("wb:evidence-update",update);
  },[projectId,actorId,editing,refreshSources]);
  const docs=catalog.data;
  const projectList=!home&&!feed?.client&&!editing&&!legacy&&shouldUseProjectFollow(params);
  const loaded=!!docs||!!catalog.error;
  useEffect(()=>{const update=(e:Event)=>{const detail=(e as CustomEvent).detail;
    if(!editing&&detail?.actorId===actorId&&detail?.projectId===projectId)void refresh();};
    window.addEventListener("wb:claim-update",update);return()=>window.removeEventListener("wb:claim-update",update);},[editing,actorId,projectId,refresh]);
  useEffect(()=>{
    const el=host.current;
    if(!el||projectList||!feed||!loaded||feed.actorId!==actorId||feed.project!==projectId||docs&&docs.actorId!==actorId)return;
    const q=Object.fromEntries(new URLSearchParams(search));
    if(q.tab==="calendar")q.tab="dates";
    if(q.who==="me")q.scope="mine";
    if(q.file&&!q.doc)q.doc=q.file;
    if(!validDay(q.day))delete q.day;
    if(q.day&&!q.month)q.month=q.day.slice(0,7);
    const open=Array.from(el.querySelectorAll("details[open] summary")).map(d=>d.textContent);
    mountReference(el,progressContext(withReviews(feed),docs,q,request),home);
    for(const d of el.querySelectorAll("details"))if(open.includes(d.querySelector("summary")?.textContent||""))d.open=true;
  },[search,home,actorId,projectId,request,feed,docs,loaded,projectList]);
  if(!feed||!loaded)return <section role="status">{error?<>{error} <button onClick={()=>void refresh()}>重试</button></>:"正在读取项目进展…"}</section>;
  if(feed.actorId!==actorId||feed.project!==projectId||docs&&docs.actorId!==actorId)return <p role="alert">账号或项目已变化，请刷新工作台。</p>;
  const task=feed.tasks.find(t=>t.id===params.get("task"));
  const combined=withReviews(feed);
  const reference=<div ref={host} style={{display:"contents"}}/>;
  return <>{catalog.error&&<p role="alert">{catalog.error} <button onClick={()=>void catalog.refresh()}>重试</button></p>}
    {home&&!feed.client&&<ProjectOverview feed={combined} catalog={docs} request={request} refresh={refresh}>{reference}</ProjectOverview>}
    {projectList&&<ProjectFollow feed={combined} catalog={docs} request={request}/>}
    {!feed.client&&!editing&&!legacy&&<ProjectWork projectId={projectId} actorId={actorId} request={request} feed={feed} catalog={docs}/>}
    {(feed.client||!home&&!projectList)&&reference}
    {!editing&&!home&&(legacy||task?.canOpenBoard)&&<div id="jw-handoff">{children}</div>}</>;
}


function withReviews(feed:ClaimSnapshot):ClaimSnapshot{
  if(!feed.reviews?.length||feed.client)return feed;
  const tasks=[...feed.tasks,...feed.reviews].sort((a,b)=>
    Number(a.state==="done")-Number(b.state==="done")||
    (a.dueDate||"9999").localeCompare(b.dueDate||"9999")||Number(b.canReview)-Number(a.canReview));
  const events=feed.events.map(e=>{
    const linked=feed.reviews!.filter(t=>t.eventId===e.id);
    return linked.length?{...e,taskIds:[...e.taskIds,...linked.map(t=>t.id)]}:e;
  });
  return {...feed,tasks,events};
}
