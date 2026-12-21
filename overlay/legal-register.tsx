"use client";

import {useEffect, useState} from "react";
import type {ReactNode} from "react";
import "./legal-register.css";

export type LegalKind = "claim" | "event" | "action" | "opinion" | "review";
export type LegalDetails = Record<string, string>;
export type ReviewDecision = {at:string; actor:string; status:string; version:string; decision:string; differences:string};
type Row = {sources?:readonly unknown[];id:string; title:string; projectId:string; type:string; source:string; date:string; dueDate:string; status:string; assignee:string; fromParty:string; toParty:string; amount:string; outstandingAmount:string; notes:string; location?:string; version:number; legalDetails?:LegalDetails; legalHistory?:ReviewDecision[]};
export const isLegalKind=(kind:string):kind is LegalKind=>["claim","event","action","opinion","review"].includes(kind);
type Field = {id:string; label:string; amount?:boolean; long?:boolean};
export const legalFields:Record<LegalKind,Field[]> = {
  claim:[{id:"interest",label:"申报利息",amount:true},{id:"confirmedAmount",label:"审查确认金额",amount:true},{id:"receipt",label:"申报回执编号"},{id:"dispute",label:"争议及补正要求",long:true}],
  event:[{id:"impact",label:"影响范围",long:true},{id:"nextAction",label:"待跟进事项"}],
  action:[{id:"nextAction",label:"下一程序"},{id:"receipt",label:"文书或送达回执编号"}],
  opinion:[{id:"subject",label:"关联债权或资产"},{id:"assessment",label:"承办律师意见",long:true},{id:"support",label:"支持依据",long:true},{id:"counter",label:"相反依据",long:true},{id:"openQuestions",label:"待证事实",long:true}],
  review:[{id:"submitter",label:"送审人"},{id:"submittedVersion",label:"送审版本"},{id:"submittedText",label:"送审原文",long:true},{id:"differences",label:"差异或缺项",long:true},{id:"decision",label:"复核意见",long:true}],
};
const desks={
  claim:{title:"申报明细",add:"登记债权",empty:"尚未登记债权。",date:"补正期限"},
  event:{title:"事件日程",add:"登记事件",empty:"尚未登记事件。",date:"跟进期限"},
  action:{title:"程序进度",add:"登记法律行动",empty:"尚未登记法律行动。",date:"办理期限"},
  opinion:{title:"争点与意见",add:"记录法律判断",empty:"尚未登记法律判断。",date:"复核期限"},
  review:{title:"成果复核",add:"登记送审成果",empty:"暂无已送审的专业成果。",date:"复核期限"},
};
const finished = new Set(["已确认","已关闭","已撤销","已完成","已出具","已复核"]);
const amount=(s?:string)=>s&&/^[+-]?\d+(\.\d{1,2})?$/.test(s)?s.replace(/\B(?=(\d{3})+\b)/g,","):"—";
const byDate=(a:string,b:string)=>(a||"9999").localeCompare(b||"9999");
const display=(value?:string)=>value||"—";
function Due({row,today}:{row:Row;today:string}){
  return row.dueDate?<time className={row.dueDate<today&&!finished.has(row.status)?"lg-late":""} dateTime={row.dueDate}>
    {row.dueDate}{row.dueDate<today&&!finished.has(row.status)&&<small>已逾期</small>}</time>:<>—</>;
}
export function LegalDesk<T extends Row>({kind,rows,drafts,internal,inspect,onCreate,onExport,today}:{
  kind:LegalKind;rows:T[];drafts:T[];internal:boolean;inspect:(row:T)=>void;onCreate?:()=>void;onExport:(rows:T[])=>void;today:string;
}){
  const [tab,setTab]=useState<"registered"|"candidates"|null>(null);
  const [query,setQuery]=useState(""),[status,setStatus]=useState(""),[period,setPeriod]=useState("");
  const config=desks[kind], candidates=internal&&(tab==="candidates"||(!tab&&!rows.length&&drafts.length>0));
  const statuses=Array.from(new Set(rows.map(r=>r.status).filter(Boolean)));
  const weekEnd=new Date(Date.parse(today+"T00:00:00Z")+7*86400000).toISOString().slice(0,10);
  const scoped=(candidates?drafts:rows).filter(r=>{
    const text=[r.title,r.assignee,r.source,r.location,r.notes,r.fromParty,r.toParty,r.date,r.dueDate,...Object.values(r.legalDetails||{})].join(" ").toLocaleLowerCase();
    const date=r.dueDate;
    const inPeriod=period==="events"?r.date>=today&&r.date<=weekEnd:
      !!date&&(period==="overdue"?date<today:date>=today&&date<=weekEnd);
    return text.includes(query.trim().toLocaleLowerCase())&&(candidates||!status||r.status===status)&&(!period||!finished.has(r.status)&&inPeriod);
  }).sort((a,b)=>{
    if(candidates)return byDate(a.dueDate,b.dueDate)||a.title.localeCompare(b.title,"zh-CN");
    return Number(finished.has(a.status))-Number(finished.has(b.status))||
      byDate(kind==="event"?a.dueDate||a.date:a.dueDate,kind==="event"?b.dueDate||b.date:b.dueDate)||
      b.date.localeCompare(a.date)||a.title.localeCompare(b.title,"zh-CN");
  });
  const titleCell=(r:T,meta?:string)=><><button type="button" className="lg-title" onClick={()=>inspect(r)}>{r.title}</button>{meta&&<small>{meta}</small>}</>;
  const dueCell=(r:T)=><Due row={r} today={today}/>;
  const cols:Array<{label:string;cell:(r:T)=>ReactNode;num?:boolean}>=[];
  if(kind==="claim")cols.push({label:"申报事项 / 回执",cell:r=>titleCell(r,r.legalDetails?.receipt)},{label:"债权人 / 债务人",cell:r=><>{display(r.fromParty)}<small>{display(r.toParty)}</small></>},
    {label:"申报本金（元）",num:true,cell:r=>amount(r.amount)},{label:"待核余额（元）",num:true,cell:r=>amount(r.outstandingAmount)},
    {label:"确认金额（元）",num:true,cell:r=>amount(r.legalDetails?.confirmedAmount)});
  if(kind==="action")cols.push({label:"行动事项 / 文书",cell:r=>titleCell(r,r.legalDetails?.receipt)},{label:"下一程序",cell:r=>display(r.legalDetails?.nextAction)});
  if(kind==="opinion")cols.push({label:"争点 / 关联标的",cell:r=>titleCell(r,r.legalDetails?.subject)},{label:"当前意见",cell:r=><span className="lg-clamp">{display(r.legalDetails?.assessment||(!r.sources?.length?r.notes:""))}</span>},{label:"待证事实",cell:r=><span className="lg-clamp">{display(r.legalDetails?.openQuestions)}</span>});
  if(kind==="review")cols.push({label:"送审成果 / 版本",cell:r=>titleCell(r,r.legalDetails?.submittedVersion&&"送审版本 "+r.legalDetails.submittedVersion)},{label:"送审人",cell:r=>display(r.legalDetails?.submitter)},{label:"差异或缺项",cell:r=><span className="lg-clamp">{display(r.legalDetails?.differences)}</span>});
  cols.push({label:config.date,cell:dueCell},{label:"经办 / 状态",cell:r=><>{display(r.assignee)}<small>{display(r.status)}</small></>});
  const filterActive=!!(query||status||period);
  return <section className="pw-panel lg-desk" aria-label={config.title}><header className="pw-spread"><h2>{config.title}</h2><div className="pw-actions">
    {!candidates&&scoped.length>0&&<button type="button" className="pw-link" onClick={()=>onExport(scoped)}>导出记录</button>}
    {onCreate&&<button type="button" className="pw-button main" onClick={onCreate}>{config.add}</button>}</div></header>
    <div className="lg-tabs" role="group" aria-label="记录范围"><button type="button" aria-pressed={!candidates} onClick={()=>{setTab("registered");setStatus("");setPeriod("");}}>已登记 <b>{rows.length}</b></button>
    {internal&&<button type="button" aria-pressed={!!candidates} onClick={()=>{setTab("candidates");setStatus("");setPeriod("");}}>资料待核 <b>{drafts.length}</b></button>}</div>
    <div className="lg-tools"><input type="search" aria-label="检索本模块" placeholder={kind==="claim"?"查申报事项、债权人或债务人":"查事项、经办人或来源"} value={query} onChange={e=>setQuery(e.target.value)}/>
      {!candidates&&!!statuses.length&&<select aria-label="办理状态" value={status} onChange={e=>setStatus(e.target.value)}><option value="">全部状态</option>{statuses.map(v=><option key={v}>{v}</option>)}</select>}
      {(kind==="event"||kind==="action"||kind==="claim"||kind==="review")&&<select aria-label="办理期限" value={period} onChange={e=>setPeriod(e.target.value)}><option value="">全部期限</option><option value="overdue">已逾期</option><option value="week">未来 7 日到期</option>{kind==="event"&&<option value="events">未来 7 日事件</option>}</select>}
    </div>
    {!scoped.length?<div className="pw-empty lg-empty">{filterActive?"当前条件没有匹配记录。":candidates?"暂无待核材料。":config.empty}
      {filterActive&&<button type="button" className="pw-link" onClick={()=>{setQuery("");setStatus("");setPeriod("");}}>清除筛选</button>}</div>:
      candidates?<ul className="lg-candidates">{scoped.map(r=><li key={r.id}><div><strong>{r.title}</strong><small>{[r.source,r.location].filter(Boolean).join(" · ")||"来源待补"}</small></div><button className="pw-link" onClick={()=>inspect(r)}>核对原文</button></li>)}</ul>:
      kind==="event"?<ol className="lg-timeline">{scoped.map(r=><li key={r.id}><div><time dateTime={r.date||undefined}>{r.date||"日期未登记"}</time>{r.dueDate&&<small>跟进期限　{dueCell(r)}</small>}</div><div>{titleCell(r,r.legalDetails?.impact)}{r.legalDetails?.nextAction&&<p>待跟进　{r.legalDetails.nextAction}</p>}</div><div>{display(r.assignee)}<small>{r.status}</small></div></li>)}</ol>:
      <div className="pw-table-wrap"><table className="pw-table lg-table"><thead><tr>{cols.map(c=><th key={c.label} className={c.num?"pw-amount":undefined}>{c.label}</th>)}</tr></thead><tbody>{scoped.map(r=><tr key={r.id}>{cols.map(c=><td key={c.label} className={c.num?"pw-amount":"wrap"}>{c.cell(r)}</td>)}</tr>)}</tbody></table></div>}
  </section>;
}

