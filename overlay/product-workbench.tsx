"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { ArrowRight, Bell, BriefcaseBusiness, CalendarDays, ChevronRight, FileCheck2, FileSearch, Files, Folder, GitBranch, Landmark, Layers, LayoutDashboard, LogOut, Menu, NotebookPen, RefreshCw, Scale, Search, Settings2, Wallet } from "lucide-react";
import CloudEvidence, { downloadCloudSource, endCloudSession } from "./cloud-evidence";
import SpaceSync from "./space-sync";
import ManagedFiles from "./managed-files";
import {CandidateFollowups} from "./model-permission";
import MyProjectTasks from "./my-project-tasks";
import {OperationsOverview, ProjectJournal} from "./project-register";
import AssetWorkspace from "./asset-workspace";
import {resolveProject} from "./project-context";
import FollowupBoard from "./followup-board";
import InvestigationDesk from "./investigation-desk";
import AssetAgentDesk, { isAssetSection } from "./asset-agent-desk";
import ReconciliationDesk from "./reconciliation-desk";
import ReportDesk from "./report-desk";
import "./product.css";

type User = {id: string; username: string; name: string; role: "admin"|"manager"|"lawyer"|"client"; status: "active"|"pending"|"disabled"};
type Project = {training?:boolean; managedFiles?:boolean; id: string; name: string; description: string; archived: boolean; version: number; access: "viewer"|"submitter"|"editor"|"manager"};
type Kind = "asset"|"valuation"|"flow"|"action"|"event"|"claim"|"opinion"|"review"|"followup";
type View = Kind|"overview"|"projects"|"project-files"|"evidence"|"search"|"investigation"|"delivery";
type EntrySource = {source?:string; sourceFileId?:string; sourceEtag?:string; quote?:string; location?:string};
type Entry = {fieldEvidence?:Record<string,EntrySource>; cashConflict?:boolean; sources?:EntrySource[]; cashReviewReason?:string; transferRef:string; cashDirection:string; outstandingAmount:string; aiDraft?:boolean; sourceFileId?:string; sourceEtag?:string; quote?:string; location?:string; clientVisible: boolean; id: string; projectId: string; type: Kind; title: string; source: string; date: string; dueDate: string; fromParty: string; toParty: string; amount: string; auctionAmount: string; assignee: string; status: string; notes: string; version: number; createdAt: string; updatedAt: string};
type Result = {title:string; context:string; excerpt:string; view:View; projectId:string; entry?:Entry};
type FormData = Pick<Entry,"clientVisible"|"projectId"|"type"|"title"|"source"|"date"|"dueDate"|"fromParty"|"toParty"|"amount"|"cashDirection"|"transferRef"|"outstandingAmount"|"auctionAmount"|"assignee"|"status"|"notes">;
type EntrySpec = {label:string; unit:string; title:string; source:string; date:string; amount?:string; parties?:[string,string]; notes:string; statuses:string[]};

