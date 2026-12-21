"use client";
import {useEffect,useState,useRef} from "react";
import type {ReactNode} from "react";
import {ArrowUpRight,FileText,Search} from "lucide-react";
import {caseHref,clauseLocation,displayAmount,matchingDocuments,sourceHref,workingTab} from "./asset-case-model";
import type {CaseView,CaseClaim,CaseProduct,CaseCatalog,CaseDocument,CaseRequest} from "./asset-case-model";
import "./asset-case-desk.css";
import AssetParity from "./asset-parity";
import CaseMatters from "./case-matters";
import {mountCasePage} from "./case-views-reference";
import type {ClaimSnapshot} from "./workboard-claim-progress";


export {isCaseDeskView} from "./asset-case-model";
type Row={id:string;projectId:string;type:string;title:string;date:string;status:string;amount:string;clientVisible:boolean;legalDetails?:Record<string,string>};
type Feed={actorId:string;events:{id:string;title:string;date:string;source:string;note:string;kind:string;taskIds?:string[];actorName?:string;scheduled?:string;evidence:{fileId:string;etag:string;name:string;location?:string}[]}[];tasks:{id:string;title:string;state:string;assigneeName:string;dueDate:string}[]};
type Props={compose:(d:Record<string,string>)=>void;canAdvise:boolean;view:CaseView;projectId:string;actorId:string;client:boolean;request:CaseRequest;rows:Row[];children:ReactNode};
const sections:Record<CaseView,[string,string]>={
  projects:["项目台账","业务登记与工时"],investigation:["产品依据","投向图与调查"],flow:["资金依据","核对与穿透"],asset:["处置标的","处置办理"],valuation:["估值依据","估值登记"],
  claim:["申报金额","申报办理"],action:["诉讼材料","行动登记"],opinion:["意见与研究","判断登记"],review:["待复核","成果复核"]
};
const books=[["claims","债权台账"],["procedure","程序台账"],["assets","资产台账"]] as const;
const pageSize=10;
const query=()=>new URLSearchParams(typeof window==="undefined"?"":window.location.search);

