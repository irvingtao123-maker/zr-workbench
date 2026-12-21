import type {Fact,Product,PublicHit} from "./asset-agent-model";

export type Node={id:string;name:string;kind:string};
export type MaterialEdge={id:string;kind:string;leftId:string;rightId:string;state:string;stale:boolean};
export type PublicEdge={id:string;name:string;reason:string;source:PublicHit};
export type Entity=Node&{ident:string;canonical:string;noteId:string};
export type Card={material?:boolean;id:string;name:string;fileId:string;etag:string;location:string;quote:string;note:string;stale:boolean};
export type Link=MaterialEdge&{materialFact?:string;summary:string;start:string;end:string;rawLeftId:string;rawRightId:string;support:string[];counter:string[]};
export type Network={actorId:string;entities:Entity[];edges:Link[];cards:Record<string,Card>};
const states:Record<string,string>={confirmed:"已核",candidate:"待核",conflict:"有争议"};
const namedRoles:Record<string,string>={"担保":"列明担保方","融资":"列明融资方","受托管理":"列明受托人","受益权转让":"列明受让方"};

export function materialGraph(product:Product,facts:Fact[],external:PublicEdge[]){
  const nodes=new Map<string,Node>([[product.id,{id:product.id,name:product.name,kind:"产品"}]]);
  const edges:MaterialEdge[]=[];
  // A cited name identifies this mention only. It does not establish legal identity across files.
  for(const f of facts){
    if(f.productId!==product.id||!["relation","contract"].includes(f.kind)||!f.target||!f.sources.length||!states[f.status])continue;
    const isProduct=f.subject===product.name||!f.subject&&f.kind==="contract";
    if(!isProduct&&!f.subject)continue;
    const leftId=isProduct?product.id:f.id+":left",rightId=f.id+":right";
    if(!isProduct)nodes.set(leftId,{id:leftId,name:f.subject,kind:"材料记载"});
    nodes.set(rightId,{id:rightId,name:f.target,kind:"材料记载"});
    const label=f.kind==="contract"&&!f.subject?"合同载明标的":namedRoles[f.label]||f.label;
    edges.push({id:f.id,leftId,rightId,kind:label,state:states[f.status],stale:false});
  }
  for(const hit of external){
    const rightId=hit.id+":right";
    nodes.set(rightId,{id:rightId,name:hit.name,kind:"公开披露"});
    edges.push({id:hit.id,leftId:product.id,rightId,kind:"披露中提及",state:"待核",stale:false});
  }
  return {nodes,edges};
}

export function materialTerms(products:Product[],facts:Fact[]){
  const known=new Map(products.map(p=>[p.id,p]));
  const matches=new Map<string,Map<string,Fact[]>>();
  for(const f of facts){
    const name=f.target.trim();
    if(!name||!known.has(f.productId)||!states[f.status]||!f.sources.length||!["relation","contract"].includes(f.kind))continue;
    const byProduct=matches.get(name)??new Map<string,Fact[]>();
    matches.set(name,byProduct);
    const rows=byProduct.get(f.productId)??[];
    byProduct.set(f.productId,rows);rows.push(f);
  }
  return [...matches].sort(([a,x],[b,y])=>y.size-x.size||a.localeCompare(b,"zh-CN"));
}

// 同一个视图同时读取人工底稿和有版本依据的产品关系。不能用名称串联不同的对象。
export function withEvidence(network:Network,products:Product[],facts:Fact[]):Network{
  const entities=new Map(network.entities.map(n=>[n.id,n]));
  const cards={...network.cards},edges=[...network.edges],links=new Map<string,Link>();
  const known=new Map(products.map(p=>[p.id,p]));
  for(const f of facts){
    const p=known.get(f.productId);
    if(f.kind!=="relation"||!f.targetKey||!f.target||!f.sources.length||!p||p.ambiguous||!states[f.status])continue;
    const rightId="material-"+f.targetKey,leftId=p.id;
    const support=[...f.sources,...(f.attributionSources||[])].map((src,i)=>{
      const id="material-"+f.id+"-"+i;
      cards[id]={...src,id,note:"",material:true,stale:false};
      return id;
    });
    if(!entities.has(leftId)){
      entities.set(leftId,{id:leftId,canonical:leftId,kind:"产品",name:[p.name,p.term].filter(Boolean).join(" · "),ident:p.code||"",noteId:support[0]});
    }
    if(!entities.has(rightId)){
      entities.set(rightId,{id:rightId,canonical:rightId,kind:f.label,name:f.target,ident:f.reference||"",noteId:support[0]});
    }
    const key=JSON.stringify([leftId,rightId,f.label,f.status]);
    const current=links.get(key);
    if(current){current.support.push(...support);continue;}
    links.set(key,{id:"material-"+f.id,leftId,rightId,rawLeftId:leftId,rawRightId:rightId,kind:f.label,
      state:states[f.status],stale:false,summary:p.name+" · "+f.label+" · "+f.target,start:f.date||"",end:"",
      support,counter:[],materialFact:f.id});
  }
  return {...network,entities:[...entities.values()],cards,edges:[...edges,...links.values()]};
}

export function networkIndex(data:Network,includePending:boolean){
  const nodes=new Map(data.entities.filter(n=>n.id===n.canonical).map(n=>[n.id,n]));
  const edges=data.edges.filter(e=>includePending||e.state==="已核"&&!e.stale);
  const incoming=new Map<string,Set<string>>();
  for(const e of edges){
    if(e.leftId===e.rightId||nodes.get(e.leftId)?.kind!=="产品"||(!e.materialFact&&!["合同拟投","权属"].includes(e.kind)))continue;
    const key=JSON.stringify([e.rightId,e.kind]);
    const owners=incoming.get(key)??new Set<string>();owners.add(e.leftId);incoming.set(key,owners);
  }
  const shared=[...new Set([...incoming].filter(([,owners])=>owners.size>1).map(([key])=>JSON.parse(key)[0] as string))];
  const direct=edges.filter(e=>e.leftId!==e.rightId&&e.kind==="合同拟投"&&nodes.get(e.leftId)?.kind==="产品"&&nodes.get(e.rightId)?.kind==="产品");
  return {nodes,edges,shared,direct};
}

export function linksAround(edges:Link[],root:string,depth:number){
  const first=edges.filter(e=>e.leftId===root||e.rightId===root);
  if(depth===1)return first;
  const seen=new Set(first.map(e=>e.id));
  const near=new Set(first.flatMap(e=>[e.leftId,e.rightId]));
  return [...first,...edges.filter(e=>!seen.has(e.id)&&(near.has(e.leftId)||near.has(e.rightId)))];
}
