"use client";

import {useState,type ReactNode} from "react";
import {ArrowRight,ChevronRight,Flag,FileClock,CalendarDays} from "lucide-react";
import {caseHref,type CaseCatalog} from "./asset-case-model";
import type {ClaimSnapshot,ClaimTask} from "./workboard-claim-progress";
import type {Request} from "./workboard-model";
import {taskStates} from "./workboard-model";
import {personalMatches} from "./project-follow";
import ProgressScopePanel,{scopeActivity} from "./workboard-progress-scope";
import "./workboard-project-overview.css";

type Props={feed:ClaimSnapshot;catalog:CaseCatalog|null;request:Request;refresh:()=>Promise<void>;children:ReactNode};
const link=(feed:ClaimSnapshot,params:Record<string,string>={})=>caseHref(feed.project,"followup",params);
const day=()=>new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
const states:Record<string,string>={ready:"提取成功",review:"待核对",partial:"部分可读",restricted:"受限",
  processing:"处理中",queued:"排队中",retry:"待重试",failed:"提取失败",stale:"版本变化"};
const tabs={mine:"我的待办",review:"待我复核",done:"我已完成",records:"我的记录"} as const;
type Tab=keyof typeof tabs;

function ProjectPhases({feed}:{feed:ClaimSnapshot}){
  const phases=Object.entries(feed.phases||{}),current=feed.currentPhase;
  const basis=feed.events.find(e=>e.currentPhase&&e.currentPhase===current);
  const latest=feed.events.find(e=>!e.id.startsWith("task-log-"));
  const nodes=(feed.nodes||[]).filter(n=>current&&n.phase===current);
  return <section className="po-box po-progress" aria-label="项目进度">
    <header><h2>项目进度</h2>
      {basis?<a href={link(feed,{event:basis.id})}><FileClock size={15}/>阶段依据 · {basis.date}</a>:
      feed.canManage?<a href={link(feed,{create:"event"})}>登记项目进展 <ArrowRight size={15}/></a>:<span>阶段尚未登记</span>}
    </header>
    <div className="stagepath po-path" aria-label="项目阶段">
      {phases.map(([id,name],index)=>{
        const active=id===current,items=feed.tasks.filter(t=>t.phase===id&&t.state!=="done");
        const recent=feed.events.find(e=>e.phase===id&&!e.id.startsWith("task-log-"));
        const count=(feed.nodes||[]).filter(n=>n.phase===id).length;
        return <a key={id} href={link(feed,{phase:id})} className="stage po-step" aria-current={active?"step":undefined}>
          <span>{index+1}</span><b>{name}{active&&<em>当前</em>}</b>
          <small title={recent?.title}>{items.length?items.length+" 项未结":recent?.title||count+" 个办理节点"}</small>
        </a>;
      })}
    </div>
    <div className="po-brief"><Flag size={15}/>
      <span>{!current&&"阶段尚未登记。"}{feed.currentStage&&feed.stages?.[feed.currentStage]&&"申报环节 · "+feed.stages[feed.currentStage]+"　"}
        {latest?<a href={link(feed,{event:latest.id})}>{latest.date}　{latest.title}</a>:
        !current?"暂无正式项目进展记录。":basis?.title||"暂无当前阶段进展。"}</span>
      <a href={link(feed,{tab:"events",phase:"all"})}>进展记录 <ArrowRight size={14}/></a>
    </div>
    {nodes.length>0&&<div className="ms-nodes po-nodes" aria-label="本阶段办理">{nodes.map(n=>
      <a className="ms-node" key={n.id} href={link(feed,{phase:n.phase,milestone:n.id})}>{n.name}<ChevronRight size={13}/></a>)}</div>}
  </section>;
}

function showRecords(feed:ClaimSnapshot,mine:boolean){
  window.dispatchEvent(new CustomEvent("wb:show-work",{detail:{projectId:feed.project,actorId:feed.actorId,mine}}));
}

