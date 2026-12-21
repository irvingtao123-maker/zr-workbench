"use client";
import {useEffect,useState,useRef} from "react";
import type {FormEvent,ReactNode} from "react";
import {caseHref,clauseLocation,displayAmount} from "./asset-case-model";
import type {CaseCatalog,CaseRequest,CaseView,CaseClause} from "./asset-case-model";
import {clauseSources,coverage,materialKinds,nextStep,payments,properties,propertyGuides,transferKinds} from "./asset-parity-model";
import type {Material,Snapshot,Source,Transfer} from "./asset-parity-model";
import TraceChart from "./asset-parity-chart";
function Icon({name,size}:{name:string;size:number}){
  return <svg className="sym" aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round"><use href={"#i-"+name}/></svg>;
}
import "./asset-parity.css";
import Research from "./asset-parity-research";
import VerifiedFlows from "./asset-verified-flows";
import PropertyTimeline from "./asset-property-timeline";
import ProjectEvidence from "./asset-project-evidence";

type SharedRow={projectId:string;id:string;type:string;clientVisible:boolean;title:string;date:string;status:string;amount:string};
type Props={client?:boolean;project:string;catalog:CaseCatalog;view:CaseView;actor:string;request:CaseRequest;shared?:SharedRow[]};
type Saved={actorId:string;project:string;id:string;asset?:string};
type Context=Props & {data:Snapshot;busy:boolean;writeFailure:string;clear:()=>void;save:(payload:object)=>Promise<Saved|null>};
const query=()=>new URLSearchParams(typeof window==="undefined"?"":window.location.search);
const message=(error:unknown)=>error instanceof Error?error.message:"请重新核对后再试";
const kinds=(map:Record<string,string>)=>Object.entries(map).map(([key,label])=><option key={key} value={key}>{label}</option>);
const productStatus:Record<string,string>={candidate:"待核对",confirmed:"已确认",corrected:"已更正",conflict:"有冲突",deferred:"暂缓",recheck:"需复核"};
function fileHref(project:string,file:FileRef,location=""){
  return caseHref(project,"project-files",{file:file.id,etag:file.etag,location});
}