const specs:Record<Kind,EntrySpec> = {
  asset:{label:"资产处置",unit:"资产",title:"资产名称",source:"权属或处置依据",date:"登记日期",amount:"账面金额",parties:["权利主体","持有或处置主体"],notes:"资产范围、权属及处置进展",statuses:["待核实","权属已核","处置中","已处置"]},
  valuation:{label:"资产估值",unit:"估值记录",title:"估值对象",source:"评估报告或可比依据",date:"估值基准日",amount:"评估参考金额",notes:"估值方法、范围与重要假设",statuses:["待估值","初步估值","待复核","已复核"]},
  flow:{label:"资金穿透",unit:"资金记录",title:"交易摘要",source:"流水、凭证或对账依据",date:"交易日期",amount:"交易金额",parties:["付款主体","收款主体"],notes:"资金用途、关联交易与核验情况",statuses:["实收","实付","待核对"]},
  action:{label:"法律行动",unit:"法律行动",title:"行动事项",source:"案号、文书或指令",date:"启动日期",notes:"请求、实施步骤与办理结果",statuses:["拟办","办理中","待反馈","已完成"]},
  event:{label:"事件监控",unit:"监控事件",title:"事件名称",source:"公告、通知或原始来源",date:"发生日期",notes:"事件事实、影响范围与跟踪要求",statuses:["待核实","跟踪中","已核实","已关闭","已撤销"]},
  claim:{label:"债权申报",unit:"债权申报",title:"申报事项",source:"合同、申报清单或回执",date:"申报登记日",amount:"原申报本金",parties:["债权人","债务人"],notes:"债权性质、证据组成与提交情况",statuses:["准备材料","待复核","已提交","需补正","已确认"]},
  opinion:{label:"初步法律判断",unit:"法律判断",title:"争点或判断事项",source:"事实及法律依据",date:"判断日期",notes:"争点、分析意见及待证事项",statuses:["研判中","待复核","已出具"]},
  review:{label:"审查与复核",unit:"复核事项",title:"复核对象",source:"管理人意见、原件或审核表",date:"审查日期",amount:"复核涉及金额",notes:"差异、复核理由与处理结论",statuses:["待审查","需补充","有异议","已复核"]},
  followup:{label:"项目跟进",unit:"跟进事项",title:"待跟进事项",source:"会议纪要、文件或反馈",date:"登记日期",notes:"具体任务、反馈与下一步工作",statuses:["待办理","办理中","待反馈","已完成","已撤销"]},
};
const groups: {label:string; items:{id:View; name:string; icon:typeof Folder}[]}[] = [
  {label:"日常工作",items:[{id:"overview",name:"工作概览",icon:LayoutDashboard},{id:"projects",name:"项目台账",icon:BriefcaseBusiness},{id:"followup",name:"项目跟进",icon:CalendarDays},{id:"project-files",name:"项目资料",icon:Files}]},
  {label:"资产与资金",items:[{id:"investigation",name:"产品投向",icon:GitBranch},{id:"asset",name:"资产处置",icon:Landmark},{id:"valuation",name:"资产估值",icon:Scale},{id:"flow",name:"资金穿透",icon:GitBranch}]},
  {label:"债权与法务",items:[{id:"claim",name:"债权申报",icon:Wallet},{id:"event",name:"事件监控",icon:Bell},{id:"action",name:"法律行动",icon:NotebookPen},{id:"opinion",name:"初步法律判断",icon:FileSearch},{id:"review",name:"审查与复核",icon:FileCheck2}]},
];
const names=new Map(groups.flatMap(g=>g.items.map(i=>[i.id,i.name] as const)));
// Published notices and existing evidence links keep their historical addresses.
names.set("delivery","底稿与通报");names.set("evidence","原件摘录");names.set("search","业务检索");
const roles={admin:"系统管理员",manager:"项目经理",lawyer:"律师",client:"委托人"};
const accessLabel={manager:"项目管理",editor:"可编辑",submitter:"查看并交资料",viewer:"只读"};
const api="/workbench-api/";
const isKind=(v:string):v is Kind=>Object.hasOwn(specs,v);
const canEdit=(p:Project)=>!p.archived && (p.access==="editor"||p.access==="manager");
const publishable: Kind[] = ["asset","valuation","flow","event","followup","claim"];
const roleWrites: Record<User["role"],Kind[]> = {
  admin: Object.keys(specs) as Kind[], manager:["asset","valuation","flow","event","action","followup"],
  lawyer:["claim","opinion","review","action","followup"], client:[],
};
function canReadType(role:User["role"],view:View) {
  if(view==="investigation"&&role==="client")return false;
  if(!isKind(view))return true;
  if(role==="client")return publishable.includes(view);
  if(role==="manager")return view!=="opinion"&&view!=="review";
  return true;
}
const today=()=>new Date().toLocaleDateString("sv-SE");
const cash=(value:string)=>{const m=/^([+-]?)(\d+)(?:\.(\d{1,2}))?$/.exec(String(value||""));return m?BigInt(m[1]+(m[2]+(m[3]||"").padEnd(2,"0"))):null;};
function total(rows:Entry[],field:"amount"|"outstandingAmount"="amount") {
  let sum=BigInt(0), count=0;
  for(const row of rows){const n=cash(row[field]);if(n!==null){sum+=n;count++;}}
  if(!count)return "—";
  return formattedCents(sum);
}
function formattedCents(cents:bigint, csv=false){
  const absolute=cents<BigInt(0)?-cents:cents;
  const whole=absolute/BigInt(100);
  const decimals=(absolute%BigInt(100)).toString().padStart(2,"0");
  const sign=cents<BigInt(0)?(csv?"-":"−"):"";
  return sign+(csv?whole.toString():whole.toLocaleString("zh-CN"))+(csv||decimals!=="00"?"."+decimals:"");
}
function compareAuction(referenceText:string,auctionText:string) {
  const reference=cash(referenceText), auction=cash(auctionText);
  if(reference===null || reference<=BigInt(0) || auction===null || auction<=BigInt(0))return null;
  const delta=reference-auction;
  const absolute=delta<BigInt(0)?-delta:delta;
  const hundredths=(absolute*BigInt(10000)+reference/BigInt(2))/reference;
  const percent=absolute>BigInt(0)&&hundredths===BigInt(0)?"不足 0.01%":(hundredths/BigInt(100)).toString()+"."+(hundredths%BigInt(100)).toString().padStart(2,"0")+"%";
  return {delta,rate:(delta>BigInt(0)?"折让 ":delta<BigInt(0)?"溢价 ":"持平 ")+percent};
}
const deadlineLabels={overdue:"已逾期",today:"今日到期",week:"未来 7 日到期"};
type Deadline=keyof typeof deadlineLabels;
const completedStatuses=new Set(["完成","已完成","已办结","办结","已结案","已关闭","关闭","已结束","已终止","已撤销","撤销","已取消","取消"]);
function deadlineBucket(entry:Entry, localDay:string):Deadline|null {
  if((entry.type!=="event"&&entry.type!=="followup") || completedStatuses.has(entry.status.trim()) || !/^\d{4}-\d{2}-\d{2}$/.test(entry.dueDate))return null;
  const due=Date.parse(entry.dueDate+"T00:00:00Z");
  if(!Number.isFinite(due)||new Date(due).toISOString().slice(0,10)!==entry.dueDate)return null;
  // Convert the two local calendar labels to UTC midnights to avoid DST clock changes.
  const difference=(due-Date.parse(localDay+"T00:00:00Z"))/86400000;
  if(difference<0)return "overdue";
  if(difference===0)return "today";
  return difference<=7?"week":null;
}
function useLocalDay(){
  const [day,setDay]=useState(today);
  useEffect(()=>{
    const refresh=()=>setDay(today());
    const midnight=new Date();
    midnight.setHours(24,0,0,0);
    const timer=window.setTimeout(refresh,midnight.getTime()-Date.now()+100);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{window.clearTimeout(timer);document.removeEventListener("visibilitychange",refresh);};
  },[day]);
  return day;
}
class ApiError extends Error {constructor(public status:number,message:string){super(message);}}
async function request<T>(path:string,body?:object,signal?:AbortSignal):Promise<T>{
  const response=await fetch(api+path,{method:body?"POST":"GET",credentials:"same-origin",cache:"no-store",signal,...(body?{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{})});
  const result=await response.json().catch(()=>null);
  if(!response.ok||!result)throw new ApiError(response.status,typeof result?.error==="string"?result.error:"服务请求失败（HTTP "+response.status+"）。");
  return result;
}
const why=(e:unknown)=>e instanceof Error?e.message:"请求失败，请重试。";
function route(){const s=new URLSearchParams(window.location.search);const v=(s.get("view")||s.get("cloudView")) as View;return {view:names.has(v)?v:"overview" as View,project:s.get("project")||"",demo:s.get("demo")==="1"};}
function login(){window.location.assign(api+"login?"+new URLSearchParams({return:window.location.pathname+window.location.search}));}
function LegacyAssetDesk({label,initialOpen,children}:{label:string;initialOpen:boolean;children:ReactNode}){
  const [open,setOpen]=useState(initialOpen);
  return <details className="pw-panel" open={open} onToggle={e=>setOpen(e.currentTarget.open)}><summary>{label}</summary>{open&&children}</details>;
}
function PreviousFollowup({children}:{children:ReactNode}){
  const [open,setOpen]=useState(false);
  return <details className="pw-panel case-archive" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>跟进台账和原件待办</summary>{open&&children}
  </details>;
}
function Button({children,onClick,primary=false,disabled=false}:{children:ReactNode;onClick:()=>void;primary?:boolean;disabled?:boolean}){return <button type="button" className={"pw-button"+(primary?" main":"")} disabled={disabled} onClick={onClick}>{children}</button>}
function Dialog({title,onClose,children}:{title:string;onClose:()=>void;children:ReactNode}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{ref.current?.showModal();},[]);
  return <dialog ref={ref} aria-label={title} className="pw-dialog" onCancel={e=>{e.preventDefault();onClose();}}><div className="pw-spread"><h2>{title}</h2><Button onClick={onClose}>关闭</Button></div>{children}</dialog>;
}
function Empty({children}:{children:ReactNode}){return <div className="pw-empty">{children}</div>;}
function Brand(){return <div className="pw-brand"><Layers size={25} strokeWidth={1.7} aria-hidden="true"/><span>中融<strong>项目工作台</strong></span></div>;}
function Source({value}:{value:string}){let url:URL|undefined;try{url=new URL(value);}catch{}return url&&["https:","http:"].includes(url.protocol)?<a href={url.href} target="_blank" rel="noreferrer">{value}</a>:<>{value||"未登记"}</>;}
function FormField({label,children,wide}:{label:string;children:ReactNode;wide?:boolean}){return <label className={"pw-field"+(wide?" pw-wide":"")}><span>{label}</span>{children}</label>}
function EntryForm({kind,existing,projects,project,onWrite,onClose}:{kind:Kind;existing?:Entry;projects:Project[];project:string;onWrite:(fields:FormData)=>Promise<void>;onClose:()=>void}){
  const spec=specs[kind];
  const [data,set]=useState<FormData>(()=>({projectId:existing?.projectId||project||projects[0]?.id||"",type:kind,clientVisible:existing?.clientVisible===true,title:existing?.title||"",source:existing?.source||"",date:existing?.date??today(),dueDate:existing?.dueDate||"",fromParty:existing?.fromParty||"",toParty:existing?.toParty||"",amount:existing?.amount||"",auctionAmount:existing?.auctionAmount||"",cashDirection:existing?.cashDirection||"",transferRef:existing?.transferRef||"",outstandingAmount:existing?.outstandingAmount||"",assignee:existing?.assignee||"",status:existing?.status||(kind==="flow"?"待核对":spec.statuses[0]),notes:existing?.notes||""}));
  const comparison=kind==="valuation"?compareAuction(data.amount,data.auctionAmount):null;
  const [error,setError]=useState(""),[saving,setSaving]=useState(false);
  const binding=(k:Exclude<keyof FormData,"clientVisible">)=>({value:data[k],onChange:(e:{target:{value:string}})=>set(d=>({...d,[k]:e.target.value}))});
  async function save(e:FormEvent){e.preventDefault();if(saving)return;setSaving(true);setError("");try{await onWrite(kind==="flow"?{...data,cashDirection:confirmedDirection(data.status)||data.cashDirection}:data);}catch(err){setError(why(err));setSaving(false);}}
  return <Dialog title={(existing?"编辑":"新增")+spec.unit} onClose={()=>{if(!saving)onClose();}}><form className="pw-form" onSubmit={save}>
    <FormField label="所属项目"><input readOnly value={projects.find(p=>p.id===data.projectId)?.name||data.projectId}/></FormField>
    <FormField label="办理状态"><select {...binding("status")}>{Array.from(new Set([...spec.statuses,data.status])).filter(Boolean).map(v=><option key={v}>{v}</option>)}</select></FormField>
    <FormField label={spec.title} wide><input {...binding("title")} required maxLength={300}/></FormField>
    {spec.parties?.map((v,i)=><FormField key={v} label={v}><input {...binding(i===0?"fromParty":"toParty")} maxLength={300}/></FormField>)}
    {spec.amount&&<FormField label={spec.amount+"（人民币元）"}><input {...binding("amount")} inputMode="decimal" pattern="(?:[+]|-)?[0-9]{1,18}([.][0-9]{1,2})?" title="最多十八位整数、两位小数"/></FormField>}
    {kind==="flow"&&<><FormField label="相对项目记账主体的收付方向"><select {...binding("cashDirection")} value={confirmedDirection(data.status)||data.cashDirection} disabled={!!confirmedDirection(data.status)}><option value="">尚未确定</option><option value="income">收入</option><option value="expense">支出</option></select></FormField><FormField label="交易流水号"><input {...binding("transferRef")} maxLength={128}/></FormField></>}
    {kind==="claim"&&<FormField label="待核余额（人民币元）"><input {...binding("outstandingAmount")} inputMode="decimal" pattern="[0-9]{1,18}([.][0-9]{1,2})?" title="请按原文填写非负余额，未载明时留空"/></FormField>}
    {kind==="valuation"&&<><FormField label="起拍价（人民币元）"><input {...binding("auctionAmount")} inputMode="decimal" pattern="(?=.*[1-9])[0-9]{1,18}([.][0-9]{1,2})?" title="请填写大于零的金额，最多十八位整数、两位小数"/></FormField>
    <p className="pw-hint pw-wide">仅比较本条记录的起拍价与评估参考金额。{comparison?"差额（参考价减起拍价）"+formattedCents(comparison.delta)+" 元，"+comparison.rate+"。":"两项正数金额填齐后显示差额和比例。"}</p></>}
    <FormField label="经办人"><input {...binding("assignee")} maxLength={300}/></FormField>
    <FormField label={spec.date}><input {...binding("date")} type="date"/></FormField>
    <FormField label="办理期限"><input {...binding("dueDate")} type="date"/></FormField>
    <FormField label={spec.source} wide><input {...binding("source")} maxLength={3000}/></FormField>
    <FormField label={spec.notes} wide><textarea {...binding("notes")} rows={4} maxLength={24000}/></FormField>
    {publishable.includes(kind)&&<label className="pw-wide"><input type="checkbox" checked={data.clientVisible} onChange={ev=>set(d=>({...d,clientVisible:ev.target.checked}))}/> 委托人可见 <small className="pw-hint">有项目权限的委托人可查看这条记录。</small></label>}
    {error&&<p role="alert" className="pw-status pw-wide">{error}</p>}
    <div className="pw-actions pw-wide"><button className="pw-button main" type="submit" disabled={saving}>{saving?"正在保存…":"保存记录"}</button><Button disabled={saving} onClick={onClose}>取消</Button></div>
  </form></Dialog>
}

