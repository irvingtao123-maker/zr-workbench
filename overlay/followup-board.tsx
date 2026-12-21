"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { CalendarDays, ChevronRight, FileText, Folders, Kanban, List, Plus, RefreshCw, X } from "lucide-react";
import { downloadResponse } from "./cloud-evidence";
import "./followup.css";

type Person={id:string;name:string;role:string;canReview?:boolean};
type Source={id:string;name:string;etag:string;uploadedBy?:string|null;uploadedAt?:string|null};
type ScopeFile=Source & {uploadedBy:string|null;canAttachToTask:boolean};
type HistoryItem={action:string;actorName:string;at:string;note:string;attachment?:Source|null};
type SourceNote={id:string; fileId:string; etag:string; currentEtag:string; name:string; location:string; note:string; actorName:string; at:string};
type Task={id:string;title:string;milestones?:{id:string;title:string;stage:string}[];kind:"file"|"action";assigneeId:string;assigneeName:string;dueDate:string;
  acceptsEvidence?:boolean;evidenceUnavailable?:boolean;
  state:"pending"|"submitted"|"returned"|"done";version:number;canSubmit:boolean;canReview:boolean;canStart?:boolean;canReopen?:boolean;canShareResult?:boolean;working?:boolean;attachment:Source|null;events:HistoryItem[];sourceNote?:SourceNote};
type CaseNode={id:string;title:string;dueDate:string;ownerName:string;state:"active"|"done";tasks:Task[];updates:Omit<HistoryItem,"action">[]};
type Board={actorId:string;canManage:boolean;assignees:Person[];nodes:CaseNode[];sourceUnavailable?:boolean;claimWorkspace?:boolean};
type CaseAction=(payload:Record<string,unknown>,signal:AbortSignal)=>Promise<void>;
type Run=(fn:(signal:AbortSignal)=>Promise<void>,message:string)=>Promise<boolean>;
const api="/workbench-api/";
const stateLabels:Record<Task["state"],string>={pending:"待办理",submitted:"待复核",returned:"需补正",done:"已完成"};
const actions:Record<string,string>={create:"建立待办",submit:"提交办理结果",confirm:"确认完成",return:"退回补正",reassign:"移交经办",start:"开始办理",edit:"调整待办",reopen:"重新开启"};
const dateFormat=new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
const stamp=(at:string)=>Number.isFinite(Date.parse(at))?dateFormat.format(new Date(at)):at;
const today=()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai"}).format(new Date());
const taskLabel=(t:Task)=>t.working?"办理中":t.state==="pending"&&t.kind==="file"?"待交材料":stateLabels[t.state];

class HttpError extends Error{constructor(public status:number, message:string){super(message);}}
async function json<T>(path:string,init:RequestInit={}):Promise<T>{
  const r=await fetch(api+path,{cache:"no-store",credentials:"same-origin",...init});
  const data=await r.json().catch(()=>null);
  if(!r.ok)throw new HttpError(r.status,data?.error||"请求失败，请刷新后重试。");
  if(!data)throw new Error("服务未返回完整结果，请刷新核对。");
  return data;
}

