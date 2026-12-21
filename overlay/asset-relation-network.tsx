"use client";

import {useState} from "react";
import {useRelationNetwork} from "./asset-relation-data";
import {ChevronRight,FileText} from "lucide-react";
import {RelationDiagram} from "./investigation-desk";
import {sourceHref} from "./asset-agent-model";
import type {Fact,Product} from "./asset-agent-model";
import {linksAround,networkIndex,materialTerms,withEvidence} from "./asset-relation-model";
import type {Card} from "./asset-relation-model";
import "./asset-relation-network.css";

type Props={project:string;actorId:string;products:Product[];facts:Fact[];params:URLSearchParams;
  request:<T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>;change:(fields:Record<string,string>)=>void};

function Proof({card,reason,project,params}:{card:Card;reason:string;project:string;params:URLSearchParams}){
  const back=new URLSearchParams(params);
  back.set("assetTab","network");
  const url=sourceHref(project,"investigation",card,back)+(card.material?"":"&note="+encodeURIComponent(card.id));
  return <article className="an-proof"><small>{reason} · {card.location||"全件"}{card.stale?" · 引用版本已更新":""}</small>
    <a href={url}><FileText size={14}/>{card.name}</a>{(card.quote||card.note)&&<blockquote>{card.quote||card.note}</blockquote>}</article>;
}

function MentionIndex({products,facts,change}:{products:Product[];facts:Fact[];change:Props["change"]}){
  const terms=materialTerms(products,facts);
  const shared=terms.filter(([,groups])=>groups.size>1);
  const [all,setAll]=useState(false),[name,setName]=useState(""),[product,setProduct]=useState(""),[limit,setLimit]=useState(12);
  const showAll=all||!shared.length;
  const choices=showAll?terms:shared;
  const chosen=choices.find(([term])=>term===name)||choices[0];
  const selectedTerm=chosen?.[0]||"",groups=chosen?.[1]||new Map<string,Fact[]>();
  const matched=products.filter(p=>groups.has(p.id));
  const pick=groups.has(product)?product:matched[0]?.id;
  const rows=groups.get(pick||"")||[];
  const termId="term:"+selectedTerm;
  const batch=matched.slice(0,limit);
  const nodes=[{id:termId,name:selectedTerm,kind:"原文称谓"},...batch.map(p=>({id:p.id,name:p.name,kind:"产品",ident:p.code||p.id}))];
  const edges=batch.map(p=>({id:p.id,kind:"材料提及",leftId:p.id,rightId:termId,state:"身份待核",stale:false}));
  function select(name:string){setName(name);setProduct("");setLimit(12);}
  return <section className="an-mentions"><h3>材料称谓比对 <small>{shared.length} 组跨产品同名线索</small></h3>
    {!terms.length?<p>当前材料中尚无可定位原文的投向对象称谓。</p>:<>
      <p>同名称谓可逐份比对。确认对象身份时，请核对统一社会信用代码、产品编号或权属凭证。</p>
      <div className="an-controls"><label>材料范围 <select value={showAll?"all":"shared"} onChange={e=>{setAll(e.target.value==="all");select("");}}>
        <option value="shared" disabled={!shared.length}>跨产品同名（{shared.length}）</option><option value="all">全部称谓（{terms.length}）</option></select></label>
        <label>原文称谓 <select value={selectedTerm} onChange={e=>select(e.target.value)}>{choices.map(([term,refs])=><option key={term} value={term}>{term} · {refs.size} 款产品</option>)}</select></label></div>
      <div className="an-layout"><div className="an-canvas"><RelationDiagram edges={edges} entities={nodes} root={termId} selected={pick||""}
        pick={setProduct} expand={id=>setProduct(id===termId?"":id)}/>
        {matched.length>limit&&<button className="pw-link" onClick={()=>setLimit(n=>n+12)}>更多产品（{batch.length} / {matched.length}）</button>}</div>
        <aside className="an-inspector" aria-label="称谓出处"><label>所涉产品 <select value={pick||""} onChange={e=>setProduct(e.target.value)}>{matched.map(p=><option key={p.id} value={p.id}>{[p.name,p.code||p.term,p.issuer,p.ambiguous?"身份待核":""].filter(Boolean).join(" · ")}{matched.some(other=>other.id!==p.id&&other.name===p.name)?" · "+p.id.slice(-8):""}</option>)}</select></label>
          {rows.map(f=><article key={f.id} className="an-proof"><small>{f.label} · {f.sources[0].location||"全件"}</small><strong>{f.sources[0].name}</strong>
            {f.sources[0].quote&&<blockquote>{f.sources[0].quote}</blockquote>}
            <button className="pw-link" onClick={()=>change({assetTab:"",assetState:"",productId:f.productId,factId:f.id,graphFocus:"",graphPage:""})}>核对材料记录 <ChevronRight size={12}/></button></article>)}</aside></div>
    </>}
  </section>;
}