function confirmedDirection(status:string){
  return status==="实收"?"income":status==="实付"?"expense":"";
}
function directionLabel(value:string){return value==="income"?"收入":value==="expense"?"支出":"待核对";}
function recordSources(entry:Entry):EntrySource[]{
  if(Array.isArray(entry.sources))return entry.sources;
  return entry.sourceFileId?[entry]:[];
}
function FieldCitations({entry}:{entry:Entry}){
  const fields=[["dueDate","办理期限"],["amount",specs[entry.type].amount||"金额"],["outstandingAmount","待核余额"],["transferRef","交易流水号"],["cashDirection","收付方向"]];
  const cited=fields.filter(([key])=>entry.fieldEvidence?.[key]?.quote);
  if(!cited.length)return null;
  return <details className="pw-wide"><summary>查看字段依据（{cited.length}）</summary><dl>{cited.map(([key,label])=>{
    const ci=entry.fieldEvidence![key];
    return <div key={key}><dt><strong>{label}</strong>　{ci.source} {ci.location}</dt><dd className="pw-draft-quote">{ci.quote}</dd></div>;
  })}</dl></details>;
}
function eligibleForPreview(row:Entry){
  return row.type==="flow" && (row.aiDraft||!confirmedDirection(row.status)) &&
    row.cashReviewReason==="" && !!row.transferRef && (row.cashDirection==="income"||row.cashDirection==="expense") && cash(row.amount)!==null;
}
function CashSummary({rows,drafts,internal}:{rows:Entry[];drafts:Entry[];internal:boolean}){
  const flows=rows.filter(e=>e.type==="flow");
  const awaiting=[...flows.filter(e=>!confirmedDirection(e.status)),...drafts.filter(e=>e.type==="flow")];
  const preview=awaiting.filter(eligibleForPreview);
  const excluded=awaiting.length-preview.length;
  const metrics=[
    {id:"confirmed-income",label:"正式实收",rows:flows.filter(e=>e.status==="实收")},
    {id:"confirmed-expense",label:"正式实付",rows:flows.filter(e=>e.status==="实付")},
    ...(internal?[{id:"pending-income",label:"待核收入",rows:preview.filter(e=>e.cashDirection==="income")},
                  {id:"pending-expense",label:"待核支出",rows:preview.filter(e=>e.cashDirection==="expense")}]:[])
  ];
  return <section className="pw-panel pw-finance" aria-label="项目收付款">
    <div className="pw-spread"><h2>收付款</h2><small className="pw-hint">人民币元</small></div>
    <div className="pw-cash-grid">{metrics.map(m=>
      <div key={m.id} data-metric={m.id}><span>{m.label}</span><strong>{m.rows.length?total(m.rows):"0"}</strong><small>{m.rows.length} 笔</small></div>
    )}</div>
    {internal&&<p className="pw-hint">待核流水按交易流水号合并，单列统计。{excluded>0&&`另有 ${excluded} 笔需核对，尚未计入。`}</p>}
  </section>;
}

function WorkQueue({projects,entries,drafts,internal,localDay,inspect}:{
  projects:Project[]; entries:Entry[]; drafts:Entry[]; internal:boolean; localDay:string; inspect:(e:Entry)=>void;
}){
  const active=new Map(projects.filter(p=>!p.archived).map(p=>[p.id,p.name]));
  const deadlines=entries.filter(e=>active.has(e.projectId)&&deadlineBucket(e,localDay))
    .sort((a,b)=>a.dueDate.localeCompare(b.dueDate)||a.title.localeCompare(b.title,"zh-CN"));
  const reviews=drafts.filter(e=>active.has(e.projectId)).sort((a,b)=>
    (a.dueDate||"9999").localeCompare(b.dueDate||"9999")||b.updatedAt.localeCompare(a.updatedAt)||a.title.localeCompare(b.title,"zh-CN"));
  const [tab,setTab]=useState<"deadline"|"review"|null>(null);
  const [expanded,setExpanded]=useState(false);
  const showReview=internal&&(tab?tab==="review":!deadlines.length&&reviews.length>0);
  const items=showReview?reviews:deadlines;
  const displayed=expanded?items:items.slice(0,5);
  return <section className="pw-panel pw-worklist" aria-label="办理清单">
    <h2>办理清单</h2>
    <div className="pw-queue-tabs" role="group" aria-label="清单类别">
      <button type="button" aria-pressed={!showReview} onClick={()=>{setTab("deadline");setExpanded(false);}}>期限提醒 <span>{deadlines.length}</span></button>
      {internal&&<button type="button" aria-pressed={showReview} onClick={()=>{setTab("review");setExpanded(false);}}>资料待核 <span>{reviews.length}</span></button>}
    </div>
    {items.length?<ul className="pw-queue-list">{displayed.map(e=>{
      const due=deadlineBucket(e,localDay);
      const meta=[projects.length>1&&active.get(e.projectId),showReview?e.source||e.location:e.assignee||specs[e.type].label].filter(Boolean).join(" · ");
      const firstSentence=e.title.match(/^[^。！？\n]+/u)?.[0]||e.title;
      return <li key={e.id}><button type="button" className="pw-queue-item" aria-label={e.title} onClick={()=>inspect(e)}>
        <span className={"pw-queue-marker"+(!showReview&&due?" pw-queue-"+due:"")}>
          {e.dueDate?<time dateTime={e.dueDate} title={e.dueDate}>{e.dueDate.slice(5).replace("-","/")}</time>:<span>{specs[e.type].label}</span>}
          {e.dueDate&&<small>{showReview?"期限待核":due==="week"?"7 日内到期":due&&deadlineLabels[due]}</small>}
        </span>
        <span className="pw-queue-copy"><strong>{firstSentence}</strong><small>{meta}</small></span><ChevronRight size={15} aria-hidden="true"/>
      </button></li>;
    })}</ul>:<p className="pw-queue-empty">{showReview?"在办项目中暂无待核材料记录。":"在办项目中暂无逾期或未来七天到期的跟进事项、监控事件。"}</p>}
    {items.length>5&&<button type="button" className="pw-link pw-queue-more" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>{expanded?"收起清单":`查看全部 ${items.length} 项`}</button>}
  </section>;
}

function Portfolio({projects,selected,entries,drafts,internal,localDay,onProject,inspect}:{
  projects:Project[]; selected?:Project; entries:Entry[]; drafts:Entry[]; internal:boolean; localDay:string;
  onProject:(p:Project)=>void; inspect:(e:Entry)=>void;
}){
  return <div className="pw-stack">
    <div className="pw-overview-top">
      <WorkQueue key={selected?.id||"all"} projects={projects} entries={entries} drafts={drafts} internal={internal} localDay={localDay} inspect={inspect}/>
      <CashSummary rows={entries} drafts={drafts} internal={internal}/>
    </div>
    {selected?<section className="pw-panel"><div className="pw-spread">
      <h2>近期登记</h2><button type="button" className="pw-link" onClick={()=>onProject(selected)}>查看项目台账</button>
    </div><EntriesTable oneProject items={[...entries].sort((a,b)=>b.createdAt.localeCompare(a.createdAt)).slice(0,5)} projects={projects} inspect={inspect} localDay={localDay}/>
    {entries.some(e=>e.type==="claim")&&<p className="pw-hint">本项目已登记原申报本金合计 {total(entries.filter(e=>e.type==="claim"))} 元。</p>}</section>
    :<section className="pw-panel"><div className="pw-spread"><h2>项目台账</h2><small className="pw-hint">{projects.length} 个项目 · 金额单位为元</small></div>
      {!projects.length?<Empty>当前账号暂无可汇总的正式项目。</Empty>:<div className="pw-table-wrap"><table className="pw-table">
        <thead><tr><th>项目</th><th>状态</th><th className="pw-amount">正式实收</th><th className="pw-amount">正式实付</th><th className="pw-amount">原申报本金</th><th>正式记录数</th></tr></thead>
        <tbody>{projects.map(p=>{
          const rows=entries.filter(e=>e.projectId===p.id);
          return <tr key={p.id}><td className="wrap"><button className="pw-link" onClick={()=>onProject(p)}>{p.name}</button><small>{p.id}</small></td>
            <td>{p.archived?"已归档":"在办"}</td><td className="pw-amount">{total(rows.filter(e=>e.type==="flow"&&e.status==="实收"))}</td>
            <td className="pw-amount">{total(rows.filter(e=>e.type==="flow"&&e.status==="实付"))}</td><td className="pw-amount">{total(rows.filter(e=>e.type==="claim"))}</td><td>{rows.length}</td></tr>;
        })}</tbody>
      </table></div>}
    </section>}
  </div>;
}
function EntriesTable({items,projects,inspect,localDay,kind,oneProject=false}:{
  items:Entry[]; projects:Project[]; inspect:(e:Entry)=>void; localDay:string; kind?:Kind; oneProject?:boolean;
}){
  const spec=kind?specs[kind]:undefined;
  const showAmount=!spec||!!spec.amount;
  const valuation=kind==="valuation",claim=kind==="claim";
  if(!items.length)return <Empty>暂无符合条件的业务记录。</Empty>;
  return <div className="pw-table-wrap"><table className="pw-table"><thead><tr>
    <th>{spec?.title||"事项"}{!oneProject&&" / 项目"}</th><th>状态</th><th>{spec?.date||"业务日期"}</th><th>经办人 / 期限</th>
    {showAmount&&<th className="pw-amount">{spec?.amount||"金额"}（元）</th>}
    {claim&&<th className="pw-amount">待核余额（元）</th>}
    {valuation&&<><th className="pw-amount">起拍价（元）</th><th className="pw-amount">参考价减起拍价（元）</th><th>相对参考价</th></>}<th>来源</th>
  </tr></thead><tbody>{items.map(e=>{
    const due=deadlineBucket(e,localDay);
    const auction=valuation?cash(e.auctionAmount):null;
    const comparison=valuation?compareAuction(e.amount,e.auctionAmount):null;
    return <tr key={e.id}>
      <td className="wrap"><button className="pw-link" onClick={()=>inspect(e)}>{e.title}</button>{!oneProject&&<small>{projects.find(p=>p.id===e.projectId)?.name||e.projectId}</small>}{e.type==="flow"&&(e.fromParty||e.toParty)&&<small>{e.fromParty||"付款方待录入"} → {e.toParty||"收款方待录入"}</small>}</td>
      <td><span className="pw-tag quiet">{e.status||"未登记"}</span></td><td>{e.date||"—"}</td>
      <td>{e.assignee||"—"}<small>{e.dueDate||""}</small>{due&&<span className={"pw-tag pw-due-"+due}>{deadlineLabels[due]}</span>}</td>
      {showAmount&&<td className="pw-amount">{total([e])}</td>}
      {claim&&<td className="pw-amount">{total([e],"outstandingAmount")}</td>}
      {valuation&&<><td className="pw-amount">{auction===null?"—":formattedCents(auction)}</td><td className="pw-amount">{comparison?formattedCents(comparison.delta):"—"}</td><td>{comparison?.rate||"—"}</td></>}
      <td className="wrap"><Source value={e.source}/></td></tr>;
  })}</tbody></table></div>;
}

