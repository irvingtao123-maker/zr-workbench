"use client";

import {useEffect,useRef,useState,type FormEvent} from "react";
import {CalendarDays,ChevronDown,ChevronRight,FileText,History,ListChecks,Plus,Search,X} from "lucide-react";
import {caseHref,type CaseCatalog} from "./asset-case-model";
import type {ClaimSnapshot,ClaimTask,ProgressEvent} from "./workboard-claim-progress";
import {fail,sourceHref,taskHref,type Request,type Source} from "./workboard-model";
import {scopeActivity,type ScopeItem} from "./workboard-progress-scope";
import "./project-follow.css";

type Props={feed:ClaimSnapshot;catalog:CaseCatalog|null;request:Request};
type Work=NonNullable<ClaimSnapshot["workRecords"]>[number];
const groups={product:"产品核对",claim:"债权申报",asset:"财产核查",report:"复核交付",other:"其他事项"};
const scopes={all:"全部事项",mine:"我的待办",review:"待我复核",done:"我已完成"};
const states:Record<string,string>={pending:"待办理",working:"办理中",returned:"退回补正",submitted:"待复核",done:"已办结"};
const views=[["list","事项清单",ListChecks],["timeline","进展时间线",History],["dates","办理期限",CalendarDays]] as const;
const today=()=>new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
const actions={work:"登记工作进展",submit:"提交复核",confirm:"确认办结",return:"退回补正"};

export function shouldUseProjectFollow(params:URLSearchParams){
  // Keep old links to individual forms, calendars, phase guides and the full handoff board.
  return !["legacy","node","create","id","tab","scope","task","event","file","doc","phase","stage","day","month","milestone","step","stepId","who","from"].some(key=>params.has(key));
}
function groupOf(row:Pick<ClaimTask,"milestone"|"phase"|"stage">):keyof typeof groups{
  if(row.milestone==="property-evidence")return "asset";
  if(row.milestone==="M22")return "product";
  if(row.phase==="s4")return "report";
  if(row.milestone?.startsWith("claim-")||row.stage)return "claim";
  return "other";
}
const scopeGroup=(item:ScopeItem):keyof typeof groups=>item.track==="delivery"?"report":item.track;
export function followGroup(t:ClaimTask):keyof typeof groups{
  return t.review?"report":groupOf(t);
}
function matchingGroup(t:ClaimTask,items:ScopeItem[]=[],group="",batch=""):keyof typeof groups|undefined{
  // The same binding must satisfy both filters. Preserve the recorded order when several bindings match.
  if(items.length){
    const match=items.find(i=>(!group||scopeGroup(i)===group)&&(!batch||i.batch===batch));
    return match&&scopeGroup(match);
  }
  const fallback=followGroup(t);
  return !batch&&(!group||fallback===group)?fallback:undefined;
}
export function personalMatches(t:ClaimTask,actorId:string,scope:"mine"|"review"|"done"){
  if(scope==="review")return t.state==="submitted"&&t.reviewerId===actorId;
  if(t.review||t.assigneeId!==actorId)return false;
  return scope==="mine"?t.state!=="done":t.state==="done"&&!!t.doneDate;
}

function labels(t:ClaimTask){
  const status=t.displayState||t.state;
  return <span className={"pf-pill pf-"+status}>{t.review?.status||states[status]||status}</span>;
}

function due(t:ClaimTask,day:string){
  if(t.state==="done")return t.doneDate?<span className="pf-doneText">{t.doneDate}<small>确认办结</small></span>:<span>{t.review?"审查已结束":"办结日待核"}</span>;
  if(!t.dueDate)return <span className="pf-muted">未定期限</span>;
  return <span className={t.dueDate<day?"pf-late":t.dueDate===day?"pf-today":""}>{t.dueDate}
    {t.dueDate<=day&&<small>{t.dueDate<day?"已逾期":"今天到期"}</small>}</span>;
}
function next(t:ClaimTask){
  if(t.state==="submitted")return t.reviewerName?"待"+t.reviewerName+"复核":"等待复核";
  return t.nextStep||"尚未登记";
}
function references(t:ClaimTask,feed:ClaimSnapshot){
  return t.products?.join("、")||feed.nodes.find(n=>n.id===t.milestone)?.name||feed.phases[t.phase]||feed.stages[t.stage]||"暂未归属";
}
function Sources({items,project}:{items:Source[];project:string}){
  return <>{items?.map((ref,i)=>{
    const label=[ref.name||"关联原件","版本 "+ref.etag,ref.location].filter(Boolean).join(" · ");
    return ref.stale?<p className="pf-late" key={i}>{label}（版本已变更）</p>:
      <a key={i} className="pf-doc" href={sourceHref(project,ref)}><FileText size={15}/>{label}</a>;
  })}</>;
}