function taskInfo(t:ClaimTask,feed:ClaimSnapshot){
  if(t.state==="done")return t.lastUpdate||t.note||"已确认办结";
  if(t.state==="submitted"&&t.assigneeId===feed.actorId&&!t.review)return "已提交，等待"+(t.reviewerName||"指定人员")+"复核";
  return t.nextStep||t.lastUpdate||t.note||feed.nodes?.find(n=>n.id===t.milestone)?.name||"查看办理要求";
}
function Personal({feed}:{feed:ClaimSnapshot}){
  const [scope,setScope]=useState<Tab>("mine");
  const owned=(s:Exclude<Tab,"records">)=>feed.tasks.filter(t=>personalMatches(t,feed.actorId,s));
  const records=(feed.workRecords||[]).filter(w=>w.actor===feed.actorId);
  const lists={mine:owned("mine").sort((a,b)=>(a.dueDate||"9999").localeCompare(b.dueDate||"9999")),
    review:owned("review"),done:owned("done").sort((a,b)=>(b.doneDate||"").localeCompare(a.doneDate||"")),records};
  const current=lists[scope],total=feed.tasks.filter(t=>!t.review&&t.assigneeId===feed.actorId).length;
  const date=day();
  return <section className="po-box po-personal"><header><h2>我的工作</h2><span>主办已办结 {lists.done.length} / {total} 项</span></header>
    <div className="po-tabs" aria-label="本人工作范围">{(Object.keys(tabs) as Tab[]).map(k=>
      <button key={k} onClick={()=>setScope(k)} aria-pressed={scope===k}>{tabs[k]} <b>{lists[k].length}</b></button>)}</div>
    {scope==="records"&&feed.workUnavailable&&<p className="po-note">部分关联资料暂不可查，记录可能不完整。</p>}
    {scope==="records"?records.slice(0,4).map(w=>
      <button key={w.id} className="po-person" onClick={()=>showRecords(feed,true)}><span><b>{w.description}</b><small>{w.outcome||w.nextStep||w.product}</small></span>
        <span>工作记录</span><time>{w.day}</time><ChevronRight size={14}/></button>)
      :lists[scope].slice(0,4).map(t=>{
        const late=t.state!=="done"&&!!t.dueDate&&t.dueDate<date;
        const due=t.state==="done"?t.doneDate:t.dueDate===date?"今天到期":(late?"已逾期 · ":"")+(t.dueDate||"期限未定");
        return <a className="po-person" key={t.id} href={link(feed,{fpTask:t.id})}>
          <span><b>{t.title}</b><small>{taskInfo(t,feed)}</small></span>
          <span className={"po-badge "+t.state}>{t.displayState==="working"?"办理中":taskStates[t.state]||t.state}</span>
          <time className={late?"po-late":""}>{due}</time><ChevronRight size={14}/></a>;
      })}
    {!current.length&&<div className="po-empty">{({mine:"暂无本人主办的待办",review:"暂无指派给我的复核",done:"暂无本人主办且已确认办结的事项",records:"暂无本人登记的工作记录"})[scope]}
      {scope==="mine"&&feed.canManage&&<a href={link(feed,{create:"task"})}>新建待办 <ArrowRight size={14}/></a>}</div>}
    {current.length>0&&<div className="po-more">{scope==="records"?<button onClick={()=>showRecords(feed,true)}>查看工作记录</button>:
      <a href={link(feed,{fpScope:scope})}>查看全部 {current.length} 项 <ArrowRight size={14}/></a>}</div>}
  </section>;
}

