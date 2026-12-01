"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { CalendarDays, ChevronRight, FileText, Plus, RefreshCw, X } from "lucide-react";
import { downloadResponse } from "./cloud-evidence";
import "./followup.css";

type Person={id:string;name:string;role:string};
type Source={id:string;name:string;etag:string;uploadedBy?:string|null;uploadedAt?:string|null};
type ScopeFile=Source & {uploadedBy:string|null;canAttachToTask:boolean};
type HistoryItem={action:string;actorName:string;at:string;note:string;attachment?:Source|null};
type SourceNote={id:string; fileId:string; etag:string; currentEtag:string; name:string; location:string; note:string; actorName:string; at:string};
type Task={id:string;title:string;kind:"file"|"action";assigneeId:string;assigneeName:string;dueDate:string;
  state:"pending"|"submitted"|"returned"|"done";version:number;canSubmit:boolean;canReview:boolean;attachment:Source|null;events:HistoryItem[];sourceNote?:SourceNote};
type CaseNode={id:string;title:string;dueDate:string;ownerName:string;state:"active"|"done";tasks:Task[];updates:Omit<HistoryItem,"action">[]};
type Board={actorId:string;canManage:boolean;assignees:Person[];nodes:CaseNode[];sourceUnavailable?:boolean};
type CaseAction=(payload:Record<string,unknown>,signal:AbortSignal)=>Promise<void>;
type Run=(fn:(signal:AbortSignal)=>Promise<void>,message:string)=>Promise<boolean>;
const api="/workbench-api/";
const stateLabels:Record<Task["state"],string>={pending:"待办理",submitted:"待复核",returned:"需补正",done:"已完成"};
const actions:Record<string,string>={create:"建立待办",submit:"提交办理结果",confirm:"确认完成",return:"退回补正",reassign:"移交经办"};
const dateFormat=new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
const stamp=(at:string)=>Number.isFinite(Date.parse(at))?dateFormat.format(new Date(at)):at;
const today=()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai"}).format(new Date());
const taskLabel=(t:Task)=>t.state==="pending"&&t.kind==="file"?"待交材料":stateLabels[t.state];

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
    const tasks=rows.map(i=>({title:String(data.get("title"+i)||"").trim(),kind:data.get("kind"+i),assigneeId:data.get("person"+i),dueDate:data.get("due"+i)||due}));
    if(!token.current)token.current=crypto.randomUUID();
    const created=await run(s=>act({action:"create",title:String(data.get("nodeTitle")||"").trim(),dueDate:due,tasks,requestId:token.current},s),"办理节点已建立");
    if(created)close();
  }
  return <form className="pw-panel case-create" onSubmit={save} onChange={()=>{token.current="";}}>
    <div className="pw-spread"><h2>新建办理节点</h2><button type="button" className="pw-link" onClick={close} disabled={busy}>取消</button></div>
    <fieldset disabled={busy}><div className="case-main-fields">
      <label>节点名称<input name="nodeTitle" required maxLength={200} autoFocus placeholder="如：申报材料核对"/></label>
      <label>节点截止日<input type="date" name="nodeDue" required/></label>
    </div>
    <div className="case-form-head"><h3>办理事项</h3><button type="button" className="pw-link" disabled={rows.length>=100} onClick={()=>{token.current="";setRows([...rows,next.current++]);}}><Plus size={14}/>添加事项</button></div>
    {rows.map((i,idx)=><div className="case-form-row" key={i}>
      <label>事项 {idx+1}<input name={"title"+i} required maxLength={200} placeholder="如：提交付款凭证"/></label>
      <label>类型<select name={"kind"+i}><option value="file">提交材料</option><option value="action">办理动作</option></select></label>
      <label>经办人<select name={"person"+i} required defaultValue=""><option value="" disabled>选项目成员</option>{people.map(p=><option key={p.id} value={p.id}>{p.name} · {p.role==="client"?"委托人":"内部成员"}</option>)}</select></label>
      <label>事项截止日<input type="date" name={"due"+i} aria-description="留空时沿用节点截止日"/></label>
      {rows.length>1&&<button type="button" className="pw-link" aria-label={"移除事项 "+(idx+1)} onClick={()=>{token.current="";setRows(rows.filter(x=>x!==i));}}>移除</button>}
    </div>)}
    <div className="case-form-foot"><small>事项截止日留空时沿用节点截止日。</small><button className="pw-button main" disabled={!people.length}>建立节点</button></div>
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
    if(await run(s=>act({action:"publish",nodeId:node.id,note:note.trim(),requestId:token.current},s),"节点进展已发布")){
      setDraft(false);setNote("");token.current="";
    }
  }
  if(!updates.length&&!canManage)return null;
  return <section className="case-updates"><div className="pw-spread"><h4>节点进展</h4>
    {canManage&&!draft&&<button type="button" className="pw-link" onClick={()=>setDraft(true)}>发布进展</button>}</div>
    {draft&&canManage&&<form onSubmit={publish}><label>进展说明<textarea value={note} required maxLength={2000} onChange={e=>{setNote(e.target.value);token.current="";}}/></label>
      <div className="case-form-foot"><small>内部项目团队和此节点的经办委托人可见。</small><div className="pw-actions"><button type="button" className="pw-link" disabled={busy} onClick={()=>setDraft(false)}>取消</button><button className="pw-button main" disabled={busy||!note.trim()}>确认发布</button></div></div></form>}
    {updates.length>0&&<ol className="case-history">{[...updates].sort((a,b)=>b.at.localeCompare(a.at)).map((u,i)=><li key={u.at+i}><p>{u.note}</p><small>{u.actorName} · {stamp(u.at)}</small></li>)}</ol>}
  </section>;
}