type Activity={itemId?:string;scopeGroup?:string;id:string;title:string;detail:string;actor:string;day:string;at:string;ids:string[];event?:ProgressEvent;record?:Work};
function activity(feed:ClaimSnapshot){
  const rows:Activity[]=feed.events.map(e=>({id:e.id,title:e.title,detail:e.note,actor:e.actorName,day:e.date,at:e.at||"",ids:e.taskIds,event:e}));
  rows.push(...scopeActivity(feed));
  for(const w of feed.workRecords||[])rows.push({id:"work-"+w.id,title:w.description,
    detail:[w.outcome,w.blocker&&"需协调　"+w.blocker,w.nextStep&&"下一步　"+w.nextStep].filter(Boolean).join("　"),
    actor:w.actorName,day:w.day,at:w.changedAt,ids:w.task?[w.task]:[],record:w});
  return rows.sort((a,b)=>b.day.localeCompare(a.day)||b.at.localeCompare(a.at));
}
function HistoryItem({item,project}:{item:Activity;project:string}){
  return <div className="pf-history">
    <small>{item.day}　{item.actor} · {item.itemId?"专项核查":item.event?.kind||"工作记录"}</small>
    {item.itemId?<a href={caseHref(project,"overview",{scopeItem:item.itemId})}>{item.title}</a>:item.event?<a href={caseHref(project,"followup",{event:item.id,tab:"events",phase:"all"})}>{item.title}</a>:<strong>{item.title}</strong>}
    {item.detail&&<p>{item.detail}</p>}
    {item.record?.product&&<small>关联产品　{item.record.product}</small>}
    <Sources project={project} items={item.event?.evidence||item.record?.evidence||[]}/>
  </div>;
}

