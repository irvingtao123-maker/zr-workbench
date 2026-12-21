import type {FlowEdge} from "./asset-register";
import type {Source} from "./asset-agent-model";

export type FlowBook = "entries" | "bank" | "product" | "project";
export type Route = {id:string; payer:string; payee:string; currency:string; direction:string; amount:string; count:number; depth:number; reportSourceId?:string};
type AllocationInput = {id:string;upstreamId:string;reference:string;date:string;payer:string;payee:string;amount:string;proof:Source};
export type Transaction = {id:string; payer:string; payee:string; date:string; currency:string; direction:string; amount:string; bankAmount?:string; reference:string; evidence:Source[]; allocationInputs?:AllocationInput[]; depth:number; edgeId:string; entryId?:string; factId?:string; books?:FlowBook[]; productNames?:string[]};
export type Allocation = {id:string; productId:string; upstreamId:string; downstreamId:string; amount:string; currency:string; active:boolean; current?:boolean; fileId:string; etag:string; location:string; quote:string; reviewer:string; created:string; reason?:string};
export type Gap = {upstreamId:string; account:string; amount:string; currency:string; evidence:Source[]; taskId?:string; bankTransactionId?:string};
type Downstream={id:string; payer:string; payee:string; reference:string; date:string; amount:string; assigned:string; unresolved:string; evidence:Source[]};
export type FlowSnapshot = {book:FlowBook; productId:string; products:{id:string;name:string}[]; observer:string; observers:string[]; currency:string; currencies:string[]; edges:Route[]; accountTotals?:{income:string;expense:string;net:string}; count:number; transactions:Transaction[]; totals:{income:string;expense:string;internal:string;refundIn?:string;refundOut?:string;net?:string;source:string;attributed:string}; downstream?:Downstream[]; gaps:Gap[]; allocations:Allocation[]; files:{id:string; name:string; etag:string}[]; assignees:{id:string;name:string}[]; canEdit:boolean; offset:number; limit:number};

export const bookNames = {entries:"项目台账登记",product:"按信托产品查阅",bank:"银行凭证登记",project:"全项目已核产品交易"};
export const directionNames:Record<string,string> = {income:"实收",expense:"实付",internal:"内部调拨",refund:"退款","refund-in":"收到退款","refund-out":"退回款项",attributed:"已归因",source:"原始投入"};
export const transferFields = ["flowBook","flowTab","productId","topicId","flowCurrency","flowStart","flowEnd","flowObserver","flowEdge","flowAccount","flowOffset"] as const;

export function diagramEdges(routes:Route[]) {
  const digits = routes.reduce((max,row)=>Math.max(max,(row.amount.split(".")[1]||"").length),0);
  const edges:FlowEdge[] = routes.map(row=>{
    const [whole,fraction=""] = row.amount.split(".");
    const fromDepth=row.depth;
    const account=(depth:number,label:string)=>({id:JSON.stringify([depth,label]),depth,label});
    return {id:row.id,from:account(fromDepth,row.payer),to:account(fromDepth+1,row.payee),
      amount:BigInt(whole+fraction.padEnd(digits,"0")),movements:[]};
  });
  return {edges,digits};
}

export function sourceLink(project:string,ref:Source,params:URLSearchParams,book:FlowBook,productId:string){
  const q=new URLSearchParams({view:"project-files",project,file:ref.fileId,etag:ref.etag,location:ref.location,fromAsset:"flow"});
  if(params.has("verifiedScope")){
    for(const key of ["verifiedScope","flowCurrency","flowStart","flowEnd","flowEdge","flowAccount","flowOffset"]){
      const value=params.get(key);if(value)q.set(key,value);
    }
    return "/workbench/?"+q;
  }
  for(const key of transferFields){const value=params.get(key);if(value)q.set(key,value);}
  q.set("flowBook",book);q.set("flowTab",params.get("flowTab")==="ledger"?"ledger":"graph");if(productId)q.set("productId",productId);
  return "/workbench/?"+q;
}

export function flowQuery(projectId:string,actorId:string,book:FlowBook,productId:string,params:URLSearchParams){
  const query=new URLSearchParams({projectId,expectedActorId:actorId,view:"flow",book});
  if(productId&&book==="product")query.set("productId",productId);
  for(const [url,api] of [["flowCurrency","currency"],["flowStart","start"],["flowEnd","end"],["flowObserver","observer"],["flowEdge","edgeId"],["flowAccount","account"],["flowOffset","offset"]]){
    const value=params.get(url);if(value) query.set(api,value);
  }
  const topic=params.get("topicId");if(topic&&book==="bank")query.set("topicId",topic);
  return query;
}