type FileRef=Pick<Source,"id"|"filename"|"etag"|"sourcePath">&{ext?:string};
function Doc({project,file,refText,label}:{project:string;file?:FileRef;refText?:string;label?:string}){
  return file?<a className="cv-source" href={fileHref(project,file,refText)}><Icon name="file-search" size={15}/><span>{label||file.filename}</span></a>:null;
}
function ClauseSource({project,doc,clause,term}:{project:string;doc:FileRef;clause:CaseClause;term?:string}){
  const at=term?clause.quote.indexOf(term):-1;
  const location=clauseLocation(clause);
  return <div><blockquote>{at<0||!term?clause.quote:<>{clause.quote.slice(0,at)}<mark>{term}</mark>{clause.quote.slice(at+term.length)}</>}</blockquote>
    <Doc project={project} file={doc} refText={location} label={[doc.filename,clause.label,location].filter(Boolean).join(" · ")}/></div>;
}
function Card({title,meta,children}:{title:string;meta?:string;children:ReactNode}){
  return <section className="card zr-card cv-card"><div className="card-body"><header className="cv-head"><h2>{title}</h2>{meta&&<span>{meta}</span>}</header>{children}</div></section>;
}
function Documents({project,files,action}:{project:string;files:FileRef[];action?:(id:string)=>ReactNode}){
  const [page,set]=useState(1),max=Math.ceil(files.length/8);
  if(!files.length)return <p className="cv-note">暂无相关原件。</p>;
  return <><ul className="cv-docs">{files.slice((page-1)*8,page*8).map(d=><li key={d.id}>
    <div><span className="cv-format">{d.ext||d.filename.split(".").pop()?.toUpperCase()}</span>
      <Doc project={project} file={d}/>{action?.(d.id)}</div><small>{d.sourcePath}</small></li>)}</ul>
    {max>1&&<nav className="cv-pages" aria-label="分页">{page>1&&<button className="cv-link" onClick={()=>set(page-1)}>上一页</button>}
      <span>{page} / {max}</span>{page<max&&<button className="cv-link" onClick={()=>set(page+1)}>下一页</button>}</nav>}</>;
}
function Dialog({ctx,title,close,children}:{ctx:Context;title:string;close:()=>void;children:ReactNode}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{ref.current?.showModal();ctx.clear();},[]);
  return <dialog ref={ref} className="cp-dialog" aria-label={title} onCancel={e=>{e.preventDefault();if(!ctx.busy)close();}}>
    <header><h2>{title}</h2><button type="button" aria-label="关闭" disabled={ctx.busy} onClick={close}><Icon name="x" size={18}/></button></header>
    <div>{children}{ctx.writeFailure&&<p role="alert">{ctx.writeFailure}</p>}</div></dialog>;
}
function Revoke({ctx,row,done}:{ctx:Context;row:Material|Transfer;done:()=>void}){
  const [confirm,set]=useState(false);
  return confirm?<><button type="button" className="cv-link" disabled={ctx.busy} onClick={async()=>{
    if(await ctx.save({action:"revoke",id:row.id,fileId:row.fileId,etag:row.etag}))done();
  }}>确认撤销</button> <button onClick={()=>set(false)}>取消</button></>:<button className="cv-link" onClick={()=>set(true)}>{row.type==="transfer"?"撤销此笔关联":"撤销关联"}</button>;
}
function Trace(props:Props&{ctx?:Context;records?:Transfer[];onOpen?:(id:string,product:string)=>void;initial?:{name:string;kind:string}}){
  const {project,catalog,ctx,records=[],onOpen,initial}=props, cash=!!ctx;
  const {products,docs}=catalog;
  const requested=query().get("caseProduct"),requestedId=query().get("caseProductId");
  const [research,open]=useState(false);
  const [filter,setFilter]=useState(initial?.name??(requestedId?products.find(p=>p.agentProductId===requestedId)?.name||requestedId:
    requested&&requested!=="all"?requested:""));
  const [kind,setKind]=useState(initial?.kind||(Object.hasOwn(transferKinds,query().get("kind")||"")?query().get("kind")!:"investment")),[picked,pick]=useState("");
  const paths=coverage(products,docs,filter);
  const groups=payments(records,filter,kind);
  const route=paths.find(x=>x.edge.id===picked)||paths[0];
  const group=groups.find(x=>x.edge.id===picked)||groups[0];
  const edges=(cash?groups:paths).map(x=>x.edge);
  const edge=(cash?group:route)?.edge;
  const product=filter?products.find(p=>p.name===filter):products.length===1?products[0]:!cash&&route?products[route.index]:undefined;
  if(filter&&!product)return <Card title="产品资料"><div className="cv-empty"><strong>所选产品已不在当前可见案卷中</strong>
    <a className="cv-link" href={caseHref(project,"investigation",cash?{tab:"flow"}:{})}>查看当前全部产品</a></div></Card>;
  const index=new Map(docs.map(d=>[d.id,d]));
  const current=product?[product]:products;
  const documents=[...new Set(current.flatMap(p=>p.docs))].flatMap(id=>{const d=index.get(id);return d&&id!==catalog.facts.claim?.doc&&d.kind!=="交易凭证"?[d]:[];});
  const citations=!cash&&!edge?current.flatMap(p=>clauseSources(p,index).map(s=>({...s,name:p.name}))):[];
  const files=ctx?.data.files.filter(f=>f.receipt)||[];
  const counts=new Map<string,number>();
  for(const r of records)counts.set(r.fileId,(counts.get(r.fileId)||0)+1);
  const href=(view:string,name=filter)=>caseHref(project,"investigation",view==="flow"?{tab:"flow",caseProduct:name||"all"}:{caseProduct:name||"all"});
  const direction=transferKinds[kind as Transfer["kind"]];
  const total=(v:bigint)=>displayAmount(String(v/100n)+"."+String(v%100n).padStart(2,"0"));
  return <>
    <div className="tr-toolbar"><nav className="cv-tabs" aria-label="投向追踪视图">
      <a href={href("investigation")} aria-current={!cash?"page":undefined}>合同投向</a>
      <a href={href("flow")} aria-current={cash?"page":undefined}>去向核查</a></nav>
      <div className="cv-selection"><label htmlFor="cv-product">产品</label><select id="cv-product" value={filter} onChange={e=>{
        setFilter(e.target.value);pick("");const url=new URL(window.location.href);url.searchParams.set("caseProduct",e.target.value||"all");url.searchParams.delete("caseProductId");history.replaceState(history.state,"",url);
      }}><option value="">全部产品</option>{products.map(p=><option key={p.name} value={p.name}>{p.name}{p.status&&productStatus[p.status]&&" · "+productStatus[p.status]}</option>)}</select>
        {product?.agentProductId&&!product.ambiguous&&(filter||products.length===1||picked)&&<a className="cv-action" onClick={e=>{if(!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&!e.altKey){e.preventDefault();open(true);}}} href={caseHref(project,"investigation",{caseDesk:"work",assetTab:"public",productId:product.agentProductId,caseProduct:product.name})}><Icon name="search" size={15}/>持续调查</a>}</div></div>
    {research&&product?.agentProductId&&<Research {...props} initial={product.agentProductId} close={()=>open(false)}/>}
    {cash&&<label className="tr-kind">划款性质<select value={kind} onChange={e=>{setKind(e.target.value);pick("");const url=new URL(window.location.href);url.searchParams.set("kind",e.target.value);history.replaceState(history.state,"",url);}}>{kinds(transferKinds)}</select></label>}
    {!edge?<Card title={cash?"已核划款":"合同投资范围"}><div className="cv-empty">
      <strong>{cash?"尚无已核实的"+direction:"尚无已定位的投向类别"}</strong>
      <p>{cash?"核对银行回单或托管流水，登记产品、收付款方和金额后即可查看资金路径。":"请核对合同投资范围及对应页码。"}</p>
      {!products.length&&<a className="cv-link" href={caseHref(project,"project-files")}>打开项目资料</a>}</div></Card>:
    <section className="tr-card"><header className="tr-heading"><h2>{cash?direction:"合同约定的投资范围"}</h2>
      <span>{cash?groups.reduce((n,g)=>n+g.rows.length,0)+" 笔划款":new Set(edges.map(e=>e.from.id)).size+" 个产品及期类 · "+new Set(edges.map(e=>e.to.id)).size+" 类投向"}</span></header>
      <div className="tr-layout"><figure className="tr-figure"><div className="tr-columns"><span>{cash?"付款方":"信托产品及期类"}</span><span>{cash?"收款方":"条款列明的投资类别"}</span></div>
        <TraceChart edges={edges} selected={edge.id} pick={pick} cash={cash}/>
        <figcaption><i aria-hidden="true"/>{cash?"流带越宽，已核实的划款总额越大（人民币元）。两端是凭证记载的直接付款方和收款方。":"流带按条款关联数绘制。同一产品每类投向只计一次。实际投资金额须查流水。"}</figcaption></figure>
      <aside className="tr-evidence" aria-label="所选流带的依据"><div className="tr-kicker"><Icon name="file-search" size={16}/>{cash?"流水凭证":"条款依据"}</div>
        <h3>{edge.from.label}</h3><div className="tr-target"><span aria-hidden="true">↳</span> {edge.to.label}</div>
        {cash?<><strong className="tr-amount">{total(edge.amount)} 元</strong><ul className="tr-payments">
          {group.rows.map(r=><li key={r.id}><strong>{r.date} · {displayAmount(r.amount)} 元</strong><span>{r.product}</span><small>{r.ref}</small>
            <Doc project={project} file={ctx.data.files.find(f=>f.id===r.fileId)} refText={r.ref}/>
            {r.statement&&<Doc project={project} file={ctx.data.files.find(f=>f.id===r.statement&&f.etag===r.statementEtag)} label="核对产品依据"/>}</li>)}</ul></>:
        <>{route.sources.map((s,i)=><ClauseSource key={i} project={project} {...s}/>)}
          <small className="tr-source-note">按当前产品关联材料的条款识别。签署版本、限制条件和投资事实须另行核实。</small>
          <a className="cv-link" href={href("flow",edge.from.label)}>核对这款产品的划款</a></>}</aside></div>
      <details className="tr-index"><summary>{cash?"收付明细":"按产品查看投向明细"}<small>{edges.length}{cash?" 组收付关系":" 条关联"}</small></summary>
        {cash?<ul className="tr-route-list">{groups.map(g=><li key={g.edge.id}><button className="tr-path-link" onClick={()=>pick(g.edge.id)}>{g.edge.from.label} → {g.edge.to.label}</button>
          <span>{g.rows.length} 笔 · {total(g.edge.amount)} 元</span></li>)}</ul>:
          [...new Set(paths.map(p=>p.index))].map(i=><div key={i} className="tr-index-row"><strong>{products[i].name}</strong><div>
            {paths.filter(p=>p.index===i).map(p=><button key={p.edge.id} className={"tr-chip"+(p===route?" tr-on":"")} onClick={()=>pick(p.edge.id)}>{p.edge.to.label}</button>)}</div></div>)}</details></section>}
    {cash?<Card title="交易凭证" meta={files.length+" 份"}>
      <div className="tr-register"><p className="cv-note">以下凭证来自全案。逐笔核对所属产品、付款方和收款方。</p>
        {files.length>0&&onOpen&&<button className="main-btn" onClick={()=>onOpen("",filter)}>核对并登记划款</button>}</div>
      <Documents project={project} files={files} action={id=>onOpen&&<button className="tr-doc-edit" onClick={()=>onOpen(id,filter)}>{counts.has(id)?"已登记 "+counts.get(id)+" 笔":"登记"}</button>}/></Card>:
      <>{citations.length>0&&<Card title="投资范围原文">{citations.map((s,i)=><div key={i}><strong>{s.name}</strong><ClauseSource project={project} {...s}/></div>)}</Card>}
        <Card title={(product?.name||"全部产品")+" · 卷内材料"} meta={documents.length+" 份"}><Documents key={product?.name||"all"} project={project} files={documents}/></Card></>}
  </>;
}