type Operation=keyof typeof actions;
function TaskAction({feed,task,request,catalog,op,close,success}:Props&{task:ClaimTask;op:Operation;close:()=>void;success:()=>void}){
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const last=useRef({fingerprint:"",key:""});
  const [version]=useState(task.version);
  const updated=version!==task.version;
  const work=op==="work";
  const docs=catalog?.docs||[];
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(busy||updated)return;
    const form=new FormData(e.currentTarget);
    const value=(key:string)=>String(form.get(key)||"").trim();
    const doc=docs.find(d=>d.id===value("file"));
    if((work||op==="return"||op==="submit")&&!value("note")){setError("请填写办理内容。");return;}
    if(value("file")&&(!doc||doc.etag!==value("etag"))){setError("材料版本已变化，请重新选择。");return;}
    const identity={projectId:feed.project,expectedActorId:feed.actorId};
    const body=work?
      {...identity,action:"work",task:task.id,description:value("note"),day:value("day"),product:value("product"),
        nextStep:value("nextStep"),blocker:value("blocker"),outcome:value("outcome"),file:doc?.id||"",etag:doc?.etag||""}:
      {...identity,action:op,note:value("note"),taskId:task.id,version};
    const fingerprint=JSON.stringify(body);
    if(last.current.fingerprint!==fingerprint)last.current={fingerprint,key:crypto.randomUUID()};
    setBusy(true);setError("");
    try{
      const result=await request<{id?:string;version?:number;ok?:boolean}>(work?"journal":"case-nodes",{...body,requestId:last.current.key});
      if(work?(!result.id||!result.version):!result.ok)throw Error("保存结果未确认，请刷新核对。");
      window.dispatchEvent(new CustomEvent("wb:claim-update",{detail:{projectId:feed.project,actorId:feed.actorId}}));
      success();
    }catch(err){setBusy(false);setError(fail(err));}
  }
  const [attachment,setAttachment]=useState({id:"",etag:""});
  return <form onSubmit={submit} className="pf-form" aria-label={actions[op]}>
    <fieldset disabled={busy}>
      {work&&<label>工作日期<input name="day" type="date" defaultValue={today()} max={today()} required/></label>}
      <label>{work?"本次进展":op==="submit"?"办理结果":op==="return"?"补正要求":"复核意见（选填）"}
        <textarea name="note" rows={3} required={op!=="confirm"} maxLength={2000} autoFocus/></label>
      {work&&<>
        <label>下一步<textarea name="nextStep" rows={2} maxLength={1000} defaultValue={task.nextStep}/></label>
        <details><summary>补充成果、阻碍、产品与依据</summary>
          <label>办理成果<textarea name="outcome" rows={2} maxLength={1000}/></label>
          <label>阻碍与需协调事项<textarea name="blocker" rows={2} maxLength={1000}/></label>
          <label>产品及期次<input name="product" list="pf-products" maxLength={300}/></label>
          <datalist id="pf-products">{catalog?.products?.map((p,i)=><option key={i} value={p.name}/>)}</datalist>
          <label>关联资料<select name="file" value={attachment.id} onChange={e=>{
            const doc=docs.find(d=>d.id===e.target.value);
            setAttachment({id:doc?.id||"",etag:doc?.etag||""});
          }}><option value="">不关联资料</option>
            {docs.map(d=><option value={d.id} key={d.id}>{d.filename||d.title} · {d.etag}</option>)}
          </select></label>
          <input type="hidden" name="etag" value={attachment.etag}/>
        </details>
        <small>保存到本人工作记录，关联此事项。不会自动办结。</small>
      </>}
      {op==="confirm"&&<small>确认本事项办结。对外发布结果请进入完整办理页。</small>}
      {updated&&<p role="alert">事项已变更，请返回核对后再提交。</p>}
      {error&&<p role="alert">{error}</p>}
      <div className="pf-actions"><button className="main-btn" disabled={updated}>{busy?"正在保存…":work?"保存进展":actions[op]}</button>
        <button className="soft-btn" type="button" onClick={close}>取消</button></div>
    </fieldset>
  </form>;
}

