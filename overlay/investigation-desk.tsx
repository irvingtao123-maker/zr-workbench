"use client";

import {useEffect,useId,useRef,useState} from "react";
import type {FormEvent,KeyboardEvent,ReactNode} from "react";
import {sourceHref as materialHref} from "./asset-agent-model";
import type {Fact,Source as MaterialSource} from "./asset-agent-model";
import "./investigation.css";

type Request=<T>(path:string,body?:object,signal?:AbortSignal)=>Promise<T>;
type Props={projectId:string;actorId:string;request:Request};
type Entity={id:string;name:string;kind:string;ident:string;alias:string;noteId:string};
type Card={id:string;name:string;fileId:string;etag:string;quote:string;location:string;note:string;stale:boolean;counter?:boolean};
const contractBases={unknown:"口径待核",committed:"指定标的约定额",ceiling:"合同额度上限"};
type Edge={id:string;leftId:string;rightId:string;kind:string;state:string;summary:string;start:string;end:string;gap:string;amount:string;currency:string;contractReference?:string;amountBasis?:keyof typeof contractBases;ownership:string;actorName:string;at:string;version:number;stale:boolean;taskId:string|null;refs:Card[]};
type Filters={kind:string;state:string;asOf:string};
type View={id:string;title:string;root:string;selected:string;selection:string[];filters:Filters};
type Match={leftId:string;rightId:string;state:string;reason:string;actorName:string;version:number};
type AssetRow={id:string;name:string;ownership:string;holdings:{owner:string;group:string;id:string}[];latest:Record<string,{id:string;day:string;amount:string;currency:string}>};
type Snapshot={actorId:string;canManage:boolean;entities:Entity[];cards:Card[];edges:Edge[];views:View[];matches:Match[];selected:Edge|null;assets:{items:AssetRow[];total:number}|null;history:{actor:string;at:string;action:string;detail:string}[];viewEdges:Edge[];total:number;pageSize:number;assignees:{id:string;name:string}[]};
type Write=(body:Record<string,unknown>,done?:(result:{id:string;taskId?:string})=>void)=>Promise<void>;
type ContractMaterial={fact:Fact;source:MaterialSource};
const kinds=["合同拟投","实际付款","权属","担保","关联","处置","评估","起拍","成交","回款"];
const states=["待核","已核","有争议","已排除"];
const emptyFilters:Filters={kind:"",state:"",asOf:""};
const entries=(form:HTMLFormElement)=>Object.fromEntries(new FormData(form).entries()) as Record<string,string>;
const options=(items:string[])=>items.map(x=><option key={x}>{x}</option>);
export function RelationDiagram({edges,root,entities,selected,pick,expand}:{edges:Pick<Edge,"id"|"leftId"|"rightId"|"state"|"stale"|"kind">[];root:string;entities:(Pick<Entity,"id"|"name"|"kind">&{ident?:string})[];selected:string;pick:(id:string)=>void;expand:(id:string)=>void}){
  const arrow=useId().replace(/:/g,"");
  const names=new Map(entities.map(n=>[n.id,n]));
  const ids=[...new Set(edges.flatMap(e=>[e.leftId,e.rightId]))];
  const depths=new Map<string,number>();
  // Keep adjacent objects together in a saved path, including reverse ownership links.
  for(const first of [root,...ids]){
    if(!first||depths.has(first)||!ids.includes(first))continue;
    const queue=[first];depths.set(first,0);
    for(let i=0;i<queue.length;i++){
      const id=queue[i],layer=depths.get(id)!;
      for(const e of edges){
        const other=e.leftId===id?e.rightId:e.rightId===id?e.leftId:"";
        if(other&&!depths.has(other)){depths.set(other,layer+(e.leftId===id?1:-1));queue.push(other);}
      }
    }
  }
  const levels=[...new Set(depths.values())].sort((a,b)=>a-b);
  const slots=levels.map(d=>ids.filter(id=>depths.get(id)===d));
  const height=Math.max(230,Math.max(...slots.map(x=>x.length))*104+60),width=Math.max(530,levels.length*265);
  const coords=new Map<string,{x:number;y:number}>();
  slots.forEach((column,i)=>column.forEach((id,j)=>coords.set(id,{
    x:100+i*(width-200)/Math.max(1,slots.length-1),y:height/2+(j-(column.length-1)/2)*104
  })));
  const keyActivate=(event:KeyboardEvent<SVGGElement>,go:()=>void)=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();go();}};
  return <div className="iv-graph" aria-label="投向关系图，可横向查看"><svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}
    style={{width:"100%",maxWidth:width,minWidth:Math.max(380,levels.length*190),height:"auto"}} role="group" aria-label="投资关系与证据">
    <defs><marker id={arrow} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#457665"/></marker></defs>
    {edges.map(e=>{
      const a=coords.get(e.leftId)!,b=coords.get(e.rightId)!,side=b.x>=a.x?1:-1;
      const sx=a.x+side*64,ex=b.x-side*64;
      const pair=edges.filter(i=>[e.leftId,e.rightId].includes(i.leftId)&&[e.leftId,e.rightId].includes(i.rightId));
      const offset=(pair.findIndex(i=>i.id===e.id)-(pair.length-1)/2)*32;
      const cy=(a.y+b.y)/2+offset;
      const cx=(sx+ex)/2+(sx===ex?24:0);
      const verified=e.state==="已核"&&!e.stale;
      const d=`M ${sx},${a.y} Q ${cx},${cy+offset} ${ex},${b.y}`;
      const go=()=>pick(e.id);
      return <g role="button" tabIndex={0} aria-label={`${names.get(e.leftId)?.name} ${e.kind} ${names.get(e.rightId)?.name}，查阅依据`}
        aria-pressed={selected===e.id} key={e.id} onClick={go} onKeyDown={ev=>keyActivate(ev,go)} className="iv-edge">
        <path d={d} fill="none" stroke="transparent" strokeWidth={15}/><path d={d} fill="none" stroke={selected===e.id?"#155545":verified?"#598675":"#a39070"} strokeWidth={selected===e.id?3:1.6} strokeDasharray={verified?undefined:"5 4"} markerEnd={`url(#${arrow})`}/>
        <rect x={cx-39} y={cy-17} width={78} height={33} rx={3}/><text x={cx} y={cy-2}>{e.kind}</text><text className="iv-state" x={cx} y={cy+11}>{e.stale?"需重核":e.state}</text>
      </g>;
    })}
    {ids.map(id=>{
      const n=names.get(id)!,p=coords.get(id)!;
      const duplicate=ids.some(other=>other!==id&&names.get(other)?.name===n.name);
      const ident=duplicate&&"ident" in n?(n.ident||id.slice(0,8)):"";
      const go=()=>expand(id);
      return <g key={id} tabIndex={0} role="button" aria-label={"从"+n.name+(ident?" "+ident:"")+"继续展开"} onClick={go} onKeyDown={ev=>keyActivate(ev,go)} className={"iv-vertex"+(id===root?" focus":"")}>
      <title>{n.name}{n.ident?" · "+n.ident:""}</title><rect x={p.x-62} y={p.y-23} width={124} height={46} rx={4}/><text className="iv-type" x={p.x} y={p.y-4}>{n.kind}{ident?" · "+ident.slice(-8):""}</text>
      <text x={p.x} y={p.y+13}>{n.name.length>8?n.name.slice(0,4)+"…"+n.name.slice(-3):n.name}</text></g>;})}
  </svg></div>;
}
function Field({title,children}:{title:string;children:ReactNode}){return <label className="iv-field"><span>{title}</span>{children}</label>;}
function sourceHref(project:string,c:Card){
  return "/workbench/?"+new URLSearchParams({view:"project-files",project,file:c.fileId,note:c.id});
}
function Source({card,project}:{card:Card;project:string}){
  return <article className="iv-source"><strong>{card.counter?"反证":"依据"} · {card.name}</strong>
    <span>{card.location||"全件"}{card.stale?" · 原件已换版":""}</span>{card.quote&&<blockquote>{card.quote}</blockquote>}
    <p>{card.note}</p><a href={sourceHref(project,card)}>打开原件和阅卷位置</a></article>;
}
function CardSelect({cards,multi=false,name,value,required=false}:{cards:Card[];multi?:boolean;name:string;value?:string|string[];required?:boolean}){
  return <select name={name} multiple={multi} defaultValue={value??(multi?[]:"")} required={required}>
    {!multi&&<option value="">选择证据卡</option>}{cards.filter(c=>!c.stale).map(c=><option value={c.id} key={c.id}>{c.name} · {c.location||"全件"} · {c.note.slice(0,38)}</option>)}</select>;
}
function EntitySelect({entities,name,value,required=true}:{entities:Entity[];name:string;value?:string;required?:boolean}){
  return <select name={name} defaultValue={value||""} required={required}><option value="">选择对象</option>{entities.map(e=><option key={e.id} value={e.id}>{e.name} · {e.kind}{e.ident?" · "+e.ident:""}</option>)}</select>;
}
function EntityForm({data,write,close}:{data:Snapshot;write:Write;close:()=>void}){
  return <form className="iv-form" onSubmit={e=>{e.preventDefault();void write({action:"entity",...entries(e.currentTarget)},close);}}>
    <Field title="对象"><select name="kind">{options(["产品","主体","账户","资产"])}</select></Field>
    <Field title="全称"><input name="name" required maxLength={300}/></Field><Field title="识别号"><input name="ident" maxLength={200}/></Field>
    <Field title="别名"><input name="alias" maxLength={400}/></Field>
    <Field title="识别依据"><CardSelect name="noteId" cards={data.cards} required/></Field><button>登记对象</button></form>;
}
function EdgeForm({data,root,edge,material,write,done}:{data:Snapshot;root:string;edge?:Edge;material?:ContractMaterial;write:Write;done:(id:string)=>void}){
  const [kind,setKind]=useState(edge?.kind||kinds[0]);
  const [proofError,setProofError]=useState("");
  const cited=material?.source;
  const sourceNotes=cited?data.cards.filter(c=>!c.stale&&c.fileId===cited.fileId&&c.etag===cited.etag&&(!cited.location||c.location===cited.location)):[];
  const notes=cited?.location&&cited.quote?sourceNotes.filter(c=>c.quote.trim()===cited.quote.trim()):[];
  function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();const f=new FormData(e.currentTarget);
    if(cited&&!sourceNotes.some(c=>f.getAll("support").includes(c.id))){
      setProofError("请选择该原件引用位置的阅卷备注作为支持证据。");return;
    }
    setProofError("");
    void write({...entries(e.currentTarget),action:edge?"revise":"edge",id:edge?.id,version:edge?.version,
      support:f.getAll("support"),counter:f.getAll("counter")},r=>done(r.id));
  }
  return <form className="iv-form" onSubmit={submit}>
    <Field title="起点"><EntitySelect name="leftId" value={edge?.leftId||root} entities={data.entities}/></Field>
    <Field title="终点"><EntitySelect name="rightId" value={edge?.rightId} entities={data.entities}/></Field>
    <Field title="关系性质"><select name="kind" value={kind} onChange={e=>setKind(e.target.value)}>{options(kinds)}</select></Field>
    {kind==="合同拟投"&&<Field title="合同编号或分笔标识"><input name="contractReference" maxLength={200} defaultValue={edge?.contractReference} placeholder="同一合同分笔时加填条款号或期次"/></Field>}
    <Field title="核验状态"><select name="state" defaultValue={edge?.state}>{options(states)}</select></Field>
    <Field title="事实陈述"><textarea name="summary" defaultValue={edge?.summary} required maxLength={1000}/></Field>
    <Field title="起始或发生日"><input type="date" name="start" defaultValue={edge?.start}/></Field>
    <Field title="终止日"><input type="date" name="end" defaultValue={edge?.end}/></Field>
    <Field title="支持证据（可多选）"><CardSelect cards={data.cards} multi required name="support" value={edge?edge.refs.filter(r=>!r.counter).map(r=>r.id):notes.length===1?[notes[0].id]:[]}/></Field>
    {cited&&!sourceNotes.length&&<p>该引用位置尚无可用备注。打开原件，在引用处写下阅卷备注，再刷新阅卷备注。</p>}
    {proofError&&<p role="alert">{proofError}</p>}
    <Field title="相反材料（可多选）"><CardSelect cards={data.cards} multi name="counter" value={edge?.refs.filter(r=>r.counter).map(r=>r.id)}/></Field>
    <Field title="资产权属"><select name="ownership" defaultValue={edge?.ownership}>{options(["归属待核","公司固有","信托项下"])}</select></Field>
    {kind==="合同拟投"&&<Field title="合同金额口径"><select name="amountBasis" defaultValue={edge?.amountBasis||(material?.fact.amountBasis==="ceiling"?"ceiling":"unknown")}>{Object.entries(contractBases).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></Field>}
    <Field title={kind==="合同拟投"?"合同载明金额":"此关系或事件载明金额"}><input name="amount" inputMode="decimal" defaultValue={edge?.amount}/></Field>
    <Field title="币种"><select name="currency" defaultValue={edge?.currency||material?.fact.currency||"CNY"}>
      {material?.fact.currency&&!["CNY","USD","HKD","EUR"].includes(material.fact.currency)&&<option value={material.fact.currency} disabled>{material.fact.currency}（登记暂不支持）</option>}
      {options(["CNY","USD","HKD","EUR"])}</select></Field>
    <Field title="尚待补查"><input name="gap" maxLength={200} defaultValue={edge?.gap}/></Field><button>保存关系</button></form>;
}
function MatchForm({data,write,project}:{data:Snapshot;write:Write;project:string}){
  const [left,setLeft]=useState("");const [right,setRight]=useState("");
  const entities=[data.entities.find(e=>e.id===left),data.entities.find(e=>e.id===right)];
  const prior=data.matches.find(m=>[left,right].includes(m.leftId)&&[left,right].includes(m.rightId));
  const candidates=data.entities.filter(e=>e.id!==left&&e.kind===entities[0]?.kind);
  const similar=(e:Entity)=>!!entities[0]&&([entities[0].name,entities[0].alias].includes(e.name)||!!e.ident&&entities[0].ident===e.ident);
  return <form className="iv-form" onSubmit={e=>{e.preventDefault();void write({action:"match",...entries(e.currentTarget),
      leftId:left,rightId:right,version:prior?.version??0});}}>
    {[0,1].map(i=><div className="iv-identity" key={i}><label>{i?"比对对象":"待查对象"}<select required value={i?right:left} onChange={e=>{if(i)setRight(e.target.value);else{setLeft(e.target.value);setRight("");}}}>
      <option value="">请选择</option>{(i?[...candidates].sort((a,b)=>Number(similar(b))-Number(similar(a))):data.entities).map(n=><option key={n.id} value={n.id}>{n.name}{n.ident?" · "+n.ident:""}{i&&similar(n)?" · 相似候选":""}</option>)}</select></label>
      {entities[i]&&<><p>{entities[i]!.kind}　{entities[i]!.ident||"识别号待补"}　{entities[i]!.alias}</p>{data.cards.filter(c=>c.id===entities[i]!.noteId).map(c=><Source key={c.id} project={project} card={c}/>)}</>}</div>)}
    {prior&&<p>{prior.state} · {prior.reason} · {prior.actorName}</p>}
    <Field title="认定"><select name="decision">{options(["暂缓","确认","驳回","撤销"])}</select></Field>
    <Field title="理由"><input name="reason" required maxLength={1000}/></Field><button>记录认定</button></form>;
}
export default function InvestigationDesk(props:Props){return <Desk key={props.projectId+"|"+props.actorId} {...props}/>;}
function Desk({projectId,actorId,request}:Props){
  const [intake]=useState(()=>new URLSearchParams(typeof window==="undefined"?"":window.location.search));
  const intakeFact=intake.get("register")==="1"?intake.get("registerFact")||"":"";
  const [material,setMaterial]=useState<ContractMaterial|null>(null),[materialError,setMaterialError]=useState(""),[newEntity,setNewEntity]=useState(false);
  const [data,setData]=useState<Snapshot|null>(null),[error,setError]=useState(""),[refresh,setRefresh]=useState(0);
  const [root,setRoot]=useState(""),[file,setFile]=useState(()=>typeof window==="undefined"?"":new URLSearchParams(window.location.search).get("file")||"");
  const [filters,setFilters]=useState<Filters>(emptyFilters),[page,setPage]=useState(0),[panel,setPanel]=useState(intakeFact?"edge":"");
  const [sel,setSel]=useState(()=>typeof window==="undefined"?"":new URLSearchParams(window.location.search).get("edge")||"");
  const [view,setView]=useState(()=>typeof window==="undefined"?"":new URLSearchParams(window.location.search).get("viewId")||""),[path,setPath]=useState<string[]>([]),[busy,setBusy]=useState(false);
  const landingView=useRef(view);
  const [assetGroup,setAssetGroup]=useState("");
  const abort=useRef<AbortController|null>(null),writing=useRef(false),alive=useRef(true);
  useEffect(()=>{alive.current=true;return ()=>{alive.current=false;};},[]);
  useEffect(()=>{
    if(!intakeFact)return;
    const c=new AbortController();
    const query=new URLSearchParams({projectId,expectedActorId:actorId,view:"desk"});
    request<{actorId:string;facts:ContractMaterial["fact"][]}>("asset-agent?"+query,undefined,c.signal).then(v=>{
      if(c.signal.aborted)return;
      const fact=v.actorId===actorId?v.facts.find(f=>f.id===intakeFact&&f.status!=="rejected"&&
        ((f.kind==="contract"&&f.label==="合同拟投")||(f.kind==="relation"&&f.label==="约定投向"))):undefined;
      const source=fact?.sources.find(s=>s.fileId===intake.get("registerFile")&&s.etag===intake.get("registerVersion")&&s.location===(intake.get("registerLocation")||""));
      if(fact&&source){setMaterial({fact,source});setMaterialError("");}
      else{setMaterial(null);setMaterialError("原引用已换版、已排除或当前不可见，请重新选择材料。");}
    }).catch(err=>{if(!c.signal.aborted){setMaterial(null);setMaterialError(err.message||"合同材料暂不可用");}});
    return ()=>c.abort();
  },[intake,intakeFact,projectId,actorId,request,refresh]);
  useEffect(()=>{
    abort.current?.abort();const c=new AbortController();abort.current=c;
    const q=new URLSearchParams({projectId,expectedActorId:actorId,root,file,...filters,page:String(page),edgeId:sel,viewId:view,
      includeAssets:panel==="assets"?"1":"0",assetGroup});
    request<Snapshot>("investigation?"+q,undefined,c.signal).then(v=>{if(!c.signal.aborted&&v.actorId===actorId){
      setData(v);setError("");if(view&&landingView.current===view){landingView.current="";const saved=v.views.find(x=>x.id===view);if(saved)activate(saved);}
    }})
      .catch(err=>{if(!c.signal.aborted){setError(err.message);setData(null);}});
    return ()=>c.abort();
  },[projectId,actorId,request,root,file,filters,page,sel,view,refresh,assetGroup,panel]);
  const write:Write=async(body,done)=>{
    if(writing.current)return;writing.current=true;setBusy(true);setError("");
    try{const result=await request<{id:string;taskId?:string}>("investigation",{projectId,expectedActorId:actorId,requestId:crypto.randomUUID(),...body});
      if(alive.current){done?.(result);setRefresh(x=>x+1);}
    }catch(err){if(alive.current)setError(err instanceof Error?err.message:"保存失败");}
    finally{writing.current=false;if(alive.current)setBusy(false);}
  };
  function setFocus(id:string){setRoot(id);setPage(0);setView("");setSel("");setFile("");}
  function activate(v:View){setView(v.id);setRoot(v.root);setFilters(v.filters);setPage(0);setSel(v.selected);setPath(v.selection);setFile("");setPanel("");}
  function filter<K extends keyof Filters>(k:K,val:string){setFilters(f=>({...f,[k]:val}));setView("");setPage(0);setSel("");}
  const edge=data?.selected?.id===sel?data.selected:null;
  const ent=(id:string)=>data?.entities.find(e=>e.id===id)?.name||"";
  const choices=view?data?.viewEdges||[]:data?.edges||[];
  const member=data?.canManage;
  const open=(s:string)=>setPanel(p=>p===s?"":s);
  const backMaterial=new URLSearchParams({project:projectId,view:"investigation",assetTab:"local"});
  if(material){backMaterial.set("productId",material.fact.productId);backMaterial.set("factId",material.fact.id);}
  function finishEdge(id:string){
    setSel(id);setPanel("");setNewEntity(false);
    if(!material)return;
    const saved=new URLSearchParams({project:projectId,view:"investigation",register:"1",edge:id});
    window.history.replaceState(window.history.state,"","/workbench/?"+saved+"#relation-register");
  }
  return <section className="iv-desk" aria-label="产品投向调查"><header><div><h2>产品投向调查</h2><span>{data?.views.find(v=>v.id===view)?.title||"关系与依据"}</span></div>
    <div className="iv-tools"><button type="button" onClick={()=>{open("assets");setPage(0);}}>资产核对</button>
    {member&&<><button type="button" onClick={()=>open("entity")}>登记对象</button><button type="button" onClick={()=>open("edge")}>登记关系</button><button type="button" onClick={()=>open("match")}>主体比对</button></>}</div></header>
    {error&&<div role="alert">{error} <button onClick={()=>{setView("");setSel("");setRoot("");setPage(0);setRefresh(x=>x+1);}}>重新打开</button></div>}
    {!error&&!data&&<p role="status">正在读取调查记录…</p>}
    {data&&<fieldset disabled={busy}><legend className="iv-sr">调查记录</legend>
    {intakeFact&&<section className="iv-source" aria-label="合同材料出处"><h3>合同材料出处</h3>
      {material?<><strong>{material.source.name} · {material.source.location||"全件"}</strong>
        <blockquote>{material.source.quote}</blockquote>
        <div className="iv-tools"><a href={materialHref(projectId,"investigation",material.source,backMaterial)} target="_blank" rel="noreferrer">打开原件并写阅卷备注</a>
        <a href={"/workbench/?"+backMaterial}>返回该条材料线索</a></div>
        {member&&panel==="edge"&&<div className="iv-tools"><button type="button" onClick={()=>setRefresh(x=>x+1)}>刷新阅卷备注</button><button type="button" onClick={()=>setNewEntity(x=>!x)}>{newEntity?"收起对象表单":"补建产品或标的"}</button></div>}
        {member&&panel==="edge"&&newEntity&&<EntityForm data={data} write={write} close={()=>setNewEntity(false)}/>}</>
        :materialError?<p role="alert">{materialError} <a href={"/workbench/?"+backMaterial}>查看产品材料</a></p>:<p role="status">正在核对原件版本…</p>}
    </section>}
    {panel==="assets"&&<div className="iv-editor"><Field title="资产归属"><select value={assetGroup} onChange={e=>{setAssetGroup(e.target.value);setPage(0);}}><option value="">全部归属</option>{options(["公司固有","信托项下","归属待核"])}</select></Field>
      {data.assets&&!data.assets.items.length&&<p>当前范围暂无资产。</p>}
      {!!data.assets?.items.length&&<div className="iv-table"><table><thead><tr>{["资产","权属","评估","起拍","成交","最近一笔回款"].map(h=><th key={h}>{h}</th>)}</tr></thead>
      <tbody>{data.assets.items.map(a=><tr key={a.id}><td><button onClick={()=>{setFocus(a.id);setPanel("");}}>{a.name}</button></td><td>{a.ownership}{a.holdings.map(h=><p key={h.id}><button onClick={()=>setSel(h.id)}>{h.owner}</button></p>)}</td>
      {["评估","起拍","成交","回款"].map(k=><td key={k}>{a.latest[k]?<button onClick={()=>setSel(a.latest[k].id)}>{a.latest[k].currency} {a.latest[k].amount}<br/>{a.latest[k].day}</button>:"待核"}</td>)}</tr>)}</tbody></table></div>}
      {data.assets&&data.assets.total>data.pageSize&&<div className="iv-tools"><button disabled={!page} onClick={()=>setPage(page-1)}>上一页资产</button><button disabled={(page+1)*data.pageSize>=data.assets.total} onClick={()=>setPage(page+1)}>下一页资产</button></div>}</div>}
    {member&&panel&&panel!=="assets"&&<div className="iv-editor"><button type="button" onClick={()=>setPanel("")}>收起</button>
      {panel==="entity"&&<EntityForm data={data} write={write} close={()=>setPanel("")}/>}
      {(panel==="edge"&&(!intakeFact||material)||panel==="revise"&&edge)&&<EdgeForm key={panel+sel} data={data} root={root} edge={panel==="revise"?edge||undefined:undefined} material={panel==="edge"?material||undefined:undefined} write={write} done={finishEdge}/>}
      {panel==="match"&&<MatchForm data={data} write={write} project={projectId}/>}</div>}
    <div className="iv-filter">
      <Field title="保存的调查"><select value={view} onChange={e=>{const v=data.views.find(v=>v.id===e.target.value);if(v)activate(v);else{setView("");setPath([]);setSel("");}}}><option value="">自由查阅</option>{data.views.map(v=><option key={v.id} value={v.id}>{v.title}</option>)}</select></Field>
      <Field title="从对象展开"><select value={root} onChange={e=>setFocus(e.target.value)}><option value="">选择起点</option>{data.entities.map(n=><option key={n.id} value={n.id}>{n.name} · {n.kind}{n.ident?" · "+n.ident:""}</option>)}</select></Field>
      <Field title="从原件查找"><select value={file} onChange={e=>{setFile(e.target.value);setSel("");setView("");setRoot("");setPage(0);}}><option value="">选择原件</option>{Array.from(new Map(data.cards.map(c=>[c.fileId,c])).values()).map(c=><option key={c.fileId} value={c.fileId}>{c.name}</option>)}</select></Field>
      <Field title="关系"><select value={filters.kind} onChange={e=>filter("kind",e.target.value)}><option value="">全部关系</option>{options(kinds)}</select></Field>
      <Field title="核验"><select value={filters.state} onChange={e=>filter("state",e.target.value)}><option value="">全部状态</option>{options(states)}</select></Field>
      <Field title="截至"><input type="date" value={filters.asOf} onChange={e=>filter("asOf",e.target.value)}/></Field></div>
    <div className="iv-layout"><div className="iv-canvas"><h3>{view?"已保存路径":root?ent(root):"调查路径"}</h3>
    {view&&member&&<a href={"/workbench/?"+new URLSearchParams({view:"delivery",project:projectId,origin:"investigation",sourceId:view})}>生成底稿</a>}
    {choices.length===0?<div className="iv-empty">{!data.cards.length?"暂无阅卷依据。":!data.entities.length?"暂无调查对象。":root||file?"当前范围暂无关系。":"请选择对象、原件或已保存的调查。"} <a href={"/workbench/?"+new URLSearchParams({view:"project-files",project:projectId})}>项目资料</a></div>:<>
      <RelationDiagram edges={choices} root={root} entities={data.entities} selected={sel} pick={setSel} expand={setFocus}/>
      <details open><summary>关系明细</summary><div className="iv-table"><table><thead><tr><th>起点 / 终点</th><th>关系</th><th>发生日</th><th>核验</th><th>依据</th></tr></thead><tbody>{choices.map(e=><tr key={e.id}><td>{ent(e.leftId)} → {ent(e.rightId)}</td><td>{e.kind}</td><td>{e.start||"待核"}</td><td>{e.stale?"需重核":e.state}</td><td><button type="button" onClick={()=>setSel(e.id)}>查阅 {e.refs.length}</button></td></tr>)}</tbody></table></div></details>
      {!view&&data.total>data.pageSize&&<div className="iv-tools"><button disabled={!page} onClick={()=>setPage(page-1)}>上一页</button><span>第 {page+1} 页 · 共 {data.total} 条</span><button disabled={(page+1)*data.pageSize>=data.total} onClick={()=>setPage(page+1)}>下一页</button></div>}</>}
    {member&&path.length>0&&<form className="iv-save" onSubmit={e=>{e.preventDefault();const vals=entries(e.currentTarget);
      const currentRoot=root||edge?.leftId||choices[0]?.leftId;if(!currentRoot)return;
      void write({action:"save-view",...vals,root:currentRoot,selection:path,selected:path.includes(sel)?sel:path[0],...filters},r=>setView(r.id));}}>
      <Field title={`保存所选 ${path.length} 段关系`}><input name="title" placeholder="要查清什么问题？" maxLength={200} required/></Field><button>保存调查视角</button><button type="button" onClick={()=>setPath([])}>清空所选</button></form>}
    </div><aside aria-live="polite"><h3>{edge?edge.kind:"关系依据"}</h3>{!edge?<p>选择一段关系后查看原件与核验记录。</p>:<>
      <b>{ent(edge.leftId)} → {ent(edge.rightId)}</b><p>{edge.summary}</p><dl><dt>核验</dt><dd>{edge.stale?"原件已换版，需重核":edge.state} · {edge.actorName}</dd><dt>期间</dt><dd>{edge.start||"待补"}{edge.end?" 至 "+edge.end:""}</dd>
      {edge.contractReference&&<><dt>合同编号或分笔标识</dt><dd>{edge.contractReference}</dd></>}
      {edge.amount&&<><dt>{edge.kind==="合同拟投"?contractBases[edge.amountBasis||"unknown"]:"材料载明"}</dt><dd>{edge.currency} {edge.amount}</dd></>}{edge.kind==="权属"&&<><dt>财产归属</dt><dd>{edge.ownership}</dd></>}</dl>
      {edge.refs.map(c=><Source key={c.id} project={projectId} card={c}/>)}
      {member&&<div className="iv-tools"><button type="button" onClick={()=>setPath(p=>p.includes(edge.id)?p.filter(id=>id!==edge.id):[...p,edge.id])}>{path.includes(edge.id)?"移出所选":"加入所选路径"}</button><button type="button" onClick={()=>open("revise")}>修订判断</button></div>}
      {edge.gap&&<div className="iv-gap"><h4>调查断点</h4><p>{edge.gap}</p>{edge.taskId?<a href={"/workbench/?"+new URLSearchParams({project:projectId,view:"followup",task:edge.taskId})}>查看补证待办</a>:member&&<form onSubmit={e=>{e.preventDefault();void write({action:"task",id:edge.id,version:edge.version,...entries(e.currentTarget)});}}>
        <Field title="经办人"><select name="assigneeId" required>{data.assignees.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></Field><Field title="截止日期"><input name="dueDate" type="date" required/></Field><button>建补证待办</button></form>}</div>}
      <details><summary>核验经过</summary>{data.history.map((h,i)=><p key={i}>{h.at.slice(0,10)} · {h.actor}<br/>{h.detail}</p>)}</details>
    </>}</aside></div></fieldset>}</section>;
}