function Flow({ctx}:{ctx:Context}){
  const {project,catalog,data}=ctx;
  const [draft,edit]=useState<{id:string;product:string}|null>(null),[initial,set]=useState<{name:string;kind:string}>();
  const index=new Map(catalog.docs.map(d=>[d.id,d]));
  const eligible=catalog.products.filter(p=>p.agentProductId&&!p.ambiguous&&p.productSourceId&&index.has(p.productSourceId)
    &&p.docs.includes(p.productSourceId)&&!["rejected","deferred","conflict","recheck"].includes(p.status||""));
  const product=eligible.find(p=>p.name===draft?.product);
  const statement=product?.productSourceId?index.get(product.productSourceId):undefined;
  const records=data.links.filter((r):r is Transfer=>r.type==="transfer");
  const files=data.files.filter(f=>f.receipt||records.some(r=>r.fileId===f.id));
  const selected=files.find(f=>f.id===draft?.id);
  const entries=records.filter(r=>r.fileId===selected?.id);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(!selected?.receipt||!statement||!product?.agentProductId)return;
    const fields=Object.fromEntries(new FormData(e.currentTarget));
    if(await ctx.save({...fields,action:"transfer",fileId:selected.id,etag:selected.etag,productId:product.agentProductId,statement:statement.id,statementEtag:statement.etag})){
      set({name:String(fields.product),kind:String(fields.kind)});edit(null);
      const url=new URL(window.location.href);url.searchParams.set("caseProduct",String(fields.product));url.searchParams.set("caseProductId",product.agentProductId);url.searchParams.set("kind",String(fields.kind));history.replaceState(history.state,"",url);
    }
  }
  return <><Trace key={JSON.stringify(initial)} {...ctx} ctx={ctx} initial={initial} records={records}
    onOpen={data.canEdit&&eligible.length?(id,product)=>edit({id,product}):undefined}/>
    {data.canEdit&&!eligible.length&&<p className="cv-note">尚无可核对的产品出处。请先核实产品名称、期次和材料版本。</p>}
    {!ctx.client&&<VerifiedFlows projectId={project} actorId={ctx.actor}/>}
    {draft&&<Dialog ctx={ctx} title="登记已核划款" close={()=>edit(null)}>
      <form onSubmit={submit}>
        <label>交易凭证<select required value={draft.id} onChange={e=>edit({...draft,id:e.target.value})}><option value="">请选择交易凭证</option>
          {files.map(f=><option key={f.id} value={f.id}>{f.filename}</option>)}</select></label>
        <a className="cv-link" href={selected?fileHref(project,selected):undefined} target="_blank" rel="noopener">查阅所选凭证</a>
        <label>关联产品<select name="product" required value={product?.name||""} onChange={e=>edit({...draft,product:e.target.value})}><option value="">请选择产品</option>{eligible.map(p=><option key={p.name} value={p.name}>{p.name}{p.status&&productStatus[p.status]&&" · "+productStatus[p.status]}</option>)}</select></label>
        {statement&&<a className="cv-link" href={fileHref(project,statement,product?.locator)} target="_blank" rel="noopener">核对产品依据 · {statement.filename}</a>}
        {product?.status==="candidate"&&<small>产品名称或期次待核对。登记前请逐项核对产品依据与交易凭证。</small>}
        <div><label>划款性质<select name="kind" required defaultValue=""><option value="">请选择</option>{kinds(transferKinds)}</select></label>
          <label>交易日期<input type="date" name="date" required/></label></div>
        <div><label>付款户名<input name="payer" required maxLength={100} placeholder="按原件填写"/></label>
          <label>收款户名<input name="payee" required maxLength={100} placeholder="按原件填写"/></label></div>
        <div><label>人民币金额（元）<input inputMode="decimal" name="amount" required maxLength={17} placeholder="0.00"/></label>
          <label>银行流水号<input name="serial" maxLength={100} placeholder="如原件载明"/></label></div>
        <label>凭证位置<input name="ref" maxLength={120} required placeholder="例如第 2 页第 3 行，或回单编号"/></label>
        <small>同一凭证的同一位置只登记一次。填写流水号后，还会按付款方、日期和流水号检查重复记录。</small>
        <footer><button className="main-btn" disabled={ctx.busy||!selected?.receipt||!statement}>确认并登记</button></footer>
      </form>
      {!!entries.length&&<><h3>本凭证已登记</h3>{entries.map(r=><details key={r.id}><summary>{r.date} · {r.payer} → {r.payee} · {displayAmount(r.amount)} 元</summary>
        <p>{r.product} · {transferKinds[r.kind]} · {r.ref}</p><Revoke ctx={ctx} row={r} done={()=>edit(null)}/></details>)}</>}
    </Dialog>}</>;
}

