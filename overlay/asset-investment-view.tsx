"use client";

import {useMemo,useRef,useState} from "react";
import {ArrowRight,ChevronRight,FileText,GitFork} from "lucide-react";
import {money,scaledAmount,sourceHref} from "./asset-agent-model";
import type {Fact,Product,Source} from "./asset-agent-model";
import {useRelationNetwork} from "./asset-relation-data";
import type {RelationRequest} from "./asset-relation-data";
import type {Node,Network} from "./asset-relation-model";
import {chartEntityId,investmentDistribution} from "./asset-investment-model";
import type {InvestmentGap,InvestmentRecord,InvestmentRoute} from "./asset-investment-model";
import AssetSankey from "./asset-sankey";
import type {FlowEdge} from "./asset-register";
import "./asset-investment-view.css";

type Props={project:string;actorId:string;canEdit?:boolean;products:Product[];facts:Fact[];request:RelationRequest;params:URLSearchParams;change:(fields:Record<string,string>)=>void};
type Change=Props["change"];
type Model=ReturnType<typeof investmentDistribution>;
const currencyNames=new Intl.DisplayNames(["zh-CN"],{type:"currency"});
function currencyName(code:string){
  if(!/^[A-Z]{3}$/.test(code))return code||"币种待核";
  const name=currencyNames.of(code);
  return name&&name!==code?name+"（"+code+"）":code;
}

function NodeFilter({label,all,nodes,value,onChange}:{label:string;all:string;nodes:Node[];value:string;onChange:(v:string)=>void}){
  return <label>{label}<select aria-label={label} value={value} onChange={e=>onChange(e.target.value)}>
    <option value="">{all}</option>{value&&!nodes.some(n=>n.id===value)&&<option value={value}>原筛选对象已不可用</option>}
    {nodes.map(n=><option key={n.id} value={n.id}>{n.name}{nodes.some(other=>other.id!==n.id&&other.name===n.name)?" · "+n.kind+" "+n.id.slice(-8):""}</option>)}
  </select></label>;
}

function SourceList({sources,project,params}:{sources:Source[];project:string;params:URLSearchParams}){
  return <ul className="idist-sources">{sources.map((s,i)=><li key={[s.fileId,s.etag,s.location,i].join("|")}>
    <a href={sourceHref(project,"investigation",s,params)}><FileText size={14}/><span>{s.name||"项目原件"}{s.location?" · "+s.location:""}</span></a>
    {s.quote&&<blockquote>{s.quote}</blockquote>}
  </li>)}</ul>;
}

function CashLink({products,records,project}:{products:Product[];records:InvestmentRecord[];project:string}){
  const [manual,setManual]=useState("");
  const ids=Array.from(new Set(records.map(r=>r.productId).filter(id=>products.some(p=>p.id===id&&!p.ambiguous))));
  const product=ids.length===1?products.find(p=>p.id===ids[0]):products.find(p=>p.id===manual&&!p.ambiguous);
  const eligible=products.filter(p=>!p.ambiguous);
  if(!eligible.length)return null;
  return <div className="idist-cash">
    {ids.length!==1&&<label>对照实付款的产品<select value={product?.id||""} onChange={e=>setManual(e.target.value)}>
      <option value="">选择产品</option>{eligible.map(p=><option key={p.id} value={p.id}>{p.name}{p.code?" · "+p.code:eligible.some(other=>other.id!==p.id&&other.name===p.name)?" · "+p.id.slice(-8):""}</option>)}
    </select></label>}
    {product&&<a href={"/workbench/?"+new URLSearchParams({view:"flow",project,productId:product.id,flowBook:"product",flowTab:"graph"})}>核对{product.name}的已核实付 <ChevronRight size={14}/></a>}
  </div>;
}

