"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { processingMessage } from "./processing-message";

type Draft = {projectId:string; type:string};
type Space = {id:string; name:string; type:"project"|"personal"};
type Binding = {
  id:string; projectId:string; spaceId:string; name:string; ownerId:string; enabled:boolean; useModel:boolean; accountingEntity?:string;
  state:string; error:string; issues?:{reason:string;count:number}[]; counts:{pending:number;done:number;failed:number;skipped:number}; lastScanAt:string|null;
};
type Request = <T,>(path:string,body?:object,signal?:AbortSignal)=>Promise<T>;
type Props = {
  projectId:string; drafts:Draft[]; labels:Record<string,{label:string}>; request:Request;
  onRefresh:()=>Promise<boolean>; onView:(type:string,projectId:string)=>void;
};
const states:Record<string,string> = {
  queued:"等待扫描",scanning:"正在扫描",processing:"正在处理",idle:"等待文件变更",error:"同步出错",revoked:"授权失效",paused:"已暂停"
};
const consent="此空间及子目录中受支持文件的正文将发送至外部服务，用于提取待核业务事项。";
const errorMessage=(e:unknown)=>e instanceof Error?processingMessage(e.message):"读取失败，请重试。";

export default function SpaceSync({projectId,drafts,labels,request,onRefresh,onView}:Props){
  const counts=new Map<string,number>();
  for(const draft of drafts)if(draft.projectId===projectId)counts.set(draft.type,(counts.get(draft.type)||0)+1);
  if(!projectId)return null;
  return <section className="pw-panel pw-sync-grid" aria-label="空间同步">
    <h2>空间同步</h2>
    <Bindings key={projectId} projectId={projectId} request={request}/>
    {counts.size>0&&<div className="pw-actions"><strong>待核记录</strong>
      {Array.from(counts,([type,count])=><button type="button" className="pw-link" key={type} onClick={()=>onView(type,projectId)}>{labels[type]?.label||type}（{count}）</button>)}</div>}
    <div><button className="pw-link" type="button" onClick={()=>void onRefresh()}>刷新项目记录</button></div>
  </section>;
}

type FileFailure={path:string;reason:string};

function FailedFiles({binding,request}:{binding:Binding;request:Request}){
  const [open,setOpen]=useState(false);
  const [files,setFiles]=useState<FileFailure[]|null>(null);
  const [error,setError]=useState("");
  useEffect(()=>{
    if(!open)return;
    const controller=new AbortController();
    setFiles(null);setError("");
    const query=new URLSearchParams({projectId:binding.projectId,id:binding.id});
    request<{files:FileFailure[]}>("space-failures?"+query,undefined,controller.signal)
      .then(result=>{if(!controller.signal.aborted)setFiles(result.files);})
      .catch(e=>{if(!controller.signal.aborted)setError(errorMessage(e));});
    return ()=>controller.abort();
  },[binding.id,binding.projectId,binding.lastScanAt,binding.state,open,request]);
  return <div className="pw-failure-files">
    <button type="button" className="pw-link" aria-expanded={open} onClick={()=>setOpen(!open)}>{open?"收起失败明细":"查看失败明细"}</button>
    {open&&(error?<p role="alert">{error}</p>:files===null?<p role="status">正在核对云盘原件…</p>:<>
      {files.length>0?<ul className="pw-list">{files.map(file=><li key={file.path}><strong>{binding.name} / {file.path}</strong><p>{processingMessage(file.reason)}</p></li>)}</ul>:<p>当前没有可核对的失败文件。请检查目录权限，或重新扫描空间。</p>}
      {binding.counts.failed>8&&<small>本次最多核对 8 份失败文件。</small>}
    </>)}
  </div>;
}