function Ledger({ctx}:{ctx:Context}){
  const assets=properties(ctx.data.links),project=ctx.project;
  if(!assets.length)return <Card title="标的清单" meta="尚无已登记标的">
    <div className="al-preparation"><div><span className="al-caption">材料准备</span>
      <h3>待取得可核对的标的清单</h3><p>收到财产报告、权属材料或处置公告后，按文件记载的标的名称登记，保留原件中的位置。</p></div>
      <div className="al-next"><a className="cv-link" href={caseHref(project,"valuation")}>查看估值材料清单</a><a className="cv-link" href={caseHref(project,"asset")}>查看处置办理步骤</a></div></div></Card>;
  return <Card title="标的清单" meta={assets.length+" 项"}><div className="cv-scroll"><table className="cv-table al-table">
    <thead><tr><th>标的 / 依据</th><th>权属核查</th><th>估值依据</th><th>处置依据</th></tr></thead>
    <tbody>{assets.map(asset=>{
      const kinds=new Set(asset.materials.map(m=>m.kind)),params={caseAsset:asset.id};
      const sale=(["receipt","deal","auction","plan"] as const).find(k=>kinds.has(k));
      const docs=[...new Set(asset.materials.map(m=>m.fileId))];
      return <tr key={asset.id}><th scope="row">{asset.name}<details className="al-refs"><summary>核对原件 · {docs.length} 份</summary><ul>
        {docs.map(id=>{
          const rows=asset.materials.filter(m=>m.fileId===id);
          return <li key={id}><Doc project={project} file={ctx.data.files.find(d=>d.id===id)} refText={rows[0].ref}/>
            <small>{rows.map(r=>[materialKinds[r.kind],r.ref].filter(Boolean).join(" · ")).join("；")}</small></li>;
        })}</ul></details></th>
        <td>{kinds.has("title")?"已有权属材料，待核归属":"归属待核"}</td>
        <td>{kinds.has("appraisal")?"已关联评估报告":"尚无评估报告"}<div><a className="cv-link" href={caseHref(project,"valuation",params)}>查看估值</a></div></td>
        <td>{sale?"已关联"+materialKinds[sale]:"尚无处置文件"}<div><a className="cv-link" href={caseHref(project,"asset",params)}>查看处置</a></div></td></tr>;
    })}</tbody></table></div></Card>;
}

