import type {FlowEdge} from "./asset-register";

export type Source={fileId:string;etag:string;name:string;path?:string;location:string;quote:string};
export type Fact={id:string;targetKey?:string;productId:string;kind:string;label:string;subject:string;target:string;amount:string;amountBasis?:"ceiling"|"committed"|"unknown";currency:string;date:string;reference:string;status:string;reviewedBy?:string;ledgerTransactionId?:string;officialEntryId?:string;ownership?:string;attributionBlocked?:boolean;supplementSources?:Source[];attributionSources?:Source[];sources:Source[]};
export const factLabel = (fact:Fact) => fact.kind==="contract"&&fact.amountBasis==="ceiling"?"合同投资上限":fact.label;
export type Product={id:string;name:string;displayName?:string;reviewStatus?:string;issuer?:string;term?:string;code?:string;ambiguous?:boolean;sources:Source[];basis?:string;identityVersion?:string;aliases?:{id:string;name:string;reason:string;actor:string;at:string}[]};
export type PublicHit={alertId?:string;alertKind?:"new"|"updated"|"expired"|"duplicate";sourceCount?:number;task?:{id:string;state:string;assigneeName:string;conclusion?:string};id:string;title:string;url:string;publisher:string;publishedAt:string;retrievedAt:string;page:number;quote:string;matchedTerm:string;sha256?:string;decision?:"accept"|"dismiss";taskId?:string;change?:"new"|"updated"|"previous";contribution?:string;findings?:{kind:string;page:number;quote:string}[]};
export type Research={expires?:number;oneShot?:boolean;nextAt?:number;revision?:number;enabled:boolean;query:string;state:string;checkedAt:string;detail:string;terms?:string[];runs?:{at:string;state:string;added:number}[];results?:{sources?:PublicHit[];nextTerms?:{name:string;sourceId:string;reason:string;page?:number}[];notices?:string[]}};
export type Snapshot={products:Product[];facts:Fact[];files:{fileId:string;etag:string;name:string;path?:string;status:string;error:string;warnings?:string[]}[];unassigned:number;
  modelFiles?:Record<string,{enabled:boolean;state:string;model:string;revision?:number}>;canManageResearch:boolean;canEdit:boolean;canPostCash?:boolean;assignees:{id:string;name:string}[];publicResearch:Record<string,Research>;gapTasks:Record<string,string>;linkedTasks?:Record<string,{task:string;title:string;assigneeId:string;dueDate:string;state:string}>};
export type ProjectField={id:string;productId:string;category:string;label:string;unit:string;day:string;value:string;original:string;status:string;conflict:boolean;businessId:string;revision:number;sources:Source[];history:{status:string;value:string;actor:string;reason:string;at:string}[]};
export type DeskSnapshot=Omit<Snapshot,"files"|"modelFiles"> & {fields?:ProjectField[]};
export type AssetSection="investigation"|"asset"|"valuation"|"flow";
export const isAssetSection=(view:string):view is AssetSection=>["investigation","asset","valuation","flow"].includes(view);
export const cashKinds=["income","expense","internal"];
export const states:Record<string,string>={candidate:"待核",confirmed:"已核",conflict:"有冲突",rejected:"已排除"};
export const investmentContextFields=["invFrom","invTo","invCurrency","invEdge","invMetric","verifiedScope"] as const;
export function sourceHref(project:string,section:AssetSection,source:Source,params:URLSearchParams){
  const url=new URLSearchParams({view:"project-files",project,file:source.fileId,etag:source.etag,location:source.location,fromAsset:section});
  for(const key of [...investmentContextFields,"productId","factId","assetTab","flowEdge","flowCurrency","flowStart","flowEnd","cashRoute","flowList","assetState","assetDate","assetScope","assetFocus","graphFocus","graphPage","flowBook","flowTab"]){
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

export function inventoryKey(fact:Fact){
  const name=fact.subject||fact.target;
  // Unknown objects and unattributed items must not coalesce across unrelated source files.
  return JSON.stringify([fact.productId,fact.productId?"":fact.ownership,name||fact.id,
    !fact.productId&&fact.ownership!=="公司固有"?fact.sources[0]?.fileId:""]);
}

export function previousValuation(current:Fact,rows:Fact[]){
  if(current.status!=="confirmed"||!current.subject||!current.date||!current.currency||
     (!current.productId&&current.ownership!=="公司固有")||!["评估值","账面价值"].includes(current.label))return null;
  const key=inventoryKey(current);
  const comparable=rows.filter(f=>f.status!=="rejected"&&f.currency===current.currency&&f.label===current.label&&inventoryKey(f)===key&&f.date);
  if(comparable.filter(f=>f.date===current.date).length!==1)return null;
  const lastDate=comparable.filter(f=>f.date<current.date).map(f=>f.date).sort().pop();
  const last=comparable.filter(f=>f.date===lastDate);
  if(last.length!==1||last[0].status!=="confirmed")return null;
  const previous=last[0];
  if(![previous,current].every(f=>/^\d{1,19}(?:\.\d{1,9})?$/.test(f.amount)&&f.sources.length))return null;
  const scale=Math.max(...[previous,current].map(f=>(f.amount.split(".")[1]||"").length));
  const units=(value:string)=>{const [whole,part=""]=value.split(".");return BigInt(whole+part.padEnd(scale,"0"));};
  const delta=units(current.amount)-units(previous.amount);
  const change=delta===0n?"持平":(delta<0n?"减少 ":"增加 ")+scaledAmount(delta<0n?-delta:delta,scale)+" "+current.currency;
  return {previous,change};
}
