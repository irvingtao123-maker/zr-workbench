"use client";

import {useCallback, useEffect, useRef, useState} from "react";
import {ChevronRight, Files, RefreshCw} from "lucide-react";
import type {Snapshot as AssetSnapshot} from "./asset-agent-model";
import {processingMessage} from "./processing-message";
import "./folder-processing.css";

type QueueState = "queued"|"running"|"done"|"failed"|"skipped"|"cancelled";
type QueueFile = {fileId:string; etag:string; name:string; path:string; state:QueueState; error:string; count:number};
type FolderState = {
  actorId:string; folderId:string; canManage:boolean; autoEnabled:boolean; revision:number;
  batchSnapshot:string; batchVersionCount:number; assetCandidateCount:number; assetSnapshot:string; inheritedFrom:string|null; jobs:QueueFile[]; counts:Record<QueueState,number>; scanError:string;
};
type Grant = {enabled:boolean;state:string;model:string;revision?:number;error?:string};
type AssetFiles = Pick<AssetSnapshot,"files"|"canManageResearch"> & {actorId:string; modelFiles?:Record<string,Grant>};
type AssetFile = AssetFiles["files"][number];
type RequestChoice =
  | {target:"ledger";action:"batch";revision:number;batchSnapshot:string;count:number}
  | {target:"ledger";action:"enable"|"disable"|"retry"|"cancel";revision:number;file?:QueueFile}
  | {target:"asset-folder";action:"asset-batch";revision:number;assetSnapshot:string;count:number}
  | {target:"assets";action:"authorize-model"|"revoke-model";file:AssetFile;grant:Grant};
type Props = {projectId:string;actorId:string;folderId:string;folderPath:string;onExpired:()=>void};

const queueLabels:Record<QueueState,string> = {
  queued:"排队中",running:"提取中",done:"已完成",failed:"失败",skipped:"已跳过",cancelled:"已取消",
};
const assetLabels:Record<string,string> = {
  queued:"等待读取",pending:"等待读取",processing:"读取中",running:"读取中",ready:"已读取",
  done:"已读取",processed:"已读取",indexed:"已读取",failed:"读取失败",error:"读取失败",
  skipped:"已跳过",unsupported:"格式不支持",
};
const grantLabels:Record<string,string> = {
  queued:"等待提取",running:"提取中",complete:"提取完成",retry:"等待重试",failed:"提取失败",
  error:"提取失败",stale:"授权失效",off:"未授权",
};
const actionLabels:Record<RequestChoice["action"],string> = {
  batch:"提取现有资料",enable:"开启自动提取",disable:"停用自动提取",retry:"重试失败项",cancel:"停止当前处理",
  "asset-batch":"批量提取资产线索","authorize-model":"授权资产调查提取","revoke-model":"撤回资产调查授权",
};
const pageSize=10;

function choiceText(choice:RequestChoice,scope:string){
  if(choice.target==="asset-folder")return "将「"+scope+"」及子文件夹内 "+choice.count+" 份尚未授权的现有版本正文发送至外部服务，用于资产调查。授权随该版本在项目内移动而保留，换版后需重新授权。每份授权均可单独撤回。";
  if(choice.target==="assets"){
    return choice.action==="authorize-model"
      ?"允许将《"+choice.file.name+"》当前版本的可提取正文发送至外部服务，用于识别产品、资产及资金关系。"
      :"停止将《"+choice.file.name+"》当前版本的正文用于外部资产调查提取。";
  }
  switch(choice.action){
    case "batch":return "本次范围含「"+scope+"」及子文件夹的 "+choice.count+" 份现有资料。将待处理版本的正文发送至外部服务，提取待核业务事项，已完成版本会跳过。";
    case "enable":return "以后上传到「"+scope+"」及子文件夹的新资料和更新版本，其正文将自动发送至外部服务，提取待核业务事项。现有资料可单独批量提取。";
    case "disable":return "停用「"+scope+"」的自动提取规则。其他目录单独开启的规则继续生效。";
    case "cancel":return "停止「"+scope+"」及子文件夹当前排队和提取中的任务。已提交给外部服务的正文无法撤回。上传后自动提取的设置单独管理。";
    case "retry":return "重新将"+(choice.file?"《"+choice.file.name+"》当前版本":"「"+scope+"」及子文件夹中提取失败的资料")+"的正文发送至外部服务，提取待核业务事项。";
  }
}