function Card({title,count,children}:{title:string;count?:string;children:ReactNode}){
  return <section className="cd-card"><header><h2>{title}</h2>{count&&<small>{count}</small>}</header>{children}</section>;
}
function DocLink({project,doc,page,location,label}:{project:string;doc:CaseDocument;page?:number;location?:string;label?:string}){
  return <a className="cd-source" href={sourceHref(project,doc,page,location)}><FileText size={15} aria-hidden="true"/>{label||doc.filename||doc.title}</a>;
}
function Pager({page,count,onChange}:{page:number;count:number;onChange:(p:number)=>void}){
  const pages=Math.max(1,Math.ceil(count/pageSize));if(pages===1)return null;
  return <nav className="cd-pager" aria-label="分页"><button disabled={!page} onClick={()=>onChange(page-1)}>上一页</button><span>{page+1} / {pages}</span><button disabled={page+1>=pages} onClick={()=>onChange(page+1)}>下一页</button></nav>;
}
function Documents({project,title,docs,empty,note}:{project:string;title:string;docs:CaseDocument[];empty?:string;note?:string}){
  const [search,setSearch]=useState(""),[page,setPage]=useState(0);
  const term=search.trim().toLocaleLowerCase(),list=docs.filter(d=>!term||(d.filename+" "+d.sourcePath).toLocaleLowerCase().includes(term));
  const current=Math.min(page,Math.max(0,Math.ceil(list.length/pageSize)-1));
  return <Card title={title} count={docs.length+" 份"}>
    {note&&<p className="cd-note">{note}</p>}
    {docs.length>pageSize&&<label className="cd-search"><Search size={15}/><input aria-label={"查找"+title} type="search" placeholder="查文件名或目录" value={search} onChange={e=>{setSearch(e.target.value);setPage(0);}}/></label>}
    {list.length?<ul className="cd-docs">{list.slice(current*pageSize,(current+1)*pageSize).map(d=><li key={d.id}>
      <span className="cd-format">{d.ext}</span><div><DocLink project={project} doc={d}/><small>{d.sourcePath}</small></div></li>)}</ul>:<p className="cd-note">{term?"没有匹配的文件。":empty||"暂无可查阅的相关原件。"}</p>}
    <Pager page={current} count={list.length} onChange={setPage}/>
  </Card>;
}
function Claim({project,claim,doc,products,rows,view}:{project:string;claim:CaseClaim;doc:CaseDocument;products:CaseProduct[];rows:Row[];view:CaseView}){
  const [page,setPage]=useState(0);const current=Math.min(page,Math.max(0,Math.ceil(claim.items.length/pageSize)-1));
  const confirmed=rows.filter(r=>r.type==="claim" && r.legalDetails?.confirmedAmount);
  return <><section className="cd-claim"><div><span>说明书列示的申报总额（元）</span><strong>{displayAmount(claim.amount)}</strong>
    <DocLink project={project} doc={doc} label="查看申报金额说明书"/></div><dl><div><dt>管理人确认额</dt><dd>{confirmed.length?<a href={caseHref(project,"claim",{caseDesk:"work"})}>已登记 {confirmed.length} 项</a>:"待取得审查结果"}</dd></div>
    <div><dt>实际受偿</dt><dd>见递交与审查记录</dd></div></dl></section>
    <div className="cd-amounts">{[["本金",claim.principal],["利息",claim.interest],["其他费用",claim.costs]].map(([name,value])=><div key={name}><span>{name}（元）</span><strong>{displayAmount(value)}</strong></div>)}</div>
    {!claim.reconciled&&<div className="cd-alert"><strong>说明书金额待核对</strong><span>正文 {displayAmount(claim.amount)} 元，第一表逐笔合计 {displayAmount(claim.tableTotal)} 元，第二表各项合计 {displayAmount(claim.componentTotal)} 元。</span></div>}
    <details className="cm-original"><summary>原表明细与分页</summary><Card title="申报明细" count={claim.items.length+" 笔"}><div className="cd-scroll"><table><thead><tr><th>序号 / 产品</th>{["本金","利息","其他费用","申报小计"].map(x=><th key={x} className="cd-num">{x}（元）</th>)}</tr></thead>
    <tbody>{claim.items.slice(current*pageSize,(current+1)*pageSize).map(item=>{
      const prod=products.find(p=>p.name===item.name.replace(/^（受让）/,""));
      return <tr key={item.sequence}><td><small className="cd-index">{item.sequence}</small>{prod?<a href={caseHref(project,"investigation",{caseProduct:prod.name})}>{item.name}</a>:item.name}</td>
      {[item.principal,item.interest,item.costs,item.amount].map((v,i)=><td key={i} className="cd-num">{displayAmount(v)}</td>)}</tr>;
    })}</tbody></table></div><Pager page={current} count={claim.items.length} onChange={setPage}/></Card></details>
    <div className="cd-links"><a href={caseHref(project,"followup")}>查看申报办理进展 <ArrowUpRight size={14}/></a><a href={caseHref(project,view==="projects"?"claim":"projects")}>{view==="projects"?"打开债权申报":"返回债权台账"}</a></div></>;
}
function ProgressList({project,actor,request,review}:{project:string;actor:string;request:CaseRequest;review:boolean}){
  const [data,setData]=useState<Feed|null>(null),[failure,setFailure]=useState(""),[retry,setRetry]=useState(0),[page,setPage]=useState(0);
  useEffect(()=>{
    const c=new AbortController();setData(null);setFailure("");
    request<Feed>("claim-progress?"+new URLSearchParams({projectId:project,expectedActorId:actor}),undefined,c.signal).then(r=>{
      if(c.signal.aborted)return;
      if(r.actorId!==actor)throw Error("账号已变化，请刷新项目。");
      setData(r);
    }).catch(e=>{if(!c.signal.aborted)setFailure(e instanceof Error?e.message:"读取失败，请重试。");});return ()=>c.abort();
  },[project,actor,request,retry]);
  const tasks=data?.tasks.filter(t=>t.state==="待复核"||t.state==="submitted")||[],events=data?.events||[],count=review?tasks.length:events.length;
  const current=Math.min(page,Math.max(0,Math.ceil(count/pageSize)-1)), start=current*pageSize;
  return <Card title={review?"待复核事项":"程序记录"} count={data?count+(review?" 项":" 条"):undefined}>
    {failure?<p role="alert">{failure} <button className="pw-link" onClick={()=>setRetry(n=>n+1)}>重试</button></p>:!data?<p role="status">正在读取项目进展…</p>:!count?<p className="cd-note">{review?"暂无待复核事项。":"暂无可见的程序记录。"}</p>:
    <ol className="cd-feed">{review?tasks.slice(start,start+pageSize).map(t=><li key={t.id}><time>{t.dueDate||"未定期限"}</time><div><a href={caseHref(project,"followup",{task:t.id})}>{t.title}</a><small>{t.assigneeName||"待指派"}</small></div></li>):
      events.slice(start,start+pageSize).map(e=><li key={e.id}><time>{e.date||"日期待核"}</time><div><small>{[e.kind,e.actorName,e.source,e.scheduled&&"预定 "+e.scheduled].filter(Boolean).join(" · ")}</small><a href={caseHref(project,"followup",{event:e.id})}>{e.title}</a>{e.note&&<p>{e.note}</p>}
      <div className="cd-links">{data.tasks.filter(t=>e.taskIds?.includes(t.id)).map(t=><a key={t.id} href={caseHref(project,"followup",{tab:"tasks",task:t.id})}>{t.title} · {t.assigneeName}</a>)}</div>
      {e.evidence?.map(f=><a className="cd-source" key={[f.fileId,f.etag,f.location].join("/")} href={caseHref(project,"project-files",{file:f.fileId,etag:f.etag,location:f.location||""})}>{f.name}</a>)}</div></li>)}</ol>}
    <Pager page={current} count={count} onChange={setPage}/><a className="cd-link" href={caseHref(project,"followup",review?{tab:"tasks"}:{})}>打开项目跟进 <ArrowUpRight size={14}/></a></Card>;
}
function Property({project,rows,docs,view}:{project:string;rows:Row[];docs:CaseDocument[];view:"asset"|"valuation"|"projects"}){
  const value=view==="valuation", entries=rows.filter(r=>r.type==="asset"||r.type==="valuation"), list=entries.filter(r=>view==="projects"||r.type===view);
  const [page,setPage]=useState(0),current=Math.min(page,Math.max(0,Math.ceil(list.length/pageSize)-1));
  return <><Card title={view==="projects"?"资产与处置登记":value?"标的估值":"处置标的"} count={list.length+" 项"}>{list.length?<><ul className="cd-docs">{list.slice(current*pageSize,(current+1)*pageSize).map(r=><li key={r.id}><div><a href={caseHref(project,r.type,{entry:r.id,caseDesk:"work"})}>{r.title}</a><small>{[r.date,r.status].filter(Boolean).join(" · ")}</small></div>{r.amount&&<span className="cd-num">{displayAmount(r.amount)} 元</span>}</li>)}</ul><Pager page={current} count={list.length} onChange={setPage}/></>:<p className="cd-note">{value?"待取得披露的标的、估值报告及基准日，再比较评估价、起拍价和实际成交价。":"尚无正式登记的处置标的。取得管理人财产清单、处置方案或成交公告后，可按标的登记。"}</p>}
  <div className="cd-links"><a href={caseHref(project,"asset",{caseDesk:"work"})}>处置办理 <ArrowUpRight size={14}/></a><a href={caseHref(project,"valuation",{caseDesk:"work"})}>估值与比价</a></div></Card>
  {view!=="projects"&&docs.length>0&&<Documents docs={docs} title="相关保全文书" project={project} note="诉讼文书记载的保全事项，仍需与财产权属、管理人披露分别核实。"/>}</>;
}
function Product({project,view,catalog}:{project:string;view:"flow"|"investigation";catalog:CaseCatalog}){
  const initialProduct=query().get("caseProduct")||"";
  const [selected,setSelected]=useState(initialProduct);
  const product=selected?catalog.products.find(p=>p.name===selected):catalog.products[0];
  if(selected&&!product)return <Card title="产品依据"><p>所选产品已不在当前可见案卷中。</p><a className="cd-link" href={caseHref(project,view)}>返回产品清单</a></Card>;
  if(!product)return <Documents project={project} title="卷内材料" docs={matchingDocuments(view,catalog.docs)}/>;
  const set=new Set(product.docs),related=catalog.docs.filter(d=>set.has(d.id)),flow=view==="flow";
  const source=product.clause, doc=source?related.find(d=>d.id===source.doc):undefined;
  const contracts=related.filter(d=>d.kind==="产品合同"||d.kind==="产品资料"),payments=related.filter(d=>d.kind==="交易凭证");
  const opts={caseProduct:product.name};
  return <><div className="cd-selector"><label>信托产品<select value={product.name} onChange={e=>{
    const name=e.target.value;setSelected(name);const url=new URL(window.location.href);url.searchParams.set("caseProduct",name);window.history.replaceState(history.state,"",url);window.dispatchEvent(new Event("workbench-case-product"));
  }}>{catalog.products.map(p=><option key={p.name}>{p.name}</option>)}</select></label>
    {product.agentProductId?<a className="pw-button" href={caseHref(project,"investigation",{caseDesk:"work",assetTab:"public",productId:product.agentProductId,caseSource:catalog.facts.claim?.doc||"",...opts})}>持续调查 <ArrowUpRight size={14}/></a>:<small>公开检索待核实产品依据</small>}</div>
  <nav className="cd-nav" aria-label="产品依据"><a href={caseHref(project,"investigation",opts)} aria-current={flow?undefined:"page"}>合同投向</a><a href={caseHref(project,"flow",opts)} aria-current={flow?"page":undefined}>实际资金去向</a></nav>
  {flow?<Card title="资金去向"><h3>{product.name}</h3><p className="cd-note">按实际划款的付款方、收款方、交易金额和流水依据核对资金去向。</p>
    {product.agentProductId&&<a className="cd-link" href={caseHref(project,"flow",{caseDesk:"work",flowBook:"product",productId:product.agentProductId,caseSource:catalog.facts.claim?.doc||"",...opts})}>查看已核资金流 <ArrowUpRight size={14}/></a>}</Card>:
    <Card title="合同约定的投资范围"><h3>{product.name}</h3>{source&&doc?<><blockquote>{source.quote}</blockquote><DocLink project={project} doc={doc} location={clauseLocation(source)} label={[source.label,clauseLocation(source)].filter(Boolean).join(" · ")}/><p className="cd-note">请对照材料核实签署版本和期次。</p></>:<p className="cd-note">本产品的合同条款尚待定位。</p>}</Card>}
  <Documents key={view+product.name} project={project} title={flow?(payments.length?"关联交易材料":"待逐笔关联的交易材料"):"同名产品卷内材料"} docs={flow?(payments.length?payments:matchingDocuments("flow",catalog.docs)):contracts}
    note={flow&&!payments.length?"以下为案卷内交易凭证，产品归属、收付款主体和用途待逐笔核对。":undefined}/></>;
}
function ClientFiles({project,view,docs}:{project:string;view:CaseView;docs:CaseDocument[]}){
  const titles:Record<string,string>={claim:"已披露的债权材料",projects:"已披露的债权材料",investigation:"已披露的产品材料",flow:"已披露的交易凭证",review:"已披露的复核成果",opinion:"已披露的法律判断",action:"已披露的诉讼文书",asset:"已披露的资产材料",valuation:"已披露的估值材料"};
  return <Documents project={project} docs={docs} title={titles[view]} empty="经办团队披露后，可在此打开原件。"/>;
}
function HistoryBook({project,request}:{project:string;request:CaseRequest}){
  const [list,setList]=useState<(Row&{notes?:string;source?:string})[]|null>(null);
  const [failure,setFailure]=useState(""),[retry,setRetry]=useState(0),[page,setPage]=useState(0);
  useEffect(()=>{
    const c=new AbortController();setList(null);setFailure("");
    request<{entries:Row[]}>("entries?"+new URLSearchParams({projectId:project,caseHistory:"1"}),undefined,c.signal)
      .then(r=>{if(!c.signal.aborted)setList(r.entries);})
      .catch(e=>{if(!c.signal.aborted)setFailure(e instanceof Error?e.message:"读取失败");});
    return()=>c.abort();
  },[project,request,retry]);
  return <Card title="历史登记" count={list?list.length+" 项":undefined}><p className="cd-note">此处保留早期登记，可能包含演示记录。案件台账单独统计。</p>
    {failure?<p role="alert">{failure} <button className="pw-link" onClick={()=>setRetry(n=>n+1)}>重试</button></p>:
    !list?<p role="status">正在读取历史登记…</p>:!list.length?<p>暂无历史登记。</p>:<ul className="cd-docs">{list.slice(page*pageSize,(page+1)*pageSize).map(r=><li key={r.id}><div><strong>{r.title}</strong><small>{[r.date,r.status,r.amount&&displayAmount(r.amount)+" 元"].filter(Boolean).join(" · ")}</small>{r.source&&<p>{r.source}</p>}{r.notes&&<p>{r.notes}</p>}</div></li>)}</ul>}
    <Pager page={page} count={list?.length||0} onChange={setPage}/></Card>;
}
function CasePage({project,actor,view,client,request,catalog,rows,args,canAdvise}:{
  project:string;actor:string;view:CaseView;client:boolean;request:CaseRequest;catalog:CaseCatalog;rows:Row[];args:URLSearchParams;canAdvise:boolean
}){
  const ref=useRef<HTMLDivElement>(null);
  const [feed,setFeed]=useState<ClaimSnapshot|null>(null);
  const [error,setError]=useState("");
  useEffect(()=>{
    const c=new AbortController();
    request<ClaimSnapshot>("claim-progress?"+new URLSearchParams({projectId:project,expectedActorId:actor}),undefined,c.signal).then(f=>{
      if(f.actorId!==actor)throw Error("登录账号已变化，请重新打开项目。");
      if(!c.signal.aborted)setFeed(f);
    }).catch(e=>{if(!c.signal.aborted)setError(e.message)});
    return ()=>c.abort();
  },[actor,project,request]);
  const serial=JSON.stringify(rows.filter(r=>r.type==="opinion"||r.type==="review"));
  const params=args.toString();
  useEffect(()=>{
    if(ref.current&&feed)return mountCasePage(ref.current,{project,actor,view,client,catalog,request,rows:JSON.parse(serial),args:new URLSearchParams(params),canAdvise},feed);
  },[project,actor,view,client,catalog,feed,request,serial,params,canAdvise]);
  return <>{error?<p role="alert">{error}</p>:!feed&&<p role="status">正在读取案卷…</p>}
    {client&&view==="opinion"&&catalog.sharedOpinions?.map((o,i)=><p key={i}>{o.text}</p>)}
    <div ref={ref} className="cv-root"/></>;
}

