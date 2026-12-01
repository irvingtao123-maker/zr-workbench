type WorkspaceProject = {id:string; archived:boolean; training?:boolean};

export function resolveProject<T extends WorkspaceProject>(projects:T[], requestedId:string):T|undefined {
  if(requestedId)return projects.find(project=>project.id===requestedId);
  const official=projects.filter(project=>!project.training);
  return official.find(project=>!project.archived) ?? official[0];
}

const recordFilters = ["ledgerKind","ledgerScope","ledgerQ","review","reviewFact","flowBook","flowTab","observer","productId","assetScope","assetDate"] as const;
const recordViews = new Set(["overview","projects","followup","asset","valuation","flow","claim","event","action","opinion","review","investigation","search","evidence"]);

export function recordSourceHref(project:string, entry:string, file:string, etag:string, location:string, origin:URL) {
  const params=new URLSearchParams({view:"project-files",project,file,etag,location,backEntry:entry,backView:origin.searchParams.get("view")||"overview"});
  for(const key of recordFilters){
    const value=origin.searchParams.get(key);
    if(value)params.set(key,value);
  }
  if(origin.hash==="#ledger-review")params.set("backReview","1");
  return "/workbench/?"+params;
}

export function recordReturnHref(project:string, params:URLSearchParams) {
  const entry=params.get("backEntry"), view=params.get("backView");
  if(!entry||!view||!recordViews.has(view))return "";
  const target=new URLSearchParams({view,project,entry});
  for(const key of recordFilters){
    const value=params.get(key);
    if(value)target.set(key,value);
  }
  return "/workbench/?"+target+(view==="projects"&&params.get("backReview")==="1"?"#ledger-review":"");
}
