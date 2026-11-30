"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { ArrowLeft, ArrowUpRight, Download, FileText, ListPlus, LockKeyhole } from "lucide-react";
import ReviewPage, {type Anchor} from "./review-page";
import ModelPermission from "./model-permission";

type NoteTask={id:string; nodeId:string; title:string; state:string; assigneeName:string};
type Note={id:string; fileId:string; etag:string; location:string; note:string; actorName:string; at:string; tasks:NoteTask[]; anchor?:Anchor};
type Choices={actorId:string; canManage:boolean; notes:Note[]; nodes:{id:string;title:string}[]; assignees:{id:string;name:string}[]};
type FileInfo={id:string; etag:string; name:string};
type Preview={actorId:string; etag:string; warnings:string[]; lines:{location:string;text:string}[]};
type Save=(fields:Record<string,unknown>)=>Promise<boolean>;
const endpoint="/workbench-api/";
const states:Record<string,string>={pending:"待办理",returned:"需补正",submitted:"待复核",done:"已完成"};
const date=new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
const errorText=(err:unknown)=>err instanceof Error?err.message:"网络请求失败，请重试。";

class ReviewError extends Error { constructor(public status:number,message:string){super(message);} }
async function read<T>(path:string,init:RequestInit):Promise<T>{
  const r=await fetch(endpoint+path,{cache:"no-store",credentials:"same-origin",...init});
  const data=await r.json().catch(()=>null);
  if(!r.ok)throw new ReviewError(r.status,data?.error||"服务暂不可用，请重试。");
  if(!data)throw new Error("返回数据不完整，请重试。");
  return data;
}

function TaskForm({note,choices,save,busy,cancel}:{note:Note;choices:Choices;save:Save;busy:boolean;cancel:()=>void}){
  const [newNode,setNewNode]=useState(!choices.nodes.length);
  const request=useRef("");
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const f=new FormData(e.currentTarget);
    const field=(name:string)=>String(f.get(name)||"").trim();
    if(!request.current)request.current=crypto.randomUUID();
    const ok=await save({action:"note-task",noteId:note.id,requestId:request.current,title:field("title"),
      nodeId:field("node"),nodeTitle:newNode?field("nodeTitle"):"",assigneeId:field("assignee"),dueDate:field("due"),dueBasis:field("dueBasis")});
    if(ok)cancel();
  }
  return <form className="rf-task-form" onSubmit={submit} onChange={()=>{request.current="";}}>
    <fieldset disabled={busy}>
      <label>待办事项<input autoFocus name="title" maxLength={200} required/></label>
      <label>项目节点<select name="node" defaultValue={choices.nodes[0]?.id||""} onChange={e=>setNewNode(!e.target.value)}>
        {choices.nodes.map(n=><option key={n.id} value={n.id}>{n.title}</option>)}<option value="">新建节点</option></select></label>
      {newNode&&<label>节点名称<input name="nodeTitle" defaultValue="阅卷跟进" maxLength={200} required/></label>}
      <div className="rf-pair"><label>经办人<select name="assignee" required defaultValue=""><option value="" disabled>选择内部成员</option>
        {choices.assignees.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label>截止日<input type="date" name="due" required/></label></div>
      <label>截止依据<input name="dueBasis" maxLength={300} required placeholder="通知条款或团队安排"/></label>
      <div className="pw-actions"><button className="pw-button main" disabled={!choices.assignees.length}>建立待办</button>
        <button className="pw-link" type="button" onClick={cancel}>取消</button></div>
    </fieldset>
  </form>;
}

