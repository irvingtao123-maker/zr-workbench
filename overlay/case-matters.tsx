"use client";
import {useEffect,useState} from "react";
import {caseHref,sourceHref,type CaseCatalog,type CaseRequest} from "./asset-case-model";
import {cents,delta,groupLines,ledgerLines,matterOf,matters,money,resolveLine,sum} from "./case-ledger";
import type {ClaimSnapshot,ProgressEvent} from "./workboard-claim-progress";
import "./case-matters.css";

export type RecordRow={id:string;projectId:string;type:string;title:string;date:string;status:string;amount:string;clientVisible:boolean;legalDetails?:Record<string,string>;assignee?:string;dueDate?:string;version?:number};
type Details=Record<string,string>;
type Scope={project:string;args:URLSearchParams;catalog:CaseCatalog;rows:RecordRow[];client:boolean;actor:string;request:CaseRequest;canAdvise:boolean;compose:(d:Details)=>void;view:string};
const entryHref=(project:string,r:RecordRow)=>caseHref(project,r.type,{caseDesk:"work",entry:r.id});
const eventHref=(project:string,id:string)=>caseHref(project,"followup",{event:id,tab:"events"});
const taskHref=(project:string,id:string)=>caseHref(project,"followup",{task:id,tab:"tasks"});
const label=(v?:string)=>money(cents(v));
const selectRef=(args:URLSearchParams)=>({caseDoc:args.get("doc")||"",caseEtag:args.get("version")||"",caseLine:args.get("line")||""});
function Sources({project,e}:{project:string;e:ProgressEvent}){
  return <div className="cd-links">{e.evidence?.map(f=><a key={[f.fileId,f.etag,f.location].join("/")} href={caseHref(project,"project-files",{file:f.fileId,etag:f.etag,location:f.location||""})}>{f.name||"查看依据"}{f.stale&&" · 旧版"}</a>)}</div>;
}
function Filing({project,feed,client,view,rows}:Scope&{feed:ClaimSnapshot}){
  const filings=feed.events.filter(e=>e.stepId==="filing-proof"&&e.milestone==="claim-filing");
  const recent=feed.events.find(e=>matterOf(e)==="filing");
  const next=feed.tasks.find(t=>t.state!=="done"&&matterOf(t)==="filing"&&!(filings.length&&t.stepId==="filing-request"));
  const results=[["管理人审查","feedback-table","待取得审查意见"],["法院确认","feedback-result","待取得确认文书"],["实际受偿","review-payment","待核分配凭证"]];
  const confirmed=rows.filter(r=>r.type==="claim"&&r.legalDetails?.confirmedAmount);
  return <section className="cd-card cm-filing">
    <header><h2>{view==="claim"?"申报办理":"递交与审查"}</h2>{feed.canManage&&!client&&<a className="pw-button" href={caseHref(project,"followup",{create:"event",phase:"s3",stage:"filing",milestone:"claim-filing",step:"filing-proof"})}>登记递交凭证</a>}</header>
    {view==="claim"&&<div className="cm-brief"><div><small>最近办理</small>{recent?<a href={eventHref(project,recent.id)}>{recent.date}　{recent.title}</a>:"暂无可见进展"}</div>
      <div><small>{client?"需我配合":"下一步"}</small>{next?<a href={taskHref(project,next.id)}>{next.title}　{next.dueDate}</a>:"暂无待办理事项"}</div></div>}
    <div className="cm-results"><div><small>正式提交金额</small>{filings.length?<a href={eventHref(project,filings[0].id)}>{filings[0].filedAmount?label(filings[0].filedAmount)+" 元":"金额待核"} · {filings[0].date}</a>:client?"尚无共享记录":"待核对提交版本"}</div>
      {results.map(([caption,key,fallback])=>{const e=feed.events.find(r=>r.stepId===key);return <div key={key}><small>{caption}</small>{e?<a href={eventHref(project,e.id)}>{e.title} · {e.date}</a>:client?"尚无共享记录":fallback}
        {key==="feedback-table"&&!!confirmed.length&&<a href={caseHref(project,"claim",{caseDesk:"work"})}>已登记确认额 {confirmed.length} 项</a>}</div>;})}</div>
    {!!filings.length&&<details><summary>递交记录与版本（{filings.length}）</summary><ol className="cd-feed">{filings.map(e=><li key={e.id}><time>{e.date}</time><div><a href={eventHref(project,e.id)}>{e.title}</a>　{label(e.filedAmount)} 元<Sources project={project} e={e}/></div></li>)}</ol></details>}
  </section>;
}
function ByLine({catalog,project,args,client,canAdvise,view}:Scope){
  const privateClaim=client?undefined:catalog.facts?.claim;
  const claim=client?catalog.sharedClaim:privateClaim;
  const doc=catalog.docs.find(d=>d.id===claim?.doc);
  const [term,search]=useState(""),[diff,filter]=useState(false);
  const [selected,select]=useState<number|undefined>(()=>{
    if(!claim)return;
    if(!args.has("line"))return claim.items[0]?.sequence;
    return resolveLine(claim.items,selectRef(args),doc?.id,doc?.etag)?.sequence;
  });
  if(!claim||(!doc&&!catalog.sharedClaim?.readingCopy))return null;
  const lines=ledgerLines(claim.items),groups=groupLines(lines,term,diff);
  const visible=groups.flatMap(([,rows])=>rows);
  const row=visible.find(r=>r.item.sequence===selected)??(term||diff?visible[0]:undefined);
  const differences=lines.filter(r=>r.difference).length;
  const seq=String(row?.item.sequence);
  const source=(table:number)=>caseHref(project,"project-files",{...(doc?{file:doc.id,etag:doc.etag}:{readingCopy:catalog.sharedClaim?.readingCopy||""}),
    caseTable:String(table),caseSequence:seq,caseOrigin:view,location:"申报金额说明书 · 表 "+table+" 序号 "+seq});
  const go=(n:number)=>{
    select(n);
    if(doc&&!client){const url=new URL(location.href);url.searchParams.set("line",String(n));url.searchParams.set("doc",doc.id);url.searchParams.set("version",doc.etag);history.replaceState(history.state,"",url);}
  };
  return <section className="cd-card cm-ledger">
    <header><h2>{client?"共享的申报明细":"按产品核账"}</h2><a className="cd-link" href={doc?sourceHref(project,doc):caseHref(project,"project-files",{readingCopy:catalog.sharedClaim?.readingCopy||""})}>{doc?"查看申报金额说明书":"查看已共享的脱敏副本"}</a></header>
    <p className="cm-amount">{client?"共享的申报总额":"说明书列示的申报总额"}　<strong>{label(claim.amount)} 元</strong>{privateClaim?.reconciled===false&&<small>　正文与表内合计不符，待核对</small>}</p>
    {privateClaim&&<details className="cm-totals"><summary>核对总额{privateClaim.reconciled===false?"差异":""} · 正文与两张表</summary>
      <div className="cd-scroll"><table><thead><tr><th>原文位置</th><th>金额（元）</th><th>与正文相比</th></tr></thead>
      <tbody>{[["正文",privateClaim.amount],["第 1 表 · 申报小计",privateClaim.tableTotal],["第 2 表 · 分项合计",privateClaim.componentTotal]].map(([name,v],i)=><tr key={name}><td>{name}</td><td>{label(v)}</td><td>{i?delta(cents(v),cents(privateClaim.amount)):"基准"}</td></tr>)}</tbody></table></div></details>}
    <div className="cm-tools"><input type="search" className="cd-search" placeholder="查产品或原表笔次" aria-label="查产品或原表笔次" value={term} onChange={e=>search(e.target.value)}/>
      {!client&&<button type="button" className="pw-button" aria-pressed={diff} disabled={!differences} onClick={()=>filter(!diff)}>逐笔差异（{differences}）</button>}
      <small>{groups.length} 个产品及期类 · {visible.length} 笔</small></div>
    <div className={client?"":"cm-panes"}><div className="cm-lines">{!groups.length&&<p className="cd-note">没有匹配的可见笔次。</p>}{groups.map(([name,items])=>
      <details key={name} open={!!term||diff||row?.product===name}><summary>{name} <small>{items.length} 笔</small><b>{money(sum(items.map(r=>r.subtotal)))}</b></summary>
        {items.map(r=><button key={r.item.sequence} type="button" aria-pressed={!client&&r===row} disabled={client} onClick={()=>go(r.item.sequence)}>
          <span>第 {r.item.sequence} 笔 {r.item.name.startsWith("（受让）")?"· 受让":""} {!client&&!!r.difference&&<em>有差异</em>}</span><span>{money(r.subtotal)}</span></button>)}</details>)}</div>
      {!client&&doc&&<aside aria-label="笔次核对">{row?<><h3>原表第 {seq} 笔</h3><p>{row.item.name}</p>
        <dl>{[["申报小计",money(row.subtotal)],["分项合计",money(row.components)],["本金",label(row.item.principal)],["利息",label(row.item.interest)],["其他费用",label(row.item.costs)]].map(([k,v],i)=><div key={k}><dt>{i<2?<a href={source(i+1)}>第 {i+1} 表 · {k}</a>:k}</dt><dd>{v}</dd></div>)}</dl>
        <p className={row.difference?"cd-alert":"cd-note"}>{row.difference===null?"分项待核":!row.difference?"两表金额一致":"第 1 表比第 2 表"+delta(row.subtotal,row.components)}</p>
        {canAdvise&&<a href={caseHref(project,"opinion",{line:seq,doc:doc.id,version:doc.etag})}>本笔法律意见与复核</a>}
        {catalog.products.some(p=>p.name===row.product)&&<a href={caseHref(project,"investigation",{caseProduct:row.product})}>查看该产品投向</a>}</>:<p>未选中有效的说明书笔次，请重新选择。</p>}</aside>}
    </div></section>;
}