type TaskChoice={id:string;title:string};
export function LegalFormFields({kind,values,onChange,project,managed,actor,request}:{
  kind:LegalKind; values:LegalDetails; onChange:(fields:LegalDetails)=>void;project:string;managed:boolean;actor:string;
  request:<T>(path:string,body?:object,signal?:AbortSignal)=>Promise<T>;
}){
  const [tasks,setTasks]=useState<TaskChoice[]>([]),[error,setError]=useState("");
  useEffect(()=>{
    if(!managed||(kind!=="action"&&kind!=="event"))return;
    const ctrl=new AbortController();
    request<{nodes:{title:string;tasks:TaskChoice[]}[]}>("case-nodes?"+new URLSearchParams({projectId:project,expectedActorId:actor}),undefined,ctrl.signal)
      .then(board=>{if(!ctrl.signal.aborted)setTasks(board.nodes.flatMap(n=>n.tasks.map(t=>({id:t.id,title:n.title+" · "+t.title}))));})
      .catch(()=>{if(!ctrl.signal.aborted)setError("关联待办暂未载入");});
    return ()=>ctrl.abort();
  },[kind,actor,project,managed,request]);
  return <>{legalFields[kind].map(f=>{
    const frozen=Boolean(kind==="review"&&values.opinionId&&["submitter","submittedVersion","submittedText"].includes(f.id));
    const props={value:values[f.id]||"",readOnly:frozen,onChange:(e:{target:{value:string}})=>onChange({...values,[f.id]:e.target.value})};
    return <label className={"pw-field"+(f.long?" pw-wide":"")} key={f.id}><span>{f.label}{f.amount?"（人民币元）":""}</span>
      {f.long?<textarea {...props} rows={3} maxLength={f.id==="submittedText"?24000:3200}/>:f.amount?<input {...props} inputMode="decimal" pattern="[0-9]{1,18}([.][0-9]{1,2})?"/>:<input {...props} maxLength={3200}/>}</label>;
  })}
    {managed&&(kind==="action"||kind==="event")&&<label className="pw-field pw-wide"><span>关联项目待办</span><select value={values.taskId||""} onChange={e=>onChange({...values,taskId:e.target.value})}><option value="">未关联</option>
      {values.taskId&&!tasks.some(t=>t.id===values.taskId)&&<option value={values.taskId}>原关联待办</option>}{tasks.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select>{error&&<small>{error}</small>}</label>}
  </>;
}
export function LegalDetail({kind,row,internal,openOpinion}:{kind:LegalKind;row:Row;internal:boolean;openOpinion?:()=>void}){
  const values=row.legalDetails||{},history=row.legalHistory||[];
  const fields=legalFields[kind].filter(f=>values[f.id]&&(kind!=="review"||!["submittedText","differences","decision"].includes(f.id)));
  return <>{!!fields.length&&<dl className="lg-details">{fields.map(f=><div key={f.id} className={f.long?"lg-wide":""}><dt>{f.label}{f.amount?"（元）":""}</dt><dd>{f.amount?amount(values[f.id]):values[f.id]}</dd></div>)}</dl>}
  {kind==="review"&&<div className="lg-compare"><section><h3>送审原文</h3><p>{values.submittedText||row.source||"尚未附送审原文。"}</p>{openOpinion&&<button type="button" className="pw-link" onClick={openOpinion}>查看当前法律判断及原件</button>}</section>
    <section><h3>差异与复核意见</h3><dl className="lg-details"><div className="lg-wide"><dt>差异或缺项</dt><dd>{values.differences||"尚未记录"}</dd></div><div className="lg-wide"><dt>复核意见</dt><dd>{values.decision||"尚未填写"}</dd></div></dl></section></div>}
  {internal&&values.reviewNote&&<p className="pw-wide">复核要求　{values.reviewNote}</p>}
  {internal&&values.caseLine&&<a href={"/workbench/?"+new URLSearchParams({view:"claim",project:row.projectId,doc:values.caseDoc,line:values.caseLine,version:values.caseEtag})}>回到原表第 {values.caseLine} 笔</a>}
  {internal&&values.caseEvent&&<a href={"/workbench/?"+new URLSearchParams({view:"followup",project:row.projectId,event:values.caseEvent})}>查看关联进展</a>}
  {internal&&values.taskId&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"followup",project:row.projectId,task:values.taskId})}>打开关联项目待办</a>}
  {internal&&!!history.length&&<section><h3>复核经过</h3><ol className="lg-history">{history.map((h,i)=><li key={i}><strong>{h.status}</strong> · {h.actor} · {new Date(h.at).toLocaleString("zh-CN")}<small>送审版本 {h.version}</small><p>{h.decision}</p>{h.differences&&<small>{h.differences}</small>}</li>)}</ol></section>}</>;
}