function csvText(input:unknown) {
  const value=String(input??"");
  const guarded=/^(?:[\u0000-\u001f\u007f]|\s*[=+@-])/u.test(value)?"'"+value:value;
  return '"'+guarded.replaceAll('"','""')+'"';
}
function exportLedger(kind:Kind,rows:Entry[],projects:Project[]) {
  const spec=specs[kind];
  const namesById=new Map(projects.map(p=>[p.id,p.name]));
  const columnNames=["记录编号","项目编号","项目名称","业务模块",spec.title,spec.parties?.[0]||"相关主体一",spec.parties?.[1]||"相关主体二",spec.date,"办理期限","经办人",(spec.amount||"金额")+"（人民币元）","办理状态","来源依据","备注","最近更新"];
  if(kind==="claim")columnNames.push("待核余额（人民币元）");
  if(kind==="flow")columnNames.push("交易流水号","相对记账主体收付方向");
  if(kind==="valuation")columnNames.push("起拍价（人民币元）","参考价减起拍价（人民币元）","相对录入参考价");
  const lines=[columnNames.map(csvText).join(",")];
  for(const row of rows){
    const amount=/^[+-]?\d{1,18}(?:\.\d{1,2})?$/.test(row.amount)?row.amount:"";
    const before=[row.id,row.projectId,namesById.get(row.projectId)||"",spec.label,row.title,row.fromParty,row.toParty,row.date,row.dueDate,row.assignee];
    const after=[row.status,row.source,row.notes,row.updatedAt];
    const columns=[...before.map(csvText),amount,...after.map(csvText)];
    if(kind==="claim")columns.push(/^\d{1,18}(?:\.\d{1,2})?$/.test(row.outstandingAmount)?row.outstandingAmount:"");
    if(kind==="flow")columns.push(csvText(row.transferRef),csvText(directionLabel(confirmedDirection(row.status)||row.cashDirection)));
    if(kind==="valuation"){
      const comparison=compareAuction(row.amount,row.auctionAmount);
      const auction=/^[+]?\d{1,18}(?:\.\d{1,2})?$/.test(row.auctionAmount)?row.auctionAmount:"";
      const difference=comparison?formattedCents(comparison.delta,true):"";
      columns.push(auction,difference,csvText(comparison?.rate));
    }
    lines.push(columns.join(","));
  }
  const url=URL.createObjectURL(new Blob(["\uFEFF"+lines.join("\r\n")+"\r\n"],{type:"text/csv;charset=utf-8"}));
  const link=document.createElement("a");
  link.href=url;link.download=spec.label+"-"+today()+".csv";
  document.body.append(link);link.click();link.remove();
  window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function ClaimPaper({record,project}:{record:Entry;project?:Project}){
  const items=[
    ["项目",project?.name||record.projectId],["项目编号",record.projectId],["记录编号",record.id],
    ["债权人",record.fromParty],["债务人",record.toParty],["原申报本金（人民币元）",total([record])],["待核余额（人民币元）",total([record],"outstandingAmount")],
    ["申报登记日",record.date],["办理期限",record.dueDate],["办理状态",record.status],
    ["经办人",record.assignee],["资料来源",record.source],["债权性质、证据及提交情况",record.notes]
  ];
  return <section className="pw-claim-print" aria-label="债权申报工作底稿"><h1>债权申报工作底稿</h1><p>中融项目工作台 · 内部复核用 · 本次输出未经外部提交</p><h2>{record.title}</h2><dl>{items.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v||"未录入"}</dd></div>)}</dl><small>记录版本 {record.version}　打印日期 {today()}</small></section>;
}

type Member = {userId:string; name:string; username:string; role?:User["role"]; access:Project["access"]; version:number};

function ProjectControl({project,onChanged}:{project:Project;onChanged:()=>Promise<boolean>}) {
  const [open,setOpen]=useState(false);
  const [name,setName]=useState(project.name),[description,setDescription]=useState(project.description);
  const [members,setMembers]=useState<Member[]|null>(null),[target,setTarget]=useState(""),[access,setAccess]=useState("viewer");
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const reloadMembers=useCallback(async()=>{
    const result=await request<{members:Member[]}>("members?"+new URLSearchParams({projectId:project.id}));
    if(!Array.isArray(result.members))throw new Error("成员清单响应不完整。");
    setMembers(result.members);
  },[project.id]);
  useEffect(()=>{if(open)void reloadMembers().catch(e=>setError(why(e)));},[open,reloadMembers]);
  async function update(payload:object) {
    if(busy)return;
    setBusy(true);setError("");setNotice("");
    try{
      const result=await request<{project:Project}>("projects",{id:project.id,version:project.version,...payload});
      if(!result.project?.id)throw new Error("服务未返回项目。");
      if(await onChanged())setNotice("项目信息已保存。");
    }catch(e){setError(why(e));}finally{setBusy(false);}
  }
  async function member(userId:string,permission:string,version:number) {
    if(busy)return;
    setBusy(true);setError("");setNotice("");
    try {
      const result=await request<{members:Member[]}>("members",{projectId:project.id,userId,access:permission,version});
      if(!Array.isArray(result.members))throw new Error("服务未返回成员清单。");
      setMembers(result.members);setTarget("");setNotice("项目成员权限已更新。");
    }catch(e){setError(why(e));await reloadMembers().catch(()=>setMembers(null));}finally{setBusy(false);}
  }
  return <details className="pw-panel pw-project-settings" open={open} onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>项目设置与成员</summary>{open&&<div className="pw-stack" style={{marginTop:16}}>
      {error&&<p role="alert" className="pw-status">{error}</p>}{notice&&<p role="status">{notice}</p>}
      {!project.archived&&<form className="pw-form" onSubmit={e=>{e.preventDefault();void update({name:name.trim(),description:description.trim()});}}>
        <FormField label="项目名称" wide><input required maxLength={240} value={name} onChange={e=>setName(e.target.value)}/></FormField>
        <FormField label="项目说明" wide><textarea maxLength={8000} value={description} onChange={e=>setDescription(e.target.value)}/></FormField>
        <div><button className="pw-button" disabled={busy||!name.trim()}>保存项目信息</button></div>
      </form>}
      <div><Button disabled={busy} onClick={()=>{if(project.archived||window.confirm("归档此项目？归档后项目及全部记录将转为只读。"))void update({archived:!project.archived});}}>{project.archived?"恢复项目":"归档项目"}</Button></div>
      <div><h3>项目成员</h3>{members===null?<p className="pw-hint">正在读取项目成员…</p>:<ul className="pw-list">{members.map(m=><li key={m.userId} className="pw-spread"><div><strong>{m.name||m.username}</strong> · {m.username} <span className="pw-tag">{accessLabel[m.access]}</span></div>
        {!project.archived&&m.access!=="manager"&&<div className="pw-actions">
          <select aria-label={(m.name||m.username)+"的项目权限"} disabled={busy} value={m.access} onChange={e=>void member(m.userId,e.target.value,m.version)}>
            <option value="viewer">只读</option>{project.managedFiles&&<option value="submitter">查看并交资料</option>}{m.role!=="client"&&<option value="editor">可编辑</option>}
          </select>
          <Button disabled={busy} onClick={()=>{if(window.confirm("移除此成员的项目权限？"))void member(m.userId,"remove",m.version);}}>移除</Button></div>}</li>)}</ul>}</div>
      {!project.archived&&members!==null&&<form className="pw-form" onSubmit={e=>{e.preventDefault();const id=target.trim();void member(id,access,members.find(m=>m.userId===id)?.version||0);}}>
        <FormField label="已启用成员的账号 ID"><input required value={target} onChange={e=>setTarget(e.target.value)} maxLength={200}/></FormField>
        <FormField label="项目权限"><select value={access} onChange={e=>setAccess(e.target.value)}><option value="viewer">只读</option>{project.managedFiles&&<option value="submitter">查看并交资料</option>}<option value="editor">可编辑</option></select></FormField>
        <div className="pw-actions pw-wide"><button className="pw-button" disabled={busy||!target.trim()}>分配项目权限</button><small className="pw-hint">{project.managedFiles?"委托人可设为只读或查看并交资料。":"委托人可设为只读。"}</small></div>
      </form>}
    </div>}
  </details>;
}

