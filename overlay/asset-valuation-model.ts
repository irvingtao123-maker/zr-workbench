import type {Fact,Product} from "./asset-agent-model";

const basisOrder=["账面价值","评估值","挂牌价","起拍价","成交价"];
const disposalPrices=new Set(["挂牌价","起拍价","成交价"]);
type Series={key:string;basis:string;currency:string;periods:Map<string,Fact[]>};
export type ValuedAsset={key:string;name:string;owner:string;records:Fact[];series:Series[];dates:string[];lastDate:string;files:number};

function knownDate(value:string){
  if(!/^\d{4}-\d{2}-\d{2}$/.test(value))return "";
  const stamp=Date.parse(value+"T00:00:00Z");
  return Number.isFinite(stamp)&&new Date(stamp).toISOString().slice(0,10)===value?value:"";
}

export function valuationDate(f:Fact){return knownDate(f.date||"");}

function identity(f:Fact){
  const name=f.subject||f.target;
  const owner=f.ownership==="公司固有"?"company":f.productId&&!f.attributionBlocked?"product:"+f.productId:"unassigned";
  // An unassigned name is only meaningful in its own source file.
  return JSON.stringify([owner,name||f.id,owner==="unassigned"?(f.sources[0]?.fileId||f.id):""]);
}

function makeAsset(key:string,records:Fact[],products:Map<string,string>):ValuedAsset{
  const first=records[0],lanes=new Map<string,Series>(),days=new Set<string>(),files=new Set<string>();
  for(const f of records){
    const basis=f.label||"口径待核",currency=f.currency||"",id=JSON.stringify([basis,currency]);
    const lane=lanes.get(id)||{key:id,basis,currency,periods:new Map<string,Fact[]>()};
    const day=valuationDate(f),observations=lane.periods.get(day)||[];
    observations.push(f);lane.periods.set(day,observations);lanes.set(id,lane);
    days.add(day);for(const source of f.sources)if(source.fileId)files.add(source.fileId);
  }
  const rank=(label:string)=>basisOrder.includes(label)?basisOrder.indexOf(label):basisOrder.length;
  const series=[...lanes.values()].sort((a,b)=>rank(a.basis)-rank(b.basis)||a.basis.localeCompare(b.basis,"zh")||a.currency.localeCompare(b.currency));
  const dates=[...days].filter(Boolean).sort(),lastDate=dates.at(-1)||"";
  if(days.has(""))dates.push("");
  const owner=first.ownership==="公司固有"?"公司固有":first.attributionBlocked?"归属待核":products.get(first.productId)||first.ownership||"归属待核";
  return {key,name:first.subject||first.target||"标的待核",owner,records,series,dates,lastDate,files:files.size};
}

export function valuationAssets(facts:Fact[],products:Product[]){
  const groups=new Map<string,Fact[]>(),seen=new Set<string>();
  for(const f of facts){
    if(f.status==="rejected"||seen.has(f.id)||!(f.kind==="valuation"||(f.kind==="disposal"&&disposalPrices.has(f.label))))continue;
    seen.add(f.id);
    const key=identity(f),group=groups.get(key)||[];
    group.push(f);groups.set(key,group);
  }
  const names=new Map(products.map(p=>[p.id,p.name]));
  return [...groups].map(([key,rows])=>makeAsset(key,rows,names)).sort((a,b)=>
    b.lastDate.localeCompare(a.lastDate)||a.name.localeCompare(b.name,"zh")||a.key.localeCompare(b.key));
}

export function competingValues(rows:Fact[]){
  const comparable=rows.map(f=>f.amount).filter(a=>/^\d+(?:\.\d+)?$/.test(a));
  const normalized=comparable.map(v=>{
    const [whole,part=""]=v.split(".");
    return whole.replace(/^0+(?=\d)/,"")+"."+part.replace(/0+$/,"");
  });
  return new Set(normalized).size>1;
}
