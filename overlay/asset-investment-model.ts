import type {Fact,Product,Source} from "./asset-agent-model";
import type {Card,Link,Network,Node} from "./asset-relation-model";
import type {FlowEdge} from "./asset-register";

export type InvestmentRecord={id:string;origin:"register"|"material";status:string;summary:string;amount:string;currency:string;
  sources:Source[];counterSources:Source[];productId?:string;date?:string;end?:string;contractReference?:string;amountBasis?:"committed"|"ceiling"|"unknown"};
export type InvestmentGap={id:string;from:Node;to:Node|null;reason:string;records:InvestmentRecord[]};
export type ClueEdge=FlowEdge&{gapIds:string[];sourceId:string;targetId:string|null};
export type InvestmentRoute={id:string;from:Node;to:Node;amount:bigint;records:InvestmentRecord[]};
type PricedLink=Link&{amount?:string;currency?:string;contractReference?:string;amountBasis?:"committed"|"ceiling"|"unknown"};
type Options={currency?:string;sourceId?:string;targetId?:string;asOf?:string};
type Leg={from:Node;to:Node;record:InvestmentRecord};
const key=(...parts:string[])=>JSON.stringify(parts);
const numeric=/^\d{1,19}(?:\.\d{1,9})?$/;
const currencyCode=/^[A-Z]{3}$/;
const excerptStates:Record<string,string>={confirmed:"已核摘录",conflict:"有争议",candidate:"待核摘录"};
const sortNodes=(a:Node,b:Node)=>a.name.localeCompare(b.name,"zh-CN")||a.id.localeCompare(b.id);
const byId=<T extends {id:string}>(items:T[])=>new Map(items.map(item=>[item.id,item]));
const proof=(card:Card):Source=>({fileId:card.fileId,etag:card.etag,location:card.location,quote:card.quote,name:card.name});

function productIdentities(network:Network,products:Product[]){
  // A registry UUID and an extracted product ID are distinct. Only a unique exact code
  // accompanied by the same accessible version links the two namespaces.
  const candidates=new Map<string,Set<string>>();
  const entitiesFor=new Map<string,Set<string>>();
  const byCode=new Map<string,Product[]>();
  for(const p of products){
    if(p.ambiguous||!p.code)continue;
    const matching=byCode.get(p.code)||[];matching.push(p);byCode.set(p.code,matching);
  }
  for(const entity of network.entities){
    if(entity.kind!=="产品"||!entity.ident)continue;
    const card=network.cards[entity.noteId];
    if(!card||card.stale)continue;
    for(const p of byCode.get(entity.ident)||[]){
      if(!p.sources.some(s=>s.fileId===card.fileId&&s.etag===card.etag))continue;
      const ids=candidates.get(entity.canonical)??new Set();
      const entities=entitiesFor.get(p.id)??new Set();
      ids.add(p.id);entities.add(entity.canonical);
      candidates.set(entity.canonical,ids);entitiesFor.set(p.id,entities);
    }
  }
  const byEntity=new Map<string,string>(),byProduct=new Map<string,string>();
  for(const [entity,ids] of candidates){
    const id=[...ids][0];
    if(ids.size===1&&entitiesFor.get(id)?.size===1){byEntity.set(entity,id);byProduct.set(id,entity);}
  }
  return {byEntity,byProduct};
}

function reviewed(edge:PricedLink,network:Network){
  return edge.state==="已核"&&!edge.stale&&edge.support.length>0&&edge.support.every(id=>{
    const card=network.cards[id];return card&&!card.stale&&card.fileId&&card.etag;
  });
}

function relevantLinks(network:Network,entities:Map<string,Node>,day?:string){
  const links=[...byId(network.edges as PricedLink[]).values()].filter(e=>e.kind==="合同拟投"&&e.state!=="已排除"&&
    (!day||!(e.start&&e.start>day||e.end&&e.end<day)));
  const outgoing=new Map<string,PricedLink[]>();
  for(const e of links){const group=outgoing.get(e.leftId)||[];group.push(e);outgoing.set(e.leftId,group);}
  const queue=[...entities.values()].filter(n=>n.kind==="产品").map(n=>n.id);
  const seen=new Set(queue);
  for(let i=0;i<queue.length;i++){
    for(const e of outgoing.get(queue[i])||[]){
      if(entities.get(e.rightId)?.kind!=="主体"||seen.has(e.rightId)||!reviewed(e,network)||(day&&!e.start))continue;
      seen.add(e.rightId);queue.push(e.rightId);
    }
  }
  return links.filter(e=>seen.has(e.leftId));
}

export function chartEntityId(chartId:string){return chartId.slice(chartId.indexOf(":")+1);}