function BusinessSearch({project,entries,open}:{project:Project;entries:Entry[];open:(hit:Result)=>void}){
  const [text,setText]=useState(""),[hits,setHits]=useState<Result[]|null>(null),[last,setLast]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const requestNo=useRef(0);
  useEffect(()=>()=>{requestNo.current++;},[]);
  async function search(event:FormEvent){
    event.preventDefault();const needle=text.trim().toLocaleLowerCase();if(!needle)return;
    const sequence=++requestNo.current;setBusy(true);setHits(null);setError("");
    try{
      type SearchFile={projectId:string;name:string;stale:boolean;summary?:string;findings?:{text:string;quote:string;location:string}[];tasks?:{text:string;quote:string;location:string}[]};
      const c=await request<{records:SearchFile[]}>("records?"+new URLSearchParams({projectId:project.id}));
      const found:Result[]=[];
      const has=(parts:(string|undefined)[])=>parts.some(v=>v?.toLocaleLowerCase().includes(needle));
      if(has([project.name,project.id,project.description]))found.push({title:project.name,context:"项目 · "+project.id,excerpt:project.description,view:"projects",projectId:project.id});
      for(const record of entries)if(has([record.title,record.projectId,record.source,record.notes,record.assignee,record.status,record.fromParty,record.toParty,record.date,record.dueDate,record.amount,record.auctionAmount,record.transferRef,record.outstandingAmount,record.quote,record.location,...recordSources(record).flatMap(s=>[s.quote,s.location,s.source])]))found.push({title:record.title,context:(record.aiDraft?"资料待核 · ":"")+specs[record.type].label+" · "+record.projectId,excerpt:record.aiDraft?(record.quote||record.notes):record.notes||record.source,view:record.type,projectId:record.projectId,entry:record});
      for(const file of c.records){
        if(file.projectId!==project.id)continue;
        const notes=file.stale?[]:[...(file.findings||[]),...(file.tasks||[])];
        const note=notes.find(n=>has([n.text,n.quote,n.location]));
        if(note||has([file.name,file.projectId,file.stale?"":file.summary]))found.push({title:file.name,context:"云盘证据 · "+file.projectId,excerpt:note?[note.location,note.quote||note.text].filter(Boolean).join("　"):file.stale?"原文件版本已变化":file.summary||"",view:"evidence",projectId:file.projectId});
      }
      if(sequence===requestNo.current){setHits(found);setLast(text.trim());}
    }catch(e){if(sequence===requestNo.current)setError(why(e));}finally{if(sequence===requestNo.current)setBusy(false);}
  }
  return <div className="pw-panel"><form onSubmit={search} className="pw-filters"><label>关键词<input autoFocus type="search" placeholder="项目、经办人、资金主体或原文摘录" value={text} onChange={e=>setText(e.target.value)} required/></label><button type="submit" className="pw-button main" disabled={busy||!text.trim()}><Search size={15}/>{busy?"检索中…":"检索"}</button></form><p className="pw-hint">检索当前项目的业务记录和云盘证据。</p>{error&&<p role="alert" className="pw-status">{error}</p>}{hits!==null&&<><h3 style={{marginTop:18}}>“{last}”的结果（{hits.length}）</h3>{hits.length?<ul className="pw-list">{hits.map((h,i)=><li key={i}><span className="pw-tag">{h.context}</span>　<button className="pw-link" onClick={()=>open(h)}>{h.title}</button>{h.excerpt&&<p>{h.excerpt}</p>}</li>)}</ul>:<Empty>当前可访问的资料中未找到匹配内容。</Empty>}</>}</div>
}