export function ReviewDecisionForm({row,onDecide}:{row:Row;onDecide:(status:string,details:LegalDetails)=>Promise<void>}){
  const [editing,setEditing]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState("");
  if(!editing)return <button type="button" className="pw-button main" onClick={()=>setEditing(true)}>填写复核意见</button>;
  return <form className="lg-decision" onSubmit={async e=>{
    e.preventDefault(); if(busy)return;
    const data=new FormData(e.currentTarget);
    const status=String(data.get("status")), decision=String(data.get("decision")||"").trim();
    if(!decision){setError("请填写本次复核意见。");return;}
    setBusy(true);setError("");
    try{await onDecide(status,{...row.legalDetails,submittedVersion:String(data.get("version")||"").trim(),differences:String(data.get("differences")||"").trim(),decision});setEditing(false);}
    catch(err){setError(err instanceof Error?err.message:"保存复核意见失败，请重试。");}
    finally{setBusy(false);}
  }}>
    <h3>本次复核</h3>
    <div className="pw-form"><label className="pw-field"><span>处理结果</span><select name="status" required><option value="">请选择</option><option>已复核</option><option>需补充</option><option>有异议</option></select></label>
    <label className="pw-field"><span>送审版本</span><input name="version" maxLength={3200} required defaultValue={row.legalDetails?.submittedVersion||""} readOnly={!!row.legalDetails?.opinionId}/></label>
    <label className="pw-field pw-wide"><span>差异或缺项</span><textarea rows={2} name="differences" maxLength={3200} defaultValue={row.legalDetails?.differences||""}/></label>
    <label className="pw-field pw-wide"><span>复核意见</span><textarea required name="decision" maxLength={3200} rows={3}/></label></div>
    {error&&<p className="pw-status" role="alert">{error}</p>}
    <div className="pw-actions"><button className="pw-button main" type="submit" disabled={busy}>{busy?"提交中…":"提交复核结果"}</button><button className="pw-button" type="button" disabled={busy} onClick={()=>setEditing(false)}>取消</button></div>
  </form>;
}