export default function CaseDesk({view,projectId,actorId,client,request,rows,children,compose,canAdvise}:Props){
  const [catalog,setCatalog]=useState<CaseCatalog|null>(null),[failure,setFailure]=useState(""),[retry,setRetry]=useState(0);
  const [args,setArgs]=useState(()=>query()),[hash,setHash]=useState("");
  useEffect(()=>{
    const read=()=>{setArgs(query());setHash(window.location.hash);};read();window.addEventListener("popstate",read);window.addEventListener("workbench-case-product",read);
    return()=>{window.removeEventListener("popstate",read);window.removeEventListener("workbench-case-product",read);};
  },[]);
  useEffect(()=>{
    const onEvidence=(event:Event)=>{
      const d=(event as CustomEvent).detail;
      if(d?.projectId===projectId&&d.actorId===actorId)setRetry(n=>n+1);
    };
    window.addEventListener("wb:evidence-update",onEvidence);
    return ()=>window.removeEventListener("wb:evidence-update",onEvidence);
  },[projectId,actorId]);
  useEffect(()=>{
    // The parent keys this component by actor, project and view. Keep the
    // current form and filters mounted while refreshing data in that scope.
    const c=new AbortController();setFailure("");
    request<CaseCatalog>("case-catalog?"+new URLSearchParams({projectId,expectedActorId:actorId}),undefined,c.signal).then(r=>{
      if(c.signal.aborted)return;
      if(r.actorId!==actorId)throw Error("账号已变化，请刷新项目。");
      setCatalog(r);
    }).catch(e=>{if(!c.signal.aborted)setFailure(e instanceof Error?e.message:"案卷暂未载入。");});return()=>c.abort();
  },[projectId,actorId,request,retry]);
  if(failure)return <div className="cd-card" role="alert">{failure} <button className="pw-link" onClick={()=>setRetry(n=>n+1)}>重新加载案卷</button></div>;
  if(!catalog)return <p className="cd-note" role="status">正在读取授权案卷…</p>;
  if(!catalog.enabled)return <>{children}</>;
  const work=workingTab(args,hash)&&!(view==="opinion"&&args.has("review")&&!args.has("entry")), book=args.get("caseBook")||args.get("book")||"claims", project=projectId;
  const formal=rows.filter(r=>r.projectId===project&&(!client||r.clientVisible));
  if(!work&&book!=="history"){
    const assets=["asset","valuation","investigation","flow"].includes(view)||(view==="projects"&&book==="assets");
    const tabs=view==="projects"?<nav className="cv-tabs" aria-label="视图">{books.map(([key,name])=><a key={key} href={caseHref(project,view,{caseBook:key})} aria-current={book===key?"page":undefined}>{name}</a>)}</nav>:null;
    const page=assets?<AssetParity project={project} catalog={catalog} actor={actorId} request={request} view={view} client={client} shared={client?formal:undefined}/>:
      <CasePage project={project} actor={actorId} view={view} client={client} request={request} catalog={catalog} rows={formal} args={args} canAdvise={canAdvise}/>;
    const registered=formal.filter(row=>view==="projects"?book==="claims"?row.type==="claim":book==="assets"?["asset","valuation"].includes(row.type):false:
      row.type===(view==="investigation"&&args.get("tab")==="flow"?"flow":view));
    const register=(!client||!assets)&&registered.length>0?<details className="card zr-card cm-original"><summary>已登记台账 · {registered.length} 项</summary>
      <ul className="cd-docs">{registered.map(r=><li key={r.id}><div><a className="cd-link" href={caseHref(project,r.type,{entry:r.id,caseDesk:"work"})}>{r.title}</a>
        <small>{[r.date,r.status].filter(Boolean).join(" · ")}</small></div></li>)}</ul></details>:null;
    return tabs?<div className="cv-root">{tabs}{page}{register}</div>:<>{page}{register}</>;
  }
  const documents=matchingDocuments(view,catalog.docs);
  const legacyVisible=!client||!["investigation","action","opinion","review"].includes(view);
  const claim=!client?catalog.facts?.claim:undefined,origin=claim&&catalog.docs.find(d=>d.id===claim.doc);
  let content:ReactNode;
  if(view==="projects"&&book==="history"&&catalog.canReadHistory)content=<HistoryBook project={project} request={request}/>;
  else if(work&&legacyVisible)content=children;
  else if(view==="projects"&&book==="procedure"||view==="review"&&!client)content=<ProgressList request={request} actor={actorId} project={project} review={view==="review"}/>;
  else if(view==="asset"||view==="valuation"||view==="projects"&&book==="assets"){
    content=<Property project={project} view={view} rows={formal} docs={client?[]:documents}/>;
  }else if(client)content=<ClientFiles view={view} project={project} docs={documents}/>;
  else if(view==="claim"||view==="projects"){
    content=claim&&origin?<Claim view={view} project={project} claim={claim} doc={origin} products={catalog.products} rows={formal}/>:
      <Documents project={project} title="申报材料" docs={documents} note={catalog.facts?.claimError||"待取得可核对的申报金额说明。"} />;
  }else if(view==="investigation"||view==="flow")content=<Product project={project} view={view} catalog={catalog}/>;
  else content=<Documents project={project} title={view==="action"?"诉讼与申请材料":"案卷内的分析与研究"} docs={documents}
    note={view==="action"?"递交、送达及裁判结果可分别对照相应凭证，在行动登记中办理。":undefined}/>;
  const caseName=args.get("caseProduct")||catalog.products[0]?.name||"";
  const productContext=(view==="investigation"||view==="flow")&&!!caseName?{caseProduct:caseName}:undefined;
  const workArgs:Record<string,string>={caseDesk:"work"};
  if(productContext){
    Object.assign(workArgs,productContext,{caseSource:catalog.facts.claim?.doc||""});
    if(view==="flow")workArgs.flowBook="product";else workArgs.assetTab="local";
  }
  const workUrl=caseHref(project,view,workArgs),docketUrl=caseHref(project,view,productContext);
  return <div className="cd-shell">
    {view==="projects"?<nav className="cd-nav cd-main-nav" aria-label="项目台账">{books.map(([key,name])=><a key={key} href={caseHref(project,view,{caseBook:key})} aria-current={!work&&key===book?"page":undefined}>{name}</a>)}{legacyVisible&&<a href={workUrl} aria-current={work?"page":undefined}>{sections[view][1]}</a>}{catalog.canReadHistory&&<a href={caseHref(project,view,{caseBook:"history"})} aria-current={book==="history"?"page":undefined}>历史登记</a>}</nav>:
      legacyVisible&&<nav className="cd-nav cd-main-nav" aria-label="业务视图"><a href={docketUrl} aria-current={!work?"page":undefined}>{sections[view][0]}</a><a href={workUrl} aria-current={work?"page":undefined}>{sections[view][1]}</a></nav>}
    {!work&&client&&view==="opinion"&&!!catalog.sharedOpinions?.length&&<Card title="已共享的法律意见">{catalog.sharedOpinions.map((o,i)=><article key={i}><small>{o.date} · 第 {o.version} 版</small><p style={{whiteSpace:"pre-line"}}>{o.text}</p></article>)}</Card>}
    {!work&&(view==="claim"||(view==="projects"&&book==="claims")||view==="action"||(!client&&(view==="opinion"||view==="review")))&&
      <CaseMatters project={project} actor={actorId} request={request} view={view} args={args} rows={formal} client={client} canAdvise={canAdvise} compose={compose} catalog={catalog}/>}
    {!work&&(view==="claim"||view==="projects"&&book==="claims")&&claim&&origin?
      <details className="cm-original"><summary>申报总额、分项与原表</summary>{content}</details>:content}
    {!work&&!client&&view==="claim"&&claim&&documents.some(d=>d.id!==claim.doc)&&
      <Documents project={project} title="其他申报材料" docs={documents.filter(d=>d.id!==claim.doc)}/>}
    {!work&&!client&&(["investigation","flow","asset","valuation"].includes(view)||(view==="projects"&&book==="assets"))&&
      <AssetParity project={project} catalog={catalog} view={view} actor={actorId} request={request}/>}
  </div>;
}