function CreateNode({people,act,run,busy,close}:{people:Person[];act:CaseAction;run:Run;busy:boolean;close:()=>void}){
  const [rows,setRows]=useState([0]);
  const next=useRef(1),token=useRef("");
  async function save(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const data=new FormData(e.currentTarget);
    const due=data.get("nodeDue");
    const tasks=rows.map(i=>({title:String(data.get("title"+i)||"").trim(),kind:data.get("kind"+i),assigneeId:data.get("person"+i),reviewerId:data.get("reviewer"+i)||"",dueDate:data.get("due"+i)||due,dueBasis:String(data.get("basis"+i)||"").trim()}));
    if(!token.current)token.current=crypto.randomUUID();
    const created=await run(s=>act({action:"create",title:String(data.get("nodeTitle")||"").trim(),dueDate:due,tasks,requestId:token.current},s),"派工单已建立");
    if(created)close();
  }
  return <form className="pw-panel case-create" onSubmit={save} onChange={()=>{token.current="";}}>
    <div className="pw-spread"><h2>新建派工单</h2><button type="button" className="pw-link" onClick={close} disabled={busy}>取消</button></div>
    <fieldset disabled={busy}><div className="case-main-fields">
      <label>派工单名称<input name="nodeTitle" required maxLength={200} autoFocus placeholder="如：申报材料核对"/></label>
      <label>派工单截止日（选填）<input type="date" name="nodeDue"/></label>
    </div>
    <div className="case-form-head"><h3>办理任务</h3><button type="button" className="pw-link" disabled={rows.length>=100} onClick={()=>{token.current="";setRows([...rows,next.current++]);}}><Plus size={14}/>添加任务</button></div>
    {rows.map((i,idx)=><div className="case-form-row" key={i}>
      <label>任务 {idx+1}<input name={"title"+i} required maxLength={200} placeholder="如：提交付款凭证"/></label>
      <label>类型<select name={"kind"+i}><option value="file">提交材料</option><option value="action">办理动作</option></select></label>
      <label>经办人<select name={"person"+i} required defaultValue=""><option value="" disabled>选项目成员</option>{people.map(p=><option key={p.id} value={p.id}>{p.name} · {p.role==="client"?"委托人":"内部成员"}</option>)}</select></label>
      <label>复核人<select name={"reviewer"+i} defaultValue=""><option value="">项目办理团队</option>{people.filter(p=>p.canReview).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label>任务截止日<input type="date" name={"due"+i} aria-description="留空时沿用派工单截止日"/></label>
      <label>期限出处<input name={"basis"+i} maxLength={300} placeholder="如通知第 2 页或团队约期"/></label>
      {rows.length>1&&<button type="button" className="pw-link" aria-label={"移除任务 "+(idx+1)} onClick={()=>{token.current="";setRows(rows.filter(x=>x!==i));}}>移除</button>}
    </div>)}
    <div className="case-form-foot"><small>任务截止日留空时沿用派工单截止日。</small><button className="pw-button main" disabled={!people.length}>建立派工单</button></div>
    </fieldset>
  </form>;
}

function NodeUpdate({node,canManage,run,act,busy}:{node:CaseNode;canManage:boolean;run:Run;act:CaseAction;busy:boolean}){
  const [draft,setDraft]=useState(false),[note,setNote]=useState("");
  const token=useRef("");
  const updates=node.updates||[];
  async function publish(e:FormEvent){
    e.preventDefault(); if(!note.trim())return;
    if(!token.current)token.current=crypto.randomUUID();
    if(await run(s=>act({action:"publish",nodeId:node.id,note:note.trim(),requestId:token.current},s),"派工进展已发布")){
      setDraft(false);setNote("");token.current="";
    }
  }
  if(!updates.length&&!canManage)return null;
  return <section className="case-updates"><div className="pw-spread"><h4>已发布的派工进展</h4>
    {canManage&&!draft&&<button type="button" className="pw-link" onClick={()=>setDraft(true)}>发布进展</button>}</div>
    {draft&&canManage&&<form onSubmit={publish}><label>进展说明<textarea value={note} required maxLength={2000} onChange={e=>{setNote(e.target.value);token.current="";}}/></label>
      <div className="case-form-foot"><small>内部项目团队和这张派工单的经办委托人可见。</small><div className="pw-actions"><button type="button" className="pw-link" disabled={busy} onClick={()=>setDraft(false)}>取消</button><button className="pw-button main" disabled={busy||!note.trim()}>确认发布</button></div></div></form>}
    {updates.length>0&&<ol className="case-history">{[...updates].sort((a,b)=>b.at.localeCompare(a.at)).map((u,i)=><li key={u.at+i}><p>{u.note}</p><small>{u.actorName} · {stamp(u.at)}</small></li>)}</ol>}
  </section>;
}

function TaskDetail({t,board,files,canUpload,filesError,projectId,actorId,preselected,busy,act,run,back}:
  {t:Task&{dueBasis?:string;investigationEdge?:string};board:Board;files:ScopeFile[];canUpload:boolean;filesError:string;projectId:string;actorId:string;preselected:string;busy:boolean;act:CaseAction;run:Run;back:Record<string,string>}){
  const [fileId,setFileId]=useState(preselected),[pending,setPending]=useState<File|null>(null);
  const [note,setNote]=useState(""),[person,setPerson]=useState(""),[mode,setMode]=useState<""|"return"|"handoff"|"reopen">("");
  const uploaded=useRef<Source|null>(null);
  const input=useRef<HTMLInputElement>(null);
  const [handoff,setHandoff]=useState("");
  const [publish,setPublish]=useState(false),[summary,setSummary]=useState("");
  const picked=files.find(f=>f.id===fileId);
  async function submit(e:FormEvent){
    e.preventDefault();
    await run(async s=>{
      let source:Source|undefined=picked||uploaded.current||undefined;
      if(pending){
        const params=new URLSearchParams({projectId,expectedActorId:actorId,name:pending.name});
        const u=await json<{file:Source}>("managed-upload?"+params,{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:pending,signal:s});
        if(!u.file?.id||!u.file.etag)throw new Error("文件登记结果未确认，请先刷新项目资料。");
        source=u.file;uploaded.current=u.file;setFileId(u.file.id);setPending(null);
        if(input.current)input.current.value="";
      }
      if(t.kind==="file"&&!source)throw new Error("请选择要提交的材料。");
      try{
        await act({action:"submit",taskId:t.id,version:t.version,requestId:t.id+":"+t.version+":submit",note:note.trim(),...((t.kind==="file"||t.acceptsEvidence)&&source?{fileId:source.id,etag:source.etag}:{})},s);
      }catch(err){
        if(uploaded.current && !(err instanceof HttpError&&err.status===401)){
          throw new Error("文件已存入项目资料。"+(err instanceof Error?err.message:"提交未确认。")+" 请核对事项状态，仍待办理时可直接提交已有原件。");
        }
        throw err;
      }
    },"已提交，等待复核");
  }
  const actOn=(action:string,extra:Record<string,unknown>,msg:string)=>run(s=>act({action,taskId:t.id,version:t.version,requestId:t.id+":"+t.version+":"+action,...extra},s),msg);
  async function download(a:Source){
    await run(async s=>{
      const params=new URLSearchParams({projectId,id:a.id,etag:a.etag,expectedActorId:actorId});
      const r=await fetch(api+"managed-source?"+params,{signal:s,cache:"no-store"});
      if(!r.ok){const d=await r.json().catch(()=>null);throw new HttpError(r.status,d?.error||"原件不可下载，请刷新核对。");}
      await downloadResponse(r,a.name,()=>!s.aborted);
    },"");
  }
  const returned=t.state==="returned"?[...t.events].reverse().find(e=>e.action==="return"):null;
  const source=t.sourceNote;
  const lastHandoff=[...t.events].reverse().find(e=>e.action==="reassign");
  return <div className="case-task-detail">
    {!!t.milestones?.length&&<section className="case-related"><h4>关联里程碑</h4>{t.milestones.map(m=><a key={m.id} className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"overview",project:projectId,wbMilestone:m.id,wbDetail:m.id})+"#wb-stages-"+encodeURIComponent(projectId)}>{m.stage} · {m.title}<ChevronRight size={14}/></a>)}</section>}
    {lastHandoff&&<section className="case-handoff"><h4>最近交接</h4><p>{lastHandoff.note}</p><small>{lastHandoff.actorName} · {stamp(lastHandoff.at)}</small></section>}
    {t.investigationEdge&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"investigation",project:projectId,edge:t.investigationEdge})}>回到调查断点</a>}
    {!source&&t.dueBasis&&<p className="case-due-basis"><b>期限依据</b> {t.dueBasis}</p>}
    {source&&<section className="case-source-note"><h4>来源备注</h4><p>{source.note}</p>
      <small>截止依据 · {t.dueBasis||"未记录"}</small>
      <small>{source.actorName} · {stamp(source.at)}{source.location&&" · "+source.location}</small>
      <a id={"case-origin-"+t.id} className="pw-link" onClick={()=>window.history.replaceState({...window.history.state,returnToOrigin:{project:projectId,actor:actorId,task:t.id}},"")} href={"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId,file:source.fileId,note:source.id,etag:source.etag,location:source.location,fromTask:t.id,...back})}>
        <FileText size={15}/>{source.name}</a>
      {source.etag!==source.currentEtag&&<small className="case-late">原件已更新，备注针对先前版本。</small>}
    </section>}
    {returned?.note&&<div className="case-return-note"><strong>补正要求</strong><p>{returned.note}</p></div>}
    {t.attachment&&<div className="case-source"><FileText size={17}/><a id={"case-attachment-"+t.id} className="pw-link" onClick={()=>window.history.replaceState({...window.history.state,returnToOrigin:{project:projectId,actor:actorId,task:t.id,attachment:true}},"")} href={"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId,file:t.attachment.id,etag:t.attachment.etag,fromTask:t.id,...back})}>{t.attachment.name}</a>
      <button type="button" className="pw-link" disabled={busy} onClick={()=>{if(t.attachment)void download(t.attachment);}}>下载提交原件（未脱敏）</button></div>}
    {(t.kind==="file"||t.evidenceUnavailable)&&!t.attachment&&(t.state==="submitted"||t.state==="done")&&<p className="pw-hint">当前原件不可用，或版本已变化。</p>}
    {t.canSubmit&&<form onSubmit={submit}><fieldset disabled={busy}>
      {(t.kind==="file"||t.acceptsEvidence)&&<div className="case-file-pick">
        {t.acceptsEvidence&&<small>可附核查依据，也可以只填写办理结果。</small>}
        {canUpload&&<label>上传新材料 <input aria-label="上传新材料" ref={input} type="file" onChange={e=>{uploaded.current=null;setFileId("");setPending(e.target.files?.[0]||null);}}/></label>}
        <label>选用项目原件<select value={pending?"":fileId} onChange={e=>{uploaded.current=null;setFileId(e.target.value);setPending(null);if(input.current)input.current.value="";}}>
          <option value="">选择文件</option>{files.map(f=><option key={f.id} value={f.id}>{f.name}{f.uploadedBy?" · "+f.uploadedBy:""}</option>)}
        </select></label>
        {filesError&&<small role="alert">{filesError}</small>}
        {pending&&pending.size>100*1024*1024&&<small role="alert">单份上传上限为 100 MiB。</small>}
      </div>}
      <label>{(board.claimWorkspace||t.acceptsEvidence)&&t.kind==="action"?"办理结果":"办理说明（选填）"}<textarea value={note} required={!!(board.claimWorkspace||t.acceptsEvidence)&&t.kind==="action"} maxLength={2000} onChange={e=>setNote(e.target.value)}/></label>
      <button className="pw-button main" disabled={t.kind==="file"&&!picked&&!pending&&!uploaded.current||!!pending&&pending.size>100*1024*1024}>{t.kind==="file"?"提交材料":"提交办理结果"}</button>
    </fieldset></form>}
    {t.canShareResult&&(t.canReview||mode==="reopen")&&<div className="case-release"><label>
      <input type="checkbox" checked={publish} onChange={e=>setPublish(e.target.checked)}/> 向可查看该待办的委托人发布办理结果</label>
      {publish&&<label>委托人可见的摘要<textarea value={summary} maxLength={1000} onChange={e=>setSummary(e.target.value)}/></label>}</div>}
    <div className="pw-actions">
      {t.canStart&&<button type="button" className="pw-button" disabled={busy} onClick={()=>void actOn("start",{},"已开始办理")}>开始办理</button>}
      {t.canReopen&&<button type="button" className="pw-link" disabled={busy} onClick={()=>setMode(mode==="reopen"?"":"reopen")}>重新开启</button>}
      {t.canReview&&<><button type="button" className="pw-button main" disabled={busy||t.evidenceUnavailable||(t.kind==="file"&&!t.attachment)||(publish&&!summary.trim())} onClick={()=>void actOn("confirm",publish?{releasedText:summary.trim()}:{},"已确认完成")}>确认完成</button>
        <button type="button" className="pw-button" disabled={busy} onClick={()=>setMode(mode==="return"?"":"return")}>退回补正</button></>}
      {board.canManage&&t.state!=="done"&&<button type="button" className="pw-link" disabled={busy} onClick={()=>setMode(mode==="handoff"?"":"handoff")}>移交经办</button>}
    </div>
    {mode==="return"&&t.canReview&&<form onSubmit={e=>{e.preventDefault();if(note.trim())void actOn("return",{note:note.trim()},"已退回，等待补正");}}>
      <label>补正要求<textarea value={note} required maxLength={2000} onChange={e=>setNote(e.target.value)}/></label><button className="pw-button" disabled={busy||!note.trim()}>确认退回</button></form>}
    {mode==="reopen"&&t.canReopen&&<form onSubmit={e=>{e.preventDefault();if(note.trim())void actOn("reopen",{note:note.trim(),...(publish?{releasedText:summary.trim()}:{})},"已重新开启");}}>
      <label>重新开启的原因<textarea value={note} required maxLength={2000} onChange={e=>setNote(e.target.value)}/></label><button className="pw-button" disabled={busy||!note.trim()||(publish&&!summary.trim())}>确认重新开启</button></form>}
    {mode==="handoff"&&board.canManage&&<form onSubmit={e=>{e.preventDefault();if(person)void actOn("reassign",{assigneeId:person,note:handoff.trim()},"已移交经办");}}>
      <label>新经办人<select value={person} required onChange={e=>setPerson(e.target.value)}><option value="">选择项目成员</option>
        {board.assignees.filter(p=>p.id!==t.assigneeId&&(!source||p.role!=="client")).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label>交接说明（新经办人可见）<textarea value={handoff} onChange={e=>setHandoff(e.target.value)} maxLength={1800} placeholder="剩余事项、已核材料及下一步"/></label>
        {t.state==="submitted"&&<small>移交后由新经办人重新提交。</small>}<button className="pw-button" disabled={busy||!person}>确认移交</button></form>}
    {!!t.events.length&&<details className="case-event-log" open><summary>办理记录 · {t.events.length} 条</summary><ol className="case-history">
      {[...t.events].sort((a,b)=>b.at.localeCompare(a.at)).map((e,i)=><li key={e.at+i}><strong>{actions[e.action]||"办理记录"}</strong>
        <small>{e.actorName} · {stamp(e.at)}</small>{e.note&&<p>{e.note}</p>}
        {e.attachment&&<div className="case-source"><button type="button" className="pw-link" disabled={busy} onClick={()=>{if(e.attachment)void download(e.attachment);}}><FileText size={14}/>{e.attachment.name} · 下载原件（未脱敏）</button>
          {e.attachment.uploadedBy&&<small>上传人 {e.attachment.uploadedBy}{e.attachment.uploadedAt&&" · "+stamp(e.attachment.uploadedAt)}</small>}</div>}</li>)}</ol></details>}
    {board.canManage&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"projects",project:projectId,timeTask:t.id})+"#work-journal"}>登记工时</a>}
  </div>;
}