function Actions({project,args,feed,canAdvise,client}:Scope&{feed:ClaimSnapshot}){
  const focus=args.get("matter");
  const events=feed.events.filter(matterOf),tasks=feed.tasks.filter(t=>t.state!=="done"&&matterOf(t));
  const visible=new Set([...events,...tasks].map(matterOf));
  const used=new Set([...events,...tasks].map(t=>t.stepId));
  const choices=[["claim-meeting","meeting-vote","会议表决","核对表决事项、参会权限和客户意见。"],["claim-feedback","feedback-objection","债权表异议","取得审查材料后核实具体异议及授权。"],["property-evidence","property-question","处置价格疑问","核实标的、价格披露和出具意见的依据。"]].filter(([,key])=>!used.has(key));
  return <section className="cd-card cm-actions"><header><h2>{client?"已共享的办理事项":"法律行动与跟进"}</h2>{focus&&<a href={caseHref(project,"action")}>返回全部法律行动</a>}</header>
    {!visible.size&&<p className="cd-note">暂无可见的办理记录。</p>}
    {[...visible].map(key=>{
      if(!key||focus&&key!==focus)return null;
      const list=events.filter(e=>matterOf(e)===key),pending=tasks.filter(t=>matterOf(t)===key);
      const first=list[0]||pending[0];
      return <article key={key}><header><h3><a href={caseHref(project,"action",{matter:key})}>{matters[key]}</a></h3><small>{list.length} 条进展 · {pending.length} 项待办</small></header>
        <ul className="cd-feed">{(focus?list:list.slice(0,1)).map(e=><li key={e.id}><time>{e.date}</time><div>
          <a href={eventHref(project,e.id)}>{e.title}</a><small>{[e.kind,e.actorName,e.source].filter(Boolean).join(" · ")}</small>
          <p>{e.note}</p><Sources project={project} e={e}/>
          {canAdvise&&e.revision&&!client&&<a href={caseHref(project,"opinion",{matter:e.id})}>事项意见</a>}
        </div></li>)}</ul>
        {pending.map(t=><p key={t.id}><a href={taskHref(project,t.id)}>{t.title}</a>　<small>{t.assigneeName}　{t.dueDate}</small></p>)}
        {focus&&first&&feed.canManage&&<a href={caseHref(project,"followup",{create:"event",phase:first.phase||"",milestone:first.milestone||"",stage:first.stage||"",step:key==="objection"?"feedback-objection":""})}>登记办理进展</a>}
      </article>;
    })}
    {!client&&!!choices.length&&<details><summary>有条件办理的行动</summary>{choices.map(([node,step,title,cue])=><p key={step}><a href={caseHref(project,"followup",{phase:"s3",milestone:node,step})}>{title}</a>　{cue}</p>)}</details>}
  </section>;
}