export default function FolderProcessing({projectId,actorId,folderId,folderPath,onExpired}:Props){
  const scope=folderPath||"项目根目录";
  const [queue,setQueue]=useState<FolderState|null>(null);
  const [assets,setAssets]=useState<AssetFiles|null>(null);
  const [tab,setTab]=useState<"ledger"|"assets"|null>(null);
  const [filter,setFilter]=useState("all"),[search,setSearch]=useState(""),[page,setPage]=useState(0);
  const [queueError,setQueueError]=useState(""),[assetError,setAssetError]=useState("");
  const [choice,setChoice]=useState<RequestChoice|null>(null);
  const [busy,setBusy]=useState(false),[notice,setNotice]=useState(""),[writeError,setWriteError]=useState("");
  const [stamp,setStamp]=useState(0);
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    if(tab&&!dialog.current?.open)dialog.current?.showModal();
    else if(!tab&&dialog.current?.open)dialog.current.close();
  },[tab]);
  const readingAssets=tab==="assets";
  const processing=Boolean(queue&&(queue.counts.queued||queue.counts.running));
  const writeController=useRef<AbortController|null>(null);
  const activeReads=useRef<{ledger?:AbortController;assets?:AbortController}>({});
  const confirmation=useRef<HTMLButtonElement>(null);
  const opener=useRef<HTMLElement|null>(null);
  const choose=(value:RequestChoice)=>{
    opener.current=document.activeElement instanceof HTMLElement?document.activeElement:null;
    setWriteError("");setNotice("");setChoice(value);
  };
  const cancel=()=>{setChoice(null);opener.current?.focus();};
  useEffect(()=>{if(choice)confirmation.current?.focus();},[choice]);

  const request=useCallback(async(path:string,signal:AbortSignal,body?:Record<string,unknown>)=>{
    const result=await fetch("/workbench-api/"+path,{
      method:body?"POST":"GET",cache:"no-store",credentials:"same-origin",signal,
      ...(body&&{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}),
    });
    if(result.status===401){onExpired();throw new Error("请重新登录。");}
    const data=await result.json().catch(()=>null);
    if(!result.ok)throw new Error(processingMessage(data?.error||"无法处理请求，请重试。"));
    if(!data)throw new Error("服务响应不完整，请刷新重试。");
    return data;
  },[onExpired]);

  const load=useCallback(async(target:"ledger"|"assets")=>{
    if(activeReads.current[target]||writeController.current)return;
    const controller=new AbortController();
    activeReads.current[target]=controller;
    try{
      const query=new URLSearchParams({projectId,expectedActorId:actorId});
      if(target==="ledger")query.set("folderId",folderId);
      else query.set("view","files");
      const data=await request((target==="ledger"?"folder-extraction":"asset-agent")+"?"+query,controller.signal);
      if(controller.signal.aborted)return;
      if(data.actorId!==actorId){onExpired();return;}
      if(target==="ledger"){
        if(data.folderId!==folderId||!Array.isArray(data.jobs)||!data.counts)throw new Error("目录状态已变化，请刷新。");
        setQueue(data);setQueueError("");
      }else{
        if(!Array.isArray(data.files))throw new Error("处理清单响应不完整，请刷新。");
        setAssets(data);setAssetError("");
      }
    }catch(error){
      if(controller.signal.aborted)return;
      const message=error instanceof Error?error.message:"读取失败，请重试。";
      if(target==="ledger"){setQueue(null);setQueueError(message);}
      else{setAssets(null);setAssetError(message);}
    }finally{
      if(activeReads.current[target]===controller)delete activeReads.current[target];
    }
  },[actorId,projectId,folderId,onExpired,request]);
  useEffect(()=>{
    const refresh=()=>{
      if(document.visibilityState!=="visible")return;
      void load("ledger");
      if(readingAssets)void load("assets");
    };
    refresh();
    const timer=tab||processing?window.setInterval(refresh,12000):undefined;
    document.addEventListener("visibilitychange",refresh);
    return ()=>{
      window.clearInterval(timer);document.removeEventListener("visibilitychange",refresh);
      for(const item of Object.values(activeReads.current))item.abort();
      activeReads.current={};
    };
  },[load,readingAssets,tab,stamp,processing]);
  useEffect(()=>()=>{writeController.current?.abort();},[]);

  async function execute(){
    if(!choice||writeController.current)return;
    const controller=new AbortController();writeController.current=controller;
    for(const item of Object.values(activeReads.current))item.abort();
    activeReads.current={};
    setBusy(true);setWriteError("");setNotice("");
    try{
      const base={projectId,expectedActorId:actorId,action:choice.action};
      if(choice.target==="ledger"){
        const data=await request("folder-extraction",controller.signal,{
          ...base,folderId,revision:choice.revision,...((choice.action==="batch"||choice.action==="enable"||choice.action==="retry")&&{consent:true}),
          ...(choice.action==="batch"&&{batchSnapshot:choice.batchSnapshot}),
          ...(choice.action==="retry"&&choice.file&&{fileId:choice.file.fileId}),
        });
        if(controller.signal.aborted)return;
        if(data.actorId!==actorId||data.folderId!==folderId)throw new Error("目录已变更，请刷新核对处理记录。");
        setQueue(data);setQueueError("");
        setNotice(choice.action==="enable"?"新上传资料及更新版本将自动提取。":choice.action==="disable"?"本目录的自动提取已停用。":choice.action==="cancel"?"已停止当前处理。":"已提交处理，可在记录中查看进度。");
        setTab("ledger");setSearch("");setFilter("all");setPage(0);
      }else if(choice.target==="asset-folder"){
        const data=await request("folder-extraction",controller.signal,{
          ...base,folderId,revision:choice.revision,consent:true,assetSnapshot:choice.assetSnapshot,
        });
        if(controller.signal.aborted)return;
        if(data.actorId!==actorId||data.folderId!==folderId)throw new Error("目录已变更，请刷新核对处理记录。");
        setQueue(data);setQueueError("");
        setNotice("已授权 "+data.assetGranted+" 份现有版本用于资产调查。");
      }else{
        await request("asset-agent",controller.signal,{...base,fileId:choice.file.fileId,etag:choice.file.etag,
          model:choice.grant.model,revision:choice.grant.revision||0,requestId:crypto.randomUUID()});
        if(controller.signal.aborted)return;
        setNotice(choice.action==="authorize-model"?"已授权本版资料用于资产调查提取。":"本版资料的资产调查授权已撤回。");
      }
      cancel();
    }catch(error){
      if(!controller.signal.aborted){
        setChoice(null);setWriteError(error instanceof Error?error.message:"操作失败，请核对后重试。");
      }
    }finally{
      if(!controller.signal.aborted){writeController.current=null;setBusy(false);setStamp(i=>i+1);}
    }
  }

  const ledgerFiles=(queue?.jobs||[]).filter(f=>(filter==="all"||f.state==="failed")&&(f.path||f.name).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  const assetFiles=(assets?.files||[]).filter(f=>{
    const issue=Boolean(f.error||assets?.modelFiles?.[f.fileId]?.error||["failed","error","skipped","unsupported"].includes(f.status));
    return (filter==="all"||issue)&&(f.path||f.name).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase());
  });
  const visibleCount=readingAssets?assetFiles.length:ledgerFiles.length;
  const lastPage=Math.max(0,Math.ceil(visibleCount/pageSize)-1),currentPage=Math.min(page,lastPage);
  const start=currentPage*pageSize;
  const changeTab=(value:typeof tab)=>{setTab(value);setSearch("");setFilter("all");setPage(0);setChoice(null);};
  const sourceLink=(f:{fileId:string;etag:string})=>"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId,file:f.fileId,etag:f.etag});
  const counts=queue?.counts;
  const countText=counts?(Object.keys(queueLabels) as QueueState[]).filter(k=>counts[k]>0).map(k=>queueLabels[k]+" "+counts[k]).join(" · "):"";
  return <section className="fp-panel" aria-label="资料处理">
    <div className="fp-summary"><button type="button" className="pw-link" aria-haspopup="dialog" onClick={()=>changeTab("ledger")}><Files size={15} aria-hidden="true"/>处理记录</button>
      {counts&&counts.failed>0&&<button type="button" className="fp-failure-count" onClick={()=>{changeTab("ledger");setFilter("issues");}}>{counts.failed} 份提取失败</button>}
      {processing&&<span role="status">处理中 {(counts?.queued||0)+(counts?.running||0)} 份</span>}
      {queueError&&<span>处理状态暂不可用</span>}{queue?.scanError&&<span>目录扫描异常</span>}</div>
    <dialog className="pw-dialog fp-dialog" ref={dialog} aria-label="资料处理记录" onCancel={e=>{e.preventDefault();if(!busy)changeTab(null);}}>
    <div className="fp-heading"><div><h3>资料处理</h3><p>{scope} · {queue?countText||"暂无提取记录":queueError?"目录状态暂不可用":"正在读取…"}</p></div>
      <button type="button" className="pw-link" disabled={busy} onClick={()=>changeTab(null)}>关闭</button>
    </div>
    {queue?.canManage&&<button type="button" className="pw-button" disabled={busy||!queue.batchSnapshot||queue.batchVersionCount===0} onClick={()=>choose({target:"ledger",action:"batch",revision:queue.revision,batchSnapshot:queue.batchSnapshot,count:queue.batchVersionCount})}>提取业务事项</button>}
    {queue&&<div className="fp-rule"><span>上传后自动提取　<strong>{queue.autoEnabled?"已开启":queue.inheritedFrom?"沿用上级目录":"未开启"}</strong></span>
      {queue.inheritedFrom&&<small>上级规则 · {queue.inheritedFrom}</small>}
      {queue.canManage&&(queue.autoEnabled||!queue.inheritedFrom)&&<button type="button" className="pw-link" disabled={busy} onClick={()=>choose({target:"ledger",action:queue.autoEnabled?"disable":"enable",revision:queue.revision})}>{queue.autoEnabled?"停用":"设置"}</button>}
    </div>}
    {queue?.scanError&&<p className="fp-error" role="alert">{processingMessage(queue.scanError)}</p>}
    {queueError&&<p className="fp-error" role="alert">{queueError}　<button type="button" className="pw-link" onClick={()=>setStamp(i=>i+1)}>重新读取</button></p>}
    {notice&&<p className="fp-notice" role="status">{notice}</p>}{writeError&&<p className="fp-error" role="alert">{writeError}</p>}
    {choice&&<div className="fp-consent" aria-label={actionLabels[choice.action]} onKeyDown={e=>{if(e.key==="Escape"&&!busy)cancel();}}>
      <strong>{actionLabels[choice.action]}</strong><p>{choiceText(choice,scope)}</p><div className="fp-actions">
        <button type="button" ref={confirmation} className="pw-button" disabled={busy} onClick={cancel}>取消</button>
        <button type="button" className="pw-button main" disabled={busy} onClick={()=>void execute()}>{busy?"正在提交…":"确认"+actionLabels[choice.action]}</button>
      </div></div>}
    {tab&&<div className="fp-records"><div className="fp-tabbar">
      <div role="group" aria-label="处理记录类型">{(["ledger","assets"] as const).map(v=><button type="button" key={v} aria-pressed={tab===v} disabled={busy} onClick={()=>changeTab(v)}>{v==="ledger"?"业务事项提取":"资产调查读取"}</button>)}</div>
      <button type="button" className="pw-link" disabled={busy} onClick={()=>setStamp(i=>i+1)}><RefreshCw size={13} aria-hidden="true"/>刷新</button>
    </div>
    {readingAssets&&queue?.canManage&&<div className="fp-asset-batch">
      <div><strong>{scope} · 资产调查</strong><small>含子文件夹，{queue.assetCandidateCount} 份现有版本可授权</small></div>
      <button type="button" className="pw-button" disabled={busy||!queue.assetCandidateCount||!queue.assetSnapshot} onClick={()=>choose({target:"asset-folder",action:"asset-batch",revision:queue.revision,assetSnapshot:queue.assetSnapshot,count:queue.assetCandidateCount})}>批量提取资产线索</button>
    </div>}
    <div className="fp-record-scope"><span>{readingAssets?"整个项目 · 资产调查读取记录":scope+" · 含子文件夹"}</span>
      {!readingAssets&&<a href={"/workbench/?"+new URLSearchParams({project:projectId,view:"projects"})+"#ledger-review"}>查看待核事项<ChevronRight size={14}/></a>}</div>
    {(!readingAssets&&queue||readingAssets&&assets)&&<>
      <div className="fp-tools"><input type="search" aria-label="按文件名或路径筛选处理记录" placeholder="查找文件名或路径" value={search} onChange={e=>{setSearch(e.target.value);setPage(0);}}/>
        <label><input type="checkbox" checked={filter==="issues"} onChange={e=>{setFilter(e.target.checked?"issues":"all");setPage(0);}}/>{readingAssets?"仅看异常":"仅看失败"}</label>
        {!readingAssets&&queue?.canManage&&queue.counts.failed>0&&<button type="button" className="pw-link" disabled={busy} onClick={()=>choose({target:"ledger",action:"retry",revision:queue.revision})}>重试本目录失败项</button>}
        {!readingAssets&&queue?.canManage&&(queue.counts.queued>0||queue.counts.running>0)&&<button type="button" className="pw-link" disabled={busy} onClick={()=>choose({target:"ledger",action:"cancel",revision:queue.revision})}>停止当前处理</button>}
      </div>
      {!visibleCount&&<p className="fp-empty">{filter!=="all"||search.trim()?"没有符合条件的记录。":readingAssets?"暂无可见原件。":"当前目录暂无提取记录。"}</p>}
      <ul className="fp-list">{readingAssets?assetFiles.slice(start,start+pageSize).map(f=>{
        const grant=assets?.modelFiles?.[f.fileId];
        return <li key={f.fileId}><div className="fp-file"><a href={sourceLink(f)}>{f.name}</a>{f.path&&f.path!==f.name&&<small>{f.path}</small>}
          <span>{assetLabels[f.status]||"状态待确认"}{grant?.enabled&&" · 资产调查"+(grantLabels[grant.state]||"已授权")}</span>
          {f.warnings?.length?<details><summary>原文解析提示</summary>{f.warnings.map((w,i)=><p key={i}>{processingMessage(w)}</p>)}</details>:null}
          {(f.error||grant?.error)&&<p className="fp-error">{[f.error,grant?.error].filter(Boolean).map(v=>processingMessage(v!)).join(" · ")}</p>}
        </div>{assets?.canManageResearch&&grant?.model&&<button className="pw-link" type="button" disabled={busy}
          aria-label={(grant.enabled?"撤回资产调查授权 ":"授权资产调查提取 ")+f.name}
          onClick={()=>choose({target:"assets",action:grant.enabled?"revoke-model":"authorize-model",file:f,grant})}>{grant.enabled?"撤回授权":"授权提取"}</button>}</li>;
      }):ledgerFiles.slice(start,start+pageSize).map(f=><li key={f.fileId}><div className="fp-file"><a href={sourceLink(f)}>{f.name}</a>
        {f.path&&f.path!==f.name&&<small>{f.path}</small>}<span>{queueLabels[f.state]}{f.state==="done"&&" · "+f.count+" 条候选记录"}</span>
        {f.error&&<p className="fp-error">{processingMessage(f.error)}</p>}</div>
        {f.state==="failed"&&queue?.canManage&&<button type="button" className="pw-link" disabled={busy} onClick={()=>choose({target:"ledger",action:"retry",file:f,revision:queue.revision})}>重试</button>}
        </li>)}</ul>
      {lastPage>0&&<nav className="fp-paging" aria-label="资料处理记录分页"><span>{start+1}–{Math.min(start+pageSize,visibleCount)} / {visibleCount} 份</span>
        <button type="button" className="pw-link" disabled={!currentPage} onClick={()=>setPage(currentPage-1)}>上一页</button>
        <button type="button" className="pw-link" disabled={currentPage>=lastPage} onClick={()=>setPage(currentPage+1)}>下一页</button></nav>}
    </>}
    {readingAssets&&!assets&&<p role={assetError?"alert":"status"} className={assetError?"fp-error":"fp-empty"}>{assetError||"正在读取资产调查记录…"}</p>}
    </div>}
    </dialog>
  </section>;
}