export default function ProductWorkbench(){
  const localDay=useLocalDay();
  const [deadline,setDeadline]=useState<Deadline|"">("");
  const [user,setUser]=useState<User|null>(null),[initial,setInitial]=useState(true),[loading,setLoading]=useState(false);
  const [projects,setProjects]=useState<Project[]>([]),[allEntries,setEntries]=useState<Entry[]>([]);
  const entries=allEntries.filter(e=>!e.aiDraft);
  const drafts=allEntries.filter(e=>e.aiDraft&&user?.role!=="client"&&user&&canReadType(user.role,e.type));
  const [dataAvailable,setDataAvailable]=useState(false);
  const [loc,setLoc]=useState({view:"overview" as View,project:"",demo:false});
  const [query,setQuery]=useState(""),[status,setStatus]=useState(""),[message,setMessage]=useState(""),[error,setError]=useState("");
  const [mobile,setMobile]=useState(false),[inspect,setInspect]=useState<Entry|null>(null),[form,setForm]=useState<{type:Kind;entry?:Entry}|null>(null);
  const [createProject,setCreateProject]=useState(false),[pName,setPName]=useState(""),[pDescription,setPDescription]=useState(""),[dialogError,setDialogError]=useState(""),[working,setWorking]=useState(false);
  const generation=useRef(0);
  const dataLoading=useRef(false);
  const principal=useRef("");
  const signOutLocal=useCallback(()=>{generation.current++;dataLoading.current=false;principal.current="";setDataAvailable(false);setUser(null);setProjects([]);setEntries([]);setForm(null);setInspect(null);setCreateProject(false);setInitial(false);setLoading(false);setMessage("");setError("");},[]);
  const load=useCallback(async(passive=false)=>{
    const editing=()=>!!document.querySelector("dialog[open],.pw-project-settings[open]");
    if(passive&&(dataLoading.current||document.visibilityState!=="visible"||editing()))return false;
    dataLoading.current=true;
    const g=++generation.current;setLoading(true);setError("");
    try{
      const session=await request<{user:User}>("session");
      if(g!==generation.current)return false;
      if(!session.user?.id)throw new Error("账号信息缺少用户标识。");
      const nextIdentity=[session.user.id,session.user.role,session.user.status].join("/");
      if(principal.current && principal.current!==nextIdentity){
        setDataAvailable(false);setEntries([]);setProjects([]);setInspect(null);setForm(null);setCreateProject(false);setDialogError("");setMessage("");
      }
      principal.current=nextIdentity;
      setUser(session.user);
      if(session.user.status!=="active"){setDataAvailable(false);setEntries([]);setProjects([]);return false;}
      const p=await request<{projects:Project[]}>("projects");
      if(!Array.isArray(p.projects))throw new Error("项目列表响应格式不完整。");
      if(g!==generation.current)return false;
      const current=resolveProject(p.projects,route().project);
      const e=current?await request<{entries:Entry[]}>("entries?"+new URLSearchParams({projectId:current.id})):{entries:[]};
      if(g!==generation.current)return false;
      if(passive&&editing())return false;
      if(!Array.isArray(e.entries))throw new Error("业务记录响应格式不完整。");
      setProjects(p.projects);setEntries(e.entries.filter(entry=>entry.projectId===current?.id));setDataAvailable(true);return true;
    }catch(e){
      if(g!==generation.current)return false;
      if(passive&&editing()&&!(e instanceof ApiError&&(e.status===401||e.status===403)))return false;
      setDataAvailable(false);setEntries([]);setProjects([]);setForm(null);setInspect(null);setCreateProject(false);
      if(e instanceof ApiError&&e.status===401){signOutLocal();}else{setError(why(e));}
      return false;
    }finally{if(g===generation.current){dataLoading.current=false;setInitial(false);setLoading(false);}}
  },[signOutLocal]);
  useEffect(()=>{
    const onRoute=()=>{setLoc(route());setForm(null);setInspect(null);setQuery("");setStatus("");setDeadline("");setMobile(false);setCreateProject(false);};
    const visible=()=>{void load(true);};
    document.addEventListener("visibilitychange",visible);
    onRoute();void load();window.addEventListener("popstate",onRoute);
    const restored=(e:PageTransitionEvent)=>{if(e.persisted)window.location.reload()};
    window.addEventListener("pageshow",restored);
    return()=>{generation.current++;document.removeEventListener("visibilitychange",visible);window.removeEventListener("popstate",onRoute);window.removeEventListener("pageshow",restored);};
  },[load]);
  function navigate(view:View,project="",demo=false){
    const s=new URLSearchParams({view});if(project)s.set("project",project);
    if(demo)s.set("demo","1");
    const current=new URLSearchParams(window.location.search);
    if(project===route().project&&isAssetSection(route().view)&&isAssetSection(view)&&current.get("productId")){
      s.set("productId",current.get("productId")!);
    }
    if(project!==route().project){window.location.assign("/workbench/?"+s);return;}
    window.history.pushState(null,"","/workbench/?"+s);setLoc({view,project,demo});setQuery("");setStatus("");setDeadline("");setForm(null);setInspect(null);setMessage("");setError("");setMobile(false);setCreateProject(false);
    window.scrollTo({top:0});
  }
  async function logout(){if(working)return;setWorking(true);try{await endCloudSession();signOutLocal();window.location.replace("/workbench/");}catch(e){setError(why(e));}finally{setWorking(false);}}
  const {view}=loc;
  useEffect(()=>{
    if(!user||user.status!=="active"||(!isKind(view)&&view!=="overview"&&view!=="projects"&&view!=="project-files")||form||inspect||createProject||working)return;
    let active=true;
    let timer:number;
    async function poll(){
      await load(true);
      if(active)timer=window.setTimeout(()=>void poll(),30000);
    }
    timer=window.setTimeout(()=>void poll(),30000);
    return ()=>{active=false;window.clearTimeout(timer);};
  },[user?.id,user?.status,view,form,inspect,createProject,working,load]);
  const selected=resolveProject(projects,loc.project);
  const projectId=selected?.id||"";
  useEffect(()=>{
    if(!dataAvailable||loc.project||!projectId||route().project)return;
    const url=new URL(window.location.href);
    url.searchParams.set("project",projectId);
    window.history.replaceState(window.history.state,"",url);
    setLoc(route());
  },[dataAvailable,loc.project,projectId]);
  const scope=selected?[selected]:[];
  const scopeIds=new Set(scope.map(p=>p.id));
  const byProject=entries.filter(e=>scopeIds.has(e.projectId));
  const scopedDrafts=drafts.filter(e=>scopeIds.has(e.projectId));
  const editable=projects.filter(p=>user?.role!=="client"&&canEdit(p));
  const writeProjects=editable.filter(p=>scopeIds.has(p.id));
  const writable=isKind(view)&&user&&roleWrites[user.role].includes(view)?writeProjects:[];
  const moduleDrafts=scopedDrafts.filter(e=>e.type===view);
  const moduleRows=isKind(view)?byProject.filter(e=>e.type===view):[];
  const term=query.trim().toLocaleLowerCase();
  const matchesTerm=(e:Entry)=>!term||[e.title,e.source,e.notes,e.assignee,e.fromParty,e.toParty,e.transferRef,e.quote,e.location].some(value=>value?.toLocaleLowerCase().includes(term));
  const matched=moduleRows.filter(e=>(!status||e.status===status)&&matchesTerm(e));
  const matchedDrafts=moduleDrafts.filter(e=>(!status||status==="AI待核")&&matchesTerm(e));
  const hasDeadlineFilter=view==="event"||view==="followup";
  const matchesDeadline=(e:Entry)=>!hasDeadlineFilter||!deadline||deadlineBucket(e,localDay)===deadline;
  const filtered=matched.filter(matchesDeadline),filteredDrafts=matchedDrafts.filter(matchesDeadline);
  const currentEntry=inspect?[...byProject,...scopedDrafts].find(e=>e.projectId===inspect.projectId&&e.id===inspect.id):undefined;
  const currentAuction=currentEntry?.type==="valuation"?cash(currentEntry.auctionAmount):null;
  const currentComparison=currentEntry?.type==="valuation"?compareAuction(currentEntry.amount,currentEntry.auctionAmount):null;
  const currentDeadline=currentEntry?deadlineBucket(currentEntry,localDay):null;
  const updateProjects=scope.map(p=>({...p,access:user?.role==="client"?"viewer" as const:p.access}));
  const openProject=(p:Project)=>navigate("projects",p.id);
  async function save(fields:FormData){
    const existing=form?.entry;
    const result=await request<{entry:Entry}>("entries",{...fields,...(existing?{id:existing.id,version:existing.version}:{})});
    if(!result.entry?.id)throw new Error("服务未返回已保存的记录。");
    setForm(null);setInspect(null);
    if(await load())setMessage("记录已保存。");
  }
  async function deleteEntry(e:Entry){
    if(working||!window.confirm("删除“"+e.title+"”？此操作将从业务台账移除此记录。"))return;
    setWorking(true);setDialogError("");try{await request("entries",{id:e.id,projectId:e.projectId,version:e.version,deleted:true});setInspect(null);if(await load())setMessage("记录已删除。");}catch(err){setDialogError(why(err));}finally{setWorking(false);}
  }
  async function downloadOrigin(projectId:string,source:EntrySource){
    if(working||!source.sourceFileId||!source.sourceEtag)return;
    const identity=principal.current;
    setWorking(true);setDialogError("");
    try{await downloadCloudSource(projectId,source.sourceFileId,"云盘原文",source.sourceEtag,()=>principal.current===identity);}
    catch(err){setDialogError(why(err));}finally{setWorking(false);}
  }
  async function adopt(draft:Entry){
    if(working||!draft.aiDraft)return;
    setWorking(true);setDialogError("");
    try{
      const {entry}=await request<{entry:Entry}>("ai-adopt",{projectId:draft.projectId,id:draft.id});
      if(!entry?.id||entry.aiDraft)throw new Error("服务未返回已采纳的正式记录，请刷新核对。");
      setInspect(null);
      if(await load())setMessage("已采纳，记录已加入正式台账。");
    }catch(err){setDialogError(why(err));}finally{setWorking(false);}
  }
  const inspectEntry=(e:Entry)=>{setDialogError("");setInspect(e);};
  async function addProject(event:FormEvent){
    event.preventDefault();if(working)return;setWorking(true);setDialogError("");
    try{const {project}=await request<{project:Project}>("projects",{name:pName.trim(),description:pDescription.trim()});if(!project?.id)throw new Error("服务未返回项目编号。");setCreateProject(false);if(await load()){navigate("projects",project.id);setMessage("项目已创建。");}}
    catch(err){setDialogError(why(err));}finally{setWorking(false);}
  }
  if(initial||!user||user.status!=="active"){
    const pending=user?.status==="pending",disabled=user?.status==="disabled";
    return <main className="pw pw-gate"><section className="pw-panel"><Brand/><h1>{initial?"正在连接":pending?"账号待开通":disabled?"账号已停用":error?"连接未完成":"登录工作台"}</h1><p>{error||(pending?"请联系项目管理员审核账号并分配项目。":disabled?"请联系项目管理员核对账号状态。":initial?"正在核对云盘身份。":"使用项目云盘账号登录，查看你参与的项目。")}</p><div className="pw-actions">{!initial&&!user&&<Button primary onClick={login}>使用云盘账号登录 <ArrowRight size={16}/></Button>}{!initial&&(user||error)&&<Button onClick={()=>void load()}>刷新状态</Button>}{user&&<Button disabled={working} onClick={()=>void logout()}>退出账号</Button>}</div></section></main>;
  }
  const title=names.get(view)||"业务工作台";
  const activeProjects=projects.filter(p=>!p.training&&!p.archived);
  const archivedProjects=projects.filter(p=>!p.training&&p.archived);
  const trainingProjects=projects.filter(p=>p.training);
  const defaultOfficial=resolveProject(projects,"");
  const demo=!!(selected?.training&&loc.demo&&(view==="flow"||view==="valuation"||view==="asset"));
  const detailRow=(label:string,value:ReactNode)=><div key={label}><div className="pw-sub">{label}</div><p>{value}</p></div>;
  const cloud=(v:"project-files"|"evidence"|"followup"|"projects")=><CloudEvidence key={[user.id,user.role,selected?.id,selected?.access,v].join("/")} actor={user.id} projects={updateProjects} view={v} projectId={selected?.id} clientMode={user.role==="client"} onSessionChange={signOutLocal}/>;
  const newProjectButton=user.role==="manager"&&<Button onClick={()=>{setPName("");setPDescription("");setDialogError("");setCreateProject(true);}}>新建项目</Button>;
  let content:ReactNode=null;
  if(!dataAvailable)content=<Empty>{loading?"正在读取有权访问的项目和记录…":"项目与业务记录未载入，请刷新数据重试。"}</Empty>;
  else if(!canReadType(user.role,view))content=<Empty>当前角色没有此业务模块的访问权限。</Empty>;
  else if(loc.project&&!selected)content=<Empty>此项目不存在或当前账号已无访问权限。 <button className="pw-link" onClick={()=>navigate("projects")}>返回项目台账</button></Empty>;
  else if(!selected&&view!=="flow"&&view!=="asset"&&view!=="valuation")content=<div className="pw-panel"><Empty>{trainingProjects.length?"尚未分配正式项目。可从导航中的「演练项目」进入演练。":"当前账号尚未加入项目。"}</Empty></div>;
  else if(view==="delivery"&&selected)content=<ReportDesk key={user.id+selected.id} projectId={selected.id} actorId={user.id} client={user.role==="client"} editable={canEdit(selected)} manager={!selected.archived&&selected.access==="manager"} request={request}/>;
  else if(view==="investigation"&&selected)content=<InvestigationDesk key={user.id+selected.id} projectId={selected.id} actorId={user.id} request={request}/>;
  else if(view==="overview")content=<div className="pw-stack">
    <OperationsOverview key={[user.id,user.role,projectId].join("/")} projects={scope} projectId={projectId} actorId={user.id} client={user.role==="client"} today={localDay} entries={byProject} request={request} inspect={inspectEntry}/>
    <MyProjectTasks key={[user.id,user.role,projectId,...scope.filter(p=>p.managedFiles&&!p.archived).map(p=>p.id)].join("/")} projects={scope} actorId={user.id} onSessionChange={signOutLocal}/>
    <details className="pw-panel case-archive"><summary>收付与业务登记</summary><Portfolio projects={scope} selected={selected} entries={byProject} drafts={scopedDrafts} internal={user.role!=="client"} localDay={localDay} onProject={openProject} inspect={inspectEntry}/></details>
  </div>;
  else if(view==="search"&&selected)content=<BusinessSearch key={user.id+"/"+projectId} project={selected} entries={[...byProject,...scopedDrafts]} open={hit=>{navigate(hit.view,hit.projectId);if(hit.entry)inspectEntry(hit.entry);}}/>;
  else if(view==="evidence"){
    content=<div className="pw-stack">{cloud(view)}
      {selected&&!selected.managedFiles&&!selected.archived&&selected.access==="manager"&&(user.role==="manager"||user.role==="admin")&&
        <details className="pw-panel pw-file-settings"><summary>原件同步设置</summary><SpaceSync key={user.id+selected.id} projectId={selected.id} drafts={scopedDrafts} labels={specs} request={request} onRefresh={load} onView={(type,projectId)=>navigate(type as Kind,projectId)}/></details>}
    </div>;
  }else if(view==="project-files"){
    if(selected?.managedFiles){
      content=<ManagedFiles key={[user.id,user.role,selected.id,selected.access,selected.archived].join("/")} actorId={user.id} projectId={selected.id} internal={user.role!=="client"} onExpired={signOutLocal} onViewEvidence={user.role!=="client"?()=>navigate("evidence",selected.id):undefined}/>;
    }else content=cloud("project-files");
  }
  else if(view==="projects"&&selected){
    const rows=byProject;
    content=<div className="pw-stack">
      {user.role!=="client"&&<ProjectJournal key={[user.id,user.role,selected.id,selected.access,selected.archived].join("/")} project={selected} actorId={user.id} editable={canEdit(selected)} request={request}/>}
      <div className="pw-panel"><div className="pw-spread"><h2>项目概况</h2><span className="pw-tag">{selected.archived?"已归档":accessLabel[selected.access]}</span></div>{selected.description&&<p>{selected.description}</p>}<small className="pw-hint">项目编号　{selected.id}</small></div>
      {user.role==="manager"&&selected.access==="manager"&&<ProjectControl key={selected.id+"-"+selected.version} project={selected} onChanged={load}/>}
      <CashSummary rows={rows} drafts={scopedDrafts} internal={user.role!=="client"}/>

      <div className="pw-panel"><h2>分模块台账</h2><div className="pw-actions">{Object.entries(specs).filter(([k])=>canReadType(user.role,k as Kind)).map(([k,s])=><Button key={k} onClick={()=>navigate(k as Kind,selected.id)}>{s.label} · {rows.filter(e=>e.type===k).length}</Button>)}</div></div>
      <div className="pw-panel"><h2>项目业务记录</h2><EntriesTable oneProject items={rows} projects={projects} inspect={inspectEntry} localDay={localDay}/></div>{cloud("projects")}</div>;
  }else if(isKind(view)){
    const spec=specs[view];
    content=<div className="pw-stack"><section className="pw-panel">
      <div className="pw-spread"><h2>{spec.unit}台账</h2><div className="pw-actions">
        <Button disabled={!filtered.length} onClick={()=>exportLedger(view,filtered,projects)}>导出正式记录</Button>
        {writable.length>0&&<Button primary onClick={()=>setForm({type:view})}>新增{spec.unit}</Button>}
      </div></div>
      <div className="pw-filters">
        <label>状态 <select value={status} onChange={e=>setStatus(e.target.value)}><option value="">全部状态</option>
          {Array.from(new Set([...moduleRows.map(e=>e.status),...(moduleDrafts.length?["AI待核"]:[])].filter(Boolean))).map(s=>
            <option key={s} value={s}>{s==="AI待核"?"资料待核":s}</option>)}</select></label>
        {hasDeadlineFilter&&<label>办理期限 <select value={deadline} onChange={e=>setDeadline(e.target.value as Deadline|"")}>
          <option value="">全部期限</option>{(Object.keys(deadlineLabels) as Deadline[]).map(k=>
            <option key={k} value={k}>{deadlineLabels[k]}（正式 {matched.filter(r=>deadlineBucket(r,localDay)===k).length}{matchedDrafts.length?" / 待核 "+matchedDrafts.filter(r=>deadlineBucket(r,localDay)===k).length:""}）</option>)}
        </select></label>}
        <input aria-label="检索当前台账" type="search" placeholder="查事项、经办人或来源" value={query} onChange={e=>setQuery(e.target.value)}/>
      </div>
      {status!=="AI待核"&&<><h3 className="pw-ledger-subheading">正式记录 <small>{filtered.length} 条</small></h3>
        <EntriesTable kind={view} oneProject={!!selected} items={filtered} projects={projects} inspect={inspectEntry} localDay={localDay}/>
      </>}
    </section>
      {(filteredDrafts.length>0||status==="AI待核")&&<section className="pw-panel">
        <div className="pw-spread"><h2>资料待核</h2><small className="pw-hint">{filteredDrafts.length} 条</small></div>
        {filteredDrafts.length?<><p className="pw-hint">从项目资料自动提取。核对原文并采纳后记入正式台账。</p>
          <ul className="pw-list pw-draft-list">{filteredDrafts.map(d=><li key={d.id}>
            <button className="pw-link" onClick={()=>inspectEntry(d)}>{d.title}</button>
            <small className="pw-draft-meta">{[!selected&&projects.find(p=>p.id===d.projectId)?.name,d.source,d.location].filter(Boolean).join(" · ")}</small>
            {d.type==="flow"&&<p>{directionLabel(d.cashDirection)} {total([d])} 元{d.transferRef&&" · 流水号 "+d.transferRef}{d.cashReviewReason&&" · "+d.cashReviewReason}</p>}
            {d.type==="claim"&&<p>原申报本金 {total([d])} 元 · 待核余额 {total([d],"outstandingAmount")} 元</p>}
            {d.dueDate&&<p>办理期限 <time dateTime={d.dueDate}>{d.dueDate}</time>{deadlineBucket(d,localDay)&&" · "+deadlineLabels[deadlineBucket(d,localDay)!]}</p>}
            {recordSources(d).length>1&&<small className="pw-draft-meta">{recordSources(d).length} 处原文依据</small>}
          </li>)}</ul>
        </>:<Empty>当前筛选条件下没有待核记录。</Empty>}
      </section>}
      {view==="flow"&&<><CashSummary rows={byProject} drafts={scopedDrafts} internal={user.role!=="client"}/></>}
      {view==="followup"&&cloud("followup")}</div>;
    if(view==="flow"||view==="asset"||view==="valuation"){
      content=<AssetWorkspace key={[projectId,view,demo].join("/")} view={view} demo={demo} projectId={projectId} entries={byProject} onInspect={inspectEntry}>{content}</AssetWorkspace>;
      if(view==="flow"&&!demo&&selected?.managedFiles&&user.role!=="client")content=<div className="pw-stack"><ReconciliationDesk key={user.id+projectId} projectId={projectId} actorId={user.id} editable={canEdit(selected)}/><details className="pw-panel"><summary>原有资金登记与明细</summary>{content}</details></div>;
    }
    if(view==="followup"&&selected?.managedFiles){
      content=<div className="pw-stack">
        <FollowupBoard key={[selected.id,user.id,user.role,selected.access,selected.archived].join("/")} projectId={selected.id}
          actorId={user.id} client={user.role==="client"} lawyer={user.role==="lawyer"} onExpired={signOutLocal}/>
        <PreviousFollowup key={projectId}>{content}</PreviousFollowup>
      </div>;
    }
  }
  if(selected?.managedFiles&&dataAvailable&&!demo&&isAssetSection(view)&&canReadType(user.role,view)&&user.role!=="client"){
    const query=typeof window==="undefined"?new URLSearchParams():new URLSearchParams(window.location.search);
    const historic=Boolean(view==="investigation"&&(query.get("edge")||query.get("viewId")||query.get("file"))||view==="flow"&&(query.get("topicId")||query.get("transactionId")));
    const legacyLabel={investigation:"人工调查与已保存的路径",flow:"交易核对与登记",asset:"资产处置台账",valuation:"资产估值台账"}[view];
    content=<div className="pw-stack"><AssetAgentDesk key={[selected.id,user.id,view].join("/")} projectId={selected.id} actorId={user.id} section={view} request={request}/>
      <LegacyAssetDesk key={[view,query.get("topicId"),query.get("transactionId"),query.get("edge"),query.get("viewId")].join("/")} label={legacyLabel} initialOpen={historic}>{content}</LegacyAssetDesk></div>;
  }
  return <div className="pw pw-layout">
    <a className="pw-skip" href="#pw-page">跳至正文</a>
    <aside className={"pw-rail"+(mobile?" open":"")}><Brand/><button type="button" className="pw-menu-toggle" aria-label="导航菜单" aria-controls="pw-navigation" aria-expanded={mobile} onClick={()=>setMobile(!mobile)}><Menu size={18}/></button>
      <nav id="pw-navigation" className="pw-nav" aria-label="主导航">{groups.map(g=><section key={g.label}><h2>{g.label}</h2>{g.items.filter(i=>canReadType(user.role,i.id)).map(({id,name,icon:Icon})=><button key={id} aria-current={id===view?"page":undefined} onClick={()=>navigate(id,loc.project||projectId,demo&&(id==="flow"||id==="asset"||id==="valuation"))}><Icon size={17} strokeWidth={1.7}/>{name}</button>)}</section>)}
        {dataAvailable&&archivedProjects.length>0&&<details className="pw-secondary-nav">
          <summary>归档项目</summary>
          {archivedProjects.map(p=><a key={p.id} href={"?"+new URLSearchParams({view,project:p.id})}>{p.name}</a>)}
        </details>}
        {dataAvailable&&trainingProjects.length>0&&<details className="pw-secondary-nav" key={selected?.training?"training":"official"} open={selected?.training||undefined}>
          <summary>演练项目</summary>
          {trainingProjects.map(p=><a key={p.id} aria-current={selected?.id===p.id&&!demo?"true":undefined}
            href={"?"+new URLSearchParams({view,project:p.id})}>{p.name}</a>)}
          {selected?.training&&canReadType(user.role,"flow")&&<a aria-current={demo?"true":undefined}
            href={"?"+new URLSearchParams({view:"flow",project:selected.id,demo:"1"})}>资金图示例</a>}
        </details>}
      </nav>
      <div className="pw-user"><div><strong>{user.name||user.username}</strong><small>{roles[user.role]}</small><details className="pw-identity"><summary>我的账号 ID</summary><code>{user.id}</code></details></div><button onClick={()=>void logout()} disabled={working} title="退出工作台" aria-label="退出工作台"><LogOut size={17}/></button></div>
    </aside>
    <main className="pw-main" id="pw-page" tabIndex={-1}>
      <div className="pw-bar">
        <div className="pw-crumb">
          {dataAvailable&&activeProjects.length>1&&!selected?.training
            ? <select aria-label="切换项目" value={selected?.id||""} onChange={e=>navigate(view,e.target.value)}>
              {(!selected||selected.archived)&&<option value={selected?.id||""} disabled>{selected?.name||"切换项目"}</option>}
              {activeProjects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            : <strong>{selected?.name||"工作台"}</strong>}
          {selected?.training&&<>
            <small>演练</small>
            {defaultOfficial&&<button type="button" className="pw-link" onClick={()=>navigate(view,defaultOfficial.id)}>返回正式项目</button>}
          </>}
          {selected?.archived&&<small>已归档</small>}
          {selected?.archived&&!selected.training&&activeProjects.length===1&&
            <button type="button" className="pw-link" onClick={()=>navigate(view,activeProjects[0].id)}>返回在办项目</button>}
          <ChevronRight size={13}/><span>{groups.find(g=>g.items.some(i=>i.id===view))?.label}</span>
        </div>
        <div>
          {user.role==="admin"&&<a href="/workbench/admin" className="pw-btn-link"><Settings2 size={15}/>管理后台</a>}
          <Button disabled={loading} onClick={()=>void load()}><RefreshCw size={14}/>{loading?"刷新中":"刷新数据"}</Button>
        </div>
      </div>
      <div className="pw-main-content"><header className="pw-heading">
        <h1>{title}</h1>
        {view==="projects"&&dataAvailable&&newProjectButton}
        {demo&&<Button onClick={()=>navigate(view,projectId)}>返回项目数据</Button>}
      </header>
      {(error||message)&&<p className="pw-status" role={error?"alert":"status"}>{error||message}</p>}{content}</div></main>
    {createProject&&<Dialog title="新建项目" onClose={()=>{if(!working)setCreateProject(false)}}><form className="pw-form" onSubmit={addProject}><FormField label="项目名称" wide><input required maxLength={200} value={pName} onChange={e=>setPName(e.target.value)}/></FormField><FormField label="项目说明" wide><textarea value={pDescription} onChange={e=>setPDescription(e.target.value)}/></FormField>{dialogError&&<p role="alert" className="pw-status pw-wide">{dialogError}</p>}<button className="pw-button main" disabled={working||!pName.trim()}>创建项目</button></form></Dialog>}
    {form&&selected&&canEdit(selected)&&roleWrites[user.role].includes(form.type)&&<EntryForm key={form.entry?.id||form.type} kind={form.type} existing={form.entry} projects={scope} project={selected.id} onWrite={save} onClose={()=>setForm(null)}/>}
    {currentEntry&&!form&&<Dialog title={currentEntry.title} onClose={()=>{if(!working)setInspect(null);}}>{!currentEntry.aiDraft&&currentEntry.type==="claim"&&<ClaimPaper record={currentEntry} project={projects.find(p=>p.id===currentEntry.projectId)}/>}<div className="pw-stack"><div className="pw-summary">
      {currentEntry.aiDraft&&<div className="pw-wide"><span className="pw-tag quiet">资料自动提取 · 待核</span></div>}
      {detailRow("所属项目",projects.find(p=>p.id===currentEntry.projectId)?.name||currentEntry.projectId)}{detailRow("记录类型",specs[currentEntry.type].label)}{!currentEntry.aiDraft&&detailRow("办理状态",currentEntry.status||"—")}{detailRow("经办人",currentEntry.assignee||"—")}{detailRow(specs[currentEntry.type].date,currentEntry.date||"—")}{detailRow("办理期限",currentEntry.dueDate||"—")}
      {specs[currentEntry.type].amount&&detailRow(specs[currentEntry.type].amount+"（元）",total([currentEntry]))}
      {currentEntry.type==="flow"&&<>{detailRow("相对记账主体收付方向",directionLabel(confirmedDirection(currentEntry.status)||currentEntry.cashDirection))}{detailRow("交易流水号",currentEntry.transferRef||"—")}{currentEntry.cashReviewReason&&detailRow("金额核验提示",currentEntry.cashReviewReason)}</>}
      {currentEntry.type==="claim"&&detailRow("待核余额（元）",total([currentEntry],"outstandingAmount"))}
      {currentEntry.type==="valuation"&&<>{detailRow("起拍价（元）",currentAuction===null?"—":formattedCents(currentAuction))}{detailRow("参考价减起拍价（元）",currentComparison?formattedCents(currentComparison.delta):"—")}{detailRow("相对本条录入参考价",currentComparison?.rate||"—")}</>}
      {currentDeadline&&detailRow("期限提醒",deadlineLabels[currentDeadline])}
      {specs[currentEntry.type].parties?.map((l,i)=>detailRow(l,(i===0?currentEntry.fromParty:currentEntry.toParty)||"—"))}
      {user.role!=="client"&&currentEntry.fieldEvidence&&<FieldCitations entry={currentEntry}/>}
      {recordSources(currentEntry).length>0&&<div className="pw-wide"><h3>云盘原文出处（{recordSources(currentEntry).length}）</h3><ul className="pw-list">{recordSources(currentEntry).map((source,index)=><li key={index}><strong>{source.source||"云盘原文"}</strong>{source.location&&<p>{source.location}</p>}{source.quote&&<blockquote className="pw-draft-quote">{source.quote}</blockquote>}<details><summary>来源版本</summary><p>文件 ID　{source.sourceFileId||"未提供"}</p><p>原文版本　{source.sourceEtag||"未提供"}</p></details><Button disabled={working||!source.sourceEtag||!source.sourceFileId} onClick={()=>void downloadOrigin(currentEntry.projectId,source)}>下载原文核对</Button></li>)}</ul></div>}
      {!currentEntry.aiDraft&&publishable.includes(currentEntry.type)&&user.role!=="client"&&detailRow("发布范围",currentEntry.clientVisible?"项目委托人可见":"仅项目业务成员可见")}{detailRow("来源依据",<Source value={currentEntry.source}/>)}</div><div>{detailRow(specs[currentEntry.type].notes,<span style={{whiteSpace:"pre-wrap"}}>{currentEntry.notes||"—"}</span>)}</div>
      {!currentEntry.aiDraft&&currentEntry.type==="claim"&&<div><Button onClick={()=>window.print()}>打印申报工作底稿</Button></div>}{dialogError&&<p role="alert" className="pw-status">{dialogError}</p>}{roleWrites[user.role].includes(currentEntry.type)&&editable.some(p=>p.id===currentEntry.projectId)&&(currentEntry.aiDraft&&currentEntry.type==="followup"&&currentEntry.sourceFileId&&currentEntry.sourceEtag&&editable.some(p=>p.id===currentEntry.projectId&&p.managedFiles)?<CandidateFollowups projectId={currentEntry.projectId} fileId={currentEntry.sourceFileId} etag={currentEntry.sourceEtag} actorId={user.id} draftId={currentEntry.id} onAssigned={()=>{setInspect(null);void load();setMessage("已加入项目跟进。")}}/>:currentEntry.aiDraft?<Button primary disabled={working||currentEntry.cashConflict===true} onClick={()=>void adopt(currentEntry)}>{working?"正在采纳…":"已核对原文，采纳为正式记录"}</Button>:<div className="pw-actions"><Button primary onClick={()=>setForm({type:currentEntry.type,entry:currentEntry})}>编辑记录</Button><button className="pw-button danger" disabled={working} onClick={()=>void deleteEntry(currentEntry)}>删除记录</button></div>)}</div></Dialog>}
  </div>;
}
