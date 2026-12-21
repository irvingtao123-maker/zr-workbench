"use client";

import {useEffect,useState} from "react";

import {archiveState,archiveStatus,archiveMethod,needsReview,type ArchiveRecord} from "./case-archive";
type Doc={id:string;etag:string;name:string;size:number|null};
type ArchiveReply={actorId:string;record:ArchiveRecord;options:{code:string;name:string}[];suggestion?:{candidates?:string[];excerpt?:string;location?:string};editable:boolean};
const api="/workbench-api/";

function ImagePreview({doc,project,actor}:{doc:Doc;project:string;actor:string}){
  const [open,setOpen]=useState(false),[url,setUrl]=useState(""),[error,setError]=useState("");
  useEffect(()=>{
    if(!open)return;
    const controller=new AbortController();
    let objectUrl="";
    const image=/\.png$/i.test(doc.name)?"image/png":"image/jpeg";
    const args=new URLSearchParams({projectId:project,id:doc.id,etag:doc.etag,expectedActorId:actor});
    void (async()=>{
      try{
        const r=await fetch(api+"managed-source?"+args,{signal:controller.signal,cache:"no-store"});
        if(!r.ok)throw new Error("原件已更新或当前账号无权读取。");
        const bytes=await r.arrayBuffer();if(controller.signal.aborted)return;
        objectUrl=URL.createObjectURL(new Blob([bytes],{type:image}));setUrl(objectUrl);
      }catch(e){if(!controller.signal.aborted)setError(e instanceof Error?e.message:"图片读取失败。");}
    })();
    return ()=>{controller.abort();if(objectUrl)URL.revokeObjectURL(objectUrl);};
  },[open,project,actor,doc.id,doc.name,doc.etag]);
  return <details onToggle={e=>{setOpen(e.currentTarget.open);if(!e.currentTarget.open){setUrl("");setError("");}}}>
    <summary>查看图片原件（未脱敏）</summary>{open&&(error?<p role="alert">{error}</p>:url?<img src={url} alt={doc.name} style={{maxWidth:"100%",height:"auto"}}/>:<p role="status">正在读取原件…</p>)}
  </details>;
}

type WorkItem={id:string;title:string;evidence:{fileId:string;etag:string}[]};
function RelatedWork({doc,project,actor}:{doc:Doc;project:string;actor:string}){
  const [open,setOpen]=useState(false),[items,setItems]=useState<{url:string;title:string}[]|null>(null),[error,setError]=useState("");
  useEffect(()=>{
    if(!open)return;
    const c=new AbortController();setError("");setItems(null);
    void fetch(api+"claim-progress?"+new URLSearchParams({projectId:project,expectedActorId:actor}),{signal:c.signal,cache:"no-store"})
      .then(async r=>{
        const data=await r.json();
        if(!r.ok||data.actorId!==actor)throw Error("关联事项暂不可读。");
        const links=(list:WorkItem[],key:string)=>list.filter(item=>item.evidence.some(e=>e.fileId===doc.id&&e.etag===doc.etag))
          .map(item=>({title:item.title,url:"/workbench/?"+new URLSearchParams({project,view:"followup",[key]:item.id})}));
        if(!c.signal.aborted)setItems([...links(data.tasks,"task"),...links(data.events,"event")]);
      }).catch(e=>{if(!c.signal.aborted)setError(e.message);});
    return()=>c.abort();
  },[open,doc.id,doc.etag,project,actor]);
  return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary>关联待办与进展</summary>{open&&(error?<p role="alert">{error}</p>:items===null?<p>正在读取…</p>:items.length?<ul>{items.map(i=><li key={i.url}><a href={i.url}>{i.title}</a></li>)}</ul>:<p>当前版本暂无可见的关联事项。</p>)}</details>;
}