function ItemDrawer({feed,request,catalog,task,events,items,close}:Props&{task:ClaimTask;events:Activity[];items:ScopeItem[];close:()=>void}){
  const ref=useRef<HTMLDialogElement>(null);
  const [op,setOp]=useState<Operation|null>(null);
  const [status,setStatus]=useState("");
  useEffect(()=>{
    const d=ref.current!;
    d.showModal();
    return ()=>d.close();
  },[]);
  const node=feed.nodes.find(n=>n.id===task.milestone);
  const position=[feed.phases[task.phase],node?.name,node?.steps.find(s=>s.id===task.stepId)?.title].filter(Boolean).join(" / ");
  const change=(action:Operation)=><button className={action==="return"?"soft-btn":"main-btn"} onClick={()=>{setStatus("");setOp(action)}}>{actions[action]}</button>;
  const project=feed.project;
  const full=taskHref(project,task.id);
  return <dialog className="pf-drawer" aria-labelledby="pf-title" ref={ref} onCancel={e=>{e.preventDefault();close()}}
    onClick={e=>{if(!op&&e.target===e.currentTarget&&e.clientX<e.currentTarget.getBoundingClientRect().left)close()}}>
    <header><strong>{items.length?[...new Set(items.map(i=>groups[scopeGroup(i)]))].join("、"):groups[followGroup(task)]} · 事项详情</strong><button aria-label="关闭事项详情" onClick={close}><X size={19}/></button></header>
    <div className="pf-inset">
      {labels(task)}<h2 id="pf-title">{task.title}</h2>
      <dl>{position&&<><dt>办理节点</dt><dd>{position}</dd></>}
        {!!items.length&&<><dt>关联核查</dt><dd className="pf-scope-links">
          {items.map(i=><a key={i.id} data-pf-scope={i.id} href={caseHref(project,"overview",{scopeItem:i.id})}>
            <small>{i.batch} · {groups[scopeGroup(i)]}</small>
            <span>{i.code} · {i.title}</span><ChevronRight size={15}/>
          </a>)}
        </dd></>}
        <dt>关联产品</dt><dd>{task.products?.join("、")||"暂未归属"}</dd>
        <dt>主办</dt><dd>{task.assigneeName||"待分派"}</dd>
        <dt>复核</dt><dd>{task.reviewerName||feed.people.find(p=>p.id===task.reviewerId)?.name||(task.reviewerId===feed.actorId?feed.actorName:"未指定")}</dd>
        <dt>办理期限</dt><dd>{task.dueDate||"未定期限"}{task.dueBasis&&" · "+task.dueBasis}</dd>
        {task.state==="done"&&task.doneDate&&<><dt>办结日期</dt><dd>{task.doneDate}</dd></>}
      </dl>
      <div className="pf-summary">
        <strong>最近进展{task.lastDate&&"　"+task.lastDate}</strong><p>{task.lastUpdate||task.note||"暂无进展记录"}</p>
        {task.state!=="done"&&<><strong>下一步</strong><p>{next(task)}</p></>}
      </div>
      {status&&<p role="status">{status}</p>}
      {op?<TaskAction {...{feed,request,catalog,task,op}} close={()=>setOp(null)} success={()=>{setStatus(op==="work"?"已保存至工作记录。":actions[op]+"成功。");setOp(null);}}/>:
        <div className="pf-actions">
          {task.review?<a className="main-btn" href={caseHref(project,"review",{caseDesk:"work",entry:task.review.id})}>{task.canReview?"办理复核":"查看复核记录"}</a>:<>
            {feed.canManage&&task.state!=="done"&&change("work")}
            {task.canSubmit&&task.kind==="action"&&change("submit")}
            {task.canReview&&change("confirm")}{task.canReview&&change("return")}
            {task.canOpenBoard&&<a href={full+"#jw-handoff"} className="soft-btn">{task.canSubmit&&task.kind==="file"?"提交资料":"移交及完整办理"}</a>}
          </>}
          <a href={full} className="text-link">查看原事项</a>
        </div>}
      {task.note&&task.note!==task.lastUpdate&&<><h3>事项说明</h3><p>{task.note}</p></>}
      <h3>关联依据</h3>
      {task.evidence?.length?<Sources project={project} items={task.evidence}/>:<small>暂无可见依据。</small>}
      <h3>办理历史</h3>
      {events.length?events.map(item=><HistoryItem key={item.id} item={item} project={project}/>):<small>暂无办理记录。</small>}
    </div>
  </dialog>;
}

function DueGroup({name,tasks,day,open}:{name:string;tasks:ClaimTask[];day:string;open:(id:string)=>void}){
  if(!tasks.length)return null;
  return <section><h3 className="pf-group">{name} · {tasks.length} 项</h3>
    {tasks.map(t=><button key={t.id} className="pf-task pf-date" onClick={()=>open(t.id)}>
      <span>{due(t,day)}</span>
      <span><b>{t.title}</b><small>{t.dueBasis||"未登记期限依据"}</small></span>
      <span>{t.assigneeName}</span>{labels(t)}<ChevronRight size={15}/>
    </button>)}</section>;
}
function DeadlineList({rows,open,day}:{rows:ClaimTask[];open:(id:string)=>void;day:string}){
  const active=rows.filter(t=>t.state!=="done");
  return <>
    <DueGroup name="已逾期" tasks={active.filter(t=>t.dueDate&&t.dueDate<day)} day={day} open={open}/>
    <DueGroup name="今日到期" tasks={active.filter(t=>t.dueDate===day)} day={day} open={open}/>
    <DueGroup name="之后到期" tasks={active.filter(t=>t.dueDate>day)} day={day} open={open}/>
    <DueGroup name="未定期限" tasks={active.filter(t=>!t.dueDate)} day={day} open={open}/>
    <DueGroup name="已办结" tasks={rows.filter(t=>t.state==="done")} day={day} open={open}/>
  </>;
}

