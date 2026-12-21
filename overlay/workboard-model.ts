export type Request = <T>(path:string, body?:object, signal?:AbortSignal)=>Promise<T>;
export type Project = {id:string; name:string; access:string; archived:boolean; managedFiles?:boolean};
export type Task = {id:string; node:string; nodeTitle:string; title:string; assigneeId:string; assigneeName?:string; state:string; kind?:string; canReview:boolean; canSubmit:boolean; dueDate:string; dueBasis?:string; origin?:string; originNote?:string};
export type Source = {fileId:string; etag:string; location:string; name?:string; stale?:boolean};
export type EventRecord = {kind:string; day:string; actorName:string; at:string; note:string; evidence:Source[]};
export type Case = {id:string; stage:string; title:string; status:string; day:string; note:string; waitingFor:string; nextAction:string; dueDate:string; dueBasis:string; completionRule:string; taskIds:string[]; version:number; evidence:Source[]; history:EventRecord[]; publications:{recipientId:string;summary:string;nextAction:string;day:string;evidence:Source[]}[]; amounts?:{expected:string;received:string}};
export type Stage = {stage:string; status:string; note:string; day:string; published:number; version:number; history?:{version:number;status:string;day:string;note:string;published:number;actorName:string;at:string}[]};
export type DayEvent = {id:string; day:string; kind:"actual"|"deadline"; title:string; label:string; taskId?:string; caseId?:string; actorName?:string; basis?:string};
export type Snapshot = {project:string; stages:Stage[]; tasks:Task[]; objects:Case[]; focusId:string; focusVersion:number; calendar:DayEvent[]; personal:{total:number;preview:Task[];items:Task[]}; recipients:{id:string;name:string}[]; sourceUnavailable?:boolean; files?:{id:string;name:string;etag:string}[]; updates?:{node:string;title:string;at:string;note:string;actorName:string}[]};
export type CalendarEntry = {id:string; projectId:string; title:string; dueDate:string; type:string; status:string; assignee?:string; source?:string};
export const stages = [{key:"签约",name:"委托签约"},{key:"付款",name:"合同付款"},{key:"债权申报",name:"债权申报及后续"},{key:"合同交付",name:"合同成果交付"}];
export const taskStates:Record<string,string> = {pending:"待办理", submitted:"待复核",returned:"需补正",done:"已完成"};
export const taskHref = (project:string,id?:string)=>"/workbench/?"+new URLSearchParams({view:"followup",project,...(id?{task:id}:{})});
export const sourceHref = (project:string,source:Source)=>"/workbench/?"+new URLSearchParams({view:"project-files",project,file:source.fileId,etag:source.etag,location:source.location});
export const fail = (error:unknown)=>error instanceof Error?error.message:"读取失败";
export function offsetDay(day:string,offset:number){
  const date=new Date(day+"T00:00:00Z");
  date.setUTCDate(date.getUTCDate()+offset);
  return date.toISOString().slice(0,10);
}
export function validDay(value:string|null): value is string {
  return !!value && /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(Date.parse(value+"T00:00:00Z")) && offsetDay(value,0)===value;
}
export function offsetMonth(day:string,amount:number){
  const date=new Date(day.slice(0,7)+"-01T00:00:00Z");
  date.setUTCMonth(date.getUTCMonth()+amount);
  return date.toISOString().slice(0,10);
}
export function rankTasks(rows:{project:string;task:Task}[]){
  const unique=new Map(rows.map(row=>[row.project+"/"+row.task.id,row]));
  return Array.from(unique.values()).sort((a,b)=>(a.task.dueDate||"9999").localeCompare(b.task.dueDate||"9999")||a.task.id.localeCompare(b.task.id)||a.project.localeCompare(b.project));
}
export function setViewParams(fields:Record<string,string>){
  const url=new URL(window.location.href);
  for(const [key,value] of Object.entries(fields)){
    if(value)url.searchParams.set(key,value); else url.searchParams.delete(key);
  }
  window.history.replaceState(window.history.state,"",url);
}
