"use client";
import {useEffect,useState} from "react";
import {ChevronRight,Search} from "lucide-react";
import {caseHref} from "./asset-case-model";
import type {CaseCatalog,CaseRequest} from "./asset-case-model";

type FileHit={id:string;caseSource?:boolean;etag:string;name:string;path?:string;archive?:{label:string;tags:string[]}};
type Item={id:string;title:string;note?:string;assigneeName?:string;dueDate?:string;displayState?:string;state?:string;actorName?:string;source?:string;date?:string;scheduled?:string};
export type SearchEntry={id:string;projectId:string;type:string;title:string;status:string;source:string;notes:string;clientVisible:boolean;assignee?:string;date?:string;dueDate?:string;aiDraft?:boolean};
type Hit={section:string;title:string;description:string;href:string};
const taskLabels:Record<string,string>={pending:"待办理",working:"办理中",returned:"退回补正",submitted:"待复核",done:"已完成"};
export default function CaseSearch({project,actor,request,entries,modules,compact=false,client=false}:{client?:boolean;compact?:boolean;modules:{label:string;id:string;name:string}[];project:string;actor:string;request:CaseRequest;entries?:SearchEntry[]}){
  const [term,setTerm]=useState(""),[limit,setLimit]=useState(30),[retry,setRetry]=useState(0);
  const [index,setIndex]=useState<Hit[]|null>(null),[error,setError]=useState("");
  const [loaded,setLoaded]=useState<SearchEntry[]>([]);
  const needEntries=entries===undefined;
  useEffect(()=>{
    const controller=new AbortController(),args=new URLSearchParams({projectId:project,expectedActorId:actor});
    setIndex(null);setError("");setLoaded([]);
    Promise.all([
      request<{actorId:string;files:FileHit[]}>("managed-files?"+args,undefined,controller.signal),
      request<{actorId:string;tasks:Item[];events:Item[]}>("claim-progress?"+args,undefined,controller.signal),
      client?null:request<CaseCatalog>("case-catalog?"+args,undefined,controller.signal),
      needEntries?request<{entries:SearchEntry[]}>("entries?"+new URLSearchParams({projectId:project}),undefined,controller.signal):null
    ]).then(([files,progress,catalog,ledger])=>{
      if(controller.signal.aborted)return;
      if(files.actorId!==actor||progress.actorId!==actor||catalog&&catalog.actorId!==actor)throw Error("账号已变化，请刷新。");
      if(ledger)setLoaded(ledger.entries);
      setIndex([
        ...(catalog?.products||[]).map(p=>({section:"信托产品",title:p.name,description:[p.locator,...(p.clauses??(p.clause?[p.clause]:[])).map(c=>c.quote)].filter(Boolean).join(" · "),
          href:caseHref(project,"investigation",{caseProduct:p.name,...(p.agentProductId?{caseProductId:p.agentProductId}:{})})})),
        ...files.files.filter(f=>f.caseSource!==false).map(f=>({section:"原件",title:f.name,description:[f.path,f.archive?.label,...(f.archive?.tags||[])].filter(Boolean).join(" · "),href:caseHref(project,"project-files",{file:f.id,etag:f.etag})})),
        ...progress.tasks.map(t=>({section:"待办",title:t.title,description:[t.assigneeName,t.dueDate,taskLabels[t.displayState||t.state||""]||t.state,t.note].filter(Boolean).join(" · "),href:caseHref(project,"followup",{tab:"tasks",task:t.id})})),
        ...progress.events.map(e=>({section:"进展",title:e.title,description:[e.date,e.scheduled,e.actorName,e.source,e.note].filter(Boolean).join(" · "),href:caseHref(project,"followup",{event:e.id})}))
      ]);
    }).catch(e=>{if(!controller.signal.aborted)setError(e.message||"搜索资料暂不可用。");});
    return ()=>controller.abort();
  },[project,actor,request,retry,client,needEntries]);
  const ledger=(entries||loaded).filter(e=>e.projectId===project&&!e.aiDraft&&(!client||e.clientVisible));
  const all:Hit[]=[...modules.map(m=>({section:"模块",title:m.name,description:m.label+(m.id==="investigation"?" · 产品投向追踪 · 资金穿透 · 合同投向 · 去向核查":""),href:caseHref(project,m.id)})),...(index||[]),...ledger.map(e=>({section:"台账",title:e.title,description:[e.status,e.assignee,e.date,e.dueDate,e.source,e.notes].filter(Boolean).join(" · "),href:caseHref(project,e.type==="event"?"followup":e.type,{entry:e.id,caseDesk:"work",...(["event","followup"].includes(e.type)?{legacy:"1"}:{})})}))];
  const q=term.trim().toLocaleLowerCase(),hits=q?all.filter(h=>(h.title+" "+h.description).toLocaleLowerCase().includes(q)):(index||[]).slice(0,5);
  if(compact)return <>
    <label className="search-box"><Search size={18}/><input type="search" id="globalquery" aria-label="搜索关键词" placeholder={client?"模块、共享文件或事项":"产品、条款、台账、文件或经办人"} value={term} onChange={e=>{setTerm(e.target.value);setLimit(30)}}/></label>
    <div id="matches">
      {error?<p role="alert">{error} <button className="soft-btn" onClick={()=>setRetry(x=>x+1)}>重试</button></p>:index===null?<p className="muted" role="status">正在读取案卷…</p>:null}
      {hits.slice(0,limit).map((h,i)=><button type="button" key={h.href+i} className="result" onClick={()=>window.location.assign(h.href)}><small>{h.section==="待办"?"事项":h.section}</small><strong>{h.title}</strong><ChevronRight size={15}/></button>)}
      {q&&index!==null&&!hits.length&&<p className="muted">未找到匹配项，可试试文件名或经办人。</p>}
      {hits.length>limit&&<button className="soft-btn" onClick={()=>setLimit(n=>n+30)}>显示更多</button>}
    </div>
  </>;
  return <section className="pw-panel cs-search"><input type="search" autoFocus aria-label="搜索项目" value={term} placeholder="模块、文件、标签、经办人、期限或状态" onChange={e=>{setTerm(e.target.value);setLimit(30);}}/>
    {error?<p role="alert">{error} <button className="pw-link" onClick={()=>setRetry(x=>x+1)}>重试</button></p>:index===null?<p role="status">正在读取可见资料…</p>:q&&<p role="status">{hits.length?"找到 "+hits.length+" 条结果":"没有匹配的可见记录。"}</p>}
    <ul className="pw-list">{hits.slice(0,limit).map(h=><li key={h.href}><small>{h.section}</small> <a href={h.href}>{h.title}</a>{h.description&&<p>{h.description}</p>}</li>)}</ul>
    {hits.length>limit&&<button className="pw-button" onClick={()=>setLimit(n=>n+30)}>再显示 30 条</button>}</section>;
}
