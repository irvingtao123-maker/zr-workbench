"use client";

import {useDeferredValue,useEffect,useMemo,useRef,useState,type ReactNode} from "react";
import {ChevronRight,FileSearch,Files,Folder,FolderOpen,Plus,Search,X} from "lucide-react";
import type {Listing,ProjectFile,ProcessingStep} from "./managed-files";
import {ReadingTools,type ReadingCopy} from "./case-redact";
import {archiveCounts,archiveState,archiveStatus,needsReview} from "./case-archive";
import {CaseReader} from "./case-document";
import {downloadResponse} from "./cloud-evidence";
import "./case-library.css";

type Props={project:string;actor:string;internal:boolean;listing:Listing;refresh:()=>Promise<void>;busy:boolean;message:string;failed:string[];upload:(batch:File[])=>Promise<void>;
  retryBatch:()=>Promise<void>;
  catalog:{docs:{id:string;sourcePath:string}[];facts?:{claim?:{doc:string};engagementDocs?:string[]}}|null};
type FileItem=ProjectFile & {dir:string;ext:string;title:string;copy?:ReadingCopy};
const query=()=>new URLSearchParams(window.location.search);
const order=new Intl.Collator("zh-CN",{numeric:true});
const title=(name:string)=>name.replace(/\.[^.]+$/,"");
const normalize=(s:string)=>s.normalize("NFKC").toLocaleLowerCase();
const mark=(doc:FileItem)=><span className="wk-file-mark" data-format={doc.ext}>{doc.ext}</span>;
function Dialog({heading,close,children}:{heading:string;close:()=>void;children:ReactNode}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{const d=ref.current!;d.showModal();return()=>d.close();},[]);
  return <dialog className="cf-dialog" aria-label={heading} ref={ref} onCancel={e=>{e.preventDefault();close();}}>
    <header className="dialoghead"><h2>{heading}</h2><button type="button" className="close-button" aria-label="关闭详情" onClick={close}><X size={18}/></button></header>
    <div className="cf-body">{children}</div></dialog>;
}
const steps: [ProcessingStep,string][]=[["receipt","接收"],["archive","分类"],["preview","文字预览"],["extraction","本地提取"],["investigation","调查索引"]];
const labelsByStatus:Record<string,string>={ready:"成功",queued:"排队中",processing:"处理中",failed:"失败",blocked:"等待提取",
  partial:"部分可读",review:"待核对",restricted:"受限",stale:"版本变化，待核对",retry:"失败，待重试",onDemand:"按需生成",unsupported:"不支持此格式"};

function Processing({file,canRetry,retry}:{file:FileItem;canRetry:boolean;retry:(step:string)=>Promise<void>}){
  const [working,setWorking]=useState(false);
  const p=file.processing;
  if(!p)return null;
  const problem=steps.find(([key])=>["stale","failed","partial","retry","restricted","blocked"].includes(p[key]));
  const active=steps.find(([key])=>["queued","processing","review"].includes(p[key]));
  const selected=problem||active;
  const unit=p.unit==="row"?"转换行":"页";
  function ranges(positions:number[]|undefined){
    const runs:[number,number][]=[];
    for(const pos of positions||[]){
      const last=runs[runs.length-1];
      if(last&&pos===last[1]+1)last[1]=pos;
      else runs.push([pos,pos]);
    }
    return runs.map(([x,y])=>x===y?String(x):x+"–"+y).join("、");
  }
  return <details className="cf-processing"><summary data-alert={!!problem}>
    处理记录{selected?" · "+selected[1]+labelsByStatus[p[selected[0]]]:""}</summary>
    {steps.map(([key,label])=><div key={key}><span>{label}</span><span>{labelsByStatus[p[key]]||"未处理"}
      {key==="extraction"&&p.total!=null&&"（"+p.read+" / "+p.total+" "+unit+"）"}</span>
      {canRetry&&(key==="archive"||key==="extraction"||key==="preview")&&(["failed","retry"].includes(p[key])||key==="extraction"&&p.extraction==="partial"&&!!p.missing)&&
        <button type="button" disabled={working} onClick={()=>{setWorking(true);void retry(key).finally(()=>setWorking(false));}}>重试{label}</button>}
    </div>)}
    {p.failedPositions?.length?<div>{unit==="页"?"取文失败，请复核原页":"含乱码，已整行排除"} · 第 {ranges(p.failedPositions)} {unit}</div>:null}
    {p.blankPositions?.length?<div>空白或未识别 · 第 {ranges(p.blankPositions)} {unit}</div>:null}
    {p.pendingPositions?.length?<div>排队续读 · 第 {ranges(p.pendingPositions)} {unit}</div>:null}
    {p.unit==="row"&&<div>按转换顺序编号，原表行号需重新核对。</div>}
  </details>;
}