function PropertyEditor({ctx,id,done,close}:{ctx:Context;id:string;done:(id:string)=>void;close:()=>void}){
  const [target,set]=useState(id),[query,search]=useState(""),[source,pick]=useState("");
  const assets=properties(ctx.data.links),files=ctx.data.files;
  const rows=assets.find(a=>a.id===target)?.materials||[];
  const norm=(s:string)=>s.normalize("NFKC").replace(/\s+/g,"").toLowerCase();
  const options=files.filter(f=>norm(f.filename+f.sourcePath).includes(norm(query)));
  const selected=options.find(f=>f.id===source);
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(!selected)return;
    const saved=await ctx.save({...Object.fromEntries(new FormData(e.currentTarget)),action:"material",asset:target,fileId:selected.id,etag:selected.etag});
    if(saved?.asset)done(saved.asset);
  }
  return <Dialog ctx={ctx} title="关联标的材料" close={close}>
    {!files.length?<p>请先在项目资料中补充原件。</p>:<form onSubmit={submit}>
      <label>标的<select value={target} onChange={e=>set(e.target.value)}><option value="">登记新标的</option>{assets.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
      {!target&&<label>标的名称<input name="name" maxLength={120} required placeholder="按原件填写名称，可附权证或标的编号"/></label>}
      <label>查找原件<input type="search" value={query} placeholder="文件名或路径" onChange={e=>search(e.target.value)}/></label>
      <label>案卷原件<select required value={selected?.id||""} onChange={e=>pick(e.target.value)}><option value="">{options.length?"请选择原件":"无匹配原件"}</option>
        {options.map(f=><option key={f.id} value={f.id}>{f.filename}{f.sourcePath?" · "+f.sourcePath:""}</option>)}</select><small>{selected?.sourcePath}</small></label>
      <label>材料用途<select name="kind" required defaultValue=""><option value="">请选择</option>{kinds(materialKinds)}</select></label>
      <label>原件中的位置（选填）<input name="ref" maxLength={160} placeholder="页码、公告轮次或清单行号"/></label>
      <footer><button className="main-btn" disabled={ctx.busy||!selected}>保存关联</button></footer></form>}
    {!!rows.length&&<><h3>已关联材料</h3>{rows.map(m=><details key={m.id}><summary>{materialKinds[m.kind]} · {files.find(f=>f.id===m.fileId)?.filename}</summary>
      {m.ref&&<p>{m.ref}</p>}<Revoke ctx={ctx} row={m} done={()=>done(rows.length>1?target:"")}/></details>)}</>}
  </Dialog>;
}