function TaskList({rows,open,feed,day,groupFor}:{rows:ClaimTask[];feed:ClaimSnapshot;open:(id:string)=>void;day:string;groupFor:(t:ClaimTask)=>keyof typeof groups|undefined}){
  const [folded,fold]=useState<string[]>([]);
  return <>
    <div className="pf-task pf-cols"><span>事项 / 关联范围</span><span>主办</span><span>状态</span><span>最近进展 / 下一步</span><span>期限 / 办结日</span></div>
    {Object.entries(groups).map(([group,title])=>{
      const tasks=rows.filter(t=>groupFor(t)===group),closed=folded.includes(group);
      if(!tasks.length)return null;
      return <section key={group}><button className="pf-group" aria-expanded={!closed} onClick={()=>fold(closed?folded.filter(g=>g!==group):[...folded,group])}>
        {closed?<ChevronRight size={16}/>:<ChevronDown size={16}/>}{title} <span>{tasks.length}</span>
        <small>已办结 {tasks.filter(t=>t.state==="done"&&!t.review&&t.doneDate).length} 项</small></button>
        {!closed&&tasks.map(t=><button key={t.id} data-pf-task={t.id} className="pf-task" onClick={()=>open(t.id)}>
          <span><b>{t.title}</b><small>{references(t,feed)}</small></span>
          <span>{t.assigneeName||"未分派"}{t.assigneeId===feed.actorId&&" · 我"}</span>
          {labels(t)}
          <span>{t.lastUpdate||t.note||"暂无进展记录"}{t.state!=="done"&&<small>下一步　{next(t)}</small>}</span>
          <span>{due(t,day)}</span><ChevronRight size={15}/>
        </button>)}
      </section>;
    })}
  </>;
}

function Filter({label,value,options,onChange}:{label:string;value:string;options:[string,string][];onChange:(s:string)=>void}){
  return <select aria-label={label} value={value} onChange={e=>onChange(e.target.value)} data-active={!!value}>
    <option value="">{label}</option>{options.map(([key,name])=><option key={key} value={key}>{name}</option>)}
  </select>;
}
const defaults={scope:"all",group:"",batch:"",product:"",person:"",state:"",query:""};
function initial(params:URLSearchParams){
  const scope=params.get("fpScope")||"all",group=params.get("fpGroup")||"";
  return {...defaults,scope:Object.hasOwn(scopes,scope)?scope:"all",group:Object.hasOwn(groups,group)?group:"",batch:params.get("fpBatch")||""};
}
function sourceMatches(phrase:string,values:(string|undefined)[]){
  return !phrase||values.some(v=>v?.toLocaleLowerCase().includes(phrase));
}
function productMatch(checked:string,p:string[]){
  return !checked||(checked==="none"?!p.length:p.some(name=>"name:"+name===checked));
}

