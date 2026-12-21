"use client";
import {useEffect,useMemo,useState} from "react";
import type {FormEvent} from "react";
import {caseHref} from "./asset-case-model";
import type {CaseRequest} from "./asset-case-model";
import type {DeskSnapshot,Product,ProjectField,Source} from "./asset-agent-model";
import type {FlowEdge} from "./asset-register";
import TraceChart from "./asset-parity-chart";
import Research from "./asset-parity-research";
import "./asset-project-evidence.css";

type Props={actor:string;project:string;request:CaseRequest;directory?:boolean};
type Result=DeskSnapshot & {actorId:string};
const productName=(p:Product)=>p.displayName||[p.name,p.term,p.code].filter(Boolean).join(" · ");
const status:Record<string,string>={candidate:"待核",confirmed:"已核",rejected:"已驳回",corrected:"已更正",deferred:"暂缓",conflict:"有冲突",recheck:"需复核",queued:"已排队",stale:"依据失效",complete:"已检索",empty:"未命中",paused:"已暂停",finished:"单次检索结束",off:"未授权",partial:"部分完成",retry:"待重试",running:"检索中"};
function Evidence({project,sources}:{project:string;sources:Source[]}){
  return <>{sources.map((s,i)=><div key={i} className="pe-source"><a target="_blank" rel="noopener noreferrer"
    href={caseHref(project,"project-files",{file:s.fileId,etag:s.etag,location:s.location})}>
    {s.name} · {s.location}</a><p>{s.quote}</p></div>)}</>;
}

export default function ProjectEvidence(props:Props){
  const {directory,actor,project,request}=props;
  const [open,setOpen]=useState(!!directory);
  return <details className="pe-panel" open={open} onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>{directory?"项目产品与财产线索":"材料关键信息与复核"}</summary>
    {open&&<Content key={actor+":"+project} {...props}/>}
  </details>;
}

