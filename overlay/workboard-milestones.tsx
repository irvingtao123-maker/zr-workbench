"use client";

import {useRef,useState} from "react";
import {ChevronRight} from "lucide-react";
import {fail,setViewParams,sourceHref,stages,taskHref,taskStates} from "./workboard-model";
import type {Case,Project,Request,Snapshot,Source,Stage} from "./workboard-model";
import CaseForm from "./workboard-case-form";
import type {EditMode} from "./workboard-case-form";

type Props={project:Project;actor:string;client:boolean;snapshot:Snapshot;selection:string;onSelect:(target:string)=>void;request:Request;refresh:()=>Promise<void>;onLegacy:(s:Stage)=>void};
function Sources({sources,project,section}:{sources:Source[];project:string;section:string}){
  return <>{sources.map((s,i)=><a key={s.fileId+"-"+i} id={"wb-file-"+section+"-"+s.fileId+"-"+i} data-wb-focus="milestone" href={sourceHref(project,s)}>{s.name||"查看原件"}{s.location&&" · "+s.location}{s.stale&&"（历史版本）"}</a>)}</>;
}
export default function Milestones({project,actor,client,snapshot:s,selection,onSelect,request,refresh,onLegacy}:Props){
  const [detail,setDetail]=useState(()=>typeof window==="undefined"?"":new URLSearchParams(location.search).get("wbDetail")||"");
  const [form,setForm]=useState<{mode:EditMode;item?:Case;stage:string}|null>(null);
  const [error,setError]=useState(""),[busy,setBusy]=useState(false),focusing=useRef(false);
  const manager=!client&&!project.archived&&project.access==="manager",canEdit=!client&&!project.archived&&["manager","editor"].includes(project.access);
  const cases=s.objects||[],focus=cases.find(c=>c.id===s.focusId);
  const visible=stages.filter(st=>!client||cases.some(c=>c.stage===st.key)||s.stages.some(row=>row.stage===st.key));
  const specified=cases.find(c=>c.id===selection);
  const current=specified?.stage||visible.find(st=>st.key===selection)?.key||focus?.stage||visible.find(st=>cases.some(c=>c.stage===st.key)||s.stages.some(row=>row.stage===st.key))?.key||visible[0]?.key;
  const options=cases.filter(c=>c.stage===current),item=specified||(focus?.stage===current?focus:null)||options[0];
  const old=s.stages.find(st=>st.stage===current);
  const choose=(key:string)=>{onSelect(key);setError("");setViewParams({wbMilestone:key});};
  async function changeFocus(){
    if(!item||focusing.current)return;
    setBusy(true);focusing.current=true;setError("");
    try{await request("overview",{action:"case-focus",projectId:project.id,expectedActorId:actor,id:focus?.id===item.id?"":item.id,version:s.focusVersion,requestId:crypto.randomUUID()});await refresh();}
    catch(e){setError(fail(e));}finally{focusing.current=false;setBusy(false);}
  }
  const last=item?.history?.find(event=>!["重点","发布","撤回"].includes(event.kind));
  const references=last?.evidence?.length?last.evidence:item?.evidence||[];
  const linked=s.tasks.filter(t=>item?.taskIds?.includes(t.id));
  return <section className="wb-card wb-milestones" id={"wb-stages-"+project.id} aria-label={project.name+"项目里程碑"}>
    <header className="wb-heading"><h2 tabIndex={-1} id="wb-milestones-heading">项目里程碑</h2><a className="pw-link" href={taskHref(project.id)}>项目跟进 <ChevronRight size={14}/></a></header>
    {visible.length?<div className="wb-stages" aria-label="履约类别">{visible.map(stage=>{
      const list=cases.filter(c=>c.stage===stage.key);
      const first=(focus?.stage===stage.key?focus:null)||list[0];
      const legacy=s.stages.find(r=>r.stage===stage.key);
      return <button id={"wb-stage-"+stage.key} key={stage.key} aria-pressed={stage.key===current} onClick={()=>choose(stage.key)}><span><strong>{stage.name}</strong>{focus?.stage===stage.key&&<small>本期重点</small>}</span><em>{first?.nextAction||first?.status||legacy?.status||"未登记"}</em></button>;
    })}</div>:<p className="wb-empty">尚无向你发布的履约进展。</p>}
    {current&&<>
      {options.length>1&&<label className="wb-object-select">办理事项 <select value={item?.id||""} onChange={e=>choose(e.target.value)}>{options.map(c=><option key={c.id} value={c.id}>{c.title}</option>)}</select></label>}
      {item?<><div className="wb-case-summary">
        <div><small>办理事项</small><strong>{item.title}</strong><em>{item.status}</em></div>
        <div><small>最近办理{last?.day&&" · "+last.day}</small><span>{last?.note||item.note||item.status||"待登记"}</span></div>
        <div><small>下一步</small><span>{item.nextAction||"待明确"}</span>{item.waitingFor&&<em>等待　{item.waitingFor}</em>}{!client&&<em>{item.dueDate?"期限　"+item.dueDate:"期限待核"}</em>}</div>
        <div><small>办理依据</small>{references.length?<Sources section="summary" sources={references.slice(0,1)} project={project.id}/>:<span>{client?"暂无已发布的附件":"待补凭证"}</span>}</div>
      </div>
      <details className="wb-case-details" key={item.id} open={detail===item.id} onToggle={event=>{const opened=event.currentTarget.open;if(opened&&detail!==item.id){setDetail(item.id);setViewParams({wbDetail:item.id});}else if(!opened&&detail===item.id){setDetail("");setViewParams({wbDetail:""});}}}><summary>办理明细{linked.length?" · "+linked.length+" 项待办":""}</summary>
        {item.dueBasis&&<p>期限依据　{item.dueBasis}</p>}{item.completionRule&&<p>达成条件　{item.completionRule}</p>}
        {item.stage==="付款"&&item.amounts&&(item.amounts.expected||item.amounts.received)&&<p>本期应付　{item.amounts.expected||"待核"} 元　已核到账　{item.amounts.received||"待核"} 元</p>}
        {linked.map(t=><p key={t.id}><a data-wb-focus="milestone" id={"wb-linked-"+t.id} href={taskHref(project.id,t.id)}>{t.title}</a>　{taskStates[t.state]||t.state}　{t.assigneeName||""}</p>)}
        {!!item.evidence?.length&&<div className="wb-refs"><Sources section="detail" project={project.id} sources={item.evidence}/></div>}
        {!!item.history?.length&&<ol className="wb-case-history">{item.history.map((h,i)=><li key={i}><time>{h.day||h.at?.slice(0,10)}</time><strong>{h.kind}</strong><span>{h.note}</span><small>{h.actorName}</small>{h.evidence?.length>0&&<Sources section={"history-"+i} project={project.id} sources={h.evidence}/>}</li>)}</ol>}
        {!client&&!!item.publications?.length&&<p>已发布给　{item.publications.map(p=>s.recipients.find(r=>r.id===p.recipientId)?.name||"项目联系人").join("、")}</p>}
      </details></>:old?<div className="wb-legacy"><strong>{old.status}</strong>　{old.day}　{old.note}<small>{client?"已发布进展":"历史登记 · 待关联办理事项"}</small>{!client&&<button className="pw-link" onClick={()=>onLegacy(old)}>查看历史登记</button>}</div>:<p className="wb-empty">尚未登记{visible.find(v=>v.key===current)?.name}事项。</p>}
      {item&&old&&!client&&<button className="pw-link" onClick={()=>onLegacy(old)}>查看历史登记</button>}
      {canEdit&&<div className="wb-case-actions"><button className="pw-link" onClick={()=>setForm({mode:"save",stage:current})}>新增事项</button>{item&&<>
        {item.status!=="已完成"&&<button className="pw-link" onClick={()=>setForm({mode:"save",item,stage:current})}>编辑事项</button>}<button className="pw-link" onClick={()=>setForm({mode:"event",item,stage:current})}>登记办理结果</button>
        {manager&&<><button className="pw-link" disabled={busy} onClick={()=>void changeFocus()}>{focus?.id===item.id?"取消本期重点":"设为本期重点"}</button><button className="pw-link" onClick={()=>setForm({mode:"publish",item,stage:current})}>发布进展</button>{!!item.publications?.length&&<button className="pw-link" onClick={()=>setForm({mode:"revoke",item,stage:current})}>撤回发布</button>}</>}
      </>}</div>}
    </>}
    {error&&<p className="wb-notice" role="alert">{error}</p>}
    {form&&<CaseForm key={[form.mode,form.item?.id,form.stage].join("/")} snapshot={s} project={project.id} actor={actor} request={request} item={form.item} stage={form.stage} mode={form.mode} onClose={()=>setForm(null)} onSaved={id=>{setForm(null);if(id)choose(id);void refresh();}}/>}
  </section>;
}