export default function FollowupBoard({projectId,actorId,client,lawyer=false,lead=false,draftCount=0,onExpired}:{projectId:string;actorId:string;client:boolean;lawyer?:boolean;lead?:boolean;draftCount?:number;onExpired:()=>void}){
  const [board,setBoard]=useState<Board|null>(null),[files,setFiles]=useState<ScopeFile[]>([]);
  const [canUpload,setCanUpload]=useState(false),[filesError,setFilesError]=useState("");
  const [error,setError]=useState(""),[notice,setNotice]=useState(""),[busy,setBusy]=useState(false);
  const [create,setCreate]=useState(false),[expanded,setExpanded]=useState(""),[incoming,setIncoming]=useState("");
  const [filter,setFilter]=useState<"all"|"mine"|"review">("all");
  const [who,setWho]=useState("");
  const [layout,setLayout]=useState<"cases"|"board">("cases");
  const [selectedNode,setSelectedNode]=useState(""),[stateFilter,setStateFilter]=useState(""),[dueFilter,setDueFilter]=useState("");
  const chooseDefault=useRef(false);
  const refreshController=useRef<AbortController|null>(null), actionController=useRef<AbortController|null>(null);
  const refresh=useCallback(async()=>{
    refreshController.current?.abort();
    const c=new AbortController();refreshController.current=c;
    const q=new URLSearchParams({projectId,expectedActorId:actorId});
    try{
      const data=await json<Board>("case-nodes?"+q,{signal:c.signal});
      if(c.signal.aborted)return;
      if(data.actorId!==actorId){onExpired();return;}
      setBoard(data);
      if(chooseDefault.current){
        chooseDefault.current=false;
        if(data.canManage&&data.nodes.some(n=>n.tasks.some(t=>t.canReview)))setFilter("review");
      }
      if(!data.canManage)setCreate(false);
      if(data.nodes.some(n=>n.tasks.some(t=>t.canSubmit&&(t.kind==="file"||t.acceptsEvidence)))){
        try{
          const list=await json<{actorId:string;canUpload:boolean;files:ScopeFile[]}>("managed-files?"+q,{signal:c.signal});
          if(c.signal.aborted)return;
          if(list.actorId!==actorId){onExpired();return;}
          setFiles(list.files.filter(f=>f.canAttachToTask));setCanUpload(list.canUpload);setFilesError("");
        }catch(e){
          if(c.signal.aborted)return;
          if(e instanceof HttpError&&e.status===401){onExpired();return;}
          setFiles([]);setCanUpload(false);setFilesError("文件清单暂不可用，请刷新。");
        }
      }else{setFiles([]);setCanUpload(false);setFilesError("");}
    }catch(e){
      if(c.signal.aborted)return;
      if(e instanceof HttpError&&e.status===401){onExpired();return;}
      setBoard(null);setFiles([]);setCreate(false);setError(e instanceof Error?e.message:"无法读取派工单。");
    }
  },[actorId,projectId,onExpired]);
  useEffect(()=>{
    const route=()=>{
      const q=new URLSearchParams(window.location.search);
      const task=q.get("task")||"",file=q.get("file")||"",scope=q.get("scope");
      chooseDefault.current=lead&&!task&&!file&&!scope&&!q.get("node")&&!q.get("due")&&!q.get("state")&&!q.get("assignee");
      setLayout(q.get("followupView")==="board"?"board":"cases");
      setExpanded(task);setIncoming(file);setWho(file?"":q.get("assignee")||"");
      setSelectedNode(file?"":q.get("node")||"");
      setDueFilter(file?"":q.get("due")||"");setStateFilter(file?"":q.get("state")||"");
      setFilter(file||task&&!scope?"all":scope==="review"?"review":scope==="mine"||
        (lawyer&&!scope&&!q.has("node")&&!q.has("due")&&!q.has("state")&&!q.has("assignee"))?"mine":"all");
    };
    route();void refresh();
    const foreground=()=>{if(document.visibilityState==="visible"&&!actionController.current)void refresh();};
    window.addEventListener("popstate",route);window.addEventListener("focus",foreground);
    const timer=window.setInterval(foreground,30000);
    return ()=>{refreshController.current?.abort();actionController.current?.abort();window.clearInterval(timer);window.removeEventListener("popstate",route);window.removeEventListener("focus",foreground);};
  },[refresh,lawyer,lead]);
  const focusOnce=useRef("");
  useEffect(()=>{
    if(!board)return;
    const id=new URLSearchParams(window.location.search).get("task")||"";
    if(expanded&&expanded===id&&focusOnce.current!==id){
      const el=document.getElementById("case-task-"+id);
      if(el){
        const prior=window.history.state?.returnToOrigin;
        const fromOrigin=prior?.actor===actorId&&prior?.project===projectId&&prior?.task===id;
        const origin=fromOrigin?document.getElementById((prior?.attachment?"case-attachment-":"case-origin-")+id):null;
        const target=origin||document.getElementById("case-inspector-title")||el.querySelector("button");
        target?.focus({preventScroll:true});(target||el).scrollIntoView({block:"nearest"});focusOnce.current=id;
        if(fromOrigin)window.history.replaceState({...window.history.state,returnToOrigin:null},"");
      }
    }
  },[board,expanded,actorId,projectId]);
  const act:CaseAction=async (payload,s)=>{
    const response=await json<{ok:boolean}>("case-nodes",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({...payload,projectId,expectedActorId:actorId}),signal:s});
    if(!response.ok)throw new Error("办理结果待确认，请刷新核对。");
    if(!s.aborted)window.dispatchEvent(new CustomEvent("wb:claim-update",{detail:{projectId,actorId}}));
  };
  const run:Run=async (fn,message)=>{
    if(actionController.current)return false;
    const c=new AbortController();actionController.current=c;setBusy(true);setError("");setNotice("");
    try{
      await fn(c.signal);if(c.signal.aborted)return false;
      setNotice(message);return true;
    }catch(e){
      if(!c.signal.aborted){
        if(e instanceof HttpError&&e.status===401){onExpired();return false;}
        setError(e instanceof Error?e.message:"操作未确认，请刷新后重试。");
      }
      return false;
    }finally{
      if(!c.signal.aborted){await refresh();if(!c.signal.aborted){actionController.current=null;setBusy(false);}}
    }
  };
  const due=today();
  const limitDay=(days:number)=>{const d=new Date(due+"T00:00:00Z");d.setUTCDate(d.getUTCDate()+days);return d.toISOString().slice(0,10);};
  const tasks=board?.nodes.flatMap(n=>n.tasks)||[];
  const nodes=board?.nodes||[];
  const scopedNodes=nodes.filter(n=>!selectedNode||selectedNode===n.id);
  const otherFilters=(t:Task)=>(!who||t.assigneeId===who)&&(!stateFilter||t.state===stateFilter)
    &&(!dueFilter||(t.state!=="done"&&(dueFilter==="unscheduled"?!t.dueDate:!!t.dueDate&&
      (dueFilter==="overdue"?t.dueDate<due:t.dueDate>=due&&t.dueDate<=limitDay(dueFilter==="period"?13:6)))));
  const ownTask=(t:Task)=>t.assigneeId===actorId&&t.state!=="done";
  const candidates=scopedNodes.flatMap(node=>node.tasks.filter(otherFilters).map(task=>({node,task})));
  const rows=candidates.filter(({task})=>filter==="all"||(filter==="review"?task.canReview:ownTask(task)))
    .sort((a,b)=>(a.task.dueDate||"9999").localeCompare(b.task.dueDate||"9999")||a.task.title.localeCompare(b.task.title,"zh-CN")||a.task.id.localeCompare(b.task.id));
  const byNode=new Map<string,typeof rows>();
  for(const row of rows){const group=byNode.get(row.node.id);if(group)group.push(row);else byNode.set(row.node.id,[row]);}
  const current=rows.find(r=>r.task.id===expanded);
  const currentNode=current?.node||nodes.find(n=>n.id===selectedNode);
  function writeView(fields:Record<string,string>){
    const url=new URL(window.location.href);
    for(const [k,v] of Object.entries(fields)){if(v)url.searchParams.set(k,v);else url.searchParams.delete(k);}
    window.history.replaceState(window.history.state,"",url);
  }
  function focusTask(id:string){
    focusOnce.current="";setExpanded(id);writeView({task:id});
    if(id)requestAnimationFrame(()=>document.getElementById("case-inspector-title")?.focus({preventScroll:window.innerWidth>980}));
  }
  function selectScope(value:"all"|"mine"|"review"){
    setFilter(value);setExpanded("");writeView({scope:value,task:""});
  }
  function selectNode(id:string){
    const previous=selectedNode;
    setSelectedNode(id);setExpanded("");writeView({node:id,task:""});
    requestAnimationFrame(()=>{
      const opener=previous&&!id?document.getElementById("case-node-"+previous):null;
      (opener||document.getElementById("case-queue-heading"))?.focus();
    });
  }
  function clearFilters(){
    setSelectedNode("");setFilter("all");setWho("");setStateFilter("");setDueFilter("");setExpanded("");
    writeView({node:"",scope:"all",assignee:"",state:"",due:"",task:""});
  }
  function switchLayout(value:"cases"|"board"){
    setLayout(value);writeView({followupView:value});
  }
  function closeInspector(){
    const id=expanded,nodeId=current?.node.id;focusTask("");
    requestAnimationFrame(()=>{
      const row=document.querySelector<HTMLButtonElement>("#case-task-"+CSS.escape(id)+" button");
      (row||(nodeId&&document.getElementById("case-node-"+nodeId))||document.getElementById("case-queue-heading"))?.focus({preventScroll:false});
    });
  }
  const filtered=!!selectedNode||filter!=="all"||!!dueFilter||!!stateFilter||!!who;
  const tasksLink="/workbench/?"+new URLSearchParams({view:"projects",project:projectId,ledgerKind:"followup",ledgerScope:"draft"})+"#ledger-review";
  function taskButton(node:CaseNode,t:Task,compact:boolean){
    const late=!!t.dueDate&&t.dueDate<due&&t.state!=="done";
    return <li key={t.id} id={"case-task-"+t.id}><button type="button" className={compact?"case-task-list-row":"case-card"} aria-pressed={t.id===expanded} aria-controls={current&&t.id===expanded?"case-task-detail":undefined} onClick={()=>t.id===expanded?closeInspector():focusTask(t.id)}>
      {!compact&&<small>{node.title}</small>}<strong>{t.title}</strong>
      <span className="case-task-info">{compact&&<span className={"case-status "+t.state}>{taskLabel(t)}</span>}
        <span>{t.assigneeName}</span><time className={late?"case-late":""} dateTime={t.dueDate||undefined}>{late?"逾期 ":""}{t.dueDate?.slice(5)||"期限待定"}</time></span>
      {!compact&&t.sourceNote&&<span className="case-card-source"><FileText size={12}/>{t.sourceNote.name}</span>}
    </button></li>;
  }
  const params=typeof window==="undefined"?new URLSearchParams():new URLSearchParams(window.location.search);
  if(board?.claimWorkspace&&params.get("task")&&params.get("legacy")!=="1"&&!incoming){
    const picked=nodes.flatMap(node=>node.tasks).find(t=>t.id===params.get("task"));
    return <section className="clp-card case-board"><h2>办理与复核</h2>
      {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
      {picked?<TaskDetail key={picked.id+"-"+picked.version} t={picked} board={board} files={files} canUpload={canUpload} filesError={filesError}
        projectId={projectId} actorId={actorId} preselected="" busy={busy} act={act} run={run} back={{}}/>:<p>{board.sourceUnavailable?"来源原件暂不可核对。":"该事项已不可办理。"}</p>}</section>;
  }
  return <div className="pw-stack case-board">
    <section className="pw-panel case-toolbar"><div className="pw-spread"><div>
      <h2>{client?"我的办理任务":"项目派工"}</h2>
      {board&&<p className="case-project-count">派工单 <b>{nodes.length}</b> 份 <span>·</span> 办理任务 <b>{tasks.length}</b> 项</p>}
    </div><div className="pw-actions">
      <button type="button" className="pw-link" disabled={busy} onClick={()=>{setError("");void refresh();}}><RefreshCw size={14}/>刷新</button>
      {board?.canManage&&!create&&<button type="button" className="pw-button main" disabled={busy} onClick={()=>setCreate(true)}><Plus size={15}/>新建派工单</button>}
    </div></div>
    {!client&&draftCount>0&&<a className="case-drafts-link" href={tasksLink}><FileText size={15}/>从材料提取的跟进线索 <b>{draftCount}</b> 条待核 <ChevronRight size={14}/></a>}
    </section>
    {error&&<p className="pw-status" role="alert">{error}</p>}
    {(busy||notice)&&<p className="pw-hint" role="status">{busy?"正在处理…":notice}</p>}
    {board?.sourceUnavailable&&<p className="pw-status" role="status">来源原件暂不可核对，请刷新后查看阅卷待办。</p>}
    {create&&board?.canManage&&<CreateNode people={board.assignees} run={run} act={act} busy={busy} close={()=>setCreate(false)}/>}
    {!board&&!error&&<p role="status" className="pw-empty">正在读取派工单…</p>}
    {incoming&&board&&<section className="pw-panel case-incoming">
      {files.some(f=>f.id===incoming)?<label>将「{files.find(f=>f.id===incoming)?.name}」用于待办
        <select value={tasks.find(t=>t.id===expanded&&t.canSubmit&&t.kind==="file")?.id||""} onChange={e=>{clearFilters();focusTask(e.target.value);}}>
          <option value="">选择本人可办理的交件事项</option>{board.nodes.flatMap(n=>n.tasks.filter(t=>t.canSubmit&&t.kind==="file").map(t=><option key={t.id} value={t.id}>{n.title} · {t.title}</option>))}
        </select></label>:<p className="pw-hint">没有可接收该文件的本人待办，或文件不可用。</p>}
    </section>}
    {board&&<section className="pw-panel case-workspace">
      <div className="case-queue-heading"><div><h2 id="case-queue-heading" tabIndex={-1}>{selectedNode?(scopedNodes[0]?.title||"派工单不可用"):"办理队列"}</h2>
        {selectedNode&&<button className="pw-link" type="button" onClick={()=>selectNode("")}>返回全部派工单</button>}</div>
        <div className="case-views" role="group" aria-label="跟进视图">
          <button aria-pressed={layout==="cases"} onClick={()=>switchLayout("cases")}><List size={15}/>按派工单</button>
          <button aria-pressed={layout==="board"} onClick={()=>switchLayout("board")}><Kanban size={15}/>按任务状态</button>
        </div>
      </div>
      {nodes.length>0&&<div className="case-queue-tools"><div className="case-tabs" role="group" aria-label="任务范围">
        <button type="button" aria-pressed={filter==="all"} onClick={()=>selectScope("all")}>{client?"全部可见任务":"全部任务"} <b>{candidates.length}</b></button>
        <button type="button" aria-pressed={filter==="mine"} onClick={()=>selectScope("mine")}>我经办的 <b>{candidates.filter(r=>ownTask(r.task)).length}</b></button>
        {board.canManage&&<button type="button" aria-pressed={filter==="review"} onClick={()=>selectScope("review")}>待我复核 <b>{candidates.filter(r=>r.task.canReview).length}</b></button>}
      </div><div className="case-filter-row">
        {!client&&<label>经办人<select aria-label="经办人" value={who} onChange={e=>{setWho(e.target.value);setExpanded("");writeView({assignee:e.target.value,task:""});}}><option value="">全部经办人</option>
          {Array.from(new Map(scopedNodes.flatMap(n=>n.tasks.map(t=>[t.assigneeId,t.assigneeName] as const)))).map(([id,name])=><option key={id} value={id}>{name}</option>)}
        </select></label>}
        <label>期限<select aria-label="期限" value={dueFilter} onChange={e=>{setDueFilter(e.target.value);setExpanded("");writeView({due:e.target.value,task:""});}}>
          <option value="">全部期限</option><option value="overdue">已逾期</option><option value="week">今天起 7 天</option><option value="unscheduled">期限待定</option>{dueFilter==="period"&&<option value="period">今天起 14 天</option>}</select></label>
        <label>任务状态<select aria-label="任务状态" value={stateFilter} onChange={e=>{setStateFilter(e.target.value);setExpanded("");writeView({state:e.target.value,task:""});}}>
          <option value="">全部状态</option>{Object.entries(stateLabels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        {(dueFilter||stateFilter||who)&&<button className="pw-link" onClick={()=>{setWho("");setStateFilter("");setDueFilter("");setExpanded("");writeView({assignee:"",state:"",due:"",task:""});}}>清除筛选</button>}
      </div></div>}
      {expanded&&!current&&!error&&<p role="status" className="pw-hint">所选任务已离开当前范围。</p>}
      {!rows.length&&<div className="case-zero"><Folders size={28} strokeWidth={1.4}/><h3>{!nodes.length?(board.sourceUnavailable?"尚无可确认的办理任务":client?"目前没有分派给你的任务":"暂无派工单"):"没有符合条件的任务"}</h3>
        {filtered&&nodes.length>0&&<button type="button" className="pw-link" onClick={clearFilters}>查看全部派工单和任务</button>}
        {!nodes.length&&board.canManage&&<p>{draftCount>0?"可从上方的跟进线索核对原文并派工，也可以新建派工单。":"建立派工单后，可将交件、核对或送交任务分给项目成员。"}</p>}
      </div>}
      <div className={"case-columns"+(current?" inspecting":"")}>
        {layout==="cases"&&rows.length>0&&<div className="case-groups">{Array.from(byNode.entries()).map(([id,items])=>{
          const node=items[0].node,complete=node.tasks.filter(t=>t.state==="done").length;
          const open=id===selectedNode||id===current?.node.id;
          const firstOpen=items.find(t=>t.task.state!=="done");
          return <article className="case-group" key={id}><header><div><h3>{node.title}</h3><small>{node.ownerName?"发起人 "+node.ownerName:""}{node.dueDate&&" · "+node.dueDate+" 截止"}</small></div>
            <span>{complete===node.tasks.length?"可见任务已办完":complete+" / "+node.tasks.length+" 项已完成"}</span></header>
            <progress className="case-progress" aria-label={node.title+"已完成任务"} max={node.tasks.length} value={complete}/>
            {open?<ul className="case-group-tasks">{items.map(({task})=>taskButton(node,task,true))}</ul>:<>{firstOpen&&<div className="case-next"><small>最早待跟进</small><ul>{taskButton(node,firstOpen.task,true)}</ul></div>}
              <button type="button" id={"case-node-"+id} className="pw-link case-group-open" onClick={()=>selectNode(id)}>查看派工单 · {items.length} 项任务 <ChevronRight size={14}/></button></>}
          </article>;
        })}</div>}
        {layout==="board"&&rows.length>0&&<div className="case-lanes">{(Object.keys(stateLabels) as Task["state"][]).map(state=>{
          const items=rows.filter(r=>r.task.state===state);
          return <section key={state} className={"case-lane "+state}><div className="case-lane-heading"><h3>{stateLabels[state]}</h3><b>{items.length}</b></div>
            <ul>{items.map(({node,task})=>taskButton(node,task,false))}</ul></section>;
        })}</div>}
        {current&&<aside className="case-inspector" id="case-task-detail" aria-label="任务详情"><header><span>{current.node.title}<ChevronRight size={12}/>办理任务</span>
          <button className="pw-link" type="button" aria-label="关闭任务详情" onClick={closeInspector}><X size={16}/></button></header>
          <h3 id="case-inspector-title" tabIndex={-1}>{current.task.title}</h3>
          <div className="case-meta"><span className={"case-status "+current.task.state}>{taskLabel(current.task)}</span>
            <span>{current.task.assigneeName}</span><span><CalendarDays size={14}/>{current.task.dueDate||"期限待定"}</span></div>
          <TaskDetail key={current.task.id+"-"+current.task.version} t={current.task} board={board} files={files} canUpload={canUpload}
            back={{backScope:filter,backLayout:layout,backDue:dueFilter,backNode:selectedNode,backState:stateFilter,backWho:who}}
            filesError={filesError} projectId={projectId} actorId={actorId} preselected={incoming} busy={busy} act={act} run={run}/>
        </aside>}
      </div>
      {currentNode&&<section className="case-published" key={currentNode.id}><NodeUpdate node={currentNode} canManage={board.canManage} busy={busy} run={run} act={act}/></section>}
    </section>}
  </div>;
}