function Opinions({project,catalog,feed,args,rows,compose,canAdvise}:Scope&{feed:ClaimSnapshot}){
  const claim=catalog.facts.claim,doc=catalog.docs.find(d=>d.id===claim?.doc);
  const ref=selectRef(args),id=args.get("matter");
  const selected=resolveLine(claim?.items||[],ref,doc?.id,doc?.etag);
  const event=feed.events.find(e=>e.id===id&&e.revision);
  const specific=!!(id||args.has("line")||args.has("doc"));
  const link=caseHref(project,"opinion");
  if(specific&&(!event&&!selected||id&&args.has("line")))return <p className="cd-alert" role="alert">关联事项或说明书版本已变化。<a href={link}>返回全部意见</a></p>;
  const subject=event?event.title:selected?"第 "+selected.sequence+" 笔 · "+selected.name:"";
  const match=rows.filter(r=>r.type==="opinion"&&(!specific||(event?r.legalDetails?.caseEvent===event.id:
    r.legalDetails?.caseDoc===ref.caseDoc&&r.legalDetails?.caseEtag===ref.caseEtag&&r.legalDetails?.caseLine===ref.caseLine)));
  return <section className="cd-card cm-actions"><header><h2>{specific?"事项法律意见":"已登记意见"}</h2>
    {specific?<a href={link}>返回全部意见</a>:<div className="cd-links"><a href={caseHref(project,"claim")}>选择申报笔次</a><a href={caseHref(project,"action")}>选择办理事项</a></div>}</header>
    {specific&&<div className="cm-tools"><a href={event?eventHref(project,event.id):caseHref(project,"claim",{line:ref.caseLine,doc:ref.caseDoc,version:ref.caseEtag})}>{subject}</a>
      {canAdvise&&feed.canManage&&<button className="pw-button main" onClick={()=>compose({subject,caseEvidence:JSON.stringify((event?event.evidence.filter(f=>catalog.docs.some(d=>d.id===f.fileId&&d.etag===f.etag)).map(f=>({id:f.fileId,etag:f.etag})):[{id:ref.caseDoc,etag:ref.caseEtag}]).slice(0,15)),...(event?{caseEvent:event.id}:ref)})}>写法律意见</button>}</div>}
    {!match.length&&<p className="cd-note">尚未登记法律意见。</p>}
    {match.map(r=>{const d=r.legalDetails||{},reviews=rows.filter(v=>v.type==="review"&&v.legalDetails?.opinionId===r.id);
      return <article key={r.id}><header><h3><a href={entryHref(project,r)}>{r.title}</a></h3><small>第 {r.version} 版 · {r.date}</small></header>
      <p>{d.assessment}</p>{d.openQuestions&&<p>待补依据　{d.openQuestions}</p>}
      {d.sharedOpinion&&<small>已向项目委托人共享摘要</small>}
      <div className="cd-links">{readRefs(d.caseEvidence).map(f=>{
        const file=catalog.docs.find(x=>x.id===f.id&&x.etag===f.etag);
        return file?<a key={f.id} href={sourceHref(project,file)}>{file.filename}</a>:<small key={f.id}>引用版本已变化</small>;
      })}</div><div className="cd-links">
        {d.caseEvent&&<a href={eventHref(project,d.caseEvent)}>原办理事项</a>}
        {d.caseLine&&<a href={caseHref(project,"claim",{line:d.caseLine,doc:d.caseDoc,version:d.caseEtag})}>回到原表第 {d.caseLine} 笔</a>}
        {reviews.map(v=><a key={v.id} href={entryHref(project,v)}>第 {v.legalDetails?.submittedVersion} 版 · {v.status}</a>)}
        <a href={entryHref(project,r)}>查看意见与送审记录</a></div></article>;
    })}</section>;
}
function Decisions({project,rows,feed,actor}:Scope&{feed:ClaimSnapshot}){
  const [tab,setTab]=useState("mine");
  const reviews=rows.filter(r=>r.type==="review"&&(tab==="done"?r.status!=="待审查":r.status==="待审查"&&(tab==="team"||r.legalDetails?.reviewerId===actor)));
  const tasks=feed.tasks.filter(t=>tab==="done"?t.state==="done"&&!!t.reviewerId:t.state==="submitted"&&(tab==="team"||t.canReview));
  return <section className="cd-card cm-actions"><header><h2>律师团队内部复核</h2></header><div className="cm-tools">
    {[["mine","待我复核"],["team","团队在办"],["done","已办结"]].map(([id,name])=><button className="pw-button" key={id} aria-pressed={id===tab} onClick={()=>setTab(id)}>{name}</button>)}</div>
    {!(reviews.length+tasks.length)&&<p className="cd-note">当前没有对应的复核记录。</p>}
    {reviews.map(r=><article key={r.id}><h3><a href={entryHref(project,r)}>{r.title}</a></h3><small>{[r.assignee,r.dueDate,r.status,r.legalDetails?.submittedVersion&&"送审第 "+r.legalDetails.submittedVersion+" 版"].filter(Boolean).join(" · ")}</small>
      <p>{r.legalDetails?.decision||r.legalDetails?.reviewNote}</p></article>)}
    {tasks.map(t=><p key={t.id}><a href={taskHref(project,t.id)}>{t.title}</a>　{t.assigneeName}　{t.dueDate}</p>)}</section>;
}
export default function CaseMatters(props:Scope){
  const {request,project,actor,view,client}=props;
  const [feed,setFeed]=useState<ClaimSnapshot>(),[fail,setFail]=useState(""),[retry,bump]=useState(0);
  useEffect(()=>{
    const c=new AbortController();
    request<ClaimSnapshot>("claim-progress?"+new URLSearchParams({projectId:project,expectedActorId:actor}),undefined,c.signal).then(s=>{
      if(c.signal.aborted)return;
      if(s.actorId!==actor||s.project!==project)throw Error("项目或账号发生变化，请重新加载。");
      setFeed(s);
    }).catch(e=>{if(!c.signal.aborted)setFail(e.message||"读取进展失败");});
    return ()=>c.abort();
  },[request,project,actor,retry]);
  return <>{fail?<p role="alert" className="cd-alert">{fail}<button className="pw-button" onClick={()=>{setFail("");bump(n=>n+1)}}>重试</button></p>:!feed?<p role="status">正在读取项目进展…</p>:
    view==="action"?<Actions {...props} feed={feed}/>:view==="opinion"&&!client?<Opinions {...props} feed={feed}/>:view==="review"&&!client?<Decisions {...props} feed={feed}/>:<Filing {...props} feed={feed}/>}
    {(view==="claim"||view==="projects")&&<ByLine {...props}/>}</>;
}

