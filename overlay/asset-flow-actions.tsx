"use client";

import {useEffect,useRef,useState} from "react";
import type {FormEvent} from "react";
import {money} from "./asset-agent-model";
import type {FlowSnapshot,Gap,Allocation} from "./asset-flow-model";

export type FlowPost = (fields:Record<string,unknown>)=>Promise<{id?:string;taskId?:string;nodeId?:string}>;
type Props={snap:FlowSnapshot;projectId:string;actorId:string;gap:Gap;post:FlowPost;done:(message:string)=>void;close:()=>void;mode:"allocate"|"task"};
export async function flowRead(query:URLSearchParams,signal:AbortSignal):Promise<FlowSnapshot>{
  const response=await fetch("/workbench-api/reconciliation?"+query,{credentials:"same-origin",signal,cache:"no-store"});
  const body=await response.json();
  if(!response.ok)throw Error(body.error||"资金记录读取失败");
  return body;
}
const errorText=(err:unknown)=>err instanceof Error?err.message:"请求未完成，请重试。";

export function RevokeAllocation({allocation,post,done,close}:{allocation:Allocation;post:FlowPost;done:(s:string)=>void;close:()=>void}){
  const [error,setError]=useState(""),[busy,setBusy]=useState(false);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();if(busy)return;
    const reason=String(new FormData(e.currentTarget).get("reason")||"").trim();
    if(!reason)return;
    setBusy(true);setError("");
    try{await post({action:"revoke-allocation",allocationId:allocation.id,reason});done("已撤回归因，资金明细已重新核算。");}
    catch(err){setError(errorText(err));}finally{setBusy(false);}
  }
  return <form className="ff-form" onSubmit={submit}><h4>撤回这笔资金归因</h4>
    <label>撤回理由<textarea required name="reason" maxLength={600}/></label>{error&&<p role="alert">{error}</p>}
    <div><button disabled={busy} className="pw-button">确认撤回</button> <button type="button" onClick={close} className="pw-link">取消</button></div></form>;
}

export function GapAction({snap,projectId,actorId,gap,post,done,close,mode}:Props){
  const [offset,setOffset]=useState(0),[choices,setChoices]=useState<FlowSnapshot|null>(null),[target,setTarget]=useState(""),[fileId,setFileId]=useState("");
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[loadError,setLoadError]=useState(""),[retry,setRetry]=useState(0);
  const [proofFiles,setProofFiles]=useState<FlowSnapshot["files"]>([]);
  const alive=useRef(true);useEffect(()=>{alive.current=true;return ()=>{alive.current=false;};},[]);
  useEffect(()=>{
    if(mode!=="allocate")return;
    const ctrl=new AbortController();
    const query=new URLSearchParams({projectId,expectedActorId:actorId,book:"bank",view:"flow",downstreamOf:gap.upstreamId,currency:gap.currency,offset:String(offset)});
    if(offset>0)query.set("omitPicker","1");
    setChoices(null);setLoadError("");setTarget("");
    flowRead(query,ctrl.signal).then(data=>{if(!ctrl.signal.aborted){setChoices(data);if(!offset)setProofFiles(data.files);}}).catch(err=>{if(!ctrl.signal.aborted)setLoadError(errorText(err));});
    return ()=>ctrl.abort();
  },[mode,projectId,actorId,gap.upstreamId,gap.currency,offset,retry]);
  const file=proofFiles.find(f=>f.id===fileId);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();if(busy)return;
    const f=Object.fromEntries(new FormData(e.currentTarget));
    const base={productId:snap.productId,upstreamId:gap.upstreamId};
    if(mode==="allocate"&&(!file||!target))return;
    setBusy(true);setError("");
    try{
      await post(mode==="allocate"?{...base,action:"allocate",downstreamId:target,fileId:file!.id,etag:file!.etag,amount:f.amount,location:f.location,quote:f.quote}
        :{...base,action:"flow-gap-task",title:f.title,assigneeId:f.assigneeId,dueDate:f.dueDate});
      if(alive.current)done(mode==="allocate"?"归因已登记。":"补证待办已建立，可在项目跟进中办理。");
    }catch(err){if(alive.current)setError(errorText(err));}finally{if(alive.current)setBusy(false);}
  }
  return <form className="ff-form" onSubmit={submit}><h4>{mode==="allocate"?"核对下游归属":"建立补证待办"}</h4>
    {mode==="allocate"?<>
      <label>下游实际付款<select required value={target} onChange={e=>setTarget(e.target.value)}><option value="">选择已核银行交易</option>
        {choices?.transactions.map(t=><option key={t.id} value={t.id}>{t.date} · {t.payee} · {money(t.bankAmount||t.amount)} {t.currency} · {t.reference||t.id}</option>)}</select></label>
      {loadError?<p role="alert">{loadError} <button type="button" className="pw-link" onClick={()=>setRetry(i=>i+1)}>重试</button></p>
        :!choices?<p role="status">正在查找可核对的下游交易…</p>:!choices.count?<p>该账户尚无可核对的同币种下游交易。</p>:choices.count>choices.limit&&<div className="ff-pages"><button type="button" disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-choices.limit))}>上一页</button><span>{offset+1}–{Math.min(choices.count,offset+choices.limit)} / {choices.count}</span><button type="button" disabled={offset+choices.limit>=choices.count} onClick={()=>setOffset(offset+choices.limit)}>下一页</button></div>}
      <label>确认归属于本产品的金额（{gap.currency}）<input required name="amount" inputMode="decimal" autoComplete="off"/></label>
      <label>归因依据<select value={fileId} onChange={e=>setFileId(e.target.value)} required><option value="">选择原件</option>{proofFiles.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
      <label>原件位置<input required name="location" placeholder="页码、段落或表格单元格" maxLength={240}/></label>
      <label>支持归因的原文<textarea required name="quote" maxLength={1500}/></label>
    </>:<>
      <label>待办事项<input required name="title" defaultValue={"核实"+gap.account+"的下游资金去向"} maxLength={160}/></label>
      <label>经办人<select name="assigneeId" required defaultValue=""><option value="">选择经办人</option>{snap.assignees.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
      <label>跟进日期<input required name="dueDate" type="date"/></label></>}
    {error&&<p role="alert">{error}</p>}<div><button disabled={busy||(mode==="allocate"&&(!file||!target))} className="pw-button main">{busy?"提交中…":mode==="allocate"?"确认归因":"创建待办"}</button> <button type="button" className="pw-link" onClick={close}>取消</button></div>
  </form>;
}