function clueDiagram(gaps:InvestmentGap[]):ClueEdge[]{
  const bands=new Map<string,ClueEdge>();
  for(const gap of gaps){
    const targetId=gap.to?.id??null;
    const id=JSON.stringify(["clue",gap.from.id,targetId]);
    let band=bands.get(id);
    if(!band){
      // A product limit with no named destination stays in its own unresolved bucket.
      band={id,sourceId:gap.from.id,targetId,gapIds:[],amount:0n,movements:[],
        from:{id:"out:"+gap.from.id,label:gap.from.name,depth:0},
        to:{id:targetId===null?"missing:"+gap.from.id:"in:"+targetId,label:gap.to?.name||"标的待核",depth:1}};
      bands.set(id,band);
    }
    band.gapIds.push(gap.id);
    band.amount+=1n;
  }
  return [...bands.values()];
}

function diagram(routes:InvestmentRoute[]){
  const incoming=new Map<string,number>(),outgoing=new Map<string,string[]>();
  const nodes=new Map<string,Node>();
  for(const {from,to} of routes){
    incoming.set(to.id,(incoming.get(to.id)||0)+1);
    const group=outgoing.get(from.id)||[];group.push(to.id);outgoing.set(from.id,group);
    nodes.set(from.id,from);nodes.set(to.id,to);
  }
  const boundaries=[...nodes.values()].filter(n=>incoming.has(n.id)&&outgoing.has(n.id)).sort(sortNodes);
  const roots=[...nodes.keys()].filter(id=>!incoming.has(id));
  const queue=[...roots],levels=new Map(roots.map(id=>[id,0]));
  for(let i=0;i<queue.length;i++){
    const here=queue[i];
    for(const next of outgoing.get(here)||[]){
      levels.set(next,Math.max(levels.get(next)||0,levels.get(here)!+1));
      const count=incoming.get(next)!-1;incoming.set(next,count);
      if(!count)queue.push(next);
    }
  }
  const layout=queue.length<nodes.size?"cyclic":boundaries.length?"layered":"direct";
  // A middle vehicle receives one contract and signs another. Do not join the
  // ribbons across that vehicle without an explicit downstream allocation.
  const boundaryIds=new Set(boundaries.map(n=>n.id));
  const edges:FlowEdge[]=routes.map(({id,from,to,amount})=>({
    id,amount,movements:[],
    from:{id:"out:"+from.id,label:from.name+(boundaryIds.has(from.id)?" · 另订合同":""),depth:layout==="layered"?levels.get(from.id)!:0},
    to:{id:"in:"+to.id,label:to.name+(boundaryIds.has(to.id)?" · 受投":""),depth:layout==="layered"?levels.get(to.id)!:1}
  }));
  return {layout,roots,edges,boundaries};
}

