"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronRight, Download, Folder, FolderPlus, FolderUp, Search, Upload } from "lucide-react";
import { downloadResponse } from "./cloud-evidence";
import ReviewFile from "./review-file";
import {investmentContextFields} from "./asset-agent-model";
import {recordReturnHref} from "./project-context";
import FolderProcessing from "./folder-processing";
import DocumentTools from "./case-document";
import {archiveCounts,archiveState,archiveStatus,needsReview,type ArchiveRecord} from "./case-archive";
import {ReadingTools, SharedCopies, type ReadingCopy} from "./case-redact";
import CaseLibrary from "./case-library";

type Visibility = "internal"|"submission"|"shared";
export type ProcessingStep="receipt"|"archive"|"preview"|"extraction"|"investigation";
type Processing=Record<ProcessingStep,string>&{read?:number;total?:number;missing?:number;
  unit?:"row";failedPositions?:number[];blankPositions?:number[];pendingPositions?:number[]};
export type ProjectFile = {
  caseSource?:boolean;
  processing?:Processing;
  id:string; name:string; etag:string; size:number|null; visibility:Visibility;
  uploadedBy:string|null; uploadedAt:string|null; canReturnToSubmitter:boolean;
  canAttachToTask?:boolean; parentId?:string; path?:string;archive?:ArchiveRecord;readingCopy?:string;
};
type ProjectFolder = {id:string; name:string; submittedBy?:string};
type ArchiveGroup={code:string;name:string;children:{code:string;name:string}[]};
export type Listing = {actorId:string; canUpload:boolean; canUploadInternal:boolean; canManageVisibility:boolean; files:ProjectFile[];
  protectedIntake?:boolean;
  archiveGroups?:ArchiveGroup[];canIndex?:boolean;archiveProgress?:{pending:number};
  readingCopies?:ReadingCopy[];
  folderId?:string; folders?:ProjectFolder[]; breadcrumbs?:ProjectFolder[]; canCreateFolder?:boolean};