function Content({actor,project,request,directory}:Props){
  const [data,setData]=useState<Result>(),[error,fail]=useState(""),[busy,wait]=useState(false);
  const [epoch,refresh]=useState(0),[selected,choose]=useState(()=>directory?new URLSearchParams(window.location.search).get("caseProductId")||"":""),
    [category,show]=useState("");
  const [query,search]=useState(""),[filter,limit]=useState(""),[count,more]=useState(12);
  const [watch,research]=useState(""),[ids,check]=useState<string[]>([]),[edge,pick]=useState("");
  useEffect(()=>{
    const abort=new AbortController();
    const args=new URLSearchParams({projectId:project,expectedActorId:actor,view:"desk"});
    setData(undefined);
    fail("");
    request<Result>("asset-agent?"+args,undefined,abort.signal).then(d=>{
      if(d.actorId!==actor||!Array.isArray(d.products)||!Array.isArray(d.facts))throw Error("请重新加载项目资料");
      if(!abort.signal.aborted){
        setData(d);
        choose(id=>d.products.some(p=>p.id===id&&p.reviewStatus!=="rejected")?id:"");
        if(directory&&epoch===0&&new URLSearchParams(window.location.search).get("focus")==="fields"){
          requestAnimationFrame(()=>document.getElementById("wb-evidence-fields")?.scrollIntoView({block:"start"}));
        }
      }
    }).catch(e=>{if(!abort.signal.aborted)fail(e.message);});
    return ()=>abort.abort();
  },[actor,project,request,epoch,directory]);
  function reloadSources(){
    window.dispatchEvent(new CustomEvent("wb:evidence-update",{detail:{projectId:project,actorId:actor}}));
    check([]);refresh(n=>n+1);
  }
  async function save(payload:object){
    if(busy)return;
    wait(true);fail("");
    try{
      await request("asset-agent",{projectId:project,expectedActorId:actor,requestId:crypto.randomUUID(),...payload});
      reloadSources();
    }catch(e){fail(e instanceof Error?e.message:"保存失败，请刷新资料");}
    finally{wait(false);}
  }
  const products=(data?.products||[]).filter(p=>p.reviewStatus!=="rejected"), fields=data?.fields||[];
  const names=new Map((data?.products||[]).map(p=>[p.id,productName(p)]));
  const relations=useMemo(()=>{
    const byEdge=new Map<string,FlowEdge>(),refs=new Map<string,Source[]>();
    const titles=new Map(data?.products?.filter(p=>p.reviewStatus!=="rejected").map(p=>[p.id,productName(p)]));
    for(const f of data?.facts||[]){
      if(f.kind!=="relation"||!titles.has(f.productId)||!f.productId||!f.target||f.status!=="confirmed"||(selected&&f.productId!==selected))continue;
      const target=f.label+" · "+f.target,id=JSON.stringify([f.productId,f.targetKey||f.id]);
      byEdge.set(id,{id,amount:1n,movements:[],from:{id:f.productId,label:titles.get(f.productId)||f.subject,depth:0},to:{id:"to-"+(f.targetKey||f.id),label:target,depth:1}});
      refs.set(id,[...(refs.get(id)||[]),...f.sources,...(f.attributionSources||[])]);
    }
    return {edges:[...byEdge.values()],refs};
  },[data,selected]);
  const filtered=fields.filter(f=>(!category||f.category===category)&&(!selected||f.productId===selected)
    &&(!filter||(filter==="conflict"?f.conflict:f.status===filter))
    &&[names.get(f.productId),f.category,f.label,f.value,...f.sources.map(s=>s.name)].join(" ").includes(query.trim()));
  function decide(e:FormEvent<HTMLFormElement>,f:ProjectField){
    e.preventDefault();
    const form=new FormData(e.currentTarget);
    void save({action:"review-field",fieldId:f.id,revision:f.revision,decision:form.get("decision"),value:form.get("value"),reason:form.get("reason")});
  }
  const current=relations.edges.find(e=>e.id===edge)||relations.edges[0];
  return <div className="pe-body">
    {error&&<p role="alert">{error} <button onClick={()=>refresh(n=>n+1)}>重新加载</button></p>}
    {!data?!error&&<p role="status">正在核对材料版本…</p>:<>
      <div className="pe-row"><b>{products.length} 个产品及期次线索</b><span>{fields.length} 条信息</span>
        <span>{fields.filter(f=>f.conflict).length} 条金额待比对</span><span>{data.unassigned||0} 条记录待归属</span>
        <button disabled={busy} onClick={reloadSources}>刷新</button></div>
      {directory&&<>
        <nav className="pe-row" aria-label="调查视图">
          <a href={caseHref(project,"investigation",{caseDesk:"work",assetTab:"network",graphFocus:selected})}>跨产品关系图</a>
          <a href={caseHref(project,"investigation",{tab:"flow",verifiedScope:selected||"project",caseProduct:"all"})}>已核资金桑基图与明细</a>
          <a href={caseHref(project,"investigation",{caseDesk:"work",assetTab:"distribution"})}>区域与投向分布</a>
          <button disabled={busy} onClick={()=>{show("材料缺口");search("");limit("");more(12);}}>查看补证缺口</button>
        </nav>
        <p className="pe-note">按当前有权查看的资料汇总。公开检索支持巨潮资讯公告，工商、司法执行、查封抵押和拍卖接口尚未接入。</p>
        <div className="pe-list">{products.map(p=>{
          const w=data.publicResearch?.[p.id],facts=data.facts.filter(f=>f.productId===p.id);
          const subjects=[...new Set(facts.filter(f=>f.kind==="relation"&&f.status!=="rejected").map(f=>f.label+" · "+f.target))];
          return <div key={p.id} className="pe-product">
            {data.canManageResearch&&!p.ambiguous&&p.sources.length>0&&<input type="checkbox" aria-label={"授权候选 "+productName(p)} checked={ids.includes(p.id)}
              onChange={e=>check(e.target.checked?[...ids,p.id]:ids.filter(id=>id!==p.id))}/>}
            <button className="pe-name" aria-pressed={selected===p.id} onClick={()=>choose(selected===p.id?"":p.id)}>{productName(p)}</button>
            <span>{status[p.reviewStatus||"candidate"]} · {new Set(p.sources.map(s=>s.fileId)).size} 份依据 · {facts.filter(f=>f.status==="candidate").length} 项待核 · {facts.filter(f=>f.kind==="gap"&&f.status!=="rejected").length} 项缺口</span>
            <button disabled={p.ambiguous} onClick={()=>research(p.id)}>{p.ambiguous?"期次待核":(w?status[w.state]||"待核":"未授权")+" · 查看调查"}</button>
            {subjects.length>0&&<small>材料提及　{subjects.join("　")}</small>}
          </div>;
        })}</div>
        {data.canEdit&&products.length>1&&<details><summary>核对同一产品的别名</summary>
          <p>仅合并有依据的同一产品。不同期次不得合并。变更后需重新确认相关外查授权。</p>
          <form className="pe-row" onSubmit={e=>{
            e.preventDefault();const form=new FormData(e.currentTarget);
            const main=products.find(p=>p.id===form.get("main")),alias=products.find(p=>p.id===form.get("alias"));
            if(main&&alias)void save({action:"merge-alias",productId:main.id,aliasId:alias.id,expected:main.identityVersion,other:alias.identityVersion,reason:form.get("reason")});
          }}>
            {["main","alias"].map((s,i)=><select required key={s} name={s} aria-label={i?"归入的别名":"保留的产品"}><option value="">{i?"归入的别名":"保留的产品"}</option>
              {products.map(p=><option value={p.id} disabled={p.ambiguous} key={p.id}>{productName(p)}</option>)}</select>)}
            <input required name="reason" aria-label="合并依据" placeholder="合并依据"/><button disabled={busy}>确认合并</button>
          </form>
        </details>}
        {products.flatMap(p=>p.aliases?.map(a=><form className="pe-row" key={a.id} onSubmit={e=>{
          e.preventDefault();void save({action:"split-alias",productId:p.id,aliasId:a.id,expected:p.identityVersion,reason:new FormData(e.currentTarget).get("reason")});
        }}><span>{productName(p)} · 别名 {a.name}　{a.reason}</span>
          {data.canEdit&&<><input name="reason" required placeholder="拆分依据" aria-label="拆分依据"/><button disabled={busy}>撤销合并</button></>}</form>)||[])}
        {watch&&<Research actor={actor} project={project} request={request} initial={watch} close={()=>{research("");check([]);refresh(n=>n+1);}}/>}
        {ids.length>0&&<form className="pe-confirm" onSubmit={e=>{
          e.preventDefault();const form=new FormData(e.currentTarget);
          void save({action:"batch-public",provider:"cninfo",days:Number(form.get("days")),mode:form.get("mode"),
            items:products.filter(p=>ids.includes(p.id)).map(p=>({productId:p.id,query:p.name,basis:p.basis,file:p.sources[0].fileId,etag:p.sources[0].etag,revision:data.publicResearch?.[p.id]?.revision||0}))});
        }}>
          <b>向巨潮资讯查询以下公开名称</b>
          {products.filter(p=>ids.includes(p.id)).map(p=><p key={p.id}>{p.name}　依据为 {p.sources[0].name} · {p.sources[0].location}</p>)}
          <div className="pe-row"><select name="mode" aria-label="查询方式"><option value="once">只查一次</option><option value="continuous">持续跟踪</option></select>
            <label>有效天数 <input name="days" type="number" min="1" max="365" defaultValue={30} required/></label>
            <button disabled={busy}>确认授权 {ids.length} 项</button></div>
        </form>}
        <details><summary>产品与主体关系 · 已核 {relations.edges.length} 条</summary>
          {current?<><TraceChart edges={relations.edges} selected={current.id} pick={pick} cash={false}/>
            <label>按关系条数展示　<select value={current.id} onChange={e=>pick(e.target.value)}>{relations.edges.map(x=><option key={x.id} value={x.id}>{x.from.label} → {x.to.label}</option>)}</select></label>
            <Evidence project={project} sources={relations.refs.get(current.id)||[]}/></>:<p>尚无已核关系。请先核对下方的主体和财产线索。</p>}
        </details>
        {data.facts.filter(f=>f.kind==="relation"&&f.status!=="confirmed"&&(!selected||f.productId===selected)).map(f=>
          <details key={f.id}><summary>{names.get(f.productId)||"未归属"} · {f.label} · {f.target}　{status[f.status]}</summary>
            <Evidence project={project} sources={[...f.sources,...(f.attributionSources||[])]}/>
            {data.canEdit&&f.productId&&<button disabled={busy} onClick={()=>void save({action:"review",productId:f.productId,factId:f.id,expectedStatus:f.status,decision:"confirmed"})}>核对后确认关系</button>}
          </details>)}
      </>}
      <div className="pe-row" id={directory?"wb-evidence-fields":undefined}><select aria-label="资料所属产品" value={selected} onChange={e=>choose(e.target.value)}><option value="">全部产品及未归属材料</option>
        {products.map(p=><option key={p.id} value={p.id}>{productName(p)}</option>)}</select>
        <select aria-label="信息类型" value={category} onChange={e=>show(e.target.value)}><option value="">全部信息</option>
          {[...new Set(fields.map(f=>f.category))].map(c=><option key={c}>{c}</option>)}</select>
        <select aria-label="核对状态" value={filter} onChange={e=>limit(e.target.value)}><option value="">全部状态</option>
          {["candidate","conflict","confirmed","corrected","deferred","recheck","rejected"].map(v=><option value={v} key={v}>{status[v]}</option>)}</select>
        <input type="search" value={query} onChange={e=>search(e.target.value)} placeholder="查字段、来源、金额" aria-label="查找项目信息"/></div>
      {filtered.slice(0,count).map(f=><details key={f.id}>
        <summary>{f.label}　{f.value} {f.unit}　<small>{names.get(f.productId)||"项目材料"} · {status[f.status]}{f.conflict?" · 金额有差异":""} · {f.sources.length} 处依据</small></summary>
        <Evidence project={project} sources={f.sources}/>
        {f.history.map((h,i)=><p key={i}>{h.at} · {h.actor} · {status[h.status]} {h.value} · {h.reason}</p>)}
        {f.businessId&&f.category==="材料缺口"&&f.status!=="rejected"&&(
          data.gapTasks?.[f.businessId]?<div className="pe-row">
            <a href={caseHref(project,"followup",{task:data.gapTasks[f.businessId]})}>查阅补证任务</a>
            <span>{data.assignees.find(x=>x.id===data.linkedTasks?.[f.businessId]?.assigneeId)?.name}　{data.linkedTasks?.[f.businessId]?.dueDate}</span>
          </div>:data.canEdit&&<form className="pe-row" onSubmit={e=>{
            e.preventDefault();const form=new FormData(e.currentTarget);
            void save({action:"task",factId:f.businessId,productId:f.productId,assigneeId:form.get("assigneeId"),dueDate:form.get("dueDate"),title:form.get("title")});
          }}>
            <input name="title" required maxLength={200} aria-label="补证要求" placeholder="填写补证要求"/>
            <select name="assigneeId" required defaultValue="" aria-label="补证律师"><option value="" disabled>经办人</option>
              {data.assignees.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select>
            <label>补证期限 <input name="dueDate" type="date" required/></label>
            <button disabled={busy}>派发补证任务</button>
          </form>)}
        {f.businessId?<a href={caseHref(project,"investigation",{caseDesk:"work",factId:f.businessId,productId:f.productId})}>打开业务记录核对</a>:
          data.canEdit&&<form className="pe-row" onSubmit={e=>decide(e,f)}>
            <select name="decision" aria-label="处理意见"><option value="confirmed">确认</option><option value="corrected">更正</option><option value="deferred">暂缓</option><option value="rejected">驳回</option><option value="reset">撤销决定</option></select>
            <input name="value" aria-label="更正值" defaultValue={f.value}/><input name="reason" aria-label="核对依据" placeholder="核对依据" required maxLength={500}/>
            <button disabled={busy}>保存核对结果</button></form>}
      </details>)}
      {filtered.length>count&&<button onClick={()=>more(count+24)}>查看更多（剩余 {filtered.length-count} 条）</button>}
      {!filtered.length&&<p className="pe-note">当前条件下没有可见的材料信息。</p>}
    </>}
  </div>;
}
