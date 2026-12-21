"use client";

import {useState} from "react";
import {ChevronLeft,ChevronRight,RotateCcw} from "lucide-react";
import {offsetDay,offsetMonth,setViewParams,taskHref,validDay} from "./workboard-model";
import type {CalendarEntry,DayEvent,Snapshot} from "./workboard-model";

const terminal=new Set(["已完成","已办结","已关闭","已结束","已撤销","已取消","办结"]);
type CalendarRow<E> = DayEvent & {project:string; entry?:E};
type Props<E>={snapshots:Snapshot[]|null; entries:E[]|null; retryEntries:()=>void; today:string; onInspect:(e:E)=>void; error:string; reload:()=>void; onCase:(project:string,id:string)=>void};
export default function WorkCalendar<E extends CalendarEntry>({snapshots,entries,retryEntries,today,onInspect,error,reload,onCase}:Props<E>){
  const query=typeof window==="undefined"?null:new URLSearchParams(location.search);
  const [selected,setSelected]=useState(()=>{const d=query?.get("wbDay")||"";return validDay(d)?d:"";});
  const [month,setMonth]=useState(()=>query?.get("wbMonth")==="1");
  const [anchor,setAnchor]=useState(()=>{const d=query?.get("wbAnchor")||"";return validDay(d)?d:selected||today;});
  const [showAll,setShowAll]=useState(false);
  function navigate(day:string,point:string,monthly=month){
    setSelected(day);setAnchor(point);setMonth(monthly);setShowAll(false);
    setViewParams({wbDay:day,wbAnchor:point,wbMonth:monthly?"1":""});
  }
  const first=anchor.slice(0,7)+"-01", gridStart=offsetDay(first,-((new Date(first+"T00:00:00Z").getUTCDay()+6)%7));
  const firstDay=month?gridStart:offsetDay(anchor,-7);
  const dates=Array.from({length:month?42:15},(_,i)=>offsetDay(firstDay,i));
  const firstColumn=(new Date(firstDay+"T00:00:00Z").getUTCDay()+6)%7+1;
  const start=month?first:offsetDay(anchor,-7),end=month?offsetDay(offsetMonth(first,1),-1):offsetDay(anchor,7);
  const projects=new Set((snapshots||[]).map(s=>s.project));
  const rows:CalendarRow<E>[]=(snapshots||[]).flatMap(s=>(s.calendar||[]).map(e=>({...e,project:s.project})));
  for(const e of entries||[]){
    if(projects.has(e.projectId)&&e.dueDate&&(e.type==="event"||e.type==="followup")&&!terminal.has(e.status))
      rows.push({id:"entry-"+e.id,project:e.projectId,kind:"deadline",title:e.title,day:e.dueDate,label:"台账期限",basis:e.source,actorName:e.assignee,entry:e});
  }
  const partial=snapshots?.some(s=>!Array.isArray(s.calendar)||s.sourceUnavailable);
  const filtered=rows.filter(r=>selected?r.day===selected:r.day>=start&&r.day<=end);
  filtered.sort((a,b)=>selected?a.id.localeCompare(b.id):Math.abs(Date.parse(a.day)-Date.parse(anchor))-Math.abs(Date.parse(b.day)-Date.parse(anchor))||a.day.localeCompare(b.day)||a.id.localeCompare(b.id));
  const visible=showAll?filtered:filtered.slice(0,4);
  const weekdays="一二三四五六日";
  function step(direction:number){const x=month?offsetMonth(anchor,direction):offsetDay(anchor,direction*7);navigate("",x);}
  return <section className="wb-card wb-calendar" aria-labelledby="wb-calendar-heading">
    <header className="wb-heading"><h2 id="wb-calendar-heading" tabIndex={-1}>近期安排</h2><button className="pw-link" onClick={()=>navigate(selected,anchor,!month)}>{month?"近期":"月历"} <ChevronRight size={13}/></button></header>
    <div className="wb-month-title"><strong>{anchor.slice(0,4)} 年 {Number(anchor.slice(5,7))} 月</strong><div><button aria-label={month?"上个月":"上一周"} onClick={()=>step(-1)}><ChevronLeft size={16}/></button><button aria-label="回到今天" onClick={()=>navigate("",today,false)}><RotateCcw size={14}/></button><button aria-label={month?"下个月":"下一周"} onClick={()=>step(1)}><ChevronRight size={16}/></button></div></div>
    <div className="wb-dates" aria-label={month?"月历":"前后各七天"}>
      {Array.from(weekdays,label=><span key={label}>{label}</span>)}
      {dates.map((day,index)=><button key={day} style={index===0?{gridColumnStart:firstColumn}:undefined} aria-current={day===today?"date":undefined} aria-pressed={selected===day} aria-label={day+"，"+rows.filter(e=>e.day===day).length+"项"} className={day===anchor&&!selected?"wb-anchor":""} data-other={month&&day.slice(0,7)!==first.slice(0,7)} onClick={()=>navigate(selected===day?"":day,anchor)}>{Number(day.slice(8))}{rows.some(e=>e.day===day)&&<i/>}</button>)}
    </div>
    <div className="wb-period"><small>{selected?selected.replaceAll("-","/"):start.slice(5).replace("-","/")+" — "+end.slice(5).replace("-","/")}</small>{selected&&<button className="pw-link" onClick={()=>navigate("",anchor)}>查看时段</button>}</div>
    {error?<p role="alert" className="wb-empty">{error} <button className="pw-link" onClick={reload}>重试</button></p>:!snapshots?<p role="status" className="wb-empty">正在读取日程…</p>:<>
      {partial&&<p className="wb-notice">部分办理日程暂未载入。 <button className="pw-link" onClick={reload}>重试</button></p>}
      {!entries&&<p className="wb-notice">台账期限暂未载入，已显示办理日程。 <button className="pw-link" onClick={retryEntries}>重试</button></p>}
      <ul className="wb-agenda">{visible.map(row=>{
        const relative=row.day===today?"今天":row.day===offsetDay(today,-1)?"昨天":row.day===offsetDay(today,1)?"明天":row.day.slice(5).replace("-","/");
        const content=<><time dateTime={row.day}>{relative}</time><span><strong>{row.title}</strong><small>{[row.kind==="actual"?"已发生 · "+row.label:row.label||"办理期限",row.kind==="actual"?row.actorName:row.basis||row.actorName].filter(Boolean).join(" · ")}</small></span></>;
        return <li key={row.project+row.id}>{row.taskId?<a data-wb-focus="calendar" id={"wb-day-"+row.id} href={taskHref(row.project,row.taskId)}>{content}</a>
          :row.caseId||row.entry?<button id={"wb-day-"+row.id} data-wb-focus="calendar" onClick={()=>{if(row.entry)onInspect(row.entry);else if(row.caseId)onCase(row.project,row.caseId);}}>{content}</button>:<div>{content}</div>}</li>;
      })}</ul>
      {!partial&&entries&&!visible.length&&<p className="wb-empty">{selected?"当日没有已登记的安排。":"本时段没有已登记的安排。"}</p>}
      {filtered.length>4&&<button className="pw-link" onClick={()=>setShowAll(!showAll)}>{showAll?"收起日程":"全部 "+filtered.length+" 项"}</button>}
    </>}
  </section>;
}