function Activity({feed}:{feed:ClaimSnapshot}){
  const rows=[
    ...scopeActivity(feed).map(r=>({...r,by:r.actor,kind:"专项核查",url:caseHref(feed.project,"overview",{scopeItem:r.itemId})})),
    ...feed.events.map(e=>({id:"event-"+e.id,title:e.title,day:e.date,at:e.at||"",by:e.actorName,kind:e.kind,
      url:e.id.startsWith("task-log-")&&e.taskIds?.[0]?link(feed,{fpTask:e.taskIds[0]}):link(feed,{event:e.id})})),
    ...(feed.workRecords||[]).map(w=>({id:"work-"+w.id,title:w.description,day:w.day,at:w.changedAt,by:w.actorName,kind:"工作记录",
      url:w.task?link(feed,{fpTask:w.task}):""}))
  ].sort((a,b)=>b.day.localeCompare(a.day)||(b.at||"").localeCompare(a.at||""));
  return <section className="po-box po-activity"><header><h2>项目动态</h2>
    <a href={link(feed,{fpView:"timeline"})}>全部进展 <ArrowRight size={14}/></a></header>
    {!rows.length&&<div className="po-empty">暂无正式进展和工作记录</div>}
    {rows.slice(0,4).map(r=>{
      const body=<><b>{r.title}</b><small>{r.day}　{[r.by,r.kind].filter(Boolean).join(" · ")}</small></>;
      return r.url?<a key={r.id} className="po-change" href={r.url}>{body}</a>:
        <button key={r.id} className="po-change" onClick={()=>showRecords(feed,false)}>{body}</button>;
    })}
  </section>;
}

function Sources({feed,catalog}:{feed:ClaimSnapshot;catalog:CaseCatalog}){
  const counts=catalog.processing!;
  const href=(view:string,extra:Record<string,string>={})=>caseHref(feed.project,view,extra);
  const ambiguous=(catalog.products||[]).filter(p=>p.ambiguous).length;
  return <section className="po-box po-data" aria-label="当前项目数据">
    <header><h2>资料处理情况</h2><a href={href("project-files",{mode:"archive"})}>资料归档 <ArrowRight size={14}/></a></header>
    <div className="wb-figures">
      <a href={href("project-files",{mode:"archive"})}><span>项目材料 <ChevronRight size={15}/></span><strong>{counts.total} 份</strong><small>按当前可见文件版本统计</small></a>
      <a href={href("investigation")}><span>产品及期次线索 <ChevronRight size={15}/></span><strong>{counts.products} 个</strong>
        <small>{ambiguous?ambiguous+" 个身份待厘清":"含待核结果，已排除驳回项"}</small></a>
      <a href={href("investigation",{focus:"fields"})}><span>材料关键信息 <ChevronRight size={15}/></span><strong>{counts.fields} 条</strong><small>已核或更正 {counts.confirmed} 条 · 差异 {counts.conflicts} 条</small></a>
    </div>
    <div className="wb-states"><b>文件提取</b>
      {Object.entries(counts.states).sort(([a],[b])=>Object.keys(states).indexOf(a)-Object.keys(states).indexOf(b)).map(([state,n])=>
        <a key={state} href={href("project-files",{mode:"archive",extraction:state})}>{states[state]||state} {n} 份</a>)}
      {!counts.total&&<span>暂无可见材料</span>}
    </div>
  </section>;
}

export default function ProjectOverview({feed,catalog,request,refresh,children}:Props){
  const active=feed.progressScope?.items.some(item=>item.status!=="withdrawn");
  const sources=catalog?.processing&&<Sources feed={feed} catalog={catalog}/>;
  return <div className="cp-shell daily-home po-root">
    <ProjectPhases feed={feed}/>
    {!active&&sources}
    <ProgressScopePanel feed={feed} request={request} refresh={refresh}/>
    <div className="po-pair"><Personal feed={feed}/><Activity feed={feed}/></div>
    {active&&sources}
    <div className="po-support">
      <div className="po-support-head"><strong>日程与办理依据</strong><a href={link(feed,{tab:"dates"})}><CalendarDays size={15}/>项目日历</a></div>
      {children}
    </div>
  </div>;
}