function Guides({sale,rows}:{sale:boolean;rows:Material[]}){
  const guide=propertyGuides[sale?"asset":"valuation"];
  const roadmap=<Card title={sale?"处置办理步骤":"核价顺序"} meta="办理参考"><ol className="pv-steps">
    {guide.steps.map(([caption,body])=><li key={caption}><strong>{caption}</strong><p>{body}</p></li>)}</ol></Card>;
  const checklist=<Card title={sale?"处置材料清单":"估值材料清单"}><ul className="pv-supplies">{guide.materials.map(([caption,hint,types])=>{
    const count=new Set(rows.filter(r=>types.includes(r.kind)).map(r=>r.fileId)).size;
    return <li key={caption}><Icon name="files" size={16}/><div><strong>{caption}</strong><p>{hint}</p>{count>0&&<small>已关联 {count} 份</small>}</div></li>;
  })}</ul></Card>;
  return <div className="pv-guides">{sale?roadmap:checklist}{sale?checklist:roadmap}</div>;
}

// Use only the entries and files projected for this recipient. Never load internal links here.
function Shared({project,catalog,view,shared=[]}:Props){
  const progress=caseHref(project,"followup",{tab:"events"});
  const cash=view==="flow"||view==="investigation"&&query().get("tab")==="flow";
  const rows=shared.filter(r=>r.projectId===project&&r.clientVisible&&
    (view==="projects"?["asset","valuation"].includes(r.type):r.type===(cash?"flow":view)));
  const title={asset:"资产处置",valuation:"资产估值",flow:"资金收付"};
  const register=rows.length?<Card title="已共享的登记记录" meta={rows.length+" 项"}><ul className="cv-docs">
    {rows.map(r=><li key={r.id}><div><span>{title[r.type as keyof typeof title]}</span><strong>{r.title}</strong></div>
      <small>{[r.date,r.status,r.amount&&displayAmount(r.amount)+" 元"].filter(Boolean).join(" · ")}</small></li>)}
  </ul></Card>:null;
  if(view==="projects")return register||<Card title="标的清单"><div className="cv-empty"><strong>尚未收到共享的标的记录</strong>
    <div><a className="cv-link" href={progress}>查看已共享的项目进展</a></div></div></Card>;
  if(view==="investigation"||view==="flow"){
    const files=catalog.docs.filter(d=>cash?d.kind==="交易凭证":d.kind==="产品合同"||d.kind==="产品资料");
    return <><nav className="cv-tabs" aria-label="投向追踪视图">
      <a href={caseHref(project,"investigation")} aria-current={!cash?"page":undefined}>合同投向</a>
      <a href={caseHref(project,"investigation",{tab:"flow"})} aria-current={cash?"page":undefined}>去向核查</a></nav>
      {register}<Card title={cash?"已共享的交易凭证":"已共享的产品材料"}>{files.length?<Documents project={project} files={files}/>:
        <div className="cv-empty"><strong>律师团队尚未共享这类材料</strong></div>}</Card></>;
  }
  const sale=view==="asset";
  return <><div className="pv-context"><div className="pv-phases"><span><small>已共享登记</small><b>{rows.length} 项</b></span></div>
    <a className="pv-other" href={caseHref(project,sale?"valuation":"asset")}>{sale?"转到资产估值":"转到资产处置"}</a></div>
    {register||<section className="pv-hero"><div className="pv-status"><span className="pv-label">{sale?<Icon name="landmark" size={17}/>:<Icon name="scale" size={17}/>}
      {sale?"处置进展":"估值核查"}</span><h2>{sale?"暂无已共享的处置记录":"暂无已共享的估值结论"}</h2></div>
      <div className="pv-next"><span className="pv-label"><Icon name="arrow-right" size={16}/>下一步</span><h3>查阅律师已共享的办理记录</h3>
        <div className="pv-actions"><a className="cv-link" href={progress}>查看项目跟进</a></div></div></section>}
    <Guides sale={sale} rows={[]}/></>;
}