export default function DocumentTools({doc,project,actor,internal,originalDirectory,caseMode,canManage,onSaved}:{doc:Doc;project:string;actor:string;internal:boolean;originalDirectory:boolean;caseMode:boolean;canManage:boolean;onSaved:()=>void}){
  const [open,setOpen]=useState(false),[data,setData]=useState<ArchiveReply|null>(null);
  const [code,setCode]=useState(""),[tags,setTags]=useState(""),[feedback,setFeedback]=useState(""),[busy,setBusy]=useState(false);
  useEffect(()=>{
    if(!open||!internal)return;
    const ac=new AbortController(),query=new URLSearchParams({projectId:project,fileId:doc.id,etag:doc.etag,expectedActorId:actor});
    setData(null);setFeedback("");
    void fetch(api+"file-archive?"+query,{signal:ac.signal,cache:"no-store"}).then(async r=>{
      const result=await r.json();
      if(!r.ok||result.actorId!==actor)throw Error(result.error||"归档信息暂不可用。");
      if(!ac.signal.aborted){setData(result);setCode(result.record.code);setTags(result.record.tags.join("，"));}
    }).catch(e=>{if(!ac.signal.aborted)setFeedback(e.message);});
    return ()=>ac.abort();
  },[open,internal,project,doc.id,doc.etag,actor]);
  async function save(){
    if(!data||busy)return;
    setBusy(true);setFeedback("");
    try{
      const r=await fetch(api+"file-archive",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({projectId:project,fileId:doc.id,etag:doc.etag,expectedActorId:actor,revision:data.record.revision,code,tags:tags.split(/[,，、]/).map(v=>v.trim()).filter(Boolean)})});
      const result=await r.json();
      if(!r.ok||result.actorId!==actor)throw Error(result.error||"保存失败。");
      setData(result);setFeedback("已保存");onSaved();
    }catch(e){setFeedback(e instanceof Error?e.message:"保存失败。");}finally{setBusy(false);}
  }
  const progress=(create:string)=>"/workbench/?"+new URLSearchParams({project,view:"followup",create,file:doc.id,etag:doc.etag});
  return <section className="wb-document-tools">
    {caseMode&&internal&&canManage&&<div className="pw-actions"><a className="pw-button" href={progress("event")}>从原件登记进展</a><a className="pw-button" href={progress("task")}>从原件建待办</a></div>}
    {caseMode&&<RelatedWork doc={doc} project={project} actor={actor}/>}
    {/\.(png|jpe?g)$/i.test(doc.name)&&<ImagePreview doc={doc} project={project} actor={actor}/>}
    {internal&&<details onToggle={e=>setOpen(e.currentTarget.open)}><summary>归档与内部标签</summary>{open&&<>
      {data&&<form className="wb-archive-fields" onSubmit={e=>{e.preventDefault();void save();}}>
        <small>{archiveStatus[archiveState(data.record,data.suggestion?.candidates)]}{originalDirectory?" · 保留原始目录":""}</small>
        <label>归档目录<select value={code} disabled={!data.editable||busy} onChange={e=>setCode(e.target.value)}><option value="">{data.record.code?"暂不归入目录":archiveStatus[archiveState(data.record,data.suggestion?.candidates)]}</option>{data.options.map(o=><option key={o.code} value={o.code}>{o.name}</option>)}</select></label>
        <label>内部标签<input value={tags} disabled={!data.editable||busy} onChange={e=>setTags(e.target.value)} placeholder="多个标签用逗号分隔" maxLength={650}/></label>
        {data.suggestion?.excerpt&&<small>原件依据 · {data.suggestion.location}　{data.suggestion.excerpt}</small>}
        {data.editable&&!data.record.manual&&!data.record.code&&!!data.suggestion?.candidates?.length&&<div className="pw-actions">建议目录{data.suggestion.candidates.map(c=><button key={c} type="button" className="pw-link" onClick={()=>setCode(c)}>{data.options.find(o=>o.code===c)?.name}</button>)}</div>}
        {data.record.reason&&<small>{data.record.reason}</small>}{data.editable&&<button className="pw-button main" disabled={busy}>保存归档</button>}
      </form>}
      <p role="status">{feedback||(!data?"正在读取归档…":"")}</p></>}</details>}
  </section>;
}

import type {Listing,ProjectFile} from "./managed-files";
import {ReadingTools} from "./case-redact";

type ReaderProps={actor:string;project:string;listing:Listing;doc:ProjectFile&{dir:string;title:string;ext:string};
  archive:boolean;refresh:()=>Promise<void>;change:(archive:boolean)=>void;done:(text:string)=>void};