export default function RelationNetwork({project,actorId,products,facts,request,params,change}:Props){
  const {data:registry,error,retry}=useRelationNetwork(project,actorId,request);
  const data=registry?withEvidence(registry,products,facts):null;
  const [page,setPage]=useState(1);
  const pending=params.get("assetState")==="pending";
  const model=data?networkIndex(data,pending):null;
  const connected=new Set(model?.edges.flatMap(e=>[e.leftId,e.rightId]));
  const focus=params.get("graphFocus")||"";
  const root=connected.has(focus)?focus:model?.shared[0]||model?.direct[0]?.leftId||model?.edges[0]?.leftId||"";
  const depth=params.get("graphPage")==="1"?1:2;
  const adjacent=linksAround(model?.edges||[],root,depth);
  const selected=adjacent.find(e=>e.id===params.get("factId"));
  const limit=page*12;
  const around=adjacent.slice(0,limit);
  const drawn=around.filter(e=>e.leftId!==e.rightId);
  const obj=model?.nodes.get(root);
  const members=data?.entities.filter(n=>n.canonical===root)||[];
  const register="/workbench/?"+new URLSearchParams({view:"investigation",project,register:"1"});
  const materials=<MentionIndex key="materials" products={products} facts={facts} change={change}/>;
  const materialsFirst=data?.edges.length===0;
  function expand(id:string){
    setPage(1);change({assetTab:"network",graphFocus:id,factId:""});
  }
  function pick(id:string){change({assetTab:"network",graphFocus:root,factId:id});}
  return <div className={"an-network"+(materialsFirst?" an-material-first":"")}>
    {materialsFirst&&materials}
    <section aria-label="已登记的投向关系">
      <div className="aa-tools"><h3>已登记的关系</h3><a className="pw-link" href={register+"#relation-register"}>关系底稿 <ChevronRight size={14}/></a></div>
      {error?<p role="alert">{error} <button className="pw-link" onClick={retry}>重试</button></p>:!data?<p role="status">正在读取关系…</p>:model&&<>
        <div className="an-controls"><label>核验范围 <select value={pending?"pending":"verified"} onChange={e=>{setPage(1);change({assetState:e.target.value==="pending"?"pending":"",factId:"",graphFocus:"",assetTab:"network"});}}>
          <option value="verified">已核且引用有效</option><option value="pending">含待核、争议及换版</option></select></label>
          {connected.size>0&&<><label>查看对象 <select value={root} onChange={e=>expand(e.target.value)}>{[...model.nodes.values()].filter(n=>connected.has(n.id)).map(n=><option key={n.id} value={n.id}>{n.name} · {n.kind} · {n.ident||n.id.slice(0,8)}</option>)}</select></label>
            <label>展开范围 <select value={depth} onChange={e=>{setPage(1);change({graphPage:e.target.value,factId:"",graphFocus:root,assetTab:"network"});}}>
              <option value="1">直接关系</option><option value="2">两层关系</option></select></label></>}</div>
        {model.shared.length>0&&<div className="an-shortcuts"><strong>{pending?"共同指向 · 含待核":"共同指向 · 历次登记"}</strong>{model.shared.map(id=><button key={id} className="pw-link" onClick={()=>expand(id)}>{model.nodes.get(id)?.name}</button>)}</div>}
        {model.direct.length>0&&<details className="an-direct"><summary>产品间约定投资 · {model.direct.length} 条</summary>
          {model.direct.map(e=><button key={e.id} className="pw-link" onClick={()=>{setPage(1);change({graphFocus:e.leftId,factId:e.id,assetTab:"network"});}}>{model.nodes.get(e.leftId)?.name} → {model.nodes.get(e.rightId)?.name} · {e.stale?"需重核":e.state}</button>)}</details>}
        {!connected.size?<p className="aa-empty">{data.edges.length?"当前没有已核且引用有效的关系，可切换核验范围。":"尚未在关系底稿登记投向关系。"}</p>:<div className="an-layout">
          <div className="an-canvas">
            {drawn.length>0&&<RelationDiagram edges={drawn} entities={[...model.nodes.values()]} root={root} selected={selected?.id||""} pick={pick} expand={expand}/>}
            <div className="aa-list" aria-label="当前对象的登记关系">{around.map(e=><button type="button" key={e.id} aria-pressed={selected?.id===e.id} onClick={()=>pick(e.id)}>
              <span>{model.nodes.get(e.leftId)?.name} → {model.nodes.get(e.rightId)?.name}<small>{e.kind} · {e.stale?"需重核":e.state}{e.start?" · "+e.start:""}{e.end?" 至 "+e.end:""}</small></span><ChevronRight size={14}/></button>)}</div>
            {adjacent.length>limit&&<button className="pw-link" onClick={()=>setPage(n=>n+1)}>更多关系（{around.length} / {adjacent.length}）</button>}
          </div>
          <aside className="an-inspector" aria-label="关系原件">
            {selected?<><small>{selected.stale?"需重核":selected.state} · {selected.kind}</small><h4>{selected.summary}</h4>
              {selected.start||selected.end?<p>{selected.start||"起始日期未记载"} 至 {selected.end||"终止日期未记载"}</p>:null}
              {selected.support.map(id=><Proof key={id} card={data.cards[id]} project={project} params={params} reason="支持材料"/>)}
              {selected.counter.map(id=><Proof key={id} card={data.cards[id]} project={project} params={params} reason="相反材料"/>)}
              {selected.materialFact?<button className="pw-link" onClick={()=>change({assetTab:"local",productId:selected.leftId,factId:selected.materialFact||"",graphFocus:""})}>查看材料核验记录</button>:
                <a className="pw-link" href={register+"&edge="+encodeURIComponent(selected.id)+"#relation-register"}>查看核验经过</a>}
            </>:obj&&<><small>{obj.kind} · 对象依据</small><h4>{obj.name}</h4>
              {members.map(n=><div key={n.id}>{(members.length>1||n.ident)&&<p>{[n.name,n.ident].filter(Boolean).join(" · ")}</p>}
                <Proof card={data.cards[n.noteId]} project={project} params={params} reason="身份来源"/></div>)}</>}
          </aside>
        </div>}
      </>}
    </section>
    {!materialsFirst&&materials}
  </div>;
}