export default function CaseLibrary({project,actor,internal,listing,catalog,refresh,busy,message,failed,upload,retryBatch}:Props){
  const [route,setRoute]=useState(query),[q,setQ]=useState(query().get("q")||""),[format,setFormat]=useState(""),[page,setPage]=useState(0);
  const [mobile,setMobile]=useState(false),[expanded,setExpanded]=useState<Record<string,boolean>>({});
  const [panel,setPanel]=useState(""),[batch,setBatch]=useState<File[]>([]),[notice,setNotice]=useState("");
  const [archiveId,setArchive]=useState("");
  const input=useRef<HTMLInputElement>(null),folder=useRef<HTMLInputElement>(null);
  useEffect(()=>{const pop=()=>{setRoute(query());setPanel("");setArchive("");};window.addEventListener("popstate",pop);return()=>window.removeEventListener("popstate",pop);},[]);
  const original=!internal||route.get("mode")==="original"||route.has("path")||route.has("q");
  const requestedPath=route.get("path")||"",category=route.get("category")||listing.archiveGroups?.find(g=>[g.name,g.code].includes(route.get("folder")||""))?.code||"",pending=route.get("scope")==="pending";
  const groups=listing.archiveGroups;
  const {docs,copies,count,labels}=useMemo(()=>{
    const src=new Map(catalog?.docs?.map(d=>[d.id,d.sourcePath]));
    const labels=new Map((groups||[]).flatMap(g=>g.children.map(c=>[c.code,g.name+" / "+c.name] as const)));
    const docs:FileItem[]=listing.files.filter(f=>!internal||f.caseSource!==false).map(f=>{
      const full=src.get(f.id)||f.path||f.name;
      const parent=full.split("/").slice(0,-1).join("/");
      const dir=internal&&!src.has(f.id)&&f.uploadedBy?["补充资料",parent].filter(Boolean).join("/"):parent;
      return {...f,title:title(f.name),dir,ext:f.name.split(".").at(-1)!.toUpperCase()};
    });
    const copies:FileItem[]=(listing.readingCopies||[]).filter(c=>!c.stale).map(copy=>({id:copy.id,name:"脱敏副本 "+copy.id.slice(0,6)+".pdf",title:"脱敏副本",copy,
      visibility:"shared",dir:"",ext:"PDF",etag:"",uploadedAt:copy.published,uploadedBy:null,size:null,canReturnToSubmitter:false}));
    if(!internal)docs.push(...copies);
    return {docs,copies,labels,count:archiveCounts(docs,groups||[])};
  },[listing,groups,catalog,internal]);
  const path=requestedPath&&docs.some(d=>d.dir===requestedPath||d.dir.startsWith(requestedPath+"/"))?requestedPath:"";
  const group=groups?.find(g=>g.code===category||g.children.some(c=>c.code===category));
  const leaf=group?.children.find(c=>c.code===category);
  const name=pending?"待核对":leaf?.name||group?.name||"全部文件";
  function navigate(opts:Record<string,string>,keep=false){
    const params=keep?new URLSearchParams(route):new URLSearchParams({project,view:"project-files"});
    for(const key of ["file","note","readingCopy","etag","location","caseTable","caseSequence"])params.delete(key);
    Object.entries(opts).forEach(([k,v])=>params.set(k,v));
    window.history.pushState(null,"","/workbench/?"+params);setRoute(params);setPanel("");setArchive("");setMobile(false);setNotice("");
    if(!keep){setQ("");setFormat("");setPage(0);setExpanded({});}
  }
  const choose=(key="")=>navigate(key==="pending"?{mode:"archive",scope:"pending"}:key?{mode:"archive",category:key}:{mode:"archive"});
  const folderAt=(path="")=>navigate({mode:"original",path});
  const show=(doc:FileItem,archive=false)=>{navigate(doc.copy?{readingCopy:doc.id}:{file:doc.id,etag:doc.etag},true);setArchive(archive?doc.id:"");};
  const close=()=>{if(panel==="upload")setPanel("");else navigate({},true);};
  const opened=route.get("readingCopy")||route.get("file");
  const sourceView=route.get("fromAsset");
  const assetBack=internal&&route.has("propertyId")&&(sourceView==="asset"||sourceView==="valuation")
    ?new URLSearchParams({project,view:sourceView}):null;
  if(assetBack)for(const key of ["propertyId","propertyProduct","propertyRegion","propertyCategory"]){
    const value=route.get(key);
    if(value)assetBack.set(key,value);
  }
  const doc=(route.has("readingCopy")?copies:docs).find(f=>f.id===opened);
  const wrong=!!route.get("etag")&&doc?.etag!==route.get("etag");
  const {rows,tree,formats}=useMemo(()=>{
    const rows=docs.filter(d=>(!pending||needsReview(archiveState(d.archive)))&&
      (original?!path||d.dir===path||d.dir.startsWith(path+"/"):pending||!category||d.archive?.code?.startsWith(category)));
    const tree=new Map<string,number>();
    if(original)for(const d of rows){
      const label=d.dir.slice(path?path.length+1:0).split("/")[0];
      if(label)tree.set(label,(tree.get(label)||0)+1);
    }
    rows.sort((a,b)=>original?order.compare(a.name,b.name):
      (b.uploadedAt||"").localeCompare(a.uploadedAt||"")||order.compare(a.name,b.name)||a.id.localeCompare(b.id));
    return {rows,tree,formats:Array.from(new Set(rows.map(d=>d.ext))).sort()};
  },[docs,original,path,category,pending]);
  const term=useDeferredValue(normalize(q.trim()));
  const extraction=internal&&!original?route.get("extraction")||"":"";
  const filtered=useMemo(()=>rows.filter(d=>(!format||format===d.ext)&&(!original||pending||term||format||path===d.dir)&&
    (!term||normalize([d.name,d.dir,d.id,d.uploadedBy,d.archive?.label,...(d.archive?.tags||[])].join(" ")).includes(term))),
    [rows,format,original,pending,term,path]);
  const stateOf=(file:FileItem)=>file.processing?.extraction||"unknown";
  const states=new Map<string,number>();
  if(internal&&!original)for(const file of filtered){
    const state=stateOf(file);
    states.set(state,(states.get(state)||0)+1);
  }
  if(extraction&&!states.has(extraction))states.set(extraction,0);
  const visible=extraction?filtered.filter(d=>stateOf(d)===extraction):filtered;
  const pages=Math.max(1,Math.ceil(visible.length/35)),current=Math.min(page,pages-1),shown=visible.slice(current*35,current*35+35);
  function item(key:string,label:string,active:boolean,icon?:ReactNode){return <button key={key} type="button" className="arc-directory-item" data-arc-pending={key==="pending"?"":undefined} aria-current={active?"page":undefined} onClick={()=>choose(key)}>
    {icon}<span>{label}</span><small>{count(key)}</small></button>;}
  const filters=<><label className={original?"case-file-search":"wk-search"}><Search size={16}/><input type="search" aria-label={original?"搜索目录内的文件":"搜索本目录"} placeholder={original?internal?"文件名、目录或内部标签":"文件名或目录":"文件名、编号或提交人"} value={q} onChange={e=>{setQ(e.target.value);setPage(0);}}/></label>
    <label className="wk-filter">{!original&&"格式"}<select aria-label="文件格式" value={format} onChange={e=>{setFormat(e.target.value);setPage(0);}}><option value="">全部格式</option>
      {formats.map(v=><option key={v}>{v}</option>)}</select></label>
    {internal&&!original&&(extraction||[...states.keys()].some(s=>s!=="unknown"))&&
      <label className="wk-filter">本地提取<select aria-label="本地提取状态" value={extraction} onChange={e=>{
        const params=new URLSearchParams(route);
        if(e.target.value)params.set("extraction",e.target.value);else params.delete("extraction");
        window.history.replaceState(window.history.state,"","/workbench/?"+params);setRoute(params);setPage(0);
      }}><option value="">全部状态（{filtered.length}）</option>
        {[...states].map(([s,n])=><option value={s} key={s}>{labelsByStatus[s]||"无处理记录"}（{n}）</option>)}
      </select></label>}</>;
  const pager=(original||pages>1)&&<div className="case-file-pager">{original&&<span>{visible.length} 份</span>}<button disabled={!current} onClick={()=>setPage(current-1)}>上一页</button><span>{current+1} / {pages}</span><button disabled={current+1===pages} onClick={()=>setPage(current+1)}>下一页</button></div>;
  const uploadButton=listing.canUpload&&<button className={original?"main-btn":"wk-button wk-primary"} onClick={()=>{setBatch([]);setPanel("upload");}}><Plus size={15}/>{original?"补充资料":"上传资料"}</button>;
  function progress(file:FileItem){
    return <Processing file={file} canRetry={!!listing.canIndex&&internal} retry={async step=>{
      const params=new URLSearchParams({projectId:project,expectedActorId:actor,id:file.id,etag:file.etag});
      try{
        const preview=step==="preview";
        if(!preview)params.set("step",step);
        const result=await fetch("/workbench-api/"+(preview?"managed-redact":"managed-retry")+"?"+params,{method:"POST",cache:"no-store",
          ...(preview&&{headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"preview"})})});
        const data=await result.json();
        setNotice(result.ok&&data.actorId===actor&&(preview?data.etag===file.etag:data.queued)
          ?(preview?"预览生成成功。":"重试已排队。"):data.error||"请刷新后重试。");
      }catch{setNotice("未确认重试结果，请刷新资料。");}
      await refresh();
    }}/>;
  }
  const shortcuts=docs.filter(d=>d.id===catalog?.facts?.claim?.doc||catalog?.facts?.engagementDocs?.includes(d.id)&&d.name.includes("代理合同")).slice(0,2);
  const crumb=path.split("/").filter(Boolean);
  async function getSharedOriginal(item:FileItem){
    const args=new URLSearchParams({projectId:project,expectedActorId:actor,id:item.id,etag:item.etag});
    try{await downloadResponse(await fetch("/workbench-api/managed-source?"+args,{cache:"no-store"}),item.name,()=>true);}
    catch(e){setNotice(e instanceof Error?e.message:"文件不可用。");}
  }
  return <div className="cf-library">
    {internal&&<nav className="arc-view-tabs" aria-label="资料视图">{["归档目录","原始目录"].map((t,i)=><a key={t}
      href={"/workbench/?"+new URLSearchParams({view:"project-files",project,mode:i?"original":"archive"})}
      aria-current={!!i===original?"page":undefined} onClick={e=>{e.preventDefault();if(i)folderAt();else choose();}}>{t}</a>)}</nav>}
    {notice&&<div className="arc-saved" role="status">{notice}</div>}
    {original?<section className="card zr-card case-files"><div className="case-file-head"><div><div className="case-crumb"><button onClick={()=>folderAt()}>{internal?"案卷根目录":"共享目录"}</button>
      {crumb.map((v,i)=><span key={i}> / <button onClick={()=>folderAt(crumb.slice(0,i+1).join("/"))}>{v}</button></span>)}</div>
      <h2>{pending?"待核对":crumb.at(-1)||(internal?"案卷原件":"已共享资料")}</h2><small>{rows.length} 份文件</small></div>{uploadButton}</div>
      <div className="case-file-tools">{filters}</div>
      {!pending&&!q&&!format&&<><div className="case-folders">{[...tree].sort(([a],[b])=>order.compare(a,b)).map(([v,n])=><button key={v} onClick={()=>folderAt([path,v].filter(Boolean).join("/"))}><Folder size={19}/><span>{v}</span><small>{n}</small><ChevronRight size={14}/></button>)}</div>
        {!path&&internal&&shortcuts.length>0&&<div className="case-doc-shortcuts"><strong>常用原件</strong>{shortcuts.map(d=><button className="wk-text" key={d.id} onClick={()=>show(d)}>{d.name}</button>)}</div>}</>}
      {visible.length?<><div className="case-grid-wrap"><table className="case-file-table"><thead><tr><th>文件名称</th><th>所在目录</th><th>格式</th></tr></thead>
        <tbody>{shown.map(d=><tr key={d.id}><td><button onClick={()=>show(d)}>{d.name}</button><small>{d.archive?.tags.join(" / ")}</small>{progress(d)}</td><td>{d.dir||"案卷根目录"}</td><td>{d.ext}</td></tr>)}</tbody></table></div>
      {pager}</> :(!rows.length||q||format)&&<p className="muted case-empty">{!internal&&!rows.length?"此目录暂无已共享的资料。":"未找到匹配的文件。"}</p>}
    </section>:<div className="wk-root" data-wk-view="files"><div className="wk-files-layout arc-layout">
      <nav className="card zr-card wk-panel arc-nav" aria-label="案卷目录"><h2>案卷目录</h2><button className="arc-mobile-toggle" aria-expanded={mobile} onClick={()=>setMobile(!mobile)}><FolderOpen size={16}/>案卷目录<ChevronRight size={14}/></button>
        <div className="arc-nav-body">{item("","全部文件",!group&&!pending,<Files size={16}/>)}{item("pending","待核对",pending,<FileSearch size={16}/>)}
          <div className="arc-branches">{groups?.map((g,i)=>{const open=expanded[g.code]??(group?group.code===g.code:!pending&&i===0);return <div className="arc-branch" key={g.code}>
            <div className="arc-parent">{item(g.code,g.name,group===g&&!leaf,<FolderOpen size={16}/>)}<button className="arc-twist" aria-label={g.name+"的二级目录"} aria-expanded={open} onClick={()=>setExpanded({...expanded,[g.code]:!open})}><ChevronRight size={14}/></button></div>
            <div className="arc-children" hidden={!open}>{g.children.map(c=>item(c.code,c.name,category===c.code))}</div></div>;})}</div>
        </div></nav>
      <section className="card zr-card wk-panel arc-files"><header className="wk-head"><div>{(group||pending)&&<div className="arc-crumb"><button onClick={()=>choose()}>全部文件</button><ChevronRight size={12}/>{leaf&&group&&<><button onClick={()=>choose(group.code)}>{group.name}</button><ChevronRight size={12}/></>}{name}</div>}
        <h2 id="arc-heading">{name}</h2><p><span aria-live="polite">{visible.length}</span> 份原件
          {!group&&!pending&&!format&&!q&&!extraction&&<span className="arc-index-status">　自动归档 {count("auto")} · 人工归档 {count("manual")} · 待核对 {count("pending")}{count("waiting")>0&&" · 待识别 "+count("waiting")}</span>}
        </p></div>{uploadButton}</header><div className="wk-toolbar">{filters}</div>
        <div className="wk-scroll"><table className="wk-table arc-table"><thead><tr><th>文件名</th><th className="arc-source-path">原始目录</th><th className="arc-action">归档</th></tr></thead>
          <tbody>{shown.map(d=>{
            const state=archiveState(d.archive),review=needsReview(state),canReview=review&&listing.canIndex;
            const suggestion=d.archive?.candidates?.map(c=>labels.get(c)).filter(Boolean).join("、");
            const info=d.archive?.code?d.archive.label||labels.get(d.archive.code)||d.archive.code:
              state==="waiting"?"等待自动识别":state==="missing"?"依据不足，未确定目录":
              suggestion?"建议目录 · "+suggestion:"建议目录待确认";
            const action=canReview?(state==="suggested"?"确认目录":"核对目录"):archiveStatus[state];
            return <tr key={d.id} data-archive-state={state}>
            <td><button className="wk-file-name" onClick={()=>show(d)}>{mark(d)}<span><strong>{d.title}</strong><small className={review?"arc-pending-text":""}>{info}</small></span></button>
              {review&&d.archive?.reason&&<small className="arc-row-reason">{d.archive.reason}</small>}
              {progress(d)}
              <small className="arc-mobile-meta">{[d.uploadedBy,d.uploadedAt?.slice(0,10)].filter(Boolean).join(" · ")}</small></td>
            <td className="arc-source-path"><button onClick={()=>folderAt(d.dir)}>{d.dir||"案卷根目录"}</button></td>
            <td className="arc-action">{state==="waiting"?<small>{archiveStatus[state]}</small>:
              <button className="wk-text" aria-label={action+" · "+d.title} onClick={()=>show(d,true)}>{action}<ChevronRight size={12}/></button>}</td>
          </tr>;})}</tbody></table></div>{pager}{!visible.length&&<div className="wk-empty">{pending&&!rows.length?"目前没有需要核对的文件。":"未找到匹配的文件。"}</div>}
      </section></div></div>}
    {panel==="upload"&&<Dialog heading="上传资料" close={close}><form className="arc-upload" onSubmit={e=>{e.preventDefault();void upload(batch).then(()=>setBatch([]));}}>
      <div>{listing.protectedIntake?"提交复审副本":"选择原件"}　<button type="button" className="soft-btn" disabled={busy} onClick={()=>input.current?.click()}>选择文件</button></div>
      <input ref={input} type="file" multiple hidden aria-label={listing.protectedIntake?"选择复审副本":"选择原件"} accept={listing.protectedIntake?".zrc":".pdf,.docx,.xlsx,.txt"} onChange={e=>{setBatch(Array.from(e.target.files||[]));e.currentTarget.value="";}}/>
      {listing.protectedIntake?<p className="muted">请在获准的本机环境完成脱敏与复审，选择签发目录中的 .zrc 副本包。原件和原目录留在本机。</p>:<>
      <div className="arc-upload-source"><button type="button" className="wk-text" disabled={busy} onClick={()=>folder.current?.click()}>选择整个文件夹</button>
        <input type="file" multiple hidden ref={folder} {...{webkitdirectory:""}} onChange={e=>{setBatch(Array.from(e.target.files||[]).filter(f=>!f.webkitRelativePath.split("/").some(v=>v.startsWith("."))));e.currentTarget.value="";}}/><small>PDF、Word（.docx）、Excel（.xlsx）、TXT</small></div>
      <p className="muted">上传后自动归档。原件保存在项目云盘，{internal?"归档不会移动文件或改变访问权限。":"仅你和办理团队可见。"}</p></>}
      <p role="status">{!busy&&batch.length?"已选 "+batch.length+" 份文件":message}</p>{failed.map((v,i)=><p key={i}>{v}</p>)}
      <footer>{failed.length>0&&<button type="button" disabled={busy} className="soft-btn" onClick={()=>void retryBatch()}>重试未完成项</button>}
        <button className="wk-button wk-primary" disabled={!batch.length||busy}>上传并归档</button></footer></form></Dialog>}
    {opened&&<Dialog heading={archiveId?needsReview(archiveState(doc?.archive))?"核对归档目录":"归档详情":doc?.name||"项目资料"} close={close}>
      {assetBack&&<a className="wk-text" href={"/workbench/?"+assetBack}>{sourceView==="asset"?"返回资产处置":"返回资产估值"}</a>}
      {!doc||wrong?<p role="alert">{wrong?"原件已更新，请重新定位。":"该副本已失效、被撤回或不可访问。"}</p>:
       doc.copy?<ReadingTools key={doc.id} compact={{}} project={project} actor={actor} manager={internal&&listing.canManageVisibility} copy={doc.copy} automatic onSaved={()=>void refresh()}/>:
       !internal?<button className="soft-btn" onClick={()=>void getSharedOriginal(doc)}>{listing.protectedIntake?"下载脱敏副本":"下载原件（未脱敏）"}</button>:
       <CaseReader key={doc.id+doc.etag+archiveId} actor={actor} project={project} listing={listing} doc={doc} archive={!!archiveId}
          refresh={refresh} change={a=>setArchive(a?doc.id:"")} done={text=>{close();setNotice(text);void refresh();}}/>}
    </Dialog>}
  </div>;
}