export function SubmitCaseReview({request,project,actor,submit,busy}:{request:CaseRequest;project:string;actor:string;submit:(assignment?:Details)=>void;busy:boolean}){
  const [people,setPeople]=useState<ClaimSnapshot["people"]>([]),[error,setError]=useState(""),[open,setOpen]=useState(false);
  useEffect(()=>{
    if(!open)return;
    const c=new AbortController();
    request<ClaimSnapshot>("claim-progress?"+new URLSearchParams({projectId:project,expectedActorId:actor}),undefined,c.signal)
      .then(s=>{if(!c.signal.aborted&&s.actorId===actor)setPeople(s.people.filter(p=>p.canReview&&["admin","lawyer"].includes(p.role)))})
      .catch(()=>{if(!c.signal.aborted)setError("暂时无法读取复核人。")});
    return ()=>c.abort();
  },[open,project,actor,request]);
  return !open?<button className="pw-button" onClick={()=>setOpen(true)}>指定复核人</button>:
    <form className="pw-form pw-wide" onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);const member=people.find(p=>p.id===f.get("reviewer"));
      if(member)submit({reviewerId:member.id,assignee:member.name,dueDate:String(f.get("dueDate")||""),reviewNote:String(f.get("note")||"")});}}>
      <label className="pw-field">复核人<select name="reviewer" required defaultValue=""><option value="" disabled>请选择</option>{people.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label className="pw-field">复核期限<input name="dueDate" type="date"/></label>
      <label className="pw-field pw-wide">复核要求<textarea required name="note" maxLength={1500}/></label>{error&&<p role="alert">{error}</p>}
      <button className="pw-button main" disabled={busy||!people.length}>提交指定复核</button><button type="button" className="pw-button" onClick={()=>setOpen(false)}>取消</button></form>;
}