export default function ProjectFollow({feed,catalog,request}:Props){
  const params=new URLSearchParams(window.location.search);
  const [view,setView]=useState(()=>views.find(([id])=>id===params.get("fpView"))?.[0]||"list");
  const [filters,setFilters]=useState(()=>initial(params));
  const [selection,setSelection]=useState(()=>params.get("fpTask")||"");
  const {scope,group,batch,person,product,state,query}=filters;
  if(feed.client)return null;
  const actor=feed.actorId,day=today(),term=query.trim().toLocaleLowerCase(),all=activity(feed);
  const href=(values:Record<string,string>)=>caseHref(feed.project,"followup",values);
  const filter=(values:Partial<typeof filters>)=>setFilters(s=>({...s,...values}));
  const selectionTask=feed.tasks.find(t=>t.id===selection);
  // Narrow by explicit associations only. Names are labels on the recorded work, not inferred from file names.
  const items=feed.progressScope?.unavailable?[]:(feed.progressScope?.items||[]).filter(i=>i.status!=="withdrawn");
  const byId=new Map(items.map(i=>[i.id,i]));
  const batches=[...new Set(items.map(i=>i.batch))].reverse();
  const bindings=new Map(feed.tasks.map(t=>[t.id,(t.scopeItemIds||[]).map(id=>byId.get(id)).filter((i):i is ScopeItem=>!!i)]));
  const groupFor=(t:ClaimTask)=>matchingGroup(t,bindings.get(t.id),group,batch);
  const people=Array.from(new Map(feed.tasks.map(t=>[t.assigneeId,t.assigneeName])).entries()).filter(([id])=>id);
  const names=[...new Set([...feed.tasks.flatMap(t=>t.products||[]),...(feed.workRecords||[]).map(w=>w.product),
    ...items.filter(i=>i.track==="product").map(i=>i.title)].filter(Boolean))].sort((a,b)=>a.localeCompare(b,"zh-CN"));
  const matching=feed.tasks.filter(t=>groupFor(t)&&(!person||person===t.assigneeId)&&productMatch(product,t.products||[])&&
    (!state||state===(t.displayState||t.state)||state==="open"&&t.state!=="done"||
      state==="late"&&t.state!=="done"&&!!t.dueDate&&t.dueDate<day));
  const relevant=(t:ClaimTask,s=scope)=>s==="all"||personalMatches(t,actor,s as "mine"|"review"|"done");
  const matchesPhrase=(t:ClaimTask)=>sourceMatches(term,[t.title,t.note,t.lastUpdate,t.nextStep,t.assigneeName,t.reviewerName,references(t,feed),
    ...(bindings.get(t.id)||[]).flatMap(i=>[i.code,i.title,i.batch]),
    ...(t.evidence||[]).map(r=>r.name)]);
  const base=matching.filter(matchesPhrase);
  const rows=base.filter(t=>relevant(t)).sort((a,b)=>Number(a.state==="done")-Number(b.state==="done")||
    (a.state==="done"?(b.doneDate||"").localeCompare(a.doneDate||""):(a.dueDate||"9999").localeCompare(b.dueDate||"9999"))||
    a.title.localeCompare(b.title,"zh-CN"));
  const allowed=new Map(matching.filter(t=>relevant(t)).map(t=>[t.id,t]));
  const timeline=view==="timeline"?all.filter(item=>{
    const independent=!item.ids.length;
    const linked=item.itemId?byId.get(item.itemId):undefined;
    if(item.itemId&&!linked)return false;
    const productName=linked?.track==="product"?linked.title:item.record?.product;
    if(independent&&(scope!=="all"||person||state||batch&&batch!==linked?.batch||
      group&&group!==(linked?scopeGroup(linked):item.event?groupOf(item.event):"other")||
      !productMatch(product,productName?[productName]:[])))return false;
    const tasks=item.ids.map(id=>allowed.get(id)).filter((t):t is ClaimTask=>!!t);
    return (independent||tasks.length>0)&&(tasks.some(matchesPhrase)||sourceMatches(term,[item.title,item.detail,item.actor,item.record?.product,
      ...((item.event?.evidence||item.record?.evidence)||[]).map(r=>r.name)]));
  }):[];
  const filtered=Object.keys(defaults).some(k=>filters[k as keyof typeof defaults]!==defaults[k as keyof typeof defaults]);
  const opened=(id:string)=>{setSelection(id);};
  const close=()=>{
    setSelection("");
    if(params.has("fpTask")){
      params.delete("fpTask");
      window.history.replaceState(window.history.state,"",window.location.pathname+"?"+params+window.location.hash);
    }
  };
  return <section className="pf" aria-label="项目跟进工作区">
    <div className="pf-bar">
      <div className="pf-tabs" role="group" aria-label="跟进视图">
        {views.map(([key,label,Icon])=><button key={key} aria-pressed={view===key} onClick={()=>setView(key)}>
          <Icon size={16}/>{label}</button>)}
      </div>
      {feed.canManage&&<div className="pf-actions">
        <a data-cp-create="task" className="soft-btn" href={href({create:"task"})}>新建待办</a>
        <a data-cp-create="event" className="main-btn" href={href({create:"event"})}><Plus size={16}/>登记进展</a>
      </div>}
    </div>
    <div className="pf-list">
      <div className="pf-controls">
        <div className="pf-tabs" role="group" aria-label="办理范围">
          {Object.entries(scopes).map(([k,v])=><button key={k} aria-pressed={scope===k} onClick={()=>filter({scope:k})}>
            {v}{view!=="timeline"&&<span>{base.filter(t=>relevant(t,k)).length}</span>}</button>)}
        </div>
        <label className="pf-search"><Search size={15}/><input type="search" aria-label="搜索事项" placeholder="搜索事项、产品、凭证" value={query} onChange={e=>filter({query:e.target.value})}/></label>
        <div className="pf-filters">
          <Filter label="全部专项" value={group} options={Object.entries(groups)} onChange={group=>filter({group})}/>
          <Filter label="全部批次" value={batch} options={batches.map(b=>[b,b])} onChange={batch=>filter({batch})}/>
          <Filter label="产品及期次" value={product} options={[["none","暂未归属"],...names.map((n):[string,string]=>["name:"+n,n])]} onChange={product=>filter({product})}/>
          <Filter label="全部主办" value={person} options={people} onChange={person=>filter({person})}/>
          <Filter label="全部状态" value={state} options={[["open","全部未结"],["late","已逾期"],...Object.entries(states)]} onChange={state=>filter({state})}/>
          {filtered&&<button className="text-link" onClick={()=>setFilters(defaults)}>清除筛选</button>}
          <small>{view==="timeline"?"共 "+timeline.length+" 条进展":"共 "+rows.length+" 项"}</small>
        </div>
      </div>
      {feed.workUnavailable&&<p className="pf-alert" role="alert">部分关联资料暂时无法核实，工作记录可能不完整。</p>}
      {feed.progressScope?.unavailable?<p className="pf-alert" role="alert">暂时无法核实专项和批次关联。</p>:
        batch&&!batches.includes(batch)&&<p className="pf-alert" role="alert">所选批次暂无可见核查对象，请切换批次或清除筛选。</p>}
      {selection&&!selectionTask&&<p className="pf-alert" role="alert">该事项已变更或不在当前可见范围。<button onClick={close}>关闭</button></p>}
      {view==="timeline"?timeline.length?<div className="pf-timeline">{timeline.map(item=>
        <article key={item.id}><HistoryItem item={item} project={feed.project}/>
          <div className="pf-actions">{item.ids.map(id=>{const t=allowed.get(id);return t?<button key={id} className="text-link" onClick={()=>opened(id)}>{t.title}<ChevronRight size={14}/></button>:null;})}</div>
        </article>)}</div>:<Blank filtered={filtered} text="暂无项目进展" detail="登记的进展、工作记录和办理历史将在此显示。"/>:
        !rows.length?<Blank filtered={filtered} text={scope==="all"?"暂无办理事项":"此范围暂无事项"} detail={feed.canManage?"可新建待办，也可以先登记已有进展。":"当前项目暂无可见事项。"}/>:
        view==="dates"?<DeadlineList day={day} rows={rows} open={opened}/>:<TaskList key={JSON.stringify(filters)} feed={feed} rows={rows} day={day} open={opened} groupFor={groupFor}/>}
      <nav className="pf-links" aria-label="其他跟进入口">
        <a href={href({tab:"events"})}>项目里程碑与进展记录</a><a href={href({tab:"dates"})}>项目日历</a>
        <a href={href({tab:"tasks",scope:"all"})}>待办记录</a>
      </nav>
    </div>
    {selectionTask&&<ItemDrawer key={selectionTask.id} task={selectionTask} feed={feed} catalog={catalog} request={request} items={bindings.get(selectionTask.id)||[]}
      events={all.filter(a=>a.ids.includes(selectionTask.id))} close={close}/>}
  </section>;
}
function Blank({filtered,text,detail}:{filtered:boolean;text:string;detail:string}){
  return <div className="pf-empty"><b>{filtered?"没有符合筛选条件的记录":text}</b><span>{filtered?"可调整条件或清除筛选后再查看。":detail}</span></div>;
}