function Bindings({projectId,request}:{projectId:string;request:Request}){
  const [spaces,setSpaces]=useState<Space[]>([]);
  const [newEntity,setNewEntity]=useState("");
  const [bindings,setBindings]=useState<Binding[]|null>(null);
  const [space,setSpace]=useState(""), [model,setModel]=useState(false),[busy,setBusy]=useState(false);
  const [error,setError]=useState(""),[optionError,setOptionError]=useState(""),[readError,setReadError]=useState("");
  const query="?"+new URLSearchParams({projectId});
  const mounted=useRef(false), sequence=useRef(0), fetching=useRef(false);
  const readBindings=useCallback(async(force=false)=>{
    if(fetching.current&&!force)return;
    fetching.current=true;
    const seq=++sequence.current;
    try{
      const {bindings:list}=await request<{bindings:Binding[]}>("space-bindings"+query);
      if(!Array.isArray(list))throw new Error("服务未返回同步状态。");
      if(!mounted.current||seq!==sequence.current)return;
      setBindings(list);setReadError("");
    }catch(e){
      if(mounted.current&&seq===sequence.current){setBindings(null);setReadError(errorMessage(e));}
    }finally{if(seq===sequence.current)fetching.current=false;}
  },[query,request]);
  const readSpaces=useCallback(async()=>{
    try{
      const {spaces:options}=await request<{spaces:Space[]}>("space-options"+query);
      if(!Array.isArray(options))throw new Error("服务未返回云盘空间。");
      if(mounted.current){setSpaces(options);setOptionError("");}
    }catch(e){if(mounted.current){setSpaces([]);setOptionError(errorMessage(e));}}
  },[query,request]);
  useEffect(()=>{
    mounted.current=true;
    void readSpaces();
    let live=true;
    let timer:number;
    async function poll(){
      if(document.visibilityState==="visible")await readBindings();
      if(live)timer=window.setTimeout(()=>void poll(),10000);
    }
    void poll();
    return ()=>{live=false;mounted.current=false;fetching.current=false;sequence.current++;window.clearTimeout(timer);};
  },[readBindings,readSpaces]);
  async function change(path:string,values:object){
    if(busy)return;
    setBusy(true);setError("");
    try{
      const {binding}=await request<{binding:Binding}>(path,{projectId,...values});
      if(!binding?.id)throw new Error("服务未返回同步绑定，请刷新状态核对。");
      if(mounted.current){setModel(false);setSpace("");setNewEntity("");}
    }catch(e){if(mounted.current)setError(errorMessage(e));}
    finally{if(mounted.current){await readBindings(true);if(mounted.current)setBusy(false);}}
  }
  const available=spaces.filter(s=>!bindings?.some(b=>b.spaceId===s.id));
  const canBind=available.some(s=>s.id===space)&&bindings!==null&&!busy;
  return <div className="pw-sync-grid">
    {error&&<p role="alert" className="pw-status">{error}</p>}{readError&&<p role="alert" className="pw-status">{readError}</p>}
    {bindings===null&&!readError&&<p role="status">正在读取同步状态…</p>}
    {bindings?.length===0&&<p className="pw-hint">当前账号尚未为此项目关联空间。</p>}
    {bindings?.map(b=><article className="pw-sync-binding" key={b.id}>
      <div className="pw-spread"><strong>{b.name||b.spaceId}</strong><span className="pw-tag">{states[b.state]||b.state}</span></div>
      <div className="pw-file-counts"><span><b>{b.counts.done}</b> 已处理</span><span><b>{b.counts.pending}</b> 待处理</span><span data-warning={b.counts.failed>0}><b>{b.counts.failed}</b> 失败</span><span><b>{b.counts.skipped}</b> 已跳过</span></div>
      {b.lastScanAt&&<p className="pw-hint">上次扫描　<time dateTime={b.lastScanAt}>{new Date(b.lastScanAt).toLocaleString("zh-CN",{hour12:false})}</time></p>}
      {!!b.issues?.length&&<ul className="pw-issue-counts">{b.issues.map(issue=><li key={issue.reason}>{processingMessage(issue.reason)}（{issue.count} 份）</li>)}</ul>}
      {b.counts.failed>0&&<FailedFiles binding={b} request={request}/>}
      {b.error&&<p className="pw-status" role="alert">{processingMessage(b.error)}</p>}
      <div className="pw-actions">
        <button type="button" className="pw-button" disabled={busy||!b.enabled} onClick={()=>void change("space-sync",{id:b.id,retry:false})}>立即同步</button>
        {(b.counts.failed>0||b.state==="error"||b.state==="revoked")&&<button type="button" className="pw-button" disabled={busy||!b.enabled} onClick={()=>void change("space-sync",{id:b.id,retry:true})}>重试失败文件</button>}
      </div>
      <details className="pw-file-settings"><summary>同步设置</summary>
        <p>后台同步{b.enabled?"已启用":"已暂停"}，业务事项提取{b.useModel?"已启用":"已关闭"}。启用同步后，关闭浏览器仍会处理新增或更新的文件。</p>
        <div className="pw-actions">
          <button type="button" className="pw-button" disabled={busy} onClick={()=>void change("space-bindings",{id:b.id,enabled:!b.enabled})}>{b.enabled?"暂停同步":"恢复同步"}</button>
          <button type="button" className="pw-button" disabled={busy} onClick={()=>{
            if(!b.useModel&&!window.confirm("对「"+b.name+"」启用分析？"+consent))return;
            void change("space-bindings",{id:b.id,useModel:!b.useModel});
          }}>{b.useModel?"关闭业务提取":"启用业务提取"}</button>
        </div>
        <EntitySetting key={b.id+"-"+(b.accountingEntity||"")} value={b.accountingEntity||""} busy={busy} onSave={value=>change("space-bindings",{id:b.id,accountingEntity:value})}/>
      </details>
    </article>)}
    <details className="pw-file-settings"><summary>关联其他云盘空间</summary>
      <p>项目空间会按唯一同名项目自动关联。需要指定其他空间时，可在这里选择。</p>
    <div className="pw-filters"><label>云盘空间 <select value={space} onChange={e=>{setSpace(e.target.value);setModel(false);setNewEntity("");}} disabled={busy}><option value="">选择可访问的空间</option>{available.map(s=><option key={s.id} value={s.id}>{s.name} · {s.type==="personal"?"个人空间":"项目空间"}</option>)}</select></label>
      <button type="button" className="pw-button" disabled={busy} onClick={()=>{void readSpaces();void readBindings();}}>刷新空间与状态</button></div>

    {optionError&&<p role="alert" className="pw-status">{optionError}</p>}
    {space&&<div><label className="pw-field">项目记账主体<input aria-label="待关联空间的项目记账主体" maxLength={240} placeholder="可填写单位全称" value={newEntity} disabled={busy} onChange={e=>setNewEntity(e.target.value)}/></label><label><input type="checkbox" checked={model} disabled={busy} onChange={e=>setModel(e.target.checked)}/> {consent}我同意发送正文。</label><div className="pw-actions"><button type="button" className="pw-button main" disabled={!canBind} onClick={()=>void change("space-bindings",{spaceId:space,useModel:model,...(newEntity.trim()?{accountingEntity:newEntity.trim()}:{})})}>{model?"关联并启用分析":"关联空间并同步"}</button></div></div>}
    </details>

  </div>;
}

function EntitySetting({value,busy,onSave}:{value:string;busy:boolean;onSave:(value:string)=>Promise<void>}){
  const [text,setText]=useState(value);
  return <form className="pw-filters" onSubmit={e=>{e.preventDefault();if(!busy&&text.trim()!==value)void onSave(text.trim());}}>
    <label>项目记账主体 <input value={text} disabled={busy} maxLength={240} placeholder="填写单位全称" onChange={e=>setText(e.target.value)}/></label>
    <button className="pw-button" disabled={busy||text.trim()===value}>保存记账主体</button>
    <small className="pw-hint">按此主体区分收入和支出。更改后会重新提取已处理资料。</small>
  </form>;
}