function readRefs(raw?:string):{id:string;etag:string}[]{
  try{const refs=JSON.parse(raw||"[]");return Array.isArray(refs)?refs.filter(r=>r&&typeof r.id==="string"&&typeof r.etag==="string"):[];}catch{return [];}
}
export function OpinionEvidence({project,actor,request,fields,change}:{project:string;actor:string;request:CaseRequest;fields:Details;change:(d:Details)=>void}){
  const [term,setTerm]=useState(""),[docs,setDocs]=useState<CaseCatalog["docs"]>(),[error,setError]=useState("");
  const refs=readRefs(fields.caseEvidence);
  useEffect(()=>{
    const c=new AbortController();
    request<CaseCatalog>("case-catalog?"+new URLSearchParams({projectId:project,expectedActorId:actor}),undefined,c.signal)
      .then(s=>{if(!c.signal.aborted&&s.actorId===actor)setDocs(s.docs);})
      .catch(()=>{if(!c.signal.aborted)setError("无法读取可用原件");});
    return ()=>c.abort();
  },[project,actor,request]);
  const set=(next:typeof refs)=>change({...fields,caseEvidence:JSON.stringify(next)});
  const shared=fields.sharedOpinion!==undefined;
  return <div className="pw-wide cm-evidence"><h3>引用原件（{refs.length} / 15）</h3>
    {refs.map(r=><p key={r.id}>{docs?.find(f=>f.id===r.id&&f.etag===r.etag)?.filename||(docs?"原件已换版或不可访问":"正在读取…")}　<button type="button" className="pw-link" onClick={()=>set(refs.filter(f=>f!==r))}>移除引用</button></p>)}
    <label className="pw-field">查找案卷依据<input type="search" value={term} placeholder="输入文件名，选择引用原件" onChange={e=>setTerm(e.target.value)}/></label>
    {error&&<p role="alert">{error}</p>}
    {!!term.trim()&&docs?.filter(d=>!refs.some(f=>f.id===d.id)&&d.filename.toLowerCase().includes(term.trim().toLowerCase())).slice(0,10).map(d=>
      <p key={d.id}><button type="button" disabled={refs.length===15} className="pw-link" onClick={()=>{set([...refs,{id:d.id,etag:d.etag}]);setTerm("")}}>{d.sourcePath||d.filename}</button></p>)}
    <label><input type="checkbox" checked={shared} onChange={e=>{const next={...fields};if(e.target.checked)next.sharedOpinion=fields.assessment||"";else delete next.sharedOpinion;change(next)}}/> 向项目委托人共享以下意见摘要</label>
    {shared&&<label className="pw-field">委托人可见内容，请先核对披露范围和个人信息<textarea rows={4} required maxLength={3200} value={fields.sharedOpinion} onChange={e=>change({...fields,sharedOpinion:e.target.value})}/></label>}
    </div>;
}
