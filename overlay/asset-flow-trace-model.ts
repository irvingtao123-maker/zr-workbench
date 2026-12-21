import type {Fact,Product,Source} from "./asset-agent-model";

export type TraceGroup={id:string;product:string;reference:string;facts:Fact[];proofs:Source[];issue:string};
export type AccountLane={id:string;product:string;payer:string;payee:string;groups:TraceGroup[]};
const cash=new Set(["income","expense","internal","refund-in","refund-out"]);
const key=(...parts:string[])=>JSON.stringify(parts);
const refText=(value:string)=>value.normalize("NFKC").trim();
const amountKey=(v:string)=>/^\d+(?:\.\d+)?$/.test(v)?v.replace(/^0+(?=\d)/,"").replace(/(\.\d*?)0+$/,"$1").replace(/\.$/,""):v;
export const accountId=(product:string,name:string)=>key(product,name);

export function accountTrace(facts:Fact[],products:Product[],filterProduct=""){
  const catalog=new Map(products.map(p=>[p.id,p]));
  const groups=new Map<string,TraceGroup>();
  for(const f of new Map(facts.map(f=>[f.id,f])).values()){
    if(!cash.has(f.kind)||f.status==="rejected"||!f.sources?.length||filterProduct&&f.productId!==filterProduct)continue;
    const reference=refText(f.reference||"");
    const id=reference&&f.productId?key("ref",f.productId,reference):key("fact",f.id);
    const g=groups.get(id)||{id,product:f.productId,reference,facts:[],proofs:[],issue:""} as TraceGroup;
    g.facts.push(f);groups.set(id,g);
  }
  const lanes=new Map<string,AccountLane>(),unresolved:TraceGroup[]=[];
  for(const g of groups.values()){
    const f=g.facts[0];
    const signatures=new Set(g.facts.map(x=>key(x.date,x.subject,x.target,x.currency,amountKey(x.amount),x.kind)));
    const proofKey=(s:Source)=>key(s.fileId,s.etag,s.location,s.quote);
    g.proofs=[...new Map(g.facts.flatMap(x=>x.sources).map(s=>[proofKey(s),s])).values()];
    if(signatures.size>1)g.issue="同号记载有差异";
    else if(g.facts.length>1&&(!f.date||!f.currency||!f.amount))g.issue="同号记录要素待补";
    else if(g.facts.some(x=>x.status==="conflict"))g.issue="凭证有争议";
    else if(!g.product||!catalog.has(g.product)||catalog.get(g.product)?.ambiguous||g.facts.some(x=>x.attributionBlocked))g.issue="产品归属待核";
    else if(!f.subject||!f.target)g.issue="收付账户待补";
    if(g.issue){unresolved.push(g);continue;}
    const id=key(g.product,f.subject,f.target);
    const lane=lanes.get(id)||{id,product:g.product,payer:f.subject,payee:f.target,groups:[]};
    lane.groups.push(g);lanes.set(id,lane);
  }
  const order=(a:TraceGroup,b:TraceGroup)=>(b.facts[0].date||"").localeCompare(a.facts[0].date||"")||a.id.localeCompare(b.id);
  for(const lane of lanes.values())lane.groups.sort(order);
  return {lanes:[...lanes.values()].sort((a,b)=>b.groups.length-a.groups.length||a.id.localeCompare(b.id)),unresolved:unresolved.sort(order),groups};
}