function Detail({item,model,products,project,params,change}:{item:InvestmentRoute|InvestmentGap;model:Model;products:Product[];project:string;params:URLSearchParams;change:Change}){
  const back=new URLSearchParams(params);back.set("assetTab","distribution");back.set("invEdge",item.id);
  const register="/workbench/?"+new URLSearchParams({view:"investigation",project,register:"1"});
  return <aside className="idist-detail" aria-label="投向依据">
    <header><h4>投向依据</h4><span>{"reason" in item?"待核对":"已核合同"}</span></header>
    <p className="idist-pair">{item.from.name}<ArrowRight size={15} aria-hidden="true"/>{item.to?.name||"标的待核"}</p>
    {"amount" in item?<p className="idist-detail-amount">{scaledAmount(item.amount,model.scale)} <small>{model.currency} · 合同拟投</small></p>:<p className="idist-issue">{item.reason}</p>}
    {item.records.map(r=><section className="idist-record" key={r.origin+":"+r.id}>
      <div className="idist-record-meta"><span>{r.origin==="material"?"材料摘录":"关系登记"} · {r.status}</span>
        {r.date&&<time dateTime={r.date}>{r.date}{r.end?" 至 "+r.end:""}</time>}{!r.date&&r.end&&<time dateTime={r.end}>截至 {r.end}</time>}</div>
      {r.summary&&<p>{r.summary}</p>}
      {"reason" in item&&r.amount&&<small>{r.amountBasis==="ceiling"?"合同上限":"载明金额"}　{money(r.amount)} {currencyName(r.currency)}</small>}
      {r.contractReference&&<small>合同编号　{r.contractReference}</small>}
      <SourceList sources={r.sources} project={project} params={back}/>
      {!!r.counterSources?.length&&<details><summary>相反依据 · {r.counterSources.length}</summary><SourceList sources={r.counterSources} project={project} params={back}/></details>}
      {r.origin==="register"?<a href={register+"&edge="+encodeURIComponent(r.id)+"#relation-register"}>查看关系底稿 <ChevronRight size={13}/></a>:
        r.productId&&<button type="button" className="pw-link" onClick={()=>change({assetTab:"local",productId:r.productId!,factId:r.id,assetState:"",graphFocus:"",graphPage:""})}>核对材料记录 <ChevronRight size={13}/></button>}
    </section>)}
    <CashLink products={products} records={item.records} project={project}/>
  </aside>;
}