type ReviewNote={id:string;actorName:string;at:string;location:string;note:string;etag:string;anchor?:{quote?:string}};
type ReviewData={notes:ReviewNote[];canManage:boolean};
export function CaseReader({project,actor,listing,doc,archive,refresh,change,done}:ReaderProps){
  const [state,setState]=useState<ArchiveReply|null>(null),[notes,setNotes]=useState<ReviewData|null>(null);
  const [links,setLinks]=useState<{url:string;title:string}[]>([]);
  const [group,setGroup]=useState(""),[leaf,setLeaf]=useState(""),[tags,setTags]=useState(""),[correcting,setCorrecting]=useState(false);
  const [message,setMessage]=useState(""),[working,setWorking]=useState(false),[version,reload]=useState(0),[focus,setFocus]=useState("");
  const groups=listing.archiveGroups||[],source={projectId:project,expectedActorId:actor,fileId:doc.id,etag:doc.etag};
  const task="/workbench/?"+new URLSearchParams({project,view:"followup",tab:"tasks",create:"task",file:doc.id,etag:doc.etag});
  useEffect(()=>{
    const controller=new AbortController();
    const read=async(path:string,fields:Record<string,string>)=>{
      const r=await fetch(api+path+"?"+new URLSearchParams({projectId:project,expectedActorId:actor,...fields}),{signal:controller.signal,cache:"no-store"});
      const result=await r.json();
      if(!r.ok||result.actorId!==actor)throw Error(result.error||"读取失败");
      return result;
    };
    const fail=(e:Error)=>{if(!controller.signal.aborted)setMessage(e.message);};
    void read("file-archive",source).then((v:ArchiveReply)=>{
      if(controller.signal.aborted)return;
      setState(v);setLeaf(v.record.code);setGroup(v.record.code.slice(0,2));setTags(v.record.tags.join("，"));
    }).catch(fail);
    if(!archive){
      void read("case-nodes",{fileId:doc.id}).then((v:ReviewData)=>setNotes(v)).catch(fail);
      void read("claim-progress",{}).then(data=>{
        const related=(items:WorkItem[],field:string)=>(items||[]).filter(i=>i.evidence?.some(e=>e.fileId===doc.id&&e.etag===doc.etag))
          .map(i=>({title:i.title,url:"/workbench/?"+new URLSearchParams({project,view:"followup",[field]:i.id})}));
        setLinks([...related(data.events,"event"),...related(data.tasks,"task")]);
      }).catch(()=>{});
    }
    return()=>controller.abort();
  },[project,actor,doc.id,doc.etag,archive,version,archive?doc.archive?.revision:undefined]);
  async function save(kind:"archive"|"tags"|"note",form?:HTMLFormElement){
    if(working)return;
    setWorking(true);setMessage("");
    try{
      const values=form?new FormData(form):null,quote=String(values?.get("quote")||"").trim(),text=String(values?.get("text")||"").trim();
      const note=kind==="note";
      if(note&&!text)throw Error("请填写办理意见。");
      const body=note?{...source,action:"add-note",requestId:crypto.randomUUID(),location:String(values?.get("location")||"").trim(),
        note:(quote?"【原文摘录】"+quote+"\n":"")+text}:{...source,revision:state?.record.revision,
        code:kind==="archive"?leaf:state?.record.code,tags:kind==="archive"?state?.record.tags:tags.split(/[,，、]/).map(s=>s.trim()).filter(Boolean)};
      const path=note?"case-nodes":"file-archive";
      const res=await fetch(api+path,{method:"POST",cache:"no-store",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
      const data=await res.json();
      if(!res.ok||(!note&&data.actorId!==actor))throw Error(data.error||"保存失败。");
      if(kind==="archive"&&data.record?.label){done(doc.title+" 已归入 "+data.record.label);return;}
      if(form)form.reset();setMessage("已保存");reload(v=>v+1);if(!note)void refresh();
    }catch(err){setMessage(err instanceof Error?err.message:"保存失败。");}finally{setWorking(false);}
  }
  const candidates=state?.record.candidates||state?.suggestion?.candidates||[];
  const status=archiveState(state?.record,candidates);
  const editing=state?.editable&&(needsReview(status)||correcting);
  if(archive)return <form className="arc-review" onSubmit={e=>{e.preventDefault();if(editing&&leaf&&leaf!==state?.record.code)void save("archive");}}>
    <div className="arc-original"><span className="wk-file-mark" data-format={doc.ext}>{doc.ext}</span><strong>{doc.title}</strong><button type="button" className="arc-link" onClick={()=>change(false)}>查看文件</button></div>
    {state&&<>
      <div className="arc-current"><span>归档目录</span><strong>{state.record.label||archiveStatus[status]}</strong>
        {state.record.code&&<small>{[archiveStatus[status],!state.record.manual&&archiveMethod(state.record)].filter(Boolean).join(" · ")}</small>}</div>
      {state.record.reason&&<p className="arc-reason"><b>归类依据</b>{state.record.reason}</p>}
      {state.suggestion?.excerpt&&<figure className="arc-evidence"><figcaption>正文摘录 · {state.suggestion.location}</figcaption><blockquote>{state.suggestion.excerpt}</blockquote></figure>}
      {needsReview(status)&&candidates.length>0&&<fieldset className="arc-suggestions"><legend>建议目录</legend>{candidates.map(key=>{
        const label=state.options.find(o=>o.code===key)?.name;
        return label&&(editing?<button type="button" key={key} aria-pressed={leaf===key} onClick={()=>{setGroup(key.slice(0,2));setLeaf(key);}}>{label}</button>:<p key={key}>{label}</p>);
      })}</fieldset>}
      {editing&&<div className="arc-destination"><label>一级目录<select required value={group} onChange={e=>{setGroup(e.target.value);setLeaf("");}}><option value="">选择一级目录</option>{groups.map(g=><option key={g.code} value={g.code}>{g.name}</option>)}</select></label>
        <label>二级目录<select required value={leaf} disabled={!group} onChange={e=>setLeaf(e.target.value)}><option value="">选择二级目录</option>{groups.find(g=>g.code===group)?.children.map(c=><option key={c.code} value={c.code}>{c.name}</option>)}</select></label></div>}
    </>}
    <p role="status">{message||(!state?"正在读取归档信息…":"")}</p><footer>
      {state?.editable&&state.record.code&&!correcting&&<button type="button" className="arc-link" onClick={()=>setCorrecting(true)}>更正目录</button>}
      <button type="button" className="soft-btn" disabled={working} onClick={()=>done("")}>{editing?"取消":"关闭"}</button>
      {editing&&<button className="main-btn" disabled={!leaf||leaf===state?.record.code||working}>{state?.record.code?"保存更正":"确认归档"}</button>}</footer>
  </form>;
  const annotations=<>{links.length>0&&<section className="case-related"><h3>关联事项</h3>{links.map(link=><a className="wk-text" key={link.url} href={link.url}>{link.title}</a>)}</section>}
    <section className="case-annotation"><h3>阅卷记录</h3>
      {notes?.notes?.map(n=>{const quote=n.anchor?.quote||/^【原文摘录】([^\n]+)/.exec(n.note)?.[1];
        return <article className="case-note" key={n.id}><small>{n.actorName} · {new Date(n.at).toLocaleString("zh-CN")} {n.location}</small>
          {quote&&<blockquote>{quote}</blockquote>}<p>{n.note.replace(/^【原文摘录】[^\n]+\n/,"")}</p>{n.location&&n.etag===doc.etag&&<button className="wk-text" onClick={()=>setFocus(n.location)}>定位原文</button>}</article>;})}
      {notes?.canManage&&<form onSubmit={e=>{e.preventDefault();void save("note",e.currentTarget);}}><div className="case-note-fields"><label>引用位置<input name="location" maxLength={100} placeholder="页码、段落或表格行"/></label><label>原文摘录（选填）<input name="quote" maxLength={600}/></label></div>
        <label>办理意见<textarea required name="text" rows={2} maxLength={2000}/></label><button className="soft-btn" disabled={working}>保存批注</button></form>}
      <span role="status">{message}</span></section></>;
  return <div className="case-document" onMouseUp={e=>{const selected=window.getSelection();const line=selected?.anchorNode?.parentElement?.closest(".rc-paper>div");
    if(!line||!selected||selected.isCollapsed)return;const quote=e.currentTarget.querySelector<HTMLInputElement>('input[name="quote"]'),loc=e.currentTarget.querySelector<HTMLInputElement>('input[name="location"]');
    if(quote)quote.value=selected.toString().trim().slice(0,600);if(loc)loc.value=line.querySelector("small")?.textContent?.split(" · 副本")[0]||"";}}>
    <div className="case-docpath">{[doc.dir,doc.name].filter(Boolean).join("/")}</div>
    <ReadingTools automatic={doc.ext==="DOCX"&&!doc.dir.startsWith("补充资料")} project={project} actor={actor} doc={doc} manager={listing.canManageVisibility} onSaved={()=>void refresh()} compact={{focus,
      actions:<>{listing.canUploadInternal&&<a className="soft-btn" href={task}>就此文件建待办</a>}<button className="soft-btn" onClick={()=>change(true)}>归档详情</button></>,
      notes:annotations,tags:<form onSubmit={e=>{e.preventDefault();void save("tags");}}><label>内部标签<input value={tags} onChange={e=>setTags(e.target.value)} maxLength={150} disabled={!state?.editable} placeholder="多个标签用逗号隔开"/></label>
        {state?.editable&&<button className="soft-btn" disabled={working}>保存标签</button>}</form>}}/>
  </div>;
}