type Attachment = {id:string; etag:string};
type FileTask = {id:string; title:string; kind:string; canSubmit:boolean; attachment:Attachment|null; events?:{attachment?:Attachment|null}[]};
type TaskNode = {title:string; tasks:FileTask[]};
type LinkedTask = {id:string; label:string; etag:string; current:boolean};
type TaskIndex = {links:Map<string,LinkedTask[]>; acceptsFile:boolean};
const readers:Record<Visibility,string>={
  internal:"仅内部项目团队", submission:"提交人和内部项目团队", shared:"全部项目成员（含委托人）",
};
const clock=new Intl.DateTimeFormat("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false,timeZone:"Asia/Shanghai"});
const api="/workbench-api/";
const maxUploadMiB=100;
const maxBytes=maxUploadMiB*1024*1024;
const chineseOrder=new Intl.Collator("zh-CN",{numeric:true,sensitivity:"base"});
const rootFolder="root";

type UploadItem={path:string; file?:File; requestId?:string};
type UploadBatch={items:UploadItem[]; folders:Map<string,string>; visibility:Visibility};
type UploadFailure={item:UploadItem; reason:string};
type DirectoryHandle={kind:"directory";name:string;values():AsyncIterable<DirectoryHandle|{kind:"file";name:string;getFile():Promise<File>}>};

async function readDirectory(dir:DirectoryHandle,parent="",items:UploadItem[]=[]):Promise<UploadItem[]>{
  const path=parent?parent+"/"+dir.name:dir.name;
  items.push({path});
  for await(const entry of dir.values()){
    if(entry.name.startsWith("."))continue;
    if(entry.kind==="directory")await readDirectory(entry,path,items);
    else items.push({path:path+"/"+entry.name,file:await entry.getFile()});
  }
  return items;
}

function validSegment(name:string){
  return name!==""&&name===name.trim()&&!name.startsWith(".")&&!/[\\/\u0000-\u001f\u007f]|%[\da-f]{2}/i.test(name)
    &&new TextEncoder().encode(name).length<=255;
}

function fileType(name:string){
  return name.match(/\.([a-z0-9]{1,12})$/i)?.[1].toUpperCase()||"其他";
}

function indexTasks(nodes:TaskNode[]):TaskIndex{
  const links=new Map<string,LinkedTask[]>();
  let acceptsFile=false;
  for(const node of nodes){
    for(const task of node.tasks){
      if(task.kind==="file"&&task.canSubmit)acceptsFile=true;
      const add=(source:Attachment|null|undefined,current:boolean)=>{
        if(!source)return;
        const related=links.get(source.id)||[];
        if(related.some(link=>link.id===task.id&&link.etag===source.etag))return;
        related.push({id:task.id,etag:source.etag,label:node.title+" / "+task.title,current});
        links.set(source.id,related);
      };
      add(task.attachment,true);
      for(const event of task.events||[])add(event.attachment,false);
    }
  }
  return {links,acceptsFile};
}

function taskPage(project:string,reference:{task:string}|{file:string}){
  return "/workbench/?"+new URLSearchParams({view:"followup",project,...reference});
}

async function serverError(response:Response){
  const body=await response.json().catch(()=>null);
  return new Error(body?.error||`请求失败（HTTP ${response.status}）。`);
}

function fileSize(bytes:number|null){
  if(bytes===null)return "—";
  if(bytes<1024)return bytes+" B";
  return bytes<1024*1024?(bytes/1024).toFixed(1)+" KiB":(bytes/1024/1024).toFixed(1)+" MiB";
}

export default function ManagedFiles({projectId,actorId,onExpired,onViewEvidence,internal=false,caseMode=false}:{
  projectId:string; actorId:string; onExpired:()=>void; onViewEvidence?:()=>void; internal?:boolean;caseMode?:boolean;
}){
  const [listing,setListing]=useState<Listing|null>(null);
  const [loadError,setLoadError]=useState("");
  const [loading,setLoading]=useState(false);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [actionError,setActionError]=useState("");
  const [uploadScope,setUploadScope]=useState<"internal"|"shared">("internal");
  const [taskIndex,setTaskIndex]=useState<TaskIndex|null>(null);
  const [taskError,setTaskError]=useState(false);
  const [search,setSearch]=useState("");
  const [selectedType,setSelectedType]=useState("");
  const [selectedAudience,setSelectedAudience]=useState("");
  const [order,setOrder]=useState("recent");
  const [folderId,setFolderId]=useState(rootFolder);
  const [folderForm,setFolderForm]=useState(false),[folderName,setFolderName]=useState("");
  const [wholeProject,setProjectSearch]=useState(false),[archiveMode,setArchiveMode]=useState(false);
  const projectSearch=wholeProject||archiveMode;
  const [rawReview,setRawReview]=useState("");
  const [archiveFilter,setArchiveFilter]=useState(""),[page,setPage]=useState(0);
  const [caseIndex,setCaseIndex]=useState<{roots:{id:string;name:string}[];docs:{id:string;kind?:string;group?:string;sourcePath:string;filename:string}[];facts?:{claim?:{doc:string};engagementDocs?:string[]}}|null>(null);
  useEffect(()=>{
    if(!caseMode)return;
    const ac=new AbortController();setCaseIndex(null);
    void fetch(api+"case-catalog?"+new URLSearchParams({projectId,expectedActorId:actorId}),{signal:ac.signal,cache:"no-store"})
      .then(r=>r.ok?r.json():null).then(d=>{if(!ac.signal.aborted&&d?.actorId===actorId)setCaseIndex(d);}).catch(()=>{});
    return ()=>ac.abort();
  },[caseMode,projectId,actorId]);
  const [failures,setFailures]=useState<UploadFailure[]>([]);
  const [progress,setProgress]=useState("");
  const retryBatch=useRef<UploadBatch|null>(null);
  const [openFile,setOpenFile]=useState(""),[focusNote,setFocusNote]=useState("");
  useEffect(()=>{
    function readRoute(){
      const q=new URLSearchParams(window.location.search);
      const archive=caseMode&&internal&&q.get("mode")==="archive";
      setArchiveMode(archive);setProjectSearch(false);
      setArchiveFilter(archive?(q.get("category")||(q.get("scope")==="pending"?"pending":"")):"");
      setRawReview("");setOpenFile(q.get("file")||"");setFocusNote(q.get("note")||"");
      setFolderId(q.get("folder")||rootFolder);
    }
    readRoute();window.addEventListener("popstate",readRoute);
    return ()=>window.removeEventListener("popstate",readRoute);
  },[caseMode,internal]);
  function changeMode(archive:boolean){
    if(currentAction.current)return;
    const url=new URL(window.location.href);
    url.searchParams.set("mode",archive?"archive":"original");
    for(const key of ["category","scope","readingCopy","caseSequence","caseTable","folder"])url.searchParams.delete(key);
    window.history.pushState(null,"",url);
    if(archive!==projectSearch||folderId!==rootFolder)setListing(null);
    setFolderId(rootFolder);setProjectSearch(false);setArchiveMode(archive);clearFilters();setNotice("");setPage(0);
  }
  function selectArchive(key:string){
    setArchiveFilter(key);
    if(!archiveMode)return;
    const url=new URL(window.location.href);
    url.searchParams.delete("scope");
    if(key)url.searchParams.set("category",key);else url.searchParams.delete("category");
    window.history.replaceState(null,"",url);
  }
  function goToFolder(id:string){
    if(currentAction.current)return;
    const url=new URL(window.location.href);
    if(id===rootFolder)url.searchParams.delete("folder");else url.searchParams.set("folder",id);
    if(archiveMode){url.searchParams.set("mode","original");url.searchParams.delete("category");url.searchParams.delete("scope");setArchiveMode(false);}
    for(const key of ["file","note","readingCopy","caseTable","caseSequence","location","etag"])url.searchParams.delete(key);
    window.history.pushState(null,"",url);
    setFolderId(id);setOpenFile("");setFocusNote("");setFolderForm(false);setFolderName("");
    setListing(null);clearFilters();setProjectSearch(false);setNotice("");setActionError("");
    setFailures([]);retryBatch.current=null;
  }
  function showFile(id:string,parent?:string){
    if(currentAction.current)return;
    const url=new URL(window.location.href);
    if(parent&&!projectSearch){
      if(parent===rootFolder)url.searchParams.delete("folder");else url.searchParams.set("folder",parent);
      setFolderId(parent);
    }
    if(id)url.searchParams.set("file",id);else url.searchParams.delete("file");
    for(const key of ["readingCopy","caseTable","caseSequence"])url.searchParams.delete(key);
    url.searchParams.delete("note");
    for(const key of ["etag","location","fromTask","backScope","backLayout","backDue","backNode","backState","backWho","fromAsset",...investmentContextFields,"productId","factId","assetTab","flowCurrency","flowStart","flowEnd","cashRoute","flowList","assetDate","assetState","assetScope","assetFocus","graphFocus","graphPage","flowEdge","flowAccount","flowOffset","flowObserver","topicId","flowBook","flowTab","fromLedger","review","backView","backEntry","backReview","ledgerKind","ledgerScope","ledgerQ","reviewFact"])url.searchParams.delete(key);
    window.history.pushState(null,"",url);
    setRawReview("");setOpenFile(id);setFocusNote("");setNotice("");setActionError("");
  }
  const currentLoad=useRef<AbortController|null>(null);
  const currentAction=useRef<AbortController|null>(null);
  const input=useRef<HTMLInputElement>(null);
  const directoryInput=useRef<HTMLInputElement>(null);
  const demoFiles=caseMode&&typeof window!=="undefined"&&new URLSearchParams(window.location.search).get("legacy")!=="1";
  const flat=demoFiles||Boolean(openFile)||projectSearch;
  const refresh=useCallback(async()=>{
    currentLoad.current?.abort();
    const controller=new AbortController();
    currentLoad.current=controller;
    setLoading(true);
    setLoadError("");
    try{
      const query=new URLSearchParams({projectId});
      const fileQuery=new URLSearchParams(query);
      if(openFile&&!demoFiles)fileQuery.set("fileId",openFile);else if(!flat)fileQuery.set("folderId",folderId);
      const response=await fetch(api+"managed-files?"+fileQuery,{cache:"no-store",signal:controller.signal});
      if(controller.signal.aborted)return;
      if(response.status===401){onExpired();return;}
      if(!response.ok)throw await serverError(response);
      const data=await response.json();
      if(controller.signal.aborted)return;
      if(data?.managed===false)throw new Error("此项目的文件空间已变更，请刷新工作台。");
      if(data?.actorId!==actorId){setListing(null);onExpired();return;}
      if(data?.managed!==true||!Array.isArray(data.files)||typeof data.canUpload!=="boolean"
        ||typeof data.canUploadInternal!=="boolean"||typeof data.canManageVisibility!=="boolean"
        ||data.files.some((f:ProjectFile)=>!f||!Object.hasOwn(readers,f.visibility))){
        throw new Error("文件目录响应不完整，请刷新。");
      }
      if(!openFile&&!flat&&(!Array.isArray(data.folders)||!Array.isArray(data.breadcrumbs)||data.folderId!==folderId)){
        throw new Error("资料目录已变化，请重新打开。");
      }
      setListing(data);
      if(demoFiles)return;
      try{
        const taskResponse=await fetch(api+"case-nodes?"+query,{cache:"no-store",signal:controller.signal});
        if(controller.signal.aborted)return;
        if(taskResponse.status===401){onExpired();return;}
        if(!taskResponse.ok)throw await serverError(taskResponse);
        const tasks=await taskResponse.json();
        if(controller.signal.aborted)return;
        if(tasks.actorId!==actorId){setListing(null);onExpired();return;}
        setTaskIndex(indexTasks(tasks.nodes));
        setTaskError(false);
      }catch{
        if(!controller.signal.aborted){setTaskIndex(null);setTaskError(true);}
      }
    }catch(error){
      if(!controller.signal.aborted){
        setListing(null);
        setTaskIndex(null);
        setLoadError(error instanceof Error?error.message:"无法读取项目文件。");
      }
    }finally{
      if(!controller.signal.aborted)setLoading(false);
    }
  },[projectId,actorId,onExpired,folderId,flat,openFile,demoFiles]);

  useEffect(()=>{
    void refresh();
    return ()=>{
      currentLoad.current?.abort();
      currentAction.current?.abort();
      currentAction.current=null;
    };
  },[refresh]);
  const pendingArchive=(listing?.archiveProgress?.pending||0)>0;
  useEffect(()=>{
    const onFocus=()=>{if(!currentAction.current&&!loading&&document.visibilityState==="visible")void refresh();};
    const timer=window.setInterval(onFocus,pendingArchive?8000:30000);
    window.addEventListener("focus",onFocus);
    return ()=>{window.clearInterval(timer);window.removeEventListener("focus",onFocus);};
  },[refresh,pendingArchive,loading]);
  useEffect(()=>{
    setBusy(false);setProgress("");setFailures([]);retryBatch.current=null;
    setFolderForm(false);setFolderName("");setActionError("");
  },[projectId,actorId,folderId,flat]);

  async function write(operation:string,params:Record<string,string>,signal:AbortSignal,file?:Blob,proof?:string){
    const query=new URLSearchParams({projectId,expectedActorId:actorId,...params});
    const result=await fetch(api+operation+"?"+query,{method:"POST",cache:"no-store",signal,
      headers:{...(file&&{"Content-Type":"application/octet-stream"}),...(proof&&{"X-Workbench-Review":proof})},body:file});
    if(result.status===401){onExpired();throw new Error("登录已过期。");}
    if(!result.ok)throw await serverError(result);
    return result.json();
  }

  async function uploadCopy(file:File,signal:AbortSignal){
    const invalid="请先在获准的本机环境生成并复审副本包。";
    if(!file.name.toLowerCase().endsWith(".zrc")||file.size>maxBytes)throw Error(invalid);
    const prefix=new Uint8Array(await file.slice(0,2080).arrayBuffer());
    const end=prefix.indexOf(10);
    if(end<1)throw Error(invalid);
    const proof=new TextDecoder().decode(prefix.subarray(0,end));
    if(!/^zrc1\.[A-Za-z0-9_-]{1,2000}={0,2}\.[0-9a-f]{64}$/.test(proof))throw Error(invalid);
    const safe=await write("managed-preflight",{},signal,undefined,proof);
    const body=file.slice(end+1);
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",await body.arrayBuffer())),
      value=>value.toString(16).padStart(2,"0")).join("");
    if(safe.actorId!==actorId||digest!==safe.sha256||!safe.requestId||!safe.name)throw Error("复审凭据与副本不一致，请重新签发。");
    await write("managed-upload",{name:safe.name,requestId:safe.requestId,visibility:safe.visibility,folderId:rootFolder},signal,body,proof);
  }

  async function createFolder(){
    if(!listing?.canCreateFolder||currentAction.current)return;
    if(!validSegment(folderName)){setActionError("请输入有效的单个文件夹名称。");return;}
    const controller=new AbortController();
    currentAction.current=controller;setBusy(true);setActionError("");setNotice("");
    try{
      await write("managed-folder",{folderId,name:folderName},controller.signal);
      if(controller.signal.aborted)return;
      setNotice(caseMode?"文件夹已新建。":"已新建「"+folderName+"」。");setFolderForm(false);setFolderName("");
      await refresh();
    }catch(err){
      if(!controller.signal.aborted)setActionError(err instanceof Error&&(!caseMode||!err.message.includes(folderName))?err.message:"创建失败。");
    }finally{
      if(!controller.signal.aborted){currentAction.current=null;setBusy(false);}
    }
  }

  async function upload(items:UploadItem[]|Promise<UploadItem[]>,previous?:UploadBatch){
    if(!listing?.canUpload||currentAction.current)return;
    const controller=new AbortController(),signal=controller.signal;
    currentAction.current=controller;setBusy(true);setNotice("");setActionError("");setProgress("正在读取所选资料…");
    try{
      const batch:UploadBatch=previous||{items:await items,folders:new Map([["",folderId]]),
        visibility:listing.canUploadInternal?uploadScope:"submission"};
      if(signal.aborted)return;
      setFailures([]);retryBatch.current=null;
      if(!batch.items.length){setNotice("此选择器未返回文件。如需空目录，请使用「新建文件夹」。");return;}
      async function ensure(path:string):Promise<string>{
        const cached=batch.folders.get(path);
        if(cached)return cached;
        const at=path.lastIndexOf("/"),name=path.slice(at+1);
        const parent=await ensure(at<0?"":path.slice(0,at));
        const response=await write("managed-folder",{name,folderId:parent,existOk:"1"},signal);
        if(!response.folder?.id)throw new Error("未取得新目录的位置。");
        batch.folders.set(path,response.folder.id);
        return response.folder.id;
      }
      const failed:UploadFailure[]=[];
      let filesDone=0,dirsDone=0;
      for(const [i,item] of batch.items.entries()){
        if(signal.aborted)return;
        setProgress("正在上传 "+(i+1)+" / "+batch.items.length+(caseMode?"":"　"+item.path));
        try{
          if(listing.protectedIntake){
            if(!item.file)throw Error("受保护项目不接收原目录。");
            await uploadCopy(item.file,signal);filesDone++;continue;
          }
          const parts=item.path.split("/");
          if(!parts.every(validSegment))throw new Error("名称包含不支持的字符。");
          if(item.file){
            if(item.file.size>maxBytes)throw new Error("单份文件上限为 "+maxUploadMiB+" MiB。");
            const name=parts.pop()!;
            const parent=await ensure(parts.join("/"));
            item.requestId??=crypto.randomUUID();
            await write("managed-upload",{name,visibility:batch.visibility,folderId:parent,requestId:item.requestId},signal,item.file);
            filesDone++;
          }else{await ensure(item.path);dirsDone++;}
        }catch(err){
          if(signal.aborted)return;
          const message=err instanceof Error?err.message:"上传失败。";
          const referencesPath=caseMode&&item.path.split("/").some(part=>part&&message.includes(part));
          const reason=referencesPath?"上传失败，请检查文件后重试。":message;
          failed.push({item,reason:caseMode?"第 "+(i+1)+" 项 · "+reason:reason});
        }
      }
      if(signal.aborted)return;
      setFailures(failed);
      if(failed.length)retryBatch.current={...batch,items:failed.map(f=>f.item)};
      else setUploadScope("internal");
      setNotice("已上传 "+filesDone+" 份文件"+(dirsDone?"，已处理 "+dirsDone+" 个文件夹":"")+(failed.length?"，"+failed.length+" 项未完成。":"。"));
      setProgress("");await refresh();
    }catch(err){
      if(!signal.aborted&&!(err instanceof DOMException&&err.name==="AbortError"))setActionError(!caseMode&&err instanceof Error?err.message:"未能读取所选文件夹。");
    }finally{
      if(!signal.aborted){currentAction.current=null;setBusy(false);setProgress("");}
    }
  }

  function chooseFolder(){
    const host=window as Window & {showDirectoryPicker?:(options:{mode:"read"})=>Promise<DirectoryHandle>};
    if(host.showDirectoryPicker&&window.top===window.self){
      void upload(host.showDirectoryPicker({mode:"read"}).then(dir=>readDirectory(dir)));
    }else directoryInput.current?.click();
  }

  async function transfer(file:ProjectFile, nextVisibility?:Visibility){
    if(!listing||currentAction.current)return;
    setActionError("");
    setNotice("");
    const changeScope=nextVisibility!==undefined;
    if(changeScope&&(!listing.canManageVisibility||file.visibility===nextVisibility))return;
    if(changeScope&&!window.confirm("将「"+file.name+"」的可见范围改为“"+readers[nextVisibility]+"”？"))return;
    const controller=new AbortController();
    currentAction.current=controller;
    setBusy(true);
    try{
      const query=new URLSearchParams({projectId,expectedActorId:listing.actorId});
      query.set("id",file.id);query.set("etag",file.etag);
      if(changeScope){query.set("visibility",nextVisibility);query.set("previous",file.visibility);}
      const operation=changeScope?"managed-visibility":"managed-source";
      const response=await fetch(api+operation+"?"+query,{
        cache:"no-store",signal:controller.signal,
        method:changeScope?"POST":"GET",
      });
      if(controller.signal.aborted)return;
      if(response.status===401){onExpired();return;}
      if(!response.ok)throw await serverError(response);
      if(changeScope){
        setNotice("已更新「"+file.name+"」的可见范围。");
        await refresh();
      }else{
        await downloadResponse(response,file.name,()=>!controller.signal.aborted);
      }
    }catch(error){
      if(!controller.signal.aborted){
        setActionError(error instanceof Error?error.message:"文件传输中断，请刷新目录核对。");
        await refresh();
      }
    }finally{
      if(!controller.signal.aborted){currentAction.current=null;setBusy(false);}
    }
  }

  const files=demoFiles?[]:listing?.files||[];
  const folders=listing?.folders||[];
  const submitter=internal&&!projectSearch&&listing?.breadcrumbs?.at(-1)?.submittedBy;
  const terms=search.trim().normalize("NFKC").toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const types=Array.from(new Set(files.map(file=>fileType(file.name)))).sort(chineseOrder.compare);
  const audiences=new Set(files.map(file=>file.visibility));
  const sourceFiles=new Set(demoFiles?[]:caseIndex?.docs.map(d=>d.id));
  const sourceKinds=new Map(demoFiles?[]:caseIndex?.docs.map(d=>[d.id,d.kind]));
  const archiveName=(file:ProjectFile)=>file.archive?.label||archiveStatus[archiveState(file.archive)];
  const groups=listing?.archiveGroups||[];
  const totals=archiveCounts(files,groups);
  const count=(code:string)=>code.startsWith("kind-")?files.filter(f=>inCategory(f,code)).length:totals(code==="unread"?"waiting":code);
  function inCategory(file:ProjectFile,key:string){
    const code=file.archive?.code||"";
    if(!key)return true;
    if(key==="pending")return needsReview(archiveState(file.archive));
    if(key==="filed")return !!code;
    if(key==="unread")return archiveState(file.archive)==="waiting";
    if(key.startsWith("kind-"))return sourceKinds.get(file.id)===key.slice(5);
    return code.startsWith(key);
  }
  const visible=files.filter(file=>{
    const text=[file.path||file.name,file.uploadedBy,file.archive?.label,...(file.archive?.tags||[])].join(" ").normalize("NFKC").toLocaleLowerCase();
    return (archiveMode?inCategory(file,archiveFilter):(!archiveFilter||archiveName(file)===archiveFilter))&&(!selectedType||fileType(file.name)===selectedType)&&
      (!selectedAudience||file.visibility===selectedAudience)&&terms.every(term=>text.includes(term));
  }).sort((a,b)=>{
    const recent=(Date.parse(b.uploadedAt||"")||0)-(Date.parse(a.uploadedAt||"")||0);
    const name=chineseOrder.compare(a.name,b.name);
    return (order==="recent"?recent||name:name||recent)||chineseOrder.compare(a.id,b.id);
  });
  const filtered=Boolean(terms.length||selectedType||selectedAudience||archiveFilter);
  const rootIds=new Set(caseIndex?.roots?.map(r=>r.id));
  const visibleFolders=selectedType||selectedAudience||archiveFilter?[]:folders.filter(folder=>terms.every(t=>folder.name.normalize("NFKC").toLocaleLowerCase().includes(t))).sort((a,b)=>Number(rootIds.has(b.id))-Number(rootIds.has(a.id))||chineseOrder.compare(a.name,b.name));
  const caseRoots=caseIndex&&internal&&folderId===rootFolder&&!projectSearch&&!filtered?visibleFolders.filter(f=>rootIds.has(f.id)):[];
  const otherFolders=caseRoots.length?visibleFolders.filter(f=>!rootIds.has(f.id)):visibleFolders;
  const engagement=!demoFiles&&caseIndex?.docs.find(d=>caseIndex.facts?.engagementDocs?.includes(d.id)&&d.filename.includes("合同"));
  const folderList=(items:ProjectFolder[])=><ul className="pw-directory-list">{items.map(folder=><li key={folder.id}><button type="button" disabled={busy} onClick={()=>goToFolder(folder.id)}><Folder size={19} aria-hidden="true"/><span>{folder.name}{folder.submittedBy&&<small>{folder.submittedBy} 提交</small>}</span><ChevronRight size={15} aria-hidden="true"/></button></li>)}</ul>;
  const lastPage=Math.max(0,Math.ceil(visible.length/40)-1),currentPage=Math.min(lastPage,page);
  useEffect(()=>{setPage(0);},[search,selectedType,selectedAudience,archiveFilter,order,folderId,projectSearch]);
  function clearFilters(){setSearch("");setSelectedType("");setSelectedAudience("");setArchiveFilter("");}
  if(demoFiles)return listing?<CaseLibrary project={projectId} actor={actorId} internal={internal} listing={listing}
      catalog={caseIndex} refresh={refresh} busy={busy} message={actionError||progress||notice} failed={failures.map(f=>f.reason)}
      retryBatch={()=>retryBatch.current?upload([],retryBatch.current):Promise.resolve()}
      upload={batch=>upload(batch.map(file=>({file,path:file.webkitRelativePath||file.name})))}
    />:<p role="status">{loadError||"正在读取归档目录…"}</p>;
  if(openFile&&listing){
    const current=files.find(f=>f.id===openFile);
    const route=new URLSearchParams(window.location.search);
    const back=new URLSearchParams({view:"followup",project:projectId,task:route.get("fromTask")||""});
    for(const [from,to] of [["backScope","scope"],["backLayout","followupView"],["backDue","due"],["backNode","node"],["backState","state"],["backWho","assignee"]]){
      const value=route.get(from);if(value)back.set(to,value);
    }
    const assetView=route.get("fromAsset");
    const fromAsset=assetView&&["investigation","asset","valuation","flow"].includes(assetView);
    const assetReturnLabel=assetView==="asset"?"返回资产处置":assetView==="valuation"?"返回资产估值":
      assetView==="flow"?(route.get("flowBook")==="trace"?"返回账户追踪":"返回资金流向"):
      route.get("assetTab")==="distribution"?"返回投向分布":"返回资产调查";
    const assetBack=new URLSearchParams({project:projectId,view:fromAsset?assetView:"investigation"});
    for(const k of [...investmentContextFields,"productId","factId","assetTab","flowCurrency","flowStart","flowEnd","cashRoute","flowList","assetDate","assetState","assetScope","assetFocus","graphFocus","graphPage","flowEdge","flowAccount","flowOffset","flowObserver","topicId","flowBook","flowTab"]){
      const v=route.get(k);if(v)assetBack.set(k,v);
    }
    const recordBack=recordReturnHref(projectId,route);
    const fromLedger=route.get("fromLedger")==="1";
    const ledgerBack=new URLSearchParams({project:projectId,view:"projects"});
    if(route.get("review")==="attribution")ledgerBack.set("review","attribution");
    if(!current)return <section className="pw-panel"><p>文件不可用，或已无权查阅。</p><div className="pw-actions">{route.get("fromTask")&&<a className="pw-link" href={"/workbench/?"+back}>返回原任务</a>}{fromAsset&&<a className="pw-link" href={"/workbench/?"+assetBack}>{assetReturnLabel}</a>}{recordBack&&<a className="pw-link" href={recordBack}>返回业务记录</a>}<button className="pw-link" onClick={()=>showFile("")}>返回文件目录</button></div></section>;
    return <div>{actionError&&<p className="pw-status" role="alert">{actionError}</p>}{busy&&<p role="status">正在读取原件…</p>}
      {(!route.get("etag")||route.get("etag")===current.etag)&&<DocumentTools key={current.id+current.etag+actorId} doc={current} project={projectId} actor={actorId} internal={internal} originalDirectory={sourceFiles.has(current.id)} caseMode={caseMode} canManage={!!listing?.canUploadInternal} onSaved={()=>void refresh()}/>}
      {internal&&(!route.get("etag")||route.get("etag")===current.etag)&&<ReadingTools key={[projectId,current.id,current.etag,actorId].join("|")}
        actor={actorId} project={projectId} doc={current} manager={listing.canManageVisibility} onSaved={()=>void refresh()}/>}
      {caseMode&&rawReview!==JSON.stringify([current.id,current.etag])?<div className="pw-actions">
        <button className="pw-link" type="button" onClick={()=>showFile("",current.parentId||folderId)}>返回文件目录</button>
        <button className="pw-button" type="button" onClick={()=>setRawReview(JSON.stringify([current.id,current.etag]))}>查看原件（未脱敏）</button>
      </div>:<ReviewFile key={current.id+"-"+actorId} file={current} project={projectId} actor={actorId} internal={internal}
        returnTask={route.get("fromTask")?"/workbench/?"+back:fromAsset?"/workbench/?"+assetBack:recordBack?recordBack:fromLedger?"/workbench/?"+ledgerBack+"#ledger-review":""}
        returnLabel={fromAsset?assetReturnLabel:recordBack?"返回业务记录":fromLedger?"返回待核事项":undefined}
        sourceLocation={route.get("location")||""} sourceEtag={route.get("etag")||""}
        focusNote={focusNote} onExpired={onExpired} close={()=>showFile("",current.parentId||folderId)} download={()=>void transfer(current)}/>}</div>;
  }
  return <section className="pw-panel pw-file-library" aria-label="项目文件">
    <div className="pw-spread pw-file-heading">
      <h2>{caseMode?(internal?"案卷原件":"已披露与已提交的资料"):"项目文件"}</h2>
      <div className="pw-actions">
        {internal&&listing&&!projectSearch&&listing.folderId===folderId&&<FolderProcessing key={[projectId,actorId,folderId].join("/")} projectId={projectId} actorId={actorId}
        folderId={folderId} folderPath={(listing.breadcrumbs||[]).slice(1).map(folder=>folder.name).join(" / ")}
        onExpired={onExpired}/>}
        <button type="button" className="pw-link" disabled={busy||loading} onClick={()=>void refresh()}>刷新目录</button>
        {onViewEvidence&&<button type="button" className="pw-link" onClick={onViewEvidence}>查看证据摘录</button>}
      </div>
    </div>
    {caseMode&&internal&&<nav className="rc-modes" aria-label="资料视图">
      <button type="button" aria-pressed={archiveMode} disabled={busy} onClick={()=>changeMode(true)}>归档目录</button>
      <button type="button" aria-pressed={!archiveMode} disabled={busy} onClick={()=>changeMode(false)}>原始目录</button>
    </nav>}
    {loadError&&<p role="alert" className="pw-status">{loadError} {folderId!==rootFolder&&<button type="button" className="pw-link" onClick={()=>goToFolder(rootFolder)}>返回项目根目录</button>}</p>}
    {!listing&&loading&&<p role="status">正在读取项目文件…</p>}
    {actionError&&<p role="alert" className="pw-status">{actionError}</p>}
    {(notice||busy)&&<p role="status" className="pw-hint pw-upload-status">{busy?(progress||"正在处理…"):notice}</p>}
    {failures.length>0&&<div className="pw-upload-failures"><details open><summary>{failures.length} 项未完成</summary><ul>{failures.map((f,i)=><li key={i}>{!caseMode&&<strong>{f.item.path}</strong>}　{f.reason}</li>)}</ul></details>
      <button type="button" disabled={busy} className="pw-button" onClick={()=>{if(retryBatch.current)void upload([],retryBatch.current);}}>重试未完成项</button></div>}
    {listing&&<>
      {folderId===rootFolder&&<SharedCopies project={projectId} actor={actorId} copies={listing.readingCopies||[]}
        manager={internal&&listing.canManageVisibility} onSaved={()=>void refresh()}/>}
      {caseIndex&&folderId===rootFolder&&!openFile&&!projectSearch&&<div className="wb-case-sources"><strong>{caseIndex.docs.length} 份案卷原件</strong>
        {engagement&&<button className="pw-link" onClick={()=>showFile(engagement.id)}>查看委托代理合同</button>}
        {caseIndex.facts?.claim?.doc&&<button className="pw-link" onClick={()=>showFile(caseIndex.facts!.claim!.doc)}>查看申报金额说明书</button>}</div>}
      <div className="pw-folder-location"><nav aria-label="目录位置">{projectSearch?<strong>全部项目文件</strong>:(listing.breadcrumbs||[]).map((folder,i,list)=><span key={folder.id}>{i>0&&<ChevronRight size={14} aria-hidden="true"/>}{i===list.length-1?<strong aria-current="page">{folder.id===rootFolder?"项目根目录":folder.name}</strong>:<button type="button" disabled={busy} onClick={()=>goToFolder(folder.id)}>{folder.id===rootFolder?"项目根目录":folder.name}</button>}</span>)}</nav>
        {!archiveMode&&
          <button className="pw-link" type="button" disabled={busy||loading} onClick={()=>{setProjectSearch(v=>!v);setListing(null);clearFilters();setNotice("");}}>
          {projectSearch?"返回当前目录":"查找整个项目"}</button>}</div>
      {archiveMode&&<nav className="rc-archive" aria-label="全项目归档统计">
        <div>{[["","全部资料"],["filed","已归档"],["pending","待核对"],["unread","待识别"]].map(([k,label])=>
          <button type="button" key={k} aria-pressed={archiveFilter===k} onClick={()=>selectArchive(k)}>{label} <b>{count(k)}</b></button>)}</div>
        <div>{groups.map(group=><button type="button" key={group.code} aria-pressed={archiveFilter.startsWith(group.code)}
           onClick={()=>selectArchive(group.code)}>{group.name} <b>{count(group.code)}</b></button>)}</div>
        {groups.filter(g=>archiveFilter.startsWith(g.code)).map(g=><div key={g.code}>{g.children.map(leaf=>
          <button type="button" key={leaf.code} aria-pressed={archiveFilter===leaf.code} onClick={()=>selectArchive(leaf.code)}>{leaf.name} <b>{count(leaf.code)}</b></button>)}</div>)}
      </nav>}
      {!projectSearch&&listing.canUpload&&<div className="pw-file-upload">
        {listing.protectedIntake?<span>仅可提交本机复审通过的 .zrc 副本包</span>:listing.canUploadInternal?<label>上传后可见
          <select disabled={busy} value={uploadScope} onChange={e=>setUploadScope(e.target.value as "internal"|"shared")}>
            <option value="internal">{readers.internal}</option><option value="shared">{readers.shared}</option>
          </select>
        </label>:<span>上传后仅你和内部项目团队可见</span>}
        <input ref={input} type="file" accept={listing.protectedIntake?".zrc":undefined} multiple hidden aria-label="选择上传文件" onChange={e=>{
          const items=Array.from(e.currentTarget.files||[],file=>({file,path:file.name}));e.currentTarget.value="";if(items.length)void upload(items);
        }}/>
        <input ref={directoryInput} type="file" {...{webkitdirectory:""}} multiple hidden aria-label="选择上传文件夹" onChange={e=>{
          const items=Array.from(e.currentTarget.files||[],file=>({file,path:file.webkitRelativePath||file.name})).filter(item=>!item.path.split("/").some(s=>s.startsWith(".")));
          e.currentTarget.value="";void upload(items);
        }}/>
        <div className="pw-folder-actions">
          {listing.canCreateFolder&&<button type="button" className="pw-button" disabled={busy} aria-expanded={folderForm} onClick={()=>{setFolderForm(!folderForm);setFolderName("");setActionError("");}}><FolderPlus size={15}/>新建文件夹</button>}
          {listing.canCreateFolder&&<button type="button" className="pw-button" disabled={busy} onClick={chooseFolder}><FolderUp size={15}/>上传文件夹</button>}
          <button type="button" className="pw-button main" disabled={busy} onClick={()=>input.current?.click()}><Upload size={15}/>上传文件</button>
        </div>
      </div>}
      {submitter&&listing.canCreateFolder&&<p className="pw-hint">文件夹名称对提交人「{submitter}」和内部项目团队可见。文件按各自的可见范围查看。</p>}
      {!projectSearch&&listing.canCreateFolder&&folderForm&&<form className="pw-folder-form" onSubmit={e=>{e.preventDefault();void createFolder();}}>
        <label>文件夹名称<input autoFocus required value={folderName} disabled={busy} onChange={e=>setFolderName(e.target.value)}/></label>
        <button className="pw-button main" disabled={busy||!folderName} type="submit">创建</button>
        <button className="pw-link" type="button" disabled={busy} onClick={()=>{setFolderForm(false);setFolderName("");}}>取消</button>
      </form>}
      {(files.length>0||folders.length>0||projectSearch)&&<div className="pw-filters pw-file-filters" role="group" aria-label="项目文件筛选">
        <label className="pw-file-search"><Search size={16} aria-hidden="true"/><input type="search" aria-label="搜索名称或上传人" placeholder={projectSearch?"搜索项目文件、路径或上传人":"搜索当前目录名称或上传人"} value={search} onChange={e=>setSearch(e.target.value)}/></label>
        <select aria-label="文件类型" value={selectedType} onChange={e=>setSelectedType(e.target.value)}>
          <option value="">全部类型</option>{types.map(type=><option key={type}>{type}</option>)}
        </select>
        {internal&&<select aria-label="归档目录" value={archiveFilter} onChange={e=>selectArchive(e.target.value)}>
          <option value="">全部归档</option>{archiveMode?<><option value="filed">已归档</option><option value="pending">待核对</option><option value="unread">待识别</option>
          {groups.map(group=><optgroup key={group.code} label={group.name}><option value={group.code}>{group.name}（全部）</option>
            {group.children.map(leaf=><option key={leaf.code} value={leaf.code}>{leaf.name}（{count(leaf.code)}）</option>)}</optgroup>)}
          <optgroup label="原案卷类别">{Array.from(new Set(sourceKinds.values())).filter(Boolean).map(label=><option key={label} value={"kind-"+label}>{label}（{count("kind-"+label)}）</option>)}</optgroup></>:
          Array.from(new Set(files.map(archiveName))).sort(chineseOrder.compare).map(l=><option key={l}>{l}</option>)}</select>}
        <select aria-label="筛选可见范围" value={selectedAudience} onChange={e=>setSelectedAudience(e.target.value)}>
          <option value="">全部可见范围</option>{Array.from(audiences).map(key=><option key={key} value={key}>{readers[key]}</option>)}
        </select>
        <select aria-label="文件排序" value={order} onChange={e=>setOrder(e.target.value)}>
          <option value="recent">最近上传优先</option><option value="name">按文件名排序</option>
        </select>
      </div>}
      <div className="pw-spread pw-file-caption">
        <span aria-live="polite">{filtered?"匹配 ":""}{!projectSearch&&<>{visibleFolders.length} 个文件夹 · </>}{visible.length} 份文件 · {listing.canUpload?`单份上传上限 ${maxUploadMiB} MiB`:"只读，可下载"}</span>
        {filtered&&<button type="button" className="pw-link" onClick={()=>{clearFilters();selectArchive("");}}>清除筛选</button>}
      </div>
      {taskError&&<p className="pw-hint" role="status">关联待办暂未载入，可刷新目录重试。</p>}
      {caseRoots.length>0&&<div className="wb-root-cards">{caseRoots.map(folder=><button type="button" key={folder.id} disabled={busy} onClick={()=>goToFolder(folder.id)}><Folder size={24}/><span><strong>{folder.name}</strong><small>{caseIndex!.docs.filter(d=>d.group===folder.name).length} 份案卷原件</small></span><ChevronRight size={17}/></button>)}</div>}
      {otherFolders.length>0&&(caseRoots.length?<details className="wb-other-folders"><summary>其他项目目录（{otherFolders.length}）</summary>{folderList(otherFolders)}</details>:folderList(otherFolders))}
      {visible.length===0?(!visibleFolders.length&&<p className="pw-empty">{filtered?"没有符合条件的资料。":projectSearch?"当前账号暂无可见文件。":"此目录暂无可见资料。"}</p>):
        <ul className="pw-managed-file-list">{visible.slice(currentPage*40,currentPage*40+40).map(file=>
          <li key={file.id}>
            <span className="pw-file-type">{fileType(file.name)}</span>
            <span className="pw-file-name"><a className="rf-filename" href={"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId,file:file.id,folder:file.parentId||folderId})}
              onClick={e=>{if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey&&!e.altKey&&e.button===0){e.preventDefault();showFile(file.id);}}}>{file.name}</a><small>{fileSize(file.size)} · {file.uploadedBy?"上传人　"+file.uploadedBy:"上传人未登记"}
              {file.uploadedAt&&Number.isFinite(Date.parse(file.uploadedAt))&&<> · <time dateTime={file.uploadedAt}>{clock.format(new Date(file.uploadedAt))}</time></>}</small>
              {file.archive&&<small>{file.archive.label||archiveStatus[archiveState(file.archive)]}{file.archive.tags.length?" · "+file.archive.tags.join("、"):""}</small>}
              {archiveMode&&<small>{archiveStatus[archiveState(file.archive)]}
                {sourceKinds.has(file.id)&&" · 原案卷类别 "+sourceKinds.get(file.id)}
                {" "}<button className="pw-link" type="button" disabled={busy} onClick={()=>showFile(file.id)}>{needsReview(archiveState(file.archive))?"核对目录":"归档详情"}</button>
                {!file.parentId&&<>　<button className="pw-link" type="button" disabled={busy} onClick={()=>goToFolder(rootFolder)}>打开根目录</button></>}</small>}
              {projectSearch&&file.path&&file.path!==file.name&&<small>{file.path}　{file.parentId&&<button type="button" className="pw-link" disabled={busy} onClick={()=>goToFolder(file.parentId!)}>打开所在目录</button>}</small>}
              {taskIndex?.links.get(file.id)?.filter(task=>task.etag===file.etag).map(task=>
                <a key={task.id} className="pw-file-task-link" href={taskPage(projectId,{task:task.id})}>{task.current?"关联待办":"历史交件"} · {task.label}</a>)}
              {file.canAttachToTask&&taskIndex?.acceptsFile&&<a className="pw-file-task-link" href={taskPage(projectId,{file:file.id})}>提交到我的待办</a>}
            </span>
            {listing.canManageVisibility?<details className="pw-file-visibility"><summary aria-label={"调整 "+file.name+" 的可见范围"}>{readers[file.visibility]}</summary>
              <label>可见范围<select aria-label={file.name+"的可见范围"} value={file.visibility} disabled={busy} onChange={e=>void transfer(file,e.target.value as Visibility)}>
                <option value="internal">{readers.internal}</option>
                {file.canReturnToSubmitter&&<option value="submission">{readers.submission}</option>}
                <option value="shared">{readers.shared}</option>
              </select></label></details>:<span className="pw-file-readers">{readers[file.visibility]}</span>}
            <button type="button" className="pw-button" disabled={busy} aria-label={(caseMode?"下载原件（未脱敏） ":"下载 ")+file.name} onClick={()=>void transfer(file)}><Download size={15}/>{caseMode?"下载原件（未脱敏）":"下载"}</button>
          </li>
        )}</ul>}
      {lastPage>0&&<nav className="pw-actions" aria-label="文件分页"><button type="button" className="pw-button" disabled={!currentPage} onClick={()=>setPage(currentPage-1)}>上一页</button><span>{currentPage+1} / {lastPage+1}</span><button type="button" className="pw-button" disabled={currentPage===lastPage} onClick={()=>setPage(currentPage+1)}>下一页</button></nav>}
    </>}
  </section>;
}