function Distribution({network,products,facts,project,params,canEdit,change}:Pick<Props,"products"|"facts"|"project"|"params"|"canEdit"|"change">&{network:Network}){
  const from=params.get("invFrom")||"",to=params.get("invTo")||"",currency=params.get("invCurrency")||"",edgeId=params.get("invEdge")||"";
  const model=useMemo(()=>investmentDistribution(network,products,facts,{sourceId:from,targetId:to,currency}),[network,products,facts,from,to,currency]);
  const [chartLimit,setChartLimit]=useState(18),[listLimit,setListLimit]=useState(12);
  const aside=useRef<HTMLDivElement>(null);
  const route=model.routes.find(r=>r.id===edgeId),gap=model.gaps.find(g=>g.id===edgeId);
  const metric=params.get("invMetric");
  const qualitative=!!gap||(!route&&(metric==="clues"||(!model.routes.length&&metric!=="amount")));
  const selected=gap||route||(qualitative?model.gaps[0]:model.routes[0]);
  const outside=!!edgeId&&!route&&!gap;
  const active=outside?undefined:selected;
  const available=qualitative?model.gaps:model.routes;
  const visible=available.slice(0,listLimit);
  const clueBand=qualitative&&active?model.clueEdges.find(e=>e.gapIds.includes(active.id)):undefined;
  const selectedBand=qualitative?clueBand?.id:active?.id;
  const diagramRows:FlowEdge[]=qualitative?model.clueEdges:model.edges;
  const graph=diagramRows.slice(0,chartLimit);
  const selectedRow=diagramRows.find(r=>r.id===selectedBand);
  if(selectedRow&&!graph.some(r=>r.id===selectedBand))graph.push(selectedRow);
  const bandGaps=clueBand&&clueBand.gapIds.length>1?model.gaps.filter(g=>clueBand.gapIds.includes(g.id)):[];
  const directTargets=new Map<string,{node:Node;amount:bigint}>();
  if(!qualitative&&!to&&model.layout==="direct"){
    for(const r of model.routes){
      const entry=directTargets.get(r.to.id)||{node:r.to,amount:0n};
      entry.amount+=r.amount;directTargets.set(r.to.id,entry);
    }
  }
  const targets=[...directTargets.values()].sort((a,b)=>a.amount===b.amount?a.node.id.localeCompare(b.node.id):a.amount>b.amount?-1:1);
  function filter(values:Record<string,string>){
    setChartLimit(18);setListLimit(12);
    change({assetTab:"distribution",invMetric:qualitative?"clues":"amount",invEdge:"",...values});
  }
  function pick(id:string,move:boolean,clues=qualitative){
    change({assetTab:"distribution",invMetric:clues?"clues":"amount",invEdge:id});
    if(move&&window.matchMedia("(max-width:800px)").matches)requestAnimationFrame(()=>aside.current?.focus());
  }
  function scopeNode(id:string,source:boolean){
    filter(source?{invFrom:id,invTo:""}:{invTo:id,invFrom:""});
  }
  function chooseBand(id:string){
    if(!qualitative){pick(id,true);return;}
    const band=model.clueEdges.find(e=>e.id===id);
    if(band)pick(band.gapIds.includes(edgeId)?edgeId:band.gapIds[0],true);
  }
  function chooseNode(id:string){
    if(!qualitative){scopeNode(chartEntityId(id),graph.some(e=>e.from.id===id));return;}
    const band=model.clueEdges.find(e=>e.from.id===id||e.to.id===id);
    if(!band)return;
    if(band.from.id===id)scopeNode(band.sourceId,true);
    else if(band.targetId)scopeNode(band.targetId,false);
    else chooseBand(band.id);
  }
  return <>
    <div className="idist-filters">
      <NodeFilter label="出资方" all="全部出资方" nodes={model.sources} value={from} onChange={id=>filter({invFrom:id})}/>
      <NodeFilter label="投向标的" all="全部标的" nodes={model.targets} value={to} onChange={id=>filter({invTo:id})}/>
      {!qualitative&&(model.currencies.length>0||currency)&&<label>合同币种<select aria-label="合同币种" value={model.currency} onChange={e=>filter({invCurrency:e.target.value})}>
        {currency&&!model.currencies.includes(currency)&&<option value={currency}>{currency}（范围内无已核金额）</option>}
        {model.currencies.map(c=><option key={c} value={c}>{currencyName(c)}</option>)}</select></label>}
      {(from||to||currency)&&<button className="pw-link" onClick={()=>filter({invFrom:"",invTo:"",invCurrency:""})}>清除筛选</button>}
    </div>
    <div className="idist-toolbar"><div className="idist-views" role="group" aria-label="金额与线索">
      <button aria-pressed={!qualitative} disabled={!model.routes.length} onClick={()=>pick(model.routes[0].id,false,false)}>已核约定 <b>{model.routes.length}</b></button>
      <button aria-pressed={qualitative} disabled={!model.gaps.length} onClick={()=>pick(model.gaps[0].id,false,true)}>待核线索 <b>{model.gaps.length}</b></button>
    </div>{qualitative&&model.gaps.length>0?<p>当前范围 <strong>{model.gaps.length} 条线索</strong></p>:!qualitative&&model.sourceTotal!==null&&<p>{from&&to?"所选双方约定":from?"所选出资方直接拟投":to?"直接投向该标的":model.layout==="direct"?"已列直接合同额":"已列起点合同额"} <strong>{scaledAmount(model.sourceTotal,model.scale)} {model.currency}</strong></p>}</div>
    {outside&&<p className="idist-notice" role="status">这条投向已不在当前可见范围。<button className="pw-link" onClick={()=>filter({})}>返回当前分布</button></p>}
    {available.length>0?<><div className={active?"idist-layout":"idist-layout idist-wide"}>
      <div className="idist-figure"><header><h4>{qualitative?"投向线索桑基图":"合同约定投向"}</h4>
        <small>{qualitative?"带宽按线索条数":"历次合同 · 带宽按直接约定金额 · "+model.currency}</small></header>
        {qualitative&&<div className="idist-columns" aria-hidden="true"><span>出资方</span><span>材料记载的标的</span></div>}
        <AssetSankey key={JSON.stringify([qualitative,...graph.map(e=>e.id)])} colorBySource={qualitative}
          regionLabel={qualitative?"投向线索桑基图，带宽按线索条数，键盘操作可使用待核明细":"合同约定投向桑基图，键盘操作可使用投向明细"}
          edges={graph} minorDigits={qualitative?0:model.scale} selected={selectedBand||""} onChoose={e=>chooseBand(e.id)} onNode={n=>chooseNode(n.id)}/>
        {qualitative&&<p className="idist-count-note">每条待核线索计 1 条。合同仅载明上限时，归入该出资方的「标的待核」。</p>}
        {diagramRows.length>graph.length&&<button className="pw-link idist-more" onClick={()=>setChartLimit(n=>n+18)}>图中已列 {graph.length} / {diagramRows.length} 条带 · 展开更多</button>}
        {!qualitative&&model.boundaries.length>0&&<p className="idist-boundary">中转处按合同分段，跨段归属待核。{model.boundaries.map(n=>n.name).slice(0,3).join("、")}{model.boundaries.length>3?"等 "+model.boundaries.length+" 个中转对象":""}</p>}
        {!qualitative&&model.layout==="cyclic"&&<p className="idist-boundary">含回投关系，按每段合同的出资方向列示。</p>}
        {targets.length>0&&<div className="idist-targets"><h5>按标的汇总{targets.length>3?" · 金额前三项":""}</h5>
          {targets.slice(0,3).map(t=><button type="button" key={t.node.id} aria-label={"查看投向"+t.node.name+"的合同"} onClick={()=>filter({invTo:t.node.id})}>
            <span>{t.node.name}</span><strong>{scaledAmount(t.amount,model.scale)} {model.currency}</strong><ChevronRight size={13}/></button>)}
        </div>}
      </div>
      {active&&<div ref={aside} tabIndex={-1} className="idist-detail-wrap">
        {bandGaps.length>0&&<label className="idist-band-members">这条带的 {bandGaps.length} 条线索
          <select value={active.id} onChange={e=>pick(e.target.value,false)}>{bandGaps.map((g,i)=><option key={g.id} value={g.id}>{i+1}. {g.records[0]?.sources[0]?.name||g.reason} · {g.records[0]?.sources[0]?.location||g.reason}</option>)}</select>
        </label>}
        <Detail key={active.id} item={active} model={model} products={products} project={project} params={params} change={change}/></div>}
    </div>
    <section className="idist-paths"><header><h4>{qualitative?"待核明细":"投向明细"}</h4><small>{available.length} 条</small></header>
      <div className="idist-table-wrap"><table><thead><tr><th>出资方</th><th>投向标的</th><th>{qualitative?"待核原因":"约定金额 · "+model.currency}</th><th>依据</th></tr></thead>
        <tbody>{visible.map(r=><tr key={r.id} data-active={r.id===active?.id}>
          <td><button onClick={()=>scopeNode(r.from.id,true)} aria-label={"筛选出资方 "+r.from.name}>{r.from.name}</button></td>
          <td>{r.to?<button onClick={()=>scopeNode(r.to!.id,false)} aria-label={"筛选投向标的 "+r.to.name}>{r.to.name}</button>:"待核"}</td>
          <td>{"reason" in r?<>{r.reason}{r.records.length===1&&r.records[0].amount&&<small>{r.records[0].amountBasis==="ceiling"?"合同上限":"载明金额"} {money(r.records[0].amount)} {currencyName(r.records[0].currency)}</small>}</>:<strong>{scaledAmount(r.amount,model.scale)}</strong>}</td>
          <td><button aria-label={r.from.name+"至"+(r.to?.name||"待核标的")+"的投向依据"} aria-pressed={r.id===active?.id} onClick={()=>pick(r.id,true)}>查依据</button></td>
        </tr>)}</tbody></table></div>
      {listLimit<available.length&&<button className="pw-link idist-more" onClick={()=>setListLimit(n=>n+24)}>更多明细（{visible.length}/{available.length}）</button>}
    </section></>:<div className="idist-empty" role="status"><GitFork size={27} strokeWidth={1.5}/><h4>{from||to||currency?"当前筛选没有投向记录":"尚无可展示的合同投向"}</h4>
      {from||to||currency?<button className="pw-link" onClick={()=>filter({invFrom:"",invTo:"",invCurrency:""})}>查看全部投向</button>:
        <><a href={"/workbench/?"+new URLSearchParams({view:"project-files",project})}>查看项目资料</a>{canEdit&&<a href={"/workbench/?"+new URLSearchParams({view:"investigation",project,register:"1"})+"#relation-register"}>登记合同关系</a>}</>}
    </div>}
  </>;
}

export default function InvestmentView({project,actorId,request,...props}:Props){
  const {data,error,retry}=useRelationNetwork(project,actorId,request);
  return <section className="idist" aria-label="合同投向分布">
    {error?<p className="idist-notice" role="alert">{error} <button className="pw-link" onClick={retry}>重新读取</button></p>:
      data?<Distribution key={project+"|"+actorId} network={data} project={project} {...props}/>:<p role="status">正在读取合同投向…</p>}
  </section>;
}