export default function ReviewFile({file,project,actor,internal,onExpired,download,close,focusNote,returnTask,returnLabel="返回原待办",sourceLocation,sourceEtag}:{
  file:FileInfo;project:string;actor:string;internal:boolean;onExpired:()=>void;download:()=>void;close:()=>void;focusNote:string;
  returnTask:string;returnLabel?:string;sourceLocation:string;sourceEtag:string;
}){
  const [choices,setChoices]=useState<Choices|null>(null),[readError,setReadError]=useState("");
  const [preview,setPreview]=useState<Preview|null>(null),[previewError,setPreviewError]=useState("");
  const [refreshKey,setRefreshKey]=useState(0);
  const [location,setLocation]=useState(""),[note,setNote]=useState(""),[draftEtag,setDraftEtag]=useState("");
  const [taskFor,setTaskFor]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const [lineLimit,setLineLimit]=useState(100);
  const isPdf=/\.pdf$/i.test(file.name);
  const [paper,setPaper]=useState<"page"|"text">(isPdf?"page":"text");
  const [page,setPage]=useState(()=>sourceEtag===file.etag?Number(/^第\s*(\d+)\s*页/.exec(sourceLocation)?.[1]||1):1),[anchor,setAnchor]=useState<Anchor|null>(null);
  const [active,setActive]=useState<{etag:string;location:string;anchor?:Anchor}|null>(null);
  const [purpose,setPurpose]=useState("其他依据");
  const [mobileTab,setMobileTab]=useState<"paper"|"notes">("paper");
  const returnCard=useRef("");
  const visibleAnchor=active?.etag===file.etag?active:null;
  const linkedCard=focusNote?choices?.notes.find(n=>n.id===focusNote):undefined;
  const awaitingCard=!!focusNote&&internal&&!choices&&!readError;
  const unknownCard=!!focusNote&&!linkedCard&&!awaitingCard;
  const staleVersion=[sourceEtag,linkedCard?.etag,active?.etag].find(tag=>tag&&tag!==file.etag);
  const unversioned=Boolean(sourceLocation&&!sourceEtag&&!focusNote);
  const withholdOriginal=awaitingCard||unknownCard||unversioned||Boolean(staleVersion);
  const currentHref="/workbench/?"+new URLSearchParams({view:"project-files",project,file:file.id});
  const load=useRef<AbortController|null>(null),action=useRef<AbortController|null>(null),request=useRef("");
  const targetFocused=useRef(""),fileTitle=useRef<HTMLHeadingElement>(null);
  const refresh=useCallback(async()=>{
    if(!internal)return;
    load.current?.abort();
    const c=new AbortController();load.current=c;
    try{
      const q=new URLSearchParams({projectId:project,fileId:file.id,expectedActorId:actor});
      const data=await read<Choices>("case-nodes?"+q,{signal:c.signal});
      if(c.signal.aborted)return;
      if(data.actorId!==actor){setChoices(null);onExpired();return;}
      setChoices(data);setReadError("");
    }catch(err){if(!c.signal.aborted){setChoices(null);setReadError(errorText(err));if(err instanceof ReviewError&&err.status===401)onExpired();}}
  },[actor,project,file.id,internal,onExpired]);
  useEffect(()=>{
    fileTitle.current?.focus();
    void refresh();
    const check=()=>{if(!document.hidden&&!action.current)void refresh();};
    const timer=window.setInterval(check,30000);window.addEventListener("focus",check);
    return ()=>{clearInterval(timer);window.removeEventListener("focus",check);load.current?.abort();action.current?.abort();};
  },[refresh]);
  useEffect(()=>{
    const key=[focusNote,sourceLocation,sourceEtag,file.etag].join("|");
    if(targetFocused.current===key)return;
    const card=focusNote?choices?.notes.find(n=>n.id===focusNote):undefined;
    if(focusNote&&!card)return;
    const ref=card||(sourceLocation?{location:sourceLocation,etag:sourceEtag,anchor:undefined}:null);
    if(!ref)return;
    if(card)returnCard.current=card.id;
    if(ref.etag!==file.etag){setActive(ref);setMobileTab("paper");}
    else{
      const match=/^第\s*(\d+)\s*页/.exec(ref.location);
      const usePage=isPdf&&!!match&&(ref.anchor?.kind==="page"||!ref.anchor);
      setPaper(usePage?"page":"text");if(usePage)setPage(Number(match![1]));
      setMobileTab("paper");setActive(ref);
    }
    targetFocused.current=key;
  },[choices,focusNote,sourceLocation,sourceEtag,file.etag,isPdf]);
  useEffect(()=>{
    if(!visibleAnchor||!preview||paper!=="text")return;
    const index=preview.lines.findIndex(line=>line.location===visibleAnchor.location);
    if(index<0){setNotice("此版本文字预览中没有该位置，请下载原件核对。");return;}
    if(index>=lineLimit){setLineLimit(index+1);return;}
    document.getElementById("rf-line-"+index)?.focus();
  },[visibleAnchor,preview,paper,lineLimit]);
  useEffect(()=>{
    setPreview(null);setPreviewError("");setLineLimit(100);
    if(withholdOriginal||(isPdf&&paper==="page"))return;
    const c=new AbortController();
    const q=new URLSearchParams({projectId:project,id:file.id,etag:file.etag,expectedActorId:actor});
    void read<Preview>("managed-preview?"+q,{signal:c.signal}).then(data=>{
      if(c.signal.aborted)return;
      if(data.actorId!==actor){onExpired();return;}
      if(data.etag!==file.etag)throw new Error("原件已更新，请重新打开文件。");
      setPreview(data);
    }).catch(err=>{
      if(c.signal.aborted)return;
      if(err instanceof ReviewError&&err.status===401)onExpired();
      else setPreviewError(errorText(err));
    });
    return ()=>c.abort();
  },[actor,project,file.id,file.etag,onExpired,refreshKey,withholdOriginal,isPdf,paper]);
  const save:Save=async(fields)=>{
    if(action.current)return false;
    const c=new AbortController();action.current=c;setBusy(true);setError("");setNotice("");
    try{
      await read("case-nodes",{signal:c.signal,method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({...fields,projectId:project,expectedActorId:actor})});
      if(c.signal.aborted)return false;
      setNotice(fields.action==="add-note"?"备注已保存":"待办已建立");
      await refresh();return !c.signal.aborted;
    }catch(err){
      if(c.signal.aborted)return false;
      if(err instanceof ReviewError&&err.status===401)onExpired();
      else {setError(errorText(err));await refresh();}
      return false;
    }finally{if(!c.signal.aborted){action.current=null;setBusy(false);}}
  };
  const staleDraft=!!draftEtag&&draftEtag!==file.etag;
  const changeDraft=()=>{if(!draftEtag)setDraftEtag(file.etag);request.current="";};
  function pick(loc:string, value:Anchor){
    changeDraft();setLocation(loc);setAnchor(value);setActive({etag:file.etag,location:loc,anchor:value});
    setMobileTab("notes");requestAnimationFrame(()=>document.getElementById("rf-note-body")?.focus());
  }
  function pickText(loc:string,line:string,element:HTMLElement,whole=false){
    let quote=Array.from(line).slice(0,2000).join(""), start=0;
    if(!whole){
      const selection=window.getSelection();
      if(!selection?.rangeCount||selection.isCollapsed)return;
      const range=selection.getRangeAt(0);
      if(!element.contains(range.startContainer)||!element.contains(range.endContainer))return;
      const before=range.cloneRange();before.selectNodeContents(element);before.setEnd(range.startContainer,range.startOffset);
      quote=range.toString();start=Array.from(before.toString()).length;
      if(!quote.trim())return;
      if(Array.from(quote).length>2000){setError("一次最多引用 2,000 字。");return;}
    }
    pick(loc,{kind:/\.xlsx$/i.test(file.name)?"cell":"passage",quote,start,purpose});
  }
  function goBackToCard(){
    setMobileTab("notes");
    requestAnimationFrame(()=>document.getElementById("review-note-"+returnCard.current)?.focus());
  }
  function revisit(n:Note){
    returnCard.current=n.id;
    if(n.etag!==file.etag){setActive(n);setMobileTab("paper");return;}
    const p=/^第\s*(\d+)\s*页/.exec(n.location);
    if(isPdf&&p&&(n.anchor?.kind==="page"||!n.anchor)){setPage(Number(p[1]));setPaper("page");}
    else setPaper("text");
    setActive({...n});setMobileTab("paper");
    requestAnimationFrame(()=>document.getElementById("rf-paper-title")?.focus());
  }
  async function addNote(e:FormEvent){
    e.preventDefault();if(!note.trim()||staleDraft)return;
    if(!request.current)request.current=crypto.randomUUID();
    if(await save({action:"add-note",fileId:file.id,etag:file.etag,location:location.trim(),note:note.trim(),
      ...(anchor?{anchor:{...anchor,purpose}}:{}),requestId:request.current})){
      setNote("");setLocation("");setAnchor(null);setDraftEtag("");request.current="";
    }
  }
  return <section className="rf-desk" aria-label="文件查阅">
    <header className="rf-header"><div>{returnTask?<a className="pw-link" href={returnTask}><ArrowLeft size={14}/>{returnLabel}</a>:
      <button type="button" className="pw-link" onClick={close}><ArrowLeft size={14}/>文件目录</button>}
      <h2 ref={fileTitle} tabIndex={-1}>{file.name}</h2></div>
      {!withholdOriginal&&<button className="pw-button" type="button" onClick={download}><Download size={15}/>下载原件</button>}</header>
    {internal&&<nav className="rf-mobile-switch" aria-label="阅卷显示"><button aria-pressed={mobileTab==="paper"} onClick={()=>setMobileTab("paper")}>原件</button><button aria-pressed={mobileTab==="notes"} onClick={()=>setMobileTab("notes")}>证据与意见</button></nav>}
    <div className={"rf-body rf-mobile-"+mobileTab+(!internal?" rf-document-only":"")}>
      <section className="rf-paper"><div className="rf-section-title"><h3 id="rf-paper-title" tabIndex={-1}><FileText size={16}/>文件原文</h3>
        {!withholdOriginal&&<details className="rf-version"><summary>版本</summary><code>{file.etag}</code></details>}</div>
        {isPdf&&!withholdOriginal&&<nav className="rf-page-tools" aria-label="PDF 阅读方式"><button className="pw-link" aria-pressed={paper==="page"} onClick={()=>setPaper("page")}>原页</button><button className="pw-link" aria-pressed={paper==="text"} onClick={()=>setPaper("text")}>文字</button></nav>}
        {returnCard.current&&<button className="pw-link" onClick={goBackToCard}>返回证据卡</button>}
        {awaitingCard?<p className="rf-empty" role="status">正在核对引用版本…</p>:
          unknownCard?<p className="rf-warning" role="status">证据卡不可用。 <a href={currentHref}>打开当前版本</a></p>:
          unversioned?<p className="rf-warning" role="status">此引文缺少原件版本，须重新定位。 <a href={currentHref}>打开当前版本</a></p>:
          staleVersion?<div className="rf-warning" role="status"><p>当前原件版本与引文不一致，引用版本已不可取。</p>
            <p>引用版本 <code>{staleVersion}</code>{(linkedCard?.location||active?.location||sourceLocation)&&<> · {linkedCard?.location||active?.location||sourceLocation}</>}</p>
            <a href={currentHref}>打开当前版本</a></div>:
          paper==="page"&&isPdf?<ReviewPage file={file.id} project={project} actor={actor} etag={file.etag} page={page}
          rect={visibleAnchor?.anchor?.page===page?visibleAnchor.anchor.rect:undefined}
          onPage={setPage} onExpired={onExpired} onPick={choices?.canManage?((p,rect)=>pick("第 "+p+" 页",{kind:"page",purpose,quote:"",page:p,...(rect?{rect}:{})})):undefined}/>:
        previewError?<div className="rf-empty" role="status"><p>{previewError}</p>
          <button className="pw-link" type="button" onClick={()=>setRefreshKey(k=>k+1)}>重试预览</button></div>:
          !preview?<p className="rf-empty" role="status">正在读取原件文字…</p>:
          <div className="rf-paper-scroll" tabIndex={0} aria-label="原件文字预览">
            {preview.warnings.map((w,i)=><p className="rf-warning" key={i}>{w}</p>)}
            {preview.lines.slice(0,lineLimit).map((line,i)=>{
              const mark=visibleAnchor?.location===line.location?visibleAnchor.anchor:null;
              const a=mark?.start??0, chars=Array.from(line.text),end=a+Array.from(mark?.quote||"").length;
              const verified=!!mark?.quote&&chars.slice(a,end).join("")===mark.quote;
              return <div className="rf-passage" id={"rf-line-"+i} tabIndex={-1} data-current={visibleAnchor?.location===line.location} key={i}>
                {choices?.canManage?<button type="button" className="rf-locator" title="引用此位置" onClick={e=>pickText(line.location,line.text,e.currentTarget,true)}>{line.location}</button>:
                  <small>{line.location}</small>}
                <p onMouseUp={e=>choices?.canManage&&pickText(line.location,line.text,e.currentTarget)}
                  onKeyUp={e=>choices?.canManage&&e.key==="Shift"&&pickText(line.location,line.text,e.currentTarget)}>
                  {verified?<>{chars.slice(0,a).join("")}<mark>{mark!.quote}</mark>{chars.slice(end).join("")}</>:line.text}</p>
              </div>;})}{preview.lines.length>lineLimit&&<button type="button" className="pw-button" onClick={()=>setLineLimit(k=>k+100)}>继续阅读</button>}
          </div>}
      </section>
      {internal&&<section className="rf-review"><div className="rf-section-title"><h3>阅卷备注 {choices&&<small>{choices.notes.length}</small>}</h3><span><LockKeyhole size={13}/>仅内部</span></div>
        {readError&&<p className="rf-warning" role="alert">{readError} <button className="pw-link" onClick={()=>void refresh()}>重试</button></p>}
        {error&&<p className="rf-warning" role="alert">{error}</p>}{notice&&<p className="pw-hint" role="status">{notice}</p>}
        {!choices&&!readError&&<p className="pw-hint" role="status">正在读取备注…</p>}
        {choices?.canManage&&!withholdOriginal&&<form className="rf-compose" onSubmit={addNote}><fieldset disabled={busy}>
          {anchor?<div className="rf-picked"><strong>{location}</strong>{anchor.quote&&<blockquote>{anchor.quote}</blockquote>}
            <label>证明事项<select value={purpose} onChange={e=>{changeDraft();setPurpose(e.target.value);}}>{["合同约定","资金凭证","待补材料","其他依据"].map(p=><option key={p}>{p}</option>)}</select></label>
            <button className="pw-link" type="button" onClick={()=>{changeDraft();setAnchor(null);setLocation("");setActive(null);}}>清除选区</button></div>:
          <label>手工位置（选填）<input value={location} maxLength={200} placeholder="第 8 页，第 5 条" onChange={e=>{changeDraft();setLocation(e.target.value);}}/></label>}
          <label>阅卷意见<textarea id="rf-note-body" rows={3} value={note} maxLength={4000} required onChange={e=>{changeDraft();setNote(e.target.value);}}/></label>
          {staleDraft&&<p role="alert" className="rf-warning">起草期间原件已更新。 <button type="button" className="pw-link" onClick={()=>{setAnchor(null);setActive(null);setLocation("");setDraftEtag(file.etag);request.current="";}}>在新版重新定位</button></p>}
          <button className="pw-button main" disabled={!note.trim()||staleDraft}>保存备注</button></fieldset></form>}
        {choices?.notes.length===0&&<p className="pw-hint">暂无阅卷记录。</p>}
        {choices?.notes.map(n=><article className="rf-note" key={n.id} id={"review-note-"+n.id} tabIndex={-1}>
          <div className="rf-byline"><strong>{n.actorName}</strong><time dateTime={n.at}>{date.format(new Date(n.at))}</time></div>
          <div className="rf-context">{n.location&&<span>{n.location}</span>}<details className="rf-version"><summary>{n.etag!==file.etag?"原件已更新":"本版备注"}</summary><code>{n.etag}</code></details></div>
          <p className="rf-note-text">{n.note}</p>
          {n.anchor&&<div className="rf-card-cite"><strong>{n.anchor.purpose}</strong>{n.anchor.quote&&<blockquote>{n.anchor.quote}</blockquote>}</div>}
          {n.location&&<button type="button" className="pw-link" onClick={()=>revisit(n)}>{n.etag!==file.etag?"核对旧版位置":"回看原文"}</button>}
          {n.tasks.map(t=><a key={t.id} className="rf-task-link" href={"/workbench/?"+new URLSearchParams({view:"followup",project,task:t.id})}>
            <span>{t.title}<small>{t.assigneeName} · {states[t.state]||t.state}</small></span><ArrowUpRight size={15}/></a>)}
          {choices.canManage&&<>{taskFor===n.id?<TaskForm note={n} choices={choices} save={save} busy={busy} cancel={()=>setTaskFor("")}/>:
            <button type="button" className="pw-link" disabled={busy} onClick={()=>setTaskFor(n.id)}><ListPlus size={15}/>从备注建待办</button>}</>}
        </article>)}
      </section>}
    </div>
    {internal&&!withholdOriginal&&<div className="rf-model">
      <ModelPermission projectId={project} fileId={file.id} etag={file.etag} actorId={actor}/></div>}
  </section>;
}
