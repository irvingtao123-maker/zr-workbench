export type CaseView = "projects"|"investigation"|"asset"|"valuation"|"flow"|"claim"|"action"|"opinion"|"review";
const views: ReadonlySet<string> = new Set(["projects","investigation","asset","valuation","flow","claim","action","opinion","review"]);
export const isCaseDeskView = (view:string):view is CaseView => views.has(view);
export type CaseDocument = { id:string; etag:string; filename:string; title:string; sourcePath:string; kind:string; ext:string };
export type CaseClause = {doc:string;page:number;location?:string;label:string;quote:string};
export type CaseProduct = { name:string; agentProductId?:string; productSourceId?:string; ambiguous?:boolean; status?:string; docs:string[]; locator?:string; clause?:CaseClause; clauses?:CaseClause[] };
export type CaseProcessing = {total:number;states:Record<string,number>;products:number;fields:number;facts:number;confirmed:number;conflicts:number};
export type ClaimItem = {sequence:number;name:string;principal?:string;interest?:string;costs?:string;amount:string;componentTotal?:string;difference?:string};
export type CaseClaim = {doc:string;locator:string;amount:string;principal:string;interest:string;costs:string;tableTotal:string;componentTotal:string;reconciled:boolean;items:ClaimItem[]};
export type SharedClaim = {amount?:string;doc?:string;readingCopy?:string;items:ClaimItem[]};
export type CaseCatalog = {processing?:CaseProcessing;sharedOpinions?:{text:string;date:string;version:number}[];sharedClaim?:SharedClaim;enabled:boolean;actorId:string;canReadHistory?:boolean;docs:CaseDocument[];products:CaseProduct[];facts:{claim?:CaseClaim;claimError?:string}};
export type CaseRequest = <T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>;
export const caseHref = (project:string,view:string,extras:Record<string,string>={}) =>
  "/workbench/?"+new URLSearchParams({project,view,...extras});

export function sourceHref(project:string,doc:CaseDocument,page?:number,location?:string) {
  const fields:Record<string,string>={file:doc.id,etag:doc.etag};
  if(location?.trim())fields.location=location.trim();
  else if(page && Number.isSafeInteger(page) && page>0)fields.location="第 "+page+" 页";
  return caseHref(project,"project-files",fields);
}

export function clauseLocation(c:CaseClause){
  return c.location?.trim()||(Number.isSafeInteger(c.page)&&c.page>0?"第 "+c.page+" 页":"");
}

export function displayAmount(input:string|undefined){
  const parts=/^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(input||"");
  if(!parts)return "待核";
  return parts[1]+parts[2].replace(/\B(?=(\d{3})+(?!\d))/g,",")+"."+(parts[3]||"").padEnd(2,"0");
}

export function matchingDocuments(view:CaseView,docs:CaseDocument[]){
  return docs.filter(d=>{
    switch(view){
      case "investigation":return d.kind==="产品合同"||d.kind==="产品资料";
      case "flow":return d.kind==="交易凭证";
      case "asset":case "valuation":return /保全(申请|裁定)|财产保全|续封申请|查控申请/.test(d.title);
      case "claim":case "projects":return ["申报材料","代理与授权"].includes(d.kind);
      case "action":return /起诉状|保全申请|查控申请|执行异议|续封申请|质证意见|答辩意见/.test(d.title);
      case "opinion":return d.kind==="法律意见"||/类案综述|要点分析|法律意见|法律分析|答辩意见的梳理/.test(d.title);
      case "review":return /复核|审查|核查/.test(d.title);
    }
  });
}

// Preserve links from old register, task and evidence screens into their original working view.
export function workingTab(params:URLSearchParams,hash:string){
  if(params.has("caseDesk"))return params.get("caseDesk")==="work";
  return Array.from(params.keys()).some(k=>["entry","ledgerQ","ledgerKind","ledgerScope","review","timeTask","productId","factId","assetTab","assetPanel","flowBook","flowTab","graphFocus","register","viewId","edge","file","node","transactionId"].includes(k))
    || ["#ledger-review","#work-journal","#fund-ledger","#relation-register"].includes(hash);
}
