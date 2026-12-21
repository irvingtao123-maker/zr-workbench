"use client";

import {useEffect,useRef,useState} from "react";
import type {FormEvent} from "react";
import {fail} from "./workboard-model";
import type {Case,Request,Snapshot,Source} from "./workboard-model";

export type EditMode="save"|"event"|"publish"|"revoke";
type Props={project:string;actor:string;snapshot:Snapshot;item?:Case;stage:string;mode:EditMode;request:Request;onClose:()=>void;onSaved:(id:string)=>void};

function EvidenceFields({project,actor,request,value,onChange}:{project:string;actor:string;request:Request;value:Source[];onChange:(v:Source[])=>void}){
  const [files,setFiles]=useState<NonNullable<Snapshot["files"]>>([]),[loading,setLoading]=useState(true),[error,setError]=useState("");
  const [file,setFile]=useState(""),[position,setPosition]=useState(""),[attempt,setAttempt]=useState(0);
  useEffect(()=>{
    const ctrl=new AbortController();
    setLoading(true);setError("");
    request<{projects:Snapshot[]}>("overview?"+new URLSearchParams({projectId:project,expectedActorId:actor,includeFiles:"1"}),undefined,ctrl.signal)
      .then(data=>{if(!ctrl.signal.aborted){const s=data.projects.find(p=>p.project===project);setFiles(s?.files||[]);if(s?.sourceUnavailable)setError("原件目录暂时不可用");}})
      .catch(e=>{if(!ctrl.signal.aborted)setError(fail(e));}).finally(()=>{if(!ctrl.signal.aborted)setLoading(false);});
    return ()=>ctrl.abort();
  },[project,actor,request,attempt]);
  function add(){
    const selected=files.find(f=>f.id===file);
    if(!selected||!position.trim())return;
    const entry={fileId:selected.id,etag:selected.etag,name:selected.name,location:position.trim()};
    if(!value.some(v=>v.fileId===entry.fileId&&v.etag===entry.etag&&v.location===entry.location))onChange([...value,entry]);
    setFile("");setPosition("");
  }
  return <fieldset className="wb-form-group pw-wide"><legend>原件及位置</legend>
    {value.map((source,i)=><div className="wb-evidence-row" key={source.fileId+i}><span>{source.name||"已关联原件"} · {source.location}</span><button type="button" className="pw-link" onClick={()=>onChange(value.filter((_,n)=>n!==i))}>移除</button></div>)}
    {loading?<small>正在读取可选原件…</small>:error?<small role="alert">{error} <button className="pw-link" type="button" onClick={()=>setAttempt(n=>n+1)}>重试</button></small>:files.length?<div className="wb-source-picker">
      <label>选择原件<select value={file} onChange={e=>setFile(e.target.value)}><option value="">请选择</option>{files.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
      <label>页码、段落或单元格<input value={position} maxLength={200} onChange={e=>setPosition(e.target.value)}/></label>
      <button className="pw-button" type="button" disabled={!file||!position.trim()} onClick={add}>加入依据</button>
    </div>:<small>当前项目暂无可引用的原件。</small>}
  </fieldset>;
}

export default function CaseForm({project,actor,snapshot,item,stage,mode,request,onClose,onSaved}:Props){
  const dialog=useRef<HTMLDialogElement>(null),inFlight=useRef(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const [evidence,setEvidence]=useState<Source[]>(mode==="save"?item?.evidence||[]:[]);
  const kinds=item?.status==="已完成"?["重开"]:stage==="签约"?["签署","归档","确认","重开"]:stage==="付款"?["到账","确认","重开"]:stage==="合同交付"?["送交","签收","验收","确认","重开"]:["送交","回执","审核反馈","确认","重开"];
  const [kind,setKind]=useState(kinds[0]);
  const [taskIds,setTasks]=useState<string[]>(item?.taskIds||[]);
  const [requestId]=useState(()=>crypto.randomUUID());
  useEffect(()=>{dialog.current?.showModal();},[]);
  const title={save:item?"编辑履约事项":"新增履约事项",event:"登记办理结果",publish:"发布委托人进展",revoke:"撤回已发布进展"}[mode];
  async function submit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();if(inFlight.current)return;
    const form=new FormData(event.currentTarget), read=(key:string)=>String(form.get(key)||"").trim();
    const body:Record<string,unknown>={action:"case-"+mode,projectId:project,expectedActorId:actor,requestId,version:item?.version||0,...(item?{id:item.id}:{})};
    if(mode==="save")Object.assign(body,{stage,title:read("title"),status:read("status"),day:read("day"),note:read("note"),nextAction:read("nextAction"),waitingFor:read("waitingFor"),dueDate:read("dueDate"),dueBasis:read("dueBasis"),completionRule:read("completionRule"),taskIds,amounts:{expected:read("expected"),received:read("received")}});
    if(mode==="event")Object.assign(body,{kind,day:read("day"),note:read("note")});
    if(mode==="publish")Object.assign(body,{summary:read("summary"),nextAction:read("nextAction"),day:read("day")});
    if(mode==="publish"||mode==="revoke"){
      const recipientIds=form.getAll("recipient").map(String);
      if(!recipientIds.length){setError("请选择接收人。");return;}
      body.recipientIds=recipientIds;
    }
    if(mode!=="revoke")body.evidence=evidence.map(({fileId,etag,location})=>({fileId,etag,location}));
    setBusy(true);setError("");inFlight.current=true;
    try{const res=await request<{id?:string}>("overview",body);onSaved(res.id||item?.id||"");}
    catch(e){setError(fail(e));}finally{inFlight.current=false;setBusy(false);}
  }
  const recipients=mode==="revoke"?snapshot.recipients.filter(r=>item?.publications.some(p=>p.recipientId===r.id)):snapshot.recipients;
  return <dialog ref={dialog} className="pw-dialog wb-dialog" aria-label={title} onCancel={e=>{e.preventDefault();if(!busy)onClose();}}>
    <header className="wb-heading"><h2>{title}</h2><button className="pw-link" disabled={busy} onClick={onClose}>关闭</button></header>
    <form className="pw-form" onSubmit={submit}>
      {mode==="save"&&<>
        <label className="pw-field pw-wide">事项名称<input name="title" required maxLength={160} autoFocus defaultValue={item?.title}/></label>
        <label className="pw-field">办理状态<select name="status" defaultValue={item?.status||"办理中"}>{["未开始","办理中","待确认","已完成"].map(x=><option key={x}>{x}</option>)}</select></label>
        <label className="pw-field">实际日期<input type="date" name="day" defaultValue={item?.day}/></label>
        <label className="pw-field pw-wide">最近办理<textarea name="note" maxLength={600} defaultValue={item?.note}/></label>
        <label className="pw-field">当前经办或等待对象<input name="waitingFor" maxLength={120} defaultValue={item?.waitingFor}/></label>
        <label className="pw-field">下一动作<input name="nextAction" maxLength={300} defaultValue={item?.nextAction}/></label>
        <label className="pw-field">办理期限<input type="date" name="dueDate" defaultValue={item?.dueDate}/></label>
        <label className="pw-field">期限出处<input name="dueBasis" maxLength={300} defaultValue={item?.dueBasis}/></label>
        <label className="pw-field pw-wide">达成条件<input name="completionRule" maxLength={400} defaultValue={item?.completionRule}/></label>
        {stage==="付款"&&<><label className="pw-field">本期应付（元）<input type="number" min="0" step="0.01" name="expected" defaultValue={item?.amounts?.expected}/></label><label className="pw-field">已核到账（元）<input type="number" min="0" step="0.01" name="received" defaultValue={item?.amounts?.received}/></label></>}
        <fieldset className="wb-form-group pw-wide"><legend>关联项目待办</legend><div className="wb-checks">{snapshot.tasks.length?snapshot.tasks.map(t=><label key={t.id}><input type="checkbox" checked={taskIds.includes(t.id)} onChange={e=>setTasks(e.target.checked?[...taskIds,t.id]:taskIds.filter(id=>id!==t.id))}/>{t.title}<small>{t.nodeTitle}</small></label>):<small>当前没有可关联的待办。</small>}</div></fieldset>
      </>}
      {mode==="event"&&<><label className="pw-field">办理动作<select autoFocus value={kind} onChange={e=>setKind(e.target.value)}>{kinds.map(x=><option key={x}>{x}</option>)}</select></label><label className="pw-field">实际日期<input name="day" type="date" required/></label><label className="pw-field pw-wide">办理说明<textarea required name="note" maxLength={600}/></label></>}
      {(mode==="publish"||mode==="revoke")&&<fieldset className="wb-form-group pw-wide"><legend>接收人</legend><div className="wb-checks">{recipients.map(r=><label key={r.id}><input type="checkbox" name="recipient" value={r.id}/>{r.name}</label>)}{!recipients.length&&<small>{mode==="revoke"?"暂无可撤回的发布。":"项目尚无可选的委托人。"}</small>}</div></fieldset>}
      {mode==="publish"&&<><label className="pw-field pw-wide">对外进展摘要<textarea required name="summary" maxLength={600}/></label><label className="pw-field">向接收人说明的下一步<input name="nextAction" maxLength={300}/></label><label className="pw-field">进展日期<input type="date" name="day"/></label></>}
      {mode!=="revoke"&&<EvidenceFields project={project} actor={actor} request={request} value={evidence} onChange={setEvidence}/>}
      {error&&<p className="pw-wide pw-status" role="alert">{error}</p>}
      <div className="pw-actions pw-wide"><button className="pw-button main" disabled={busy}>{busy?"正在保存…":mode==="publish"?"确认发布":mode==="revoke"?"撤回所选接收人的进展":"保存"}</button></div>
    </form>
  </dialog>;
}