function Property({ctx}:{ctx:Context}){
  const {project,data}=ctx,sale=ctx.view==="asset",progress=data.progress;
  const assets=properties(data.links);
  const [id,set]=useState(()=>query().get("caseAsset")||""),[editor,edit]=useState(false);
  const asset=id?assets.find(a=>a.id===id):assets[0];
  function choose(value:string){
    const url=new URL(window.location.href);
    if(value)url.searchParams.set("caseAsset",value);else url.searchParams.delete("caseAsset");
    window.history.replaceState(history.state,"",url);
    set(value);edit(false);
  }
  if(id&&!asset&&!ctx.busy)return <Card title="标的不可用"><div className="cv-empty"><strong>当前案卷查不到此标的</strong>
    <p>请返回本页重新选择。</p><a className="cv-link" href={caseHref(project,ctx.view)}>查看当前标的</a></div></Card>;
  const rows=asset?.materials||[],[title,next]=nextStep(rows,sale);
  const meeting=sale&&title==="待取得财产披露"&&progress?.meeting;
  const note=sale?(!asset?"当前案卷尚未登记已披露的处置标的。":meeting?"本标的尚未关联财产报告或处置文件。":""):
    (asset?"按标的核对报告、可比交易及各轮价格文件。":"先核对资产名称、权属和估值范围。");
  const link=caseHref(project,sale?"valuation":"asset",asset?{caseAsset:asset.id}:{});
  const action=meeting?caseHref(project,"followup",{task:meeting}):sale?caseHref(project,"followup",{phase:"s3",milestone:"property-evidence"}):caseHref(project,"project-files");
  const relevant=rows.filter(m=>!(sale?["appraisal","comparable"]:["plan","receipt"]).includes(m.kind));
  const related=ctx.catalog.docs.filter(d=>/保全(申请|裁定)|财产保全|续封申请|查控申请/.test(d.title));
  return <><div className="pv-context"><div className="pv-phases"><span><small>当前办理</small><b>{progress?.stage||"待登记"}</b></span>
    {progress?.phase&&<span><small>所属里程碑</small><b>{progress.phase}</b></span>}</div>
    <a className="pv-other" href={link}>{asset?(sale?"查看此标的估值":"查看此标的处置"):(sale?"转到资产估值":"转到资产处置")}</a></div>
    {asset&&<label className="pv-picker">当前标的<select value={asset.id} onChange={e=>choose(e.target.value)}>{assets.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>}
    <section className="pv-hero"><div className="pv-status"><span className="pv-label">{sale?<Icon name="landmark" size={17}/>:<Icon name="scale" size={17}/>}
      {sale?(asset?"处置进展":"处置准备"):(asset?"估值核查":"估值准备")}</span><h2>{title}</h2>{note&&<p>{note}</p>}</div>
      <div className="pv-next"><span className="pv-label"><Icon name="arrow-right" size={16}/>下一步</span><h3>{meeting?progress?.meetingTitle||"核对会议任务及相关材料":next}</h3>
        <div className="pv-actions"><a className="cv-link" href={action}>{meeting?"查看通知跟进":sale?"查看财产核查事项":"查阅项目资料"}</a>
          {data.canEdit&&<button type="button" className="soft-btn" onClick={()=>edit(true)}><Icon name="paperclip" size={15}/>{asset?"管理关联材料":"收到材料后登记标的"}</button>}</div></div></section>
    {asset&&<Card title="本标的核查依据" meta={asset.name}>{relevant.length?<ul className="pv-sources">
      {relevant.map(m=><li key={m.id}><span>{materialKinds[m.kind]}</span><div><Doc project={project} file={data.files.find(d=>d.id===m.fileId)} refText={m.ref}/>
        {m.ref&&<small>{m.ref}</small>}</div></li>)}</ul>:<p className="cv-note">此标的尚未关联本页所需材料。</p>}</Card>}
    <PropertyTimeline project={project} actor={ctx.actor} request={ctx.request} data={data} sale={sale} selected={asset?.id||""}/>
    <Guides sale={sale} rows={rows}/>
    {sale&&!asset&&related.length>0&&<details className="pv-related"><summary>卷内保全文书 <small>{related.length} 份</small></summary>
      <p className="cv-note">这些文书记载保全情况。标的归属和处置进展仍须核对披露文件。</p><Documents project={project} files={related}/></details>}
    {editor&&<PropertyEditor ctx={ctx} id={asset?.id||""} close={()=>edit(false)} done={choose}/>}</>;
}

function CaseLinks(props:Props){
  const {project,actor,request,view}=props;
  const [data,setData]=useState<Snapshot|null>(null),[failure,fail]=useState(""),[busy,setBusy]=useState(false);
  const [retry,refresh]=useState(0),[writeFailure,setError]=useState("");
  useEffect(()=>{
    const abort=new AbortController();fail("");setError("");
    request<Snapshot>("asset-parity?"+new URLSearchParams({projectId:project,expectedActorId:actor}),undefined,abort.signal)
      .then(result=>{
        if(abort.signal.aborted)return;
        if(result.actorId!==actor||result.project!==project)throw Error("账号或项目已变化，请刷新。");
        setData(result);
      }).catch(err=>{if(!abort.signal.aborted)fail(message(err));})
      .finally(()=>{if(!abort.signal.aborted)setBusy(false);});
    return ()=>abort.abort();
  },[project,actor,request,retry]);
  async function save(payload:object){
    if(busy)return null;
    setBusy(true);setError("");
    try{
      const result=await request<Saved>("asset-parity",{...payload,projectId:project,expectedActorId:actor});
      if(result.actorId!==actor||result.project!==project)throw Error("账号或项目已变化，请刷新。");
      refresh(i=>i+1);return result;
    }catch(error){setBusy(false);setError(message(error));return null;}
  }
  if(failure)return <div className="cd-card" role="alert">{failure} <button className="pw-link" onClick={()=>refresh(i=>i+1)}>重新读取核查依据</button></div>;
  if(!data)return <p role="status" className="cd-note">正在读取核查依据…</p>;
  const ctx={...props,data,busy,save,writeFailure,clear:()=>setError("")};
  return <div className="cp-assets cv-root" aria-busy={busy}>
    {view==="flow"?<Flow ctx={ctx}/>:view==="projects"?<Ledger ctx={ctx}/>:<Property ctx={ctx}/>}
  </div>;
}

export default function AssetParity(props:Props){
  if(props.catalog.actorId!==props.actor||!props.catalog.enabled)return null;
  if(props.client&&["investigation","flow","asset","valuation","projects"].includes(props.view))return <div className="cv-root cp-shared"><Shared {...props}/></div>;
  if(props.view==="investigation"&&query().get("tab")==="flow")return <CaseLinks {...props} view="flow" key={JSON.stringify([props.project,props.actor,"flow"])}/>;
  if(props.view==="investigation")return <div className="cp-assets cv-root">
    <ProjectEvidence {...props} directory/>
    <Trace {...props}/></div>;
  if(!["flow","asset","valuation","projects"].includes(props.view))return null;
  return <CaseLinks key={JSON.stringify([props.project,props.actor,props.view])} {...props}/>;
}