export function investmentDistribution(network:Network,products:Product[],facts:Fact[],options:Options={}){
  const entities=byId(network.entities.filter(n=>n.canonical===n.id));
  const identities=productIdentities(network,products);
  const allGaps:InvestmentGap[]=[],legsByPair=new Map<string,Leg[]>();
  for(const e of relevantLinks(network,entities,options.asOf)){
    const from=entities.get(e.leftId),to=entities.get(e.rightId);
    if(!from||!to)continue;
    const read=(ids:string[])=>ids.flatMap(id=>network.cards[id]?[proof(network.cards[id])]:[]);
    const record:InvestmentRecord={id:e.id,origin:"register",summary:e.summary,status:e.state,date:e.start,end:e.end,
      amount:e.amount||"",currency:e.currency||"",contractReference:e.contractReference?.trim()||"",amountBasis:e.amountBasis||"unknown",
      sources:read(e.support),counterSources:read(e.counter),productId:identities.byEntity.get(from.id)};
    let reason="";
    if(record.amountBasis==="ceiling")reason="合同上限，尚无分标的约定金额";
    else if(from.id===to.id)reason="两端归为同一对象，待核投资关系";
    else if(to.kind==="账户")reason="待核账户对应的投资标的";
    else if(e.stale)reason="引用原件已换版，待重新核对";
    else if(!reviewed(e,network))reason=e.state==="有争议"?"投向依据有争议":"合同关系或依据待核";
    else if(options.asOf&&!e.start)reason="生效日期待核";
    else if(!record.amount)reason="合同未列可核金额";
    else if(record.amountBasis!=="committed")reason="待核该金额是否为给此标的的合同拟投额";
    else if(!numeric.test(record.amount)||!currencyCode.test(record.currency))reason="金额或币种待核";
    else if(/^0+(?:\.0+)?$/.test(record.amount))reason="合同列示零金额";
    if(reason){allGaps.push({id:key("register",e.id),from,to,reason,records:[record]});continue;}
    const pair=key(from.id,to.id,record.currency);
    const group=legsByPair.get(pair)||[];
    group.push({from,to,record});legsByPair.set(pair,group);
  }
  const eligible:Leg[]=[];
  for(const [pair,group] of legsByPair){
    if(group.length>1&&group.some(row=>!row.record.contractReference)){
      allGaps.push({id:key("unresolved",pair),from:group[0].from,to:group[0].to,reason:"同一投向有多条登记，待核独立合同编号",records:group.map(r=>r.record)});
      continue;
    }
    const contracts=new Map<string,Leg[]>();
    for(const row of group){
      const number=row.record.contractReference?.normalize("NFKC").replace(/\s+/gu," ").trim()||row.record.id;
      const matching=contracts.get(number)||[];matching.push(row);contracts.set(number,matching);
    }
    for(const [number,rows] of contracts){
      if(rows.length===1){eligible.push(rows[0]);continue;}
      allGaps.push({id:key("duplicate",pair,number),from:rows[0].from,to:rows[0].to,reason:"同一合同编号有重复登记，待核版本",records:rows.map(r=>r.record)});
    }
  }
  const catalog=byId(products);
  for(const f of byId(facts).values()){
    if(f.status==="rejected"||!f.sources.length||!(f.kind==="contract"&&f.label==="合同拟投"||f.kind==="relation"&&f.label==="约定投向"))continue;
    const product=catalog.get(f.productId);
    const owner=product&&identities.byProduct.get(product.id);
    const anotherParty=product&&f.subject&&f.subject!==product.name;
    const from=anotherParty?{id:"material-source:"+f.id,name:f.subject,kind:"原文称谓"}:
      owner?entities.get(owner)!:product?{id:"product:"+product.id,name:product.name,kind:"产品"}:
      {id:"unknown:"+f.id,name:"产品待归属",kind:"待核"};
    // The mention's identity is local to this fact. Its name cannot join target nodes across products.
    const to=f.target?{id:"mention:"+f.id,name:f.target,kind:"原文称谓"}:null;
    const status=excerptStates[f.status]||"待核摘录";
    const ceiling=f.amountBasis==="ceiling";
    const reason=ceiling?"合同上限，尚无分标的约定金额":!product||f.attributionBlocked||anotherParty?"产品归属待核":!to?"合同金额与标的待配对":
      !f.amount?"原文投向未列可核金额":"标的身份与合同登记待核";
    const record:InvestmentRecord={id:f.id,origin:"material",productId:product?.id,status,summary:f.label,
      amount:f.amount,currency:f.currency,date:f.date,sources:f.sources,counterSources:[],...(ceiling?{amountBasis:"ceiling" as const}:{})};
    allGaps.push({id:key("material",f.id),from,to,reason,records:[record]});
  }

  const candidates=[...eligible,...allGaps];
  const sources=[...byId(candidates.map(x=>x.from)).values()].sort(sortNodes);
  const targets=[...byId(candidates.flatMap(x=>x.to?[x.to]:[])).values()].sort(sortNodes);
  const match=(r:{from:Node;to:Node|null})=>(!options.sourceId||r.from.id===options.sourceId)&&(!options.targetId||r.to?.id===options.targetId);
  const legs=eligible.filter(match);
  const currencies=[...new Set(legs.map(r=>r.record.currency))].sort();
  const currency=options.currency|| (currencies.includes("CNY")?"CNY":currencies[0])||"";
  const local=legs.filter(r=>r.record.currency===currency);
  const gaps=allGaps.filter(match);
  const scale=local.reduce((digits,r)=>Math.max(digits,r.record.amount.split(".")[1]?.length||0),2);
  const pairs=new Map<string,InvestmentRoute>();
  for(const {from,to,record} of local){
    const id=key(from.id,to.id,currency);
    const route=pairs.get(id)||{id,from,to,amount:0n,records:[]};
    const [integer,fraction=""]=record.amount.split(".");
    route.amount+=BigInt(integer+fraction.padEnd(scale,"0"));
    route.records.push(record);pairs.set(id,route);
  }
  const routes=[...pairs.values()].sort((a,b)=>a.amount===b.amount?a.id.localeCompare(b.id):a.amount>b.amount?-1:1);
  const {edges,boundaries,layout,roots}=diagram(routes);
  let sourceTotal:bigint|null=null;
  if(routes.length&&(options.sourceId||options.targetId||layout!=="cyclic")){
    const firstLayer=new Set(roots);
    sourceTotal=routes.reduce((sum,r)=>sum+(options.sourceId||options.targetId||firstLayer.has(r.from.id)?r.amount:0n),0n);
  }
  return {currencies,currency,scale,sources,targets,routes,gaps,clueEdges:clueDiagram(gaps),edges,boundaries,layout,sourceTotal};
}
