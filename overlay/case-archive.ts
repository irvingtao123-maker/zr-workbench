export type ArchiveRecord={
  code:string; label:string; tags:string[]; manual:boolean; reason:string; revision:number;
  status?:"classified"|"provisional"|"unclassified"|"pending";
  method?:"manual"|"model"|"document"|"metadata"|"pending";
  candidates?:string[];
};
type Group={code:string;children:{code:string}[]};
export type ArchiveState="auto"|"manual"|"suggested"|"missing"|"waiting";
export const archiveStatus:Record<ArchiveState,string>={
  auto:"自动归档",manual:"人工归档",suggested:"待确认",missing:"依据不足",waiting:"待识别"
};

export function archiveState(record?:ArchiveRecord,candidates=record?.candidates):ArchiveState{
  // Only a saved category counts as filed. Suggestions alone never count.
  if(record?.code)return record.manual||record.method==="manual"?"manual":"auto";
  if(!record||record.status==="pending"||(!record.status&&!record.revision))return "waiting";
  if(record.status==="provisional"||(!record.status&&candidates?.length))return "suggested";
  return "missing";
}
export const needsReview=(state:ArchiveState)=>state==="missing"||state==="suggested";
export function archiveMethod(record:ArchiveRecord){
  switch(record.method){
    case "document":return "正文识别";
    case "metadata":return "文件信息";
    case "model":return "模型识别";
    case "manual":return "人工确认";
    default:return "";
  }
}
export function archiveCounts(files:ReadonlyArray<{archive?:ArchiveRecord}>,groups:readonly Group[]){
  const parent=new Map(groups.flatMap(g=>g.children.map(c=>[c.code,g.code] as const)));
  const counts=new Map<string,number>([["",files.length]]);
  const add=(key:string)=>counts.set(key,(counts.get(key)||0)+1);
  for(const {archive} of files){
    const state=archiveState(archive);
    add(state);
    if(needsReview(state))add("pending");
    if(archive?.code){
      add("filed");add(archive.code);
      const group=parent.get(archive.code);
      if(group)add(group);
    }
  }
  return (key:string)=>counts.get(key)||0;
}
