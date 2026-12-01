"use client";
import {useEffect,useState} from "react";
import {processingMessage} from "./processing-message";

type Permission={revision:number;canGrant:boolean;canRun:boolean;enabled:boolean;count?:number};
type SourceProps={projectId:string;fileId:string;etag:string;actorId:string};
type Candidate={id:string;title:string;quote:string;location:string;dueDate:string;taskId?:string|null};
export function CandidateFollowups({projectId,fileId,etag,actorId,draftId,refresh=0,onAssigned}:SourceProps&{draftId?:string;refresh?:number;onAssigned?:()=>void}){
  const [rows,setRows]=useState<Candidate[]>([]),[members,setMembers]=useState<{id:string;name:string}[]>([]);
  const [error,setError]=useState(""),[busy,setBusy]=useState(false),[stamp,reload]=useState(0);
  useEffect(()=>{
    const c=new AbortController();setRows([]);setError("");
    fetch("/workbench-api/model-permissions?"+new URLSearchParams({action:"followups",projectId,fileId,etag,expectedActorId:actorId}),{cache:"no-store",signal:c.signal})
      .then(async r=>{const body=await r.json();if(!r.ok)throw Error(body.error||"读取待办候选失败");if(!c.signal.aborted){setRows(body.followups);setMembers(body.assignees)}})
      .catch(e=>{if(!c.signal.aborted)setError(e.message)});
    return ()=>c.abort();
  },[projectId,fileId,etag,actorId,refresh,stamp]);
  const selected=draftId?rows.filter(r=>r.id===draftId):rows;
  return <div>{selected.map(row=>row.taskId?<p key={row.id}><a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"followup",project:projectId})}>查看项目跟进</a> · {row.location}</p>:
    <form key={row.id} className="pw-panel" onSubmit={async e=>{
      e.preventDefault();if(busy)return;
      const fields=Object.fromEntries(new FormData(e.currentTarget));setBusy(true);setError("");
      try{const r=await fetch("/workbench-api/model-permissions",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"assign",projectId,fileId,etag,expectedActorId:actorId,draftId:row.id,...fields})});
        const body=await r.json();if(!r.ok)throw Error(body.error||"派工失败");reload(n=>n+1);onAssigned?.();
      }catch(e){setError(e instanceof Error?e.message:"派工失败");}finally{setBusy(false)}
    }}>
      <strong>补证待办 · {row.location}</strong><p>{row.quote}</p>
      <div className="pw-actions"><label>经办人 <select name="assigneeId" required defaultValue=""><option value="">请选择</option>{members.map(m=><option value={m.id} key={m.id}>{m.name}</option>)}</select></label>
      <label>{row.dueDate?"原文期限":"请核定期限"} <input name="dueDate" type="date" required defaultValue={row.dueDate}/></label>
      <button type="submit" className="pw-button main" disabled={busy}>确认并加入项目跟进</button></div>
    </form>)}{error&&<p role="alert">{error}</p>}</div>;
}
export default function ModelPermission({projectId,fileId,etag,actorId}:{projectId:string;fileId:string;etag:string;actorId:string}){
  const [expanded,setExpanded]=useState(false),[perm,setPerm]=useState<Permission|null>(null);
  const [busy,setBusy]=useState(false),[message,setMessage]=useState(""),[stamp,reload]=useState(0);
  const params={projectId,fileId,etag,expectedActorId:actorId};
  useEffect(()=>{
    if(!expanded)return;
    const c=new AbortController();setPerm(null);setMessage("");
    fetch("/workbench-api/model-permissions?"+new URLSearchParams(params),{cache:"no-store",signal:c.signal})
      .then(async r=>{const json=await r.json();if(!r.ok)throw Error(json.error);if(!c.signal.aborted)setPerm(json);})
      .catch(e=>{if(!c.signal.aborted)setMessage(processingMessage(e.message));});
    return ()=>c.abort();
  },[expanded,projectId,fileId,etag,actorId]);
  async function act(action:string){
    if(!perm||busy)return;
    setBusy(true);setMessage("");
    try{const r=await fetch("/workbench-api/model-permissions",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({...params,action,revision:perm.revision})});
      const json=await r.json();if(!r.ok)throw Error(json.error);setPerm(json);
      if(action==="run")reload(n=>n+1);
      setMessage(action==="run"?"已生成 "+json.count+" 条待核事项。":action==="grant"?"已允许提取此版本。":"已撤回此版本的提取授权。");
    }catch(e){setMessage(e instanceof Error?processingMessage(e.message):"操作失败");}finally{setBusy(false);}
  }
  return <details onToggle={e=>setExpanded(e.currentTarget.open)}><summary>单份资料提取</summary>{perm&&<div>
    <p>{perm.enabled?"本版已获准将正文发送至外部服务，用于提取台账和补证事项。":"提取时会将此版本正文发送至外部服务，用于生成待核台账和补证事项。"}</p>
    <div className="pw-actions">{perm.canGrant&&<button type="button" className="pw-button" disabled={busy} onClick={()=>void act(perm.enabled?"revoke":"grant")}>{perm.enabled?"撤回本版授权":"允许提取此版本"}</button>}
    {perm.canRun&&perm.enabled&&<button type="button" className="pw-button" disabled={busy} onClick={()=>void act("run")}>提取业务事项</button>}</div>
    {expanded&&perm.canRun&&<CandidateFollowups projectId={projectId} fileId={fileId} etag={etag} actorId={actorId} refresh={stamp}/>}</div>}{message&&<p role="status">{message}</p>}</details>;
}
