import type {FlowEdge} from "./asset-register";

export type Source={fileId:string;etag:string;name:string;path?:string;location:string;quote:string};
export type Fact={id:string;productId:string;kind:string;label:string;subject:string;target:string;amount:string;currency:string;date:string;reference:string;status:string;reviewedBy?:string;ledgerTransactionId?:string;ownership?:string;supplementSources?:Source[];attributionSources?:Source[];sources:Source[]};
export type Product={id:string;name:string;issuer?:string;term?:string;code?:string;ambiguous?:boolean;sources:Source[]};
export type PublicHit={id:string;title:string;url:string;publisher:string;publishedAt:string;retrievedAt:string;page:number;quote:string;matchedTerm:string;change?:"new"|"updated"|"previous";contribution?:string;findings?:{kind:string;page:number;quote:string}[]};
export type Research={revision?:number;enabled:boolean;query:string;state:string;checkedAt:string;detail:string;terms?:string[];results?:{sources?:PublicHit[];nextTerms?:{name:string;sourceId:string;reason:string;page?:number}[];notices?:string[]}};
export type Snapshot={products:Product[];facts:Fact[];files:{fileId:string;etag:string;name:string;path?:string;status:string;error:string;warnings?:string[]}[];unassigned:number;
  modelFiles?:Record<string,{enabled:boolean;state:string;model:string;revision?:number}>;canManageResearch:boolean;canEdit:boolean;assignees:{id:string;name:string}[];publicResearch:Record<string,Research>;gapTasks:Record<string,string>};
export type AssetSection="investigation"|"asset"|"valuation"|"flow";
export const isAssetSection=(view:string):view is AssetSection=>["investigation","asset","valuation","flow"].includes(view);
export const cashKinds=["income","expense","internal"];
export const states:Record<string,string>={candidate:"待核",confirmed:"已核",conflict:"有冲突",rejected:"已排除"};
export function sourceHref(project:string,section:AssetSection,source:Source,params:URLSearchParams){
  const url=new URLSearchParams({view:"project-files",project,file:source.fileId,etag:source.etag,location:source.location,fromAsset:section});
  for(const key of ["productId","factId","assetTab","flowCurrency","flowStart","flowEnd","cashRoute","flowList","assetState","assetDate","assetScope","graphFocus","graphPage"]){
    const value=params.get(key);if(value)url.set(key,value);
  }
  return "/workbench/?"+url;
}
export function money(value:string){
  return String(value||"").replace(/^[+-]?\d+/,whole=>whole.replace(/\B(?=(\d{3})+(?!\d))/g,","));
}
export function cashPaths(facts:Fact[],currency:string,start:string,end:string){
  const valid=facts.filter(f=>cashKinds.includes(f.kind)&&f.status==="confirmed"&&f.subject&&f.target&&
    f.currency===currency&&(!start||f.date&&f.date>=start)&&(!end||f.date&&f.date<=end)&&/^\d+(\.\d{1,9})?$/.test(f.amount));
  const scale=valid.reduce((n,f)=>Math.max(n,(f.amount.split(".")[1]||"").length),0);
  const groups=new Map<string,{edge:FlowEdge;rows:Fact[]}>();
  for(const fact of valid){
    const id=JSON.stringify([fact.kind,fact.subject,fact.target,currency]);
    const [whole,fraction=""]=fact.amount.split(".");
    const minor=BigInt(whole+fraction.padEnd(scale,"0"));
    if(minor===0n)continue;
    if(!groups.has(id))groups.set(id,{edge:{id,from:{id:"payer:"+fact.subject,label:fact.subject,depth:0},to:{id:"payee:"+fact.target,label:fact.target,depth:1},amount:0n,movements:[]},rows:[]});
    const group=groups.get(id)!;group.edge.amount+=minor;group.rows.push(fact);
  }
  return {scale,groups:Array.from(groups.values())};
}
export function scaledAmount(amount:bigint,scale:number){
  const digits=amount.toString().padStart(scale+1,"0");
  return money(scale?digits.slice(0,-scale)+"."+digits.slice(-scale):digits);
}