function TaskDetail({t,board,files,canUpload,filesError,projectId,actorId,preselected,busy,act,run,back}:
  {t:Task&{dueBasis?:string;investigationEdge?:string};board:Board;files:ScopeFile[];canUpload:boolean;filesError:string;projectId:string;actorId:string;preselected:string;busy:boolean;act:CaseAction;run:Run;back:Record<string,string>}){
  const [fileId,setFileId]=useState(preselected),[pending,setPending]=useState<File|null>(null);
  const [note,setNote]=useState(""),[person,setPerson]=useState(""),[mode,setMode]=useState<""|"return"|"handoff">("");
  const uploaded=useRef<Source|null>(null);
  const input=useRef<HTMLInputElement>(null);
  const [handoff,setHandoff]=useState("");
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
        await act({action:"submit",taskId:t.id,version:t.version,note:note.trim(),...(t.kind==="file"&&source?{fileId:source.id,etag:source.etag}:{})},s);
      }catch(err){
        if(uploaded.current && !(err instanceof HttpError&&err.status===401)){
          throw new Error("文件已存入项目资料。"+(err instanceof Error?err.message:"提交未确认。")+" 请核对事项状态，仍待办理时可直接提交已有原件。");
        }
        throw err;
      }
    },"已提交，等待复核");
  }
  const actOn=(action:string,extra:Record<string,unknown>,msg:string)=>run(s=>act({action,taskId:t.id,version:t.version,...extra},s),msg);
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
    {lastHandoff&&<section className="case-handoff"><h4>最近交接</h4><p>{lastHandoff.note}</p><small>{lastHandoff.actorName} · {stamp(lastHandoff.at)}</small></section>}
    {t.investigationEdge&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"investigation",project:projectId,edge:t.investigationEdge})}>回到调查断点</a>}
    {source&&<section className="case-source-note"><h4>来源备注</h4><p>{source.note}</p>
      <small>截止依据 · {t.dueBasis||"未记录"}</small>
      <small>{source.actorName} · {stamp(source.at)}{source.location&&" · "+source.location}</small>
      <a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId,file:source.fileId,note:source.id,etag:source.etag,location:source.location,fromTask:t.id,...back})}>
        <FileText size={15}/>{source.name}</a>
      {source.etag!==source.currentEtag&&<small className="case-late">原件已更新，备注针对先前版本。</small>}
    </section>}
    {returned?.note&&<div className="case-return-note"><strong>补正要求</strong><p>{returned.note}</p></div>}
    {t.attachment&&<div className="case-source"><FileText size={17}/><strong>{t.attachment.name}</strong>
      <button type="button" className="pw-link" disabled={busy} onClick={()=>{if(t.attachment)void download(t.attachment);}}>下载提交版本</button></div>}
    {t.kind==="file"&&!t.attachment&&(t.state==="submitted"||t.state==="done")&&<p className="pw-hint">当前原件不可用，或版本已变化。</p>}
    {t.canSubmit&&<form onSubmit={submit}><fieldset disabled={busy}>
      {t.kind==="file"&&<div className="case-file-pick">
        {canUpload&&<label>上传新材料 <input aria-label="上传新材料" ref={input} type="file" onChange={e=>{uploaded.current=null;setFileId("");setPending(e.target.files?.[0]||null);}}/></label>}
        <label>选用项目原件<select value={pending?"":fileId} onChange={e=>{uploaded.current=null;setFileId(e.target.value);setPending(null);if(input.current)input.current.value="";}}>
          <option value="">选择文件</option>{files.map(f=><option key={f.id} value={f.id}>{f.name}{f.uploadedBy?" · "+f.uploadedBy:""}</option>)}
        </select></label>
        {filesError&&<small role="alert">{filesError}</small>}
        {pending&&pending.size>100*1024*1024&&<small role="alert">单份上传上限为 100 MiB。</small>}
      </div>}
      <label>办理说明（选填）<textarea value={note} maxLength={2000} onChange={e=>setNote(e.target.value)}/></label>
      <button className="pw-button main" disabled={t.kind==="file"&&(!picked&&!pending&&!uploaded.current||!!pending&&pending.size>100*1024*1024)}>{t.kind==="file"?"提交材料":"提交办理结果"}</button>
    </fieldset></form>}
    <div className="pw-actions">
      {t.canReview&&<><button type="button" className="pw-button main" disabled={busy||(t.kind==="file"&&!t.attachment)} onClick={()=>void actOn("confirm",{},"已确认完成")}>确认完成</button>
        <button type="button" className="pw-button" disabled={busy} onClick={()=>setMode(mode==="return"?"":"return")}>退回补正</button></>}
      {board.canManage&&t.state!=="done"&&<button type="button" className="pw-link" disabled={busy} onClick={()=>setMode(mode==="handoff"?"":"handoff")}>移交经办</button>}
    </div>
    {mode==="return"&&t.canReview&&<form onSubmit={e=>{e.preventDefault();if(note.trim())void actOn("return",{note:note.trim()},"已退回，等待补正");}}>
      <label>补正要求<textarea value={note} required maxLength={2000} onChange={e=>setNote(e.target.value)}/></label><button className="pw-button" disabled={busy||!note.trim()}>确认退回</button></form>}
    {mode==="handoff"&&board.canManage&&<form onSubmit={e=>{e.preventDefault();if(person)void actOn("reassign",{assigneeId:person,note:handoff.trim()},"已移交经办");}}>
      <label>新经办人<select value={person} required onChange={e=>setPerson(e.target.value)}><option value="">选择项目成员</option>
        {board.assignees.filter(p=>p.id!==t.assigneeId&&(!source||p.role!=="client")).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label>交接说明（新经办人可见）<textarea value={handoff} onChange={e=>setHandoff(e.target.value)} maxLength={1800} placeholder="剩余事项、已核材料及下一步"/></label>
        {t.state==="submitted"&&<small>移交后由新经办人重新提交。</small>}<button className="pw-button" disabled={busy||!person}>确认移交</button></form>}
    {!!t.events.length&&<details className="case-event-log" open><summary>办理记录 · {t.events.length} 条</summary><ol className="case-history">
      {[...t.events].sort((a,b)=>b.at.localeCompare(a.at)).map((e,i)=><li key={e.at+i}><strong>{actions[e.action]||"办理记录"}</strong>
        <small>{e.actorName} · {stamp(e.at)}</small>{e.note&&<p>{e.note}</p>}
        {e.attachment&&<div className="case-source"><button type="button" className="pw-link" disabled={busy} onClick={()=>{if(e.attachment)void download(e.attachment);}}><FileText size={14}/>{e.attachment.name}</button>
          {e.attachment.uploadedBy&&<small>上传人 {e.attachment.uploadedBy}{e.attachment.uploadedAt&&" · "+stamp(e.attachment.uploadedAt)}</small>}</div>}</li>)}</ol></details>}
    {board.canManage&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"projects",project:projectId,timeTask:t.id})+"#work-journal"}>登记工时</a>}
  </div>;
}

