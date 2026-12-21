import {caseHref,displayAmount,type CaseCatalog} from "./asset-case-model";
import {icon} from "./case-icons";
import type {ClaimSnapshot} from "./workboard-claim-progress";
import {sourceHref,taskStates,type Request,type Source} from "./workboard-model";

export type Step={id:string;title:string;trigger:string;requiresEvidence:boolean;action:string;evidence:string};
export type Milestone={id:string;name:string;phase:string;criterion?:string;steps:Step[]};
export type Position={phase:string;milestone:string;stepId:string};

type FormValues=Position&{docs:string[];public:boolean;setPhase:boolean;setCurrent:boolean;reuseStepTask:boolean;
  id?:string;eventId?:string;title:string;stage:string;note:string;status?:string;outcome?:string;due?:string;owner?:string;
  date?:string;scheduled?:string;kind?:string;source?:string;filedAmount?:string;scopeItemIds?:string[];reviewerId?:string};
const esc=(value:unknown)=>String(value??"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;");
const docIds=(row:{evidence:Source[]})=>(row.evidence||[]).map(d=>d.fileId);

export function progressContext(s:ClaimSnapshot,catalog:CaseCatalog|null,params:Record<string,string>,request:Request){
  const identity={projectId:s.project,expectedActorId:s.actorId};
  const files=new Map((s.files||[]).map(d=>[d.id,d]));
  const directory=new Map((catalog?.docs||[]).map(d=>[d.id,d]));
  const docs=params.create?(s.files||[]).map(d=>({...d,title:d.name,filename:d.name})):Array.from(directory.values());
  const events=s.events.map(e=>({...e,docs:docIds(e),public:e.disclosed,rev:e.revision,
    setPhase:!!e.currentPhase&&e.actorName!=="案卷导入",setCurrent:!!e.currentStage&&e.currentStage===e.stage,
    taskId:e.id.startsWith("task-log-")?e.taskIds[0]:""}));
  const tasks=s.tasks.map(t=>{
    const status=t.displayState==="working"?"办理中":taskStates[t.displayState]||t.state;
    const allowedStatuses=[status];
    if(t.claimTask&&s.canManage&&t.kind==="action"){
      if(t.canSubmit){
        if(t.displayState==="pending")allowedStatuses.push("办理中");
        allowedStatuses.push("待复核");
        if(!t.reviewerId||t.reviewerId===s.actorId)allowedStatuses.push("已完成");
      }
      if(t.canReview)allowedStatuses.push("已完成");
      if(t.state==="done"&&(!t.reviewerId||t.reviewerId===s.actorId))allowedStatuses.push("待办理");
    }
    return {...t,owner:t.assigneeName,due:t.dueDate,status,allowedStatuses,canChangeState:allowedStatuses.length>1,
      mine:t.assigneeId===s.actorId||t.canReview,docs:docIds(t),public:t.disclosed,rev:t.version,
      history:events.filter(e=>e.taskId===t.id),
      ...(t.review?{opinionOf:{caseDesk:"work",entry:t.review.opinionId},reviewVersion:t.review.version,
        reviewSubject:{title:t.title,note:t.review.text,docs:docIds(t)}}:{})};
  });
  const data={...s,nodes:s.nodes||[],phases:s.phases||{},stages:s.stages||{},audience:s.client?"client":"team",
    actor:s.actorName||s.people.find(p=>p.id===s.actorId)?.name||"当前账号",
    day:new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"}),docs,localCase:catalog||{docs:[],facts:{},products:[]},events,tasks};
  const href=(name:string,args:Record<string,string>)=>{
    if(name==="ledger")return caseHref(s.project,"projects",{caseBook:args.book||"claims"});
    const view=name==="progress"?"followup":name==="files"?"project-files":name;
    return caseHref(s.project,view,Object.fromEntries(Object.entries(args).filter(([,v])=>!!v)));
  };
  const go=(name:string,args:Record<string,string>)=>window.location.assign(href(name,args));
  const openDoc=(id:string)=>{
    const ref=(tasks.find(t=>t.id===params.task)||events.find(e=>e.id===params.event))?.evidence.find(r=>r.fileId===id);
    if(ref)return window.location.assign(sourceHref(s.project,ref));
    go("files",{file:id,etag:directory.get(id)?.etag||files.get(id)?.etag||""});
  };
  let lastHash="",requestId="";
  async function post(endpoint:string,payload:object){
    const hash=JSON.stringify(payload);
    if(hash!==lastHash){lastHash=hash;requestId=crypto.randomUUID();}
    return request<{id:string}>(endpoint,{...identity,...payload,requestId});
  }
  async function save(type:"task"|"event",v:FormValues){
    const task=tasks.find(t=>t.id===v.id),event=events.find(e=>e.id===v.id);
    if(task&&!task.editable&&task.canChangeState){
      if(task.status===v.status)return task.id;
      await post("case-nodes",{action:task.state==="done"?"reopen":"confirm",taskId:task.id,version:task.version,
        note:v.outcome,releasedText:task.disclosed?v.outcome:""});
      return task.id;
    }
    if((v.setCurrent&&!v.stage)||(v.setPhase&&!v.phase))throw Error("请先选择要更新的项目阶段或申报环节。");
    const origin=task||event||events.find(e=>e.id===v.eventId);
    const evidence=v.docs.map(fileId=>{
      const old=origin?.evidence.find(r=>r.fileId===fileId),fromFile=params.file===fileId;
      return {fileId,etag:old?.etag||(fromFile&&params.etag)||files.get(fileId)?.etag||"",location:old?.location||(fromFile&&params.location)||""};
    });
    const transition=v.status===task?.status?"":v.status==="办理中"?"start":v.status==="待复核"?"submit":v.status==="已完成"?"complete":"";
    const body={action:task?"task-edit":type,title:v.title,stage:v.stage,phase:v.phase,milestone:v.milestone,stepId:v.stepId,
      disclosed:v.public,evidence,note:v.note,...(type==="event"?{...(event?{id:event.id,revision:event.revision}:{}),
        date:v.date,kind:v.kind,source:v.source,scheduled:v.scheduled,filedAmount:v.filedAmount||"",
        currentStage:v.setCurrent?v.stage:event?.currentStage&&event.currentStage!==event.stage?event.currentStage:"",
        currentPhase:v.setPhase?v.phase:event?.actorName==="案卷导入"&&event.phase===v.phase?event.currentPhase:""}:
      {...(task?{id:task.id,version:task.version,transfer:v.owner!==task.assigneeId}:{}),
        eventId:v.eventId||"",reuseStepTask:v.reuseStepTask,kind:task?.kind||"action",assigneeId:v.owner,
        ...(v.scopeItemIds?{scopeItemIds:v.scopeItemIds}:{}),
        reviewerId:v.reviewerId??task?.reviewerId??"",transition,outcome:v.outcome||"",dueDate:v.due,
        dueBasis:v.due?(task?.dueDate===v.due&&task.dueBasis)||"项目团队登记的办理期限":""})};
    return (await post("claim-progress",body)).id;
  }
  return {data,params,href,go,openDoc,save,esc,icon,claimMoney:displayAmount};
}