export default function FollowupBoard({projectId,actorId,client,lawyer=false,lead=false,onExpired}:{projectId:string;actorId:string;client:boolean;lawyer?:boolean;lead?:boolean;onExpired:()=>void}){
  const [board,setBoard]=useState<Board|null>(null),[files,setFiles]=useState<ScopeFile[]>([]);
  const [canUpload,setCanUpload]=useState(false),[filesError,setFilesError]=useState("");
  const [error,setError]=useState(""),[notice,setNotice]=useState(""),[busy,setBusy]=useState(false);
  const [create,setCreate]=useState(false),[expanded,setExpanded]=useState(""),[incoming,setIncoming]=useState("");
  const [filter,setFilter]=useState<"all"|"mine"|"review">("all");
  const [who,setWho]=useState("");
  const [selectedNode,setSelectedNode]=useState(""),[stateFilter,setStateFilter]=useState(""),[dueFilter,setDueFilter]=useState("");
  const chooseDefault=useRef(false);
  const refreshController=useRef<AbortController|null>(null), actionController=useRef<AbortController|null>(null);
  const refresh=useCallback(async()=>{
    refreshController.current?.abort();
    const c=new AbortController();refreshController.current=c;
    const q=new URLSearchParams({projectId});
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
      if(data.nodes.some(n=>n.tasks.some(t=>t.canSubmit&&t.kind==="file"))){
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
      setBoard(null);setFiles([]);setCreate(false);setError(e instanceof Error?e.message:"无法读取办理节点。");
    }
  },[actorId,projectId,onExpired]);
  useEffect(()=>{
    const route=()=>{
      const q=new URLSearchParams(window.location.search);
      const task=q.get("task")||"",file=q.get("file")||"",scope=q.get("scope");
      chooseDefault.current=lead&&!task&&!file&&!scope&&!q.get("node")&&!q.get("due")&&!q.get("state")&&!q.get("assignee");
      setExpanded(task);setIncoming(file);setWho(file?"":q.get("assignee")||"");
      setSelectedNode(file?"":q.get("node")||"");
      setDueFilter(file?"":q.get("due")||"");setStateFilter(file?"":q.get("state")||"");
      setFilter(file||task&&!scope?"all":scope==="review"?"review":scope==="mine"||
        (lawyer&&!scope&&!q.has("node")&&!q.has("due")&&!q.has("state"))?"mine":"all");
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
      if(el){el.scrollIntoView({block:"nearest"});focusOnce.current=id;}
    }
  },[board,expanded]);
  const act:CaseAction=async (payload,s)=>{
    const response=await json<{ok:boolean}>("case-nodes",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({...payload,projectId,expectedActorId:actorId}),signal:s});
    if(!response.ok)throw new Error("办理结果待确认，请刷新核对。");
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
  const horizon=new Date(due+"T00:00:00Z");horizon.setUTCDate(horizon.getUTCDate()+13);
  const endOfPeriod=horizon.toISOString().slice(0,10);
  const tasks=board?.nodes.flatMap(n=>n.tasks)||[];
  const visible=(t:Task)=>(filter==="all"||(filter==="review"&&t.canReview)||(filter==="mine"&&t.assigneeId===actorId&&t.state!=="done"))
    &&(!who||t.assigneeId===who)&&(!stateFilter||t.state===stateFilter)
    &&(!dueFilter||(!!t.dueDate&&t.state!=="done"&&(dueFilter==="overdue"?t.dueDate<due:t.dueDate>=due&&t.dueDate<=endOfPeriod)));
  const groups=board?.nodes.filter(n=>!selectedNode||selectedNode===n.id)||[];
  const rows=groups.flatMap(node=>node.tasks.filter(visible).map(task=>({node,task}))).sort((a,b)=>(a.task.dueDate||"9999").localeCompare(b.task.dueDate||"9999")||a.task.title.localeCompare(b.task.title,"zh-CN"));
  const current=rows.find(r=>r.task.id===expanded);
  const currentNode=current?.node||board?.nodes.find(n=>n.id===selectedNode);
  function focusTask(id:string){
    setExpanded(id);
    const u=new URL(window.location.href);
    if(id)u.searchParams.set("task",id);else u.searchParams.delete("task");
    window.history.replaceState(null,"",u);
    if(id)requestAnimationFrame(()=>document.getElementById("case-inspector-title")?.focus({preventScroll:window.innerWidth>980}));
  }
  function selectScope(value:"all"|"mine"|"review"){
    setFilter(value);setWho("");setStateFilter("");setDueFilter("");focusTask("");
  }
  return <div className="pw-stack case-board">
    <section className="pw-panel case-toolbar"><div className="pw-spread">
      <h2>办理节点</h2><div className="pw-actions">
        <button type="button" className="pw-link" disabled={busy} onClick={()=>{setError("");void refresh();}}><RefreshCw size={14}/>刷新</button>
        {board?.canManage&&!create&&<button type="button" className="pw-button main" disabled={busy} onClick={()=>setCreate(true)}><Plus size={15}/>新建节点</button>}
      </div></div>
      {!!board?.nodes.length&&<nav aria-label="项目节点" className="case-stages">
        <button type="button" aria-pressed={!selectedNode} onClick={()=>{setSelectedNode("");focusTask("");}}><strong>全部节点</strong><small>{board.nodes.length} 个</small></button>
        {board.nodes.map(n=><button type="button" key={n.id} aria-pressed={n.id===selectedNode} onClick={()=>{setSelectedNode(n.id);focusTask("");}}>
          <strong><i className={n.state==="done"?"done":""}/>{n.title}</strong><small>{n.dueDate} · {n.tasks.filter(t=>t.state==="done").length}/{n.tasks.length} 完成</small>
        </button>)}
      </nav>}
    </section>
    {error&&<p className="pw-status" role="alert">{error}</p>}
    {(busy||notice)&&<p className="pw-hint" role="status">{busy?"正在处理…":notice}</p>}
    {board?.sourceUnavailable&&<p className="pw-status" role="status">来源原件暂不可核对，请刷新后查看阅卷待办。</p>}
    {create&&board?.canManage&&<CreateNode people={board.assignees} run={run} act={act} busy={busy} close={()=>setCreate(false)}/>}
    {!board&&!error&&<p role="status" className="pw-empty">正在读取办理节点…</p>}
    {incoming&&board&&<section className="pw-panel case-incoming">
      {files.some(f=>f.id===incoming)?<label>将「{files.find(f=>f.id===incoming)?.name}」用于待办
        <select value={tasks.find(t=>t.id===expanded&&t.canSubmit&&t.kind==="file")?.id||""} onChange={e=>{setFilter("all");setWho("");setSelectedNode("");setStateFilter("");setDueFilter("");focusTask(e.target.value);}}>
          <option value="">选择本人可办理的交件事项</option>{board.nodes.flatMap(n=>n.tasks.filter(t=>t.canSubmit&&t.kind==="file").map(t=><option key={t.id} value={t.id}>{n.title} · {t.title}</option>))}
        </select></label>:<p className="pw-hint">没有可接收该文件的本人待办，或文件不可用。</p>}
    </section>}
    {board&&<section className="pw-panel case-workspace">
      <div className="pw-spread"><h2>{selectedNode?(groups[0]?.title||"节点不可用"):"办理看板"}</h2>
        <div className="case-tabs" role="group" aria-label="事项范围">
          <button type="button" aria-pressed={filter==="all"} onClick={()=>selectScope("all")}>{client?"全部事项":"全团队"}</button>
          <button type="button" aria-pressed={filter==="mine"} onClick={()=>selectScope("mine")}>我经办的 <b>{tasks.filter(t=>t.assigneeId===actorId&&t.state!=="done").length}</b></button>
          {board.canManage&&<button type="button" aria-pressed={filter==="review"} onClick={()=>selectScope("review")}>待我复核 <b>{tasks.filter(t=>t.canReview).length}</b></button>}
        </div>
      </div>
      {!client&&<div className="rf-page-tools"><label>经办人 <select aria-label="经办人" value={who} onChange={e=>{setWho(e.target.value);focusTask("");}}>
        <option value="">全部经办人</option>{Array.from(new Map(tasks.map(t=>[t.assigneeId,t.assigneeName])).entries()).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>
        <label>期限 <select aria-label="期限" value={dueFilter} onChange={e=>{setDueFilter(e.target.value);focusTask("");}}><option value="">全部期限</option><option value="overdue">已逾期</option><option value="period">未来 14 天</option></select></label>
        <label>状态 <select aria-label="状态" value={stateFilter} onChange={e=>{setStateFilter(e.target.value);focusTask("");}}><option value="">全部状态</option>{Object.entries(stateLabels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></div>}
      {(dueFilter||stateFilter)&&<p className="case-meta">{dueFilter==="overdue"?"已逾期":dueFilter?"未来 14 天":""} {stateLabels[stateFilter as Task["state"]]}
        <button className="pw-link" onClick={()=>{setDueFilter("");setStateFilter("");}}>清除筛选</button></p>}
      {expanded&&!current&&!error&&<p role="status" className="pw-hint">所选待办不在当前范围。</p>}
      {!rows.length&&<p className="case-noitems">{!board.nodes.length?(board.canManage?"尚未建立办理节点。":"暂无分派的事项。"):"当前范围暂无事项。"}
        {board.nodes.length>0&&(filter!=="all"||!!selectedNode||!!dueFilter||!!stateFilter||!!who)&&<button type="button" className="pw-link" onClick={()=>{selectScope("all");setSelectedNode("");}}>查看全部事项</button>}</p>}
      <div className={"case-columns"+(current?" inspecting":"")}>
        <div className="case-lanes">{(Object.keys(stateLabels) as Task["state"][]).map(state=>{
          const items=rows.filter(r=>r.task.state===state);
          return <section key={state} className={"case-lane "+state}><div className="case-lane-heading"><h3>{stateLabels[state]}</h3><b>{items.length}</b></div>
            <ul>{items.map(({node,task:t})=><li key={t.id} id={"case-task-"+t.id}>
              <button type="button" className="case-card" aria-pressed={t.id===expanded} onClick={()=>focusTask(t.id===expanded?"":t.id)}>
                <small>{node.title}</small><strong>{t.title}</strong>
                {t.sourceNote&&<span className="case-card-source"><FileText size={12}/>{t.sourceNote.name}</span>}
                <span className="case-card-meta">{t.assigneeName}<time className={t.state!=="done"&&t.dueDate<due?"case-late":""} dateTime={t.dueDate}>
                  {t.state!=="done"&&t.dueDate<due?"逾期 ":""}{t.dueDate?.slice(5)}</time></span>
              </button>
            </li>)}</ul>
          </section>;
        })}</div>
        {current&&<aside className="case-inspector" aria-label="待办详情"><header><span>{current.node.title}<ChevronRight size={12}/>办理事项</span>
          <button className="pw-link" type="button" aria-label="关闭待办详情" onClick={()=>{const id=expanded;focusTask("");document.querySelector<HTMLButtonElement>("#case-task-"+CSS.escape(id)+" button")?.focus();}}><X size={16}/></button></header>
          <h3 id="case-inspector-title" tabIndex={-1}>{current.task.title}</h3>
          <div className="case-meta"><span className={"case-status "+current.task.state}>{taskLabel(current.task)}</span>
            <span>{current.task.assigneeName}</span><span><CalendarDays size={14}/>{current.task.dueDate}</span></div>
          <TaskDetail key={current.task.id+"-"+current.task.version} t={current.task} board={board} files={files} canUpload={canUpload}
            back={{backScope:filter,backDue:dueFilter,backNode:selectedNode,backState:stateFilter,backWho:who}}
            filesError={filesError} projectId={projectId} actorId={actorId} preselected={incoming} busy={busy} act={act} run={run}/>
        </aside>}
      </div>
      {currentNode&&<section className="case-published" key={currentNode.id}><div className="case-meta"><strong>{currentNode.title}</strong><span>负责人 {currentNode.ownerName}</span><span>截止 {currentNode.dueDate}</span></div>
        <NodeUpdate node={currentNode} canManage={board.canManage} busy={busy} run={run} act={act}/></section>}
    </section>}
  </div>;
}
