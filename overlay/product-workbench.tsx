"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { ArrowRight, Bell, BriefcaseBusiness, CalendarDays, ChevronRight, FileCheck2, FileSearch, Files, Folder, GitBranch, Landmark, Layers, LayoutDashboard, LogOut, Menu, NotebookPen, RefreshCw, Scale, Search, Settings2, Wallet } from "lucide-react";
import CloudEvidence, { downloadCloudSource, endCloudSession } from "./cloud-evidence";
import SpaceSync from "./space-sync";
import ManagedFiles from "./managed-files";
import {CandidateFollowups} from "./model-permission";
import WorkboardHome from "./workboard-home";
import {ProjectJournal} from "./project-register";
import AssetWorkspace from "./asset-workspace";
import FlowView from "./asset-flow-view";
import {recordSourceHref,resolveProject} from "./project-context";
import FollowupBoard from "./followup-board";
import InvestigationDesk from "./investigation-desk";
import AssetAgentDesk, { FundingBooks, isAssetSection } from "./asset-agent-desk";
import LedgerReview from "./asset-ledger-review";
import ReconciliationDesk from "./reconciliation-desk";
import ReportDesk from "./report-desk";
import {isLegalKind, LegalDesk, LegalFormFields, LegalDetail, legalFields, ReviewDecisionForm} from "./legal-register";
import type {LegalDetails,ReviewDecision} from "./legal-register";
import ClaimProgress from "./workboard-claim-progress";
import CaseDesk,{isCaseDeskView} from "./asset-case-desk";
import CaseSearch from "./case-search";
import CaseLayout from "./case-layout";
import ProjectEvidence from "./asset-project-evidence";
import {workingTab} from "./asset-case-model";
import {SubmitCaseReview,OpinionEvidence} from "./case-matters";
import "./product.css";
import "./case-shell.css";

type User = {id: string; username: string; name: string; role: "admin"|"manager"|"lawyer"|"client"; status: "active"|"pending"|"disabled"};
type Project = {caseWorkbench?:boolean; training?:boolean; managedFiles?:boolean; id: string; name: string; description: string; archived: boolean; version: number; access: "viewer"|"submitter"|"editor"|"manager"};
type Kind = "asset"|"valuation"|"flow"|"action"|"event"|"claim"|"opinion"|"review"|"followup";
type View = Kind|"overview"|"projects"|"project-files"|"evidence"|"search"|"investigation"|"delivery";
type EntrySource = {source?:string; sourceFileId?:string; sourceEtag?:string; quote?:string; location?:string};
type Entry = {sourceRevision?:string;legalDetails?:LegalDetails;legalHistory?:ReviewDecision[];fieldEvidence?:Record<string,EntrySource>; cashConflict?:boolean; sources?:EntrySource[]; cashReviewReason?:string; transferRef:string; cashDirection:string; outstandingAmount:string; aiDraft?:boolean; sourceFileId?:string; sourceEtag?:string; quote?:string; location?:string; clientVisible: boolean; id: string; projectId: string; type: Kind; title: string; source: string; date: string; dueDate: string; fromParty: string; toParty: string; amount: string; auctionAmount: string; assignee: string; status: string; notes: string; version: number; createdAt: string; updatedAt: string};
type Result = {title:string; context:string; excerpt:string; view:View; projectId:string; entry?:Entry};
type FormData = Pick<Entry,"clientVisible"|"projectId"|"type"|"title"|"source"|"date"|"dueDate"|"fromParty"|"toParty"|"amount"|"cashDirection"|"transferRef"|"outstandingAmount"|"auctionAmount"|"assignee"|"status"|"notes"> & {legalDetails?:LegalDetails};
type EntrySpec = {label:string; unit:string; title:string; source:string; date:string; amount?:string; parties?:[string,string]; notes:string; statuses:string[]};

const specs:Record<Kind,EntrySpec> = {
  asset:{label:"资产处置",unit:"资产",title:"资产名称",source:"权属或处置依据",date:"登记日期",amount:"账面金额",parties:["权利主体","持有或处置主体"],notes:"资产范围、权属及处置进展",statuses:["待核实","权属已核","处置中","已处置"]},
  valuation:{label:"资产估值",unit:"估值记录",title:"估值对象",source:"评估报告或可比依据",date:"估值基准日",amount:"评估参考金额",notes:"估值方法、范围与重要假设",statuses:["待估值","初步估值","待复核","已复核"]},
  flow:{label:"资金穿透",unit:"资金记录",title:"交易摘要",source:"流水、凭证或对账依据",date:"交易日期",amount:"交易金额",parties:["付款主体","收款主体"],notes:"资金用途、关联交易与核验情况",statuses:["实收","实付","待核对"]},
  action:{label:"法律行动",unit:"法律行动",title:"行动事项",source:"案号、文书或指令",date:"启动日期",notes:"请求、实施步骤与办理结果",statuses:["拟办","办理中","待反馈","已完成"]},
  event:{label:"事件监控",unit:"监控事件",title:"事件名称",source:"公告、通知或原始来源",date:"发生日期",notes:"事件事实、影响范围与跟踪要求",statuses:["待核实","跟踪中","已核实","已关闭","已撤销"]},
  claim:{label:"债权申报",unit:"债权申报",title:"申报事项",source:"合同、申报清单或回执",date:"申报登记日",amount:"原申报本金",parties:["债权人","债务人"],notes:"债权性质、证据组成与提交情况",statuses:["准备材料","待复核","已提交","需补正","已确认"]},
  opinion:{label:"初步法律判断",unit:"法律判断",title:"争点或判断事项",source:"事实及法律依据",date:"判断日期",notes:"办理备注与原有记录",statuses:["研判中","待复核","已出具"]},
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
  return sign+(csv?whole.toString():whole.toLocaleString("zh-CN"))+"."+decimals;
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
function login(){window.location.assign(api+"login?"+new URLSearchParams({return:window.location.pathname+window.location.search+window.location.hash}));}
function LegacyAssetDesk({label,initialOpen,children}:{label:string;initialOpen:boolean;children:ReactNode}){
  const [open,setOpen]=useState(initialOpen);
  return <details id={label==="人工调查与已保存的路径"?"relation-register":undefined} className="pw-panel" open={open} onToggle={e=>setOpen(e.currentTarget.open)}><summary>{label}</summary>{open&&children}</details>;
}
function PreviousFollowup({children,formal}:{children:ReactNode;formal:number}){
  const [open,setOpen]=useState(false);
  return <details className="pw-panel case-archive" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>正式跟进登记与导出{formal>0&&" · "+formal+" 条"}</summary>{open&&children}
  </details>;
}
function Button({children,onClick,primary=false,disabled=false}:{children:ReactNode;onClick:()=>void;primary?:boolean;disabled?:boolean}){return <button type="button" className={"pw-button"+(primary?" main":"")} disabled={disabled} onClick={onClick}>{children}</button>}
function Dialog({title,onClose,children,record=false}:{title:string;onClose:()=>void;children:ReactNode;record?:boolean}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{ref.current?.showModal();},[]);
  return <dialog ref={ref} aria-label={title} className={record?"pw-dialog pw-record-dialog":"pw-dialog"} onCancel={e=>{e.preventDefault();onClose();}}><div className="pw-spread"><h2>{title}</h2><Button onClick={onClose}>关闭</Button></div>{children}</dialog>;
}
function Empty({children}:{children:ReactNode}){return <div className="pw-empty">{children}</div>;}
function Brand(){return <div className="pw-brand"><Layers size={25} strokeWidth={1.7} aria-hidden="true"/><span>中融<strong>项目工作台</strong></span></div>;}
function Source({value}:{value:string}){let url:URL|undefined;try{url=new URL(value);}catch{}return url&&["https:","http:"].includes(url.protocol)?<a href={url.href} target="_blank" rel="noreferrer">{value}</a>:<>{value||"未登记"}</>;}
function FormField({label,children,wide}:{label:string;children:ReactNode;wide?:boolean}){return <label className={"pw-field"+(wide?" pw-wide":"")}><span>{label}</span>{children}</label>}
function EntryForm({kind,existing,projects,project,actor,onWrite,onClose,preset}:{preset?:LegalDetails;actor:string;kind:Kind;existing?:Entry;projects:Project[];project:string;onWrite:(fields:FormData)=>Promise<void>;onClose:()=>void}){
  const spec=specs[kind];
  const [data,set]=useState<FormData>(()=>({projectId:existing?.projectId||project||projects[0]?.id||"",type:kind,legalDetails:existing?.legalDetails||preset,clientVisible:existing?.clientVisible===true,title:existing?.title||(preset?.subject||"").slice(0,300),source:existing?.source||preset?.subject||"",date:existing?.date??today(),dueDate:existing?.dueDate||"",fromParty:existing?.fromParty||"",toParty:existing?.toParty||"",amount:existing?.amount||"",auctionAmount:existing?.auctionAmount||"",cashDirection:existing?.cashDirection||"",transferRef:existing?.transferRef||"",outstandingAmount:existing?.outstandingAmount||"",assignee:existing?.assignee||"",status:existing?.status||(kind==="flow"?"待核对":spec.statuses[0]),notes:existing?.notes||""}));
  const comparison=kind==="valuation"?compareAuction(data.amount,data.auctionAmount):null;
  const [error,setError]=useState(""),[saving,setSaving]=useState(false);
  const binding=(k:Exclude<keyof FormData,"clientVisible"|"legalDetails">)=>({value:data[k],onChange:(e:{target:{value:string}})=>set(d=>({...d,[k]:e.target.value}))});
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
    {isLegalKind(kind)&&<LegalFormFields kind={kind} values={data.legalDetails||{}} onChange={legalDetails=>set(d=>({...d,legalDetails}))} project={project} actor={actor} request={request} managed={!!projects.find(p=>p.id===project)?.managedFiles}/>}
    {kind==="opinion"&&data.legalDetails&&(data.legalDetails.caseDoc||data.legalDetails.caseEvent)&&<OpinionEvidence project={project} actor={actor} request={request} fields={data.legalDetails} change={legalDetails=>set(d=>({...d,legalDetails}))}/>}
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
  if(entry.sources?.length)return entry.sources;
  return entry.sourceFileId?[entry]:[];
}
function RecordEvidence({entry,managed,busy,download}:{entry:Entry;managed:boolean;busy:boolean;download:(source:EntrySource)=>void}){
  const sources=recordSources(entry);
  if(!sources.length)return null;
  return <section className="pw-wide pw-origins" aria-label="原件依据"><h3>原件依据 <small>{sources.length} 处</small></h3>
    {sources.map((source,index)=>{
      const filename=(source.source||"项目原件").split("/").pop()||"项目原件";
      const href=managed&&source.sourceFileId&&source.sourceEtag?recordSourceHref(entry.projectId,entry.id,source.sourceFileId,source.sourceEtag,source.location||"",new URL(window.location.href)):"";
      return <article key={[source.sourceFileId,source.sourceEtag,source.location,index].join("|")}>
        <div className="pw-origin-title"><strong>{filename}</strong>{source.location&&<small>{source.location}</small>}</div>
        {source.quote&&<blockquote className="pw-draft-quote">{source.quote}</blockquote>}
        <div className="pw-actions">
          {href&&<a className="pw-link" href={href} onClick={event=>{
            if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
            const current=new URL(window.location.href);
            current.searchParams.set("entry",entry.id);
            window.history.replaceState(window.history.state,"",current);
          }}>打开原件核对</a>}
          {source.sourceFileId&&source.sourceEtag&&<button className="pw-link" disabled={busy} onClick={()=>download(source)}>下载原文</button>}
          <details><summary>来源版本</summary>{source.source&&<p>{source.source}</p>}<p>文件 ID　{source.sourceFileId||"未提供"}</p><p>原文版本　{source.sourceEtag||"未提供"}</p></details>
        </div>
      </article>;
    })}
  </section>;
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
type BankTotals={observer:string;observers:string[];totals:{currency:string;income:string;expense:string}[]};
function BankCashSummary({projectId,actorId}:{projectId:string;actorId:string}){
  const [observer,setObserver]=useState(""),[snapshot,setSnapshot]=useState<BankTotals|null>(null),[error,setError]=useState("");
  const [retry,setRetry]=useState(0);
  useEffect(()=>{
    const ac=new AbortController();
    setSnapshot(null);setError("");
    const query=new URLSearchParams({projectId,expectedActorId:actorId,...(observer?{observer}:{})});
    request<BankTotals>("reconciliation?"+query,undefined,ac.signal).then(res=>{
      if(!ac.signal.aborted)setSnapshot(res);
    }).catch(err=>{if(!ac.signal.aborted)setError(why(err));});
    return ()=>ac.abort();
  },[projectId,actorId,observer,retry]);
  if(error)return <p role="alert">{error} <button className="pw-link" onClick={()=>setRetry(n=>n+1)}>重试</button></p>;
  if(!snapshot)return <p role="status">正在读取已核凭证…</p>;
  return <div className="jr-bank-summary">
    {snapshot.observers.length>0&&<label>观察主体 <select value={snapshot.observer} onChange={e=>setObserver(e.target.value)}>{snapshot.observers.map(name=><option key={name}>{name}</option>)}</select></label>}
    {snapshot.totals.length?<div className="pw-table-wrap"><table className="pw-table"><thead><tr><th>币种</th><th className="pw-amount">已核收入</th><th className="pw-amount">已核支出</th></tr></thead><tbody>{snapshot.totals.map(t=><tr key={t.currency}><td>{t.currency}</td><td className="pw-amount">{t.income}</td><td className="pw-amount">{t.expense}</td></tr>)}</tbody></table></div>:<p className="pw-hint">当前范围尚无已核交易。</p>}
    <a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"flow",project:projectId,flowBook:"bank",observer:snapshot.observer})}>查看银行凭证与交易</a>
  </div>;
}
type CashConfirmation={date:string;fromParty:string;toParty:string;amount:string;transferRef:string;cashDirection:string;note:string;sourceRevision:string};
function ConfirmPayment({entry,busy,confirm,adopt}:{entry:Entry;busy:boolean;confirm:(value:CashConfirmation)=>void;adopt:()=>void}){
  return <div className="jr-payment-review"><h3>核对收付</h3>
    {entry.cashConflict?<p role="status">凭证记载存在冲突，补齐或更正原件后再登记。</p>:<>
      <form onSubmit={event=>{
        event.preventDefault();if(busy)return;
        const fields=new window.FormData(event.currentTarget);
        confirm({amount:String(fields.get("amount")),transferRef:String(fields.get("ref")).trim(),
          cashDirection:String(fields.get("direction")),date:String(fields.get("date")),fromParty:String(fields.get("fromParty")).trim(),toParty:String(fields.get("toParty")).trim(),note:String(fields.get("note")).trim(),sourceRevision:entry.sourceRevision||""});
      }}>
        <label>原件金额（人民币元）<input name="amount" type="number" step="0.01" min="0.01" defaultValue={entry.amount} required/></label>
        <label>交易流水号<input name="ref" maxLength={128} defaultValue={entry.transferRef} readOnly={!!entry.transferRef} required/></label>
        <label>项目收付方向<select name="direction" defaultValue={entry.cashDirection} required><option value="">选择方向</option><option value="income">实收</option><option value="expense">实付</option></select></label>
        <label>交易日期<input type="date" name="date" defaultValue={entry.date}/></label>
        <label>付款账户或主体<input name="fromParty" maxLength={300} defaultValue={entry.fromParty}/></label>
        <label>收款账户或主体<input name="toParty" maxLength={300} defaultValue={entry.toParty}/></label>
        <label>核对依据<textarea name="note" maxLength={1200} required placeholder="记账主体、到账或支付凭证及其位置"/></label>
        <small>同一笔流水只记一次。填齐收付双方后，可在资金流向中查看。</small>
        <div className="pw-actions"><button className="pw-button main" disabled={busy||!entry.sourceRevision}>核对并登记收付</button><button type="button" className="pw-link" disabled={busy} onClick={adopt}>仅登记为待核实</button></div>
      </form></>}
    </div>;
}
type CashBucket="confirmed-income"|"confirmed-expense"|"pending-income"|"pending-expense"|"cash";
const cashBuckets:Record<CashBucket,string>={
  "confirmed-income":"已登记实收","confirmed-expense":"已登记实付","pending-income":"待核收入","pending-expense":"待核支出",cash:"收付条件待核对",
};
function cashBucket(row:Entry):CashBucket|null{
  if(row.type!=="flow")return null;
  if(!row.aiDraft&&row.status==="实收")return "confirmed-income";
  if(!row.aiDraft&&row.status==="实付")return "confirmed-expense";
  if(eligibleForPreview(row))return row.cashDirection==="income"?"pending-income":"pending-expense";
  return "cash";
}
function CashSummary({rows,drafts,internal,selected,onPick}:{rows:Entry[];drafts:Entry[];internal:boolean;selected?:string;onPick?:(scope:CashBucket)=>void}){
  const all=internal?[...rows,...drafts]:rows;
  const amounts=(Object.keys(cashBuckets) as CashBucket[]).filter(k=>k!=="cash"&&(internal||k.startsWith("confirmed-")));
  const excluded=internal?all.filter(row=>cashBucket(row)==="cash").length:0;
  return <section className="pw-panel jr-money-panel" aria-label="项目收付款">
    <div className="pw-spread"><h2>收付汇总</h2><small className="pw-hint">人民币元</small></div>
    <div className="jr-money-grid">{amounts.map(k=>{
      const group=all.filter(row=>cashBucket(row)===k);
      const value=<><span>{cashBuckets[k]}</span><strong>{total(group)}</strong><small>{group.length} 笔</small></>;
      return onPick?<button key={k} type="button" aria-pressed={selected===k} data-metric={k} onClick={()=>onPick(k)}>{value}</button>:<div key={k} data-metric={k}>{value}</div>;
    })}</div>
    {excluded>0&&<div className="jr-cash-note">{onPick?<button className="pw-link" aria-pressed={selected==="cash"} onClick={()=>onPick("cash")}>查看 {excluded} 条未计入金额的资金线索 <ChevronRight size={14}/></button>:<small>{excluded} 条资金线索未计入待核金额</small>}</div>}
  </section>;
}

type BookTab="records"|"cashbook"|"review"|"journal"|"about";
function DailyLedger({project,actor,role,rows,drafts,localDay,inspect,currentId,onChanged,onCreate,children}:{
  project:Project;actor:string;role:User["role"];rows:Entry[];drafts:Entry[];localDay:string;inspect:(entry:Entry)=>void;currentId?:string;onChanged:()=>Promise<boolean>;onCreate:(kind:Kind)=>void;children?:ReactNode;
}){
  const internal=role!=="client";
  const params=()=>new URLSearchParams(typeof window==="undefined"?"":window.location.search);
  const initialScope=()=>{
    const value=params().get("ledgerScope")||"formal";
    if(internal&&["all","draft",...Object.keys(cashBuckets)].includes(value))return value;
    return ["formal","deadlines","cash-all","confirmed-income","confirmed-expense"].includes(value)?value:"formal";
  };
  const [tab,setTab]=useState<BookTab>(()=>{
    if(typeof window==="undefined")return "records";
    const url=new URL(window.location.href),scope=initialScope();
    if(internal&&(url.hash==="#work-journal"||url.searchParams.has("timeTask")))return "journal";
    if(internal&&(url.hash==="#ledger-review"||url.searchParams.has("review")||scope==="draft"))return "review";
    if(url.hash==="#project-profile")return "about";
    return scope==="cash-all"||Object.hasOwn(cashBuckets,scope)?"cashbook":"records";
  });
  const [kind,setKind]=useState<Kind|"">(()=>{const k=params().get("ledgerKind")||"";return isKind(k)&&canReadType(role,k)?k:"";});
  const [scope,setScope]=useState(initialScope);
  const [term,setTerm]=useState(()=>params().get("ledgerQ")||""),[limit,setLimit]=useState(10);
  const [bank,setBank]=useState(false);
  useEffect(()=>{
    const url=new URL(window.location.href);
    for(const [name,value] of [["ledgerKind",kind],["ledgerScope",scope==="formal"?"":scope],["ledgerQ",term]]){
      if(value)url.searchParams.set(name,value);else url.searchParams.delete(name);
    }
    window.history.replaceState(window.history.state,"",url);
  },[kind,scope,term]);
  function switchTab(next:BookTab){
    if(next===tab)return;
    setTab(next);setKind("");setTerm("");setLimit(10);setBank(false);
    setScope(next==="cashbook"?"cash-all":next==="review"?"draft":"formal");
    const url=new URL(window.location.href);
    url.hash=next==="review"?"ledger-review":next==="journal"?"work-journal":next==="about"?"project-profile":"";
    if(next!=="review"){url.searchParams.delete("review");url.searchParams.delete("reviewFact");}
    window.history.replaceState(window.history.state,"",url);
  }
  const formal=rows.filter(e=>canReadType(role,e.type)&&(internal||e.clientVisible));
  const pending=internal?drafts.filter(e=>canReadType(role,e.type)):[];
  const all=[...formal,...pending];
  const cashRows=formal.filter(e=>e.type==="flow"&&(internal||!!confirmedDirection(e.status)));
  const cashDrafts=pending.filter(e=>e.type==="flow");
  const q=term.trim().toLocaleLowerCase();
  const matches=(row:Entry)=>!q||[row.title,row.status,row.source,row.quote,row.location,row.amount,total([row]),row.transferRef,row.fromParty,row.toParty,row.assignee,...recordSources(row).map(s=>s.source)].some(v=>v?.toLocaleLowerCase().includes(q));
  const bookMode=tab==="cashbook";
  const matchingCash=cashRows.filter(matches),matchingDrafts=cashDrafts.filter(matches);
  const filtered=(bookMode?[...matchingCash,...matchingDrafts].filter(e=>scope==="cash-all"||cashBucket(e)===scope)
    :(scope==="all"?all:formal).filter(e=>(!kind||e.type===kind)&&(scope!=="deadlines"||deadlineBucket(e,localDay))&&matches(e)))
    .sort((a,b)=>scope==="deadlines"?a.dueDate.localeCompare(b.dueDate)||a.title.localeCompare(b.title,"zh-CN"):(b.date||b.updatedAt||"").localeCompare(a.date||a.updatedAt||"")||a.title.localeCompare(b.title,"zh-CN")||a.id.localeCompare(b.id));
  const cards=[
    {id:"records" as const,title:"业务登记",count:formal.length,unit:"条已登记",icon:BriefcaseBusiness},
    {id:"cashbook" as const,title:"收付核账",count:cashRows.length+cashDrafts.length,unit:internal?"条记录及线索":"条已披露收付",icon:Wallet},
    ...(internal?[{id:"review" as const,title:"资料核对",count:pending.length,unit:"条业务摘录待核",icon:FileCheck2}]:[]),
  ];
  const clear=()=>{setKind("");setTerm("");setScope(bookMode?"cash-all":"formal");setLimit(10);};
  const selectedCash=Object.hasOwn(cashBuckets,scope)?cashBuckets[scope as CashBucket]:"全部收付";
  const createType=bookMode?"flow":kind;
  const showRegister=!!createType&&!(createType==="followup"&&project.managedFiles)&&canEdit(project)&&roleWrites[role].includes(createType);
  return <div className="pw-stack jr-ledger">
    <div className="jr-book-bar"><div>
      {internal&&<button className="pw-link" aria-pressed={tab==="journal"} onClick={()=>switchTab("journal")}><NotebookPen size={15}/>工时与办理记录</button>}
      <button className="pw-link" aria-pressed={tab==="about"} onClick={()=>switchTab("about")}>项目概况</button>
      {project.managedFiles&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"project-files",project:project.id})}>项目原件 <ChevronRight size={14}/></a>}
    </div></div>
    <nav className="jr-book-cards" aria-label="台账栏目">{cards.map(({id,title,count,unit,icon:Icon})=><button type="button" key={id} aria-pressed={tab===id} onClick={()=>switchTab(id)}><span><Icon size={17} aria-hidden="true"/>{title}<ChevronRight size={15} aria-hidden="true"/></span><span><strong>{count}</strong><small>{unit}</small></span></button>)}</nav>
    {bookMode&&internal&&project.managedFiles&&<div className="jr-tabs" role="group" aria-label="收付口径"><button aria-pressed={!bank} onClick={()=>setBank(false)}>业务收付记录</button><button aria-pressed={bank} onClick={()=>setBank(true)}>已核银行凭证</button></div>}
    {bookMode&&bank?<section className="pw-panel"><h2>已核银行凭证</h2><BankCashSummary projectId={project.id} actorId={actor}/></section>:<>
    {bookMode&&<CashSummary rows={matchingCash} drafts={matchingDrafts} internal={internal} selected={scope} onPick={s=>{setScope(s);setLimit(10);}}/>}
    {(tab==="records"||bookMode)&&<section id="jr-module-ledger" className="pw-panel jr-book-detail">
      <div className="pw-spread"><h2>{bookMode?"收付明细":"项目业务记录"}</h2>{showRegister&&<button className="pw-button" onClick={()=>onCreate(createType as Kind)}>登记{bookMode?"收付":specs[createType as Kind].unit}</button>}</div>
      <div className="pw-filters jr-book-filter">
        {bookMode?<label>款项范围 <select value={scope} onChange={e=>{setScope(e.target.value);setLimit(10);}}><option value="cash-all">全部收付</option>{Object.entries(cashBuckets).filter(([k])=>internal||k.startsWith("confirmed-")).map(([k,label])=><option key={k} value={k}>{label}</option>)}</select></label>:<>
          <label>业务类型 <select value={kind} onChange={e=>{setKind(e.target.value as Kind|"");setLimit(10);}}><option value="">全部类型</option>{(Object.keys(specs) as Kind[]).filter(k=>canReadType(role,k)).map(k=><option key={k} value={k}>{specs[k].label}</option>)}</select></label>
          <label>记录范围 <select value={scope} onChange={e=>{setScope(e.target.value);setLimit(10);}}><option value="formal">已登记事项</option><option value="deadlines">逾期及七日内到期的跟进或事件</option>{internal&&<option value="all">含待核业务摘录</option>}</select></label>
        </>}
        <input aria-label="查找台账记录" type="search" value={term} placeholder={bookMode?"查流水号、收付方或凭证":"查事项、经办人或原件"} onChange={e=>{setTerm(e.target.value);setLimit(10);}}/>
      </div>
      <div className="jr-book-results" role="status"><span>{bookMode?selectedCash:scope==="deadlines"?"办理期限":scope==="all"?"登记与待核事项":"已登记事项"} · {filtered.length} 条</span>{(kind||q||scope!==(bookMode?"cash-all":"formal"))&&<button className="pw-link" onClick={clear}>清除筛选</button>}</div>
      {filtered.length?<div className="pw-table-wrap"><table className={"pw-table jr-record-table"+(bookMode?" jr-cash-table":"")}><thead><tr><th>{bookMode?"交易 / 凭证":"事项 / 原件"}</th><th>{bookMode?"收付双方":"业务类型 / 经办人"}</th><th>{bookMode?"核账状态":"办理状态"}</th><th className="pw-amount">{bookMode?"交易金额（元）":"材料金额（元）"}</th><th>{bookMode?"交易日期":"办理期限"}</th></tr></thead>
        <tbody>{filtered.slice(0,limit).map(e=>{
          const original=recordSources(e)[0],file=(original?.source||e.source||"").split("/").pop();
          const source=[file,original?.location&&!file?.includes(original.location)?original.location:""].filter(Boolean).join(" · ");
          return <tr key={e.id} data-current={currentId===e.id||undefined}>
            <td className="wrap"><button className="jr-record-link" onClick={()=>inspect(e)}>{e.title}</button>{source&&<small>{source}</small>}{bookMode&&e.transferRef&&<small>流水号 {e.transferRef}</small>}{bookMode&&e.cashReviewReason&&<small>{e.cashReviewReason}</small>}</td>
            <td>{bookMode?<><small>付　{e.fromParty||"待核"}</small><small>收　{e.toParty||"待核"}</small></>:<>{specs[e.type].label}{e.assignee&&<small>{e.assignee}</small>}</>}</td>
            <td><span className={e.aiDraft?"jr-draft":"pw-tag quiet"}>{bookMode?cashBuckets[cashBucket(e)!]:e.aiDraft?"资料待核":e.status||"已登记"}</span></td>
            <td className="pw-amount" data-empty={cash(e.amount)===null||undefined}>{total([e])}</td>
            <td data-empty={!(bookMode?e.date:e.dueDate)||undefined}>{(bookMode?e.date:e.dueDate)||"—"}{!bookMode&&deadlineBucket(e,localDay)&&<small>{deadlineLabels[deadlineBucket(e,localDay)!]}</small>}</td>
          </tr>;
        })}</tbody></table></div>:<div className="jr-book-empty">{q||kind||!["cash-all","formal"].includes(scope)?"当前筛选下没有记录。":bookMode?"尚无可查看的收付记录。":!internal?"暂无已披露的业务记录。":"尚无已登记业务记录。"}{tab==="records"&&scope==="formal"&&!kind&&!q&&pending.length>0&&<button className="pw-link" onClick={()=>switchTab("review")}>核对 {pending.length} 条业务摘录 <ChevronRight size={14}/></button>}</div>}
      {filtered.length>limit&&<button className="pw-link jr-more" onClick={()=>setLimit(n=>n+20)}>再显示 {Math.min(20,filtered.length-limit)} 条 · 当前 {limit} / {filtered.length}</button>}
    </section>}</>}
    {tab==="records"&&children}
    {tab==="review"&&internal&&<LedgerReview project={project.id} actor={actor} managed={!!project.managedFiles} draftCount={pending.length} request={request}><DraftReviewList drafts={pending} inspect={inspect} kind={kind} setKind={setKind} term={term} setTerm={setTerm}/></LedgerReview>}
    {tab==="journal"&&internal&&<ProjectJournal project={project} actorId={actor} editable={canEdit(project)} request={request}/>}
    {tab==="about"&&<section className="pw-panel"><h2>项目概况</h2><p>{project.description||project.name}</p><small className="pw-hint">项目编号　{project.id}</small>{role==="manager"&&project.access==="manager"&&<ProjectControl key={project.version} project={project} onChanged={onChanged}/>}</section>}
  </div>;
}
function DraftReviewList({drafts,inspect,kind,setKind,term,setTerm}:{drafts:Entry[];inspect:(entry:Entry)=>void;kind:Kind|"";setKind:(kind:Kind|"")=>void;term:string;setTerm:(value:string)=>void}){
  const [limit,setLimit]=useState(10);
  const needle=term.trim().toLocaleLowerCase();
  const rows=drafts.filter(e=>(!kind||e.type===kind)&&(!needle||[e.title,e.source,e.quote,e.transferRef,e.assignee].some(v=>v?.toLocaleLowerCase().includes(needle)))).sort((a,b)=>
    (a.dueDate||"9999").localeCompare(b.dueDate||"9999")||a.title.localeCompare(b.title,"zh-CN"));
  if(!drafts.length)return <p className="pw-empty">暂无待核业务记录。</p>;
  return <><div className="lr-tools"><label>业务类别 <select value={kind} onChange={e=>{setKind(e.target.value as Kind|"");setLimit(10);}}>
    <option value="">全部类别</option>{Object.entries(specs).filter(([k])=>k===kind||drafts.some(e=>e.type===k)).map(([k,s])=>
      <option key={k} value={k}>{s.label}</option>)}</select></label><input type="search" aria-label="查找待核摘录" placeholder="查摘录或原件" value={term} onChange={e=>{setTerm(e.target.value);setLimit(10);}}/><span>共 {rows.length} 条</span></div>
    <ul className="lr-list">{rows.slice(0,limit).map(e=>{
      const src=recordSources(e)[0];
      return <li key={e.id}><button className="lr-row" type="button" onClick={()=>inspect(e)}>
        <span><small>{specs[e.type].label}{e.dueDate&&" · 期限 "+e.dueDate}</small><strong>{e.title}</strong>
          {src&&<small>{[src.source,src.location].filter(Boolean).join(" · ")}</small>}</span>
        <span className="lr-value">{e.amount&&total([e])+" 元"}</span><span className="lr-action">核对原文</span>
      </button></li>;
    })}</ul>{!rows.length&&<p className="pw-empty">当前筛选下没有待核摘录。</p>}
    {rows.length>limit&&<button className="pw-link" onClick={()=>setLimit(n=>n+10)}>再显示 10 条</button>}</>;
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
  if(isLegalKind(kind))columnNames.push(...legalFields[kind].map(f=>f.label+(f.amount?"（人民币元）":"")));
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
    if(isLegalKind(kind))columns.push(...legalFields[kind].map(f=>csvText(row.legalDetails?.[f.id]||"")));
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
    ...legalFields.claim.map(f=>[f.label+(f.amount?"（人民币元）":""),record.legalDetails?.[f.id]||""]),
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
  const [projectsReady,setProjectsReady]=useState(false),[ledgerProject,setLedgerProject]=useState<string|null>(null);
  const [loc,setLoc]=useState({view:"overview" as View,project:"",demo:false});
  const [query,setQuery]=useState(""),[status,setStatus]=useState(""),[message,setMessage]=useState(""),[error,setError]=useState("");
  const [manualRefresh,setManualRefresh]=useState(0);
  const [mobile,setMobile]=useState(false),[inspect,setInspect]=useState<Entry|null>(null),[form,setForm]=useState<{type:Kind;entry?:Entry;preset?:LegalDetails}|null>(null);
  const [createProject,setCreateProject]=useState(false),[pName,setPName]=useState(""),[pDescription,setPDescription]=useState(""),[dialogError,setDialogError]=useState(""),[working,setWorking]=useState(false);
  const generation=useRef(0);
  const activeLoad=useRef<AbortController|null>(null);
  const principal=useRef("");
  const signOutLocal=useCallback(()=>{generation.current++;activeLoad.current?.abort();activeLoad.current=null;principal.current="";setProjectsReady(false);setLedgerProject(null);setUser(null);setProjects([]);setEntries([]);setForm(null);setInspect(null);setCreateProject(false);setInitial(false);setLoading(false);setMessage("");setError("");},[]);
  const load=useCallback(async(passive=false)=>{
    const editing=()=>!!document.querySelector("dialog[open],.pw-project-settings[open]");
    if(passive&&(activeLoad.current||document.visibilityState!=="visible"||editing()))return false;
    activeLoad.current?.abort();
    const controller=new AbortController();
    activeLoad.current=controller;
    const g=++generation.current;
    const destination=route();
    let projectsVerified=false;
    setLoading(true);setError("");
    async function read<T>(path:string,label:string,timeout:number){
      const timer=window.setTimeout(()=>controller.abort(new Error(label+"超时，请刷新重试。")),timeout);
      try{return await request<T>(path,undefined,controller.signal);}
      finally{window.clearTimeout(timer);}
    }
    try{
      const session=await read<{user:User}>("session","核对账号",15000);
      if(g!==generation.current)return false;
      if(!session.user?.id)throw new Error("账号信息缺少用户标识。");
      const nextIdentity=[session.user.id,session.user.role,session.user.status].join("/");
      if(principal.current && principal.current!==nextIdentity){
        setProjectsReady(false);setLedgerProject(null);setEntries([]);setProjects([]);setInspect(null);setForm(null);setCreateProject(false);setDialogError("");setMessage("");
      }
      principal.current=nextIdentity;
      setUser(session.user);setInitial(false);
      if(session.user.status!=="active"){setProjectsReady(false);setLedgerProject(null);setEntries([]);setProjects([]);return false;}
      const p=await read<{projects:Project[]}>("projects","读取项目",20000);
      if(g!==generation.current)return false;
      if(!Array.isArray(p.projects))throw new Error("项目列表响应格式不完整。");
      const current=resolveProject(p.projects,destination.project);
      projectsVerified=true;
      setProjects(p.projects);setProjectsReady(true);
      if(!current||destination.view==="project-files"&&!current.caseWorkbench){
        setLedgerProject(current?null:"");setEntries([]);return true;
      }
      const e=await read<{entries:Entry[]}>("entries?"+new URLSearchParams({projectId:current.id}),"读取项目台账",90000);
      if(g!==generation.current)return false;
      if(passive&&editing())return false;
      if(!Array.isArray(e.entries))throw new Error("业务记录响应格式不完整。");
      setEntries(e.entries.filter(entry=>entry.projectId===current.id));setLedgerProject(current.id);
      if(!passive&&destination.view==="flow"){
        const url=new URL(window.location.href),id=url.searchParams.get("entry");
        const record=id&&e.entries.find(entry=>entry.id===id&&entry.type==="flow"&&entry.projectId===current.id&&!entry.aiDraft);
        if(record){setInspect(record);url.searchParams.delete("entry");window.history.replaceState(history.state,"",url);}
      }
      return true;
    }catch(e){
      if(g!==generation.current)return false;
      if(passive&&destination.view!=="overview"&&editing()&&!(e instanceof ApiError&&(e.status===401||e.status===403)))return false;
      if(e instanceof ApiError&&e.status===401){signOutLocal();return false;}
      if(!projectsVerified||(e instanceof ApiError&&e.status===403)){setProjectsReady(false);setProjects([]);}
      setLedgerProject(null);setEntries([]);setForm(null);setInspect(null);setCreateProject(false);
      const detail=why(controller.signal.aborted?controller.signal.reason:e);
      setError(projectsVerified&&detail==="工作台资料空间的连接授权暂不可用"
        ?"工作台暂时无法连接项目云盘，台账数据未载入。":detail);
      return false;
    }finally{if(g===generation.current){activeLoad.current=null;setInitial(false);setLoading(false);}}
  },[signOutLocal]);
  useEffect(()=>{
    const onRoute=()=>{setLoc(route());setForm(null);setInspect(null);setQuery("");setStatus("");setDeadline("");setMobile(false);setCreateProject(false);void load();};
    const visible=()=>{void load(true);};
    document.addEventListener("visibilitychange",visible);
    onRoute();window.addEventListener("popstate",onRoute);
    const restored=(e:PageTransitionEvent)=>{if(e.persisted)window.location.reload()};
    window.addEventListener("pageshow",restored);
    return()=>{generation.current++;activeLoad.current?.abort();activeLoad.current=null;document.removeEventListener("visibilitychange",visible);window.removeEventListener("popstate",onRoute);window.removeEventListener("pageshow",restored);};
  },[load]);
  function navigate(view:View,project="",demo=false){
    const s=new URLSearchParams({view});if(project)s.set("project",project);
    if(demo)s.set("demo","1");
    const current=new URLSearchParams(window.location.search);
    const previous=route();
    if(project===previous.project&&isAssetSection(previous.view)&&(view==="flow"||view==="investigation")&&current.get("productId")){
      s.set("productId",current.get("productId")!);
    }
    if(project!==previous.project){window.location.assign("/workbench/?"+s);return;}
    window.history.pushState(null,"","/workbench/?"+s);setLoc({view,project,demo});setQuery("");setStatus("");setDeadline("");setForm(null);setInspect(null);setMessage("");setError("");setMobile(false);setCreateProject(false);
    if((previous.view==="project-files")!==(view==="project-files"))void load();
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
  const dataAvailable=projectsReady&&(view==="project-files"||ledgerProject===projectId);
  useEffect(()=>{
    if(!projectsReady||loc.project||!projectId||route().project)return;
    const url=new URL(window.location.href);
    url.searchParams.set("project",projectId);
    window.history.replaceState(window.history.state,"",url);
    setLoc(route());
  },[projectsReady,loc.project,projectId]);
  useEffect(()=>{
    if(!selected?.caseWorkbench||view!=="event")return;
    const url=new URL(window.location.href);
    url.searchParams.set("view","followup");url.searchParams.set("tab","events");
    window.history.replaceState(window.history.state,"",url);setLoc(route());
  },[selected?.caseWorkbench,view]);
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
  useEffect(()=>{
    if(!user||!projectId||ledgerProject!==projectId||view==="project-files")return;
    const url=new URL(window.location.href), id=url.searchParams.get("entry");
    if(!id||url.searchParams.get("project")!==projectId)return;
    url.searchParams.delete("entry");
    window.history.replaceState(window.history.state,"",url);
    const row=allEntries.find(item=>item.id===id&&item.projectId===projectId&&canReadType(user.role,item.type));
    if(row){setInspect(row);setDialogError("");}
    else setMessage("该记录已更新或当前账号无权查看，请在台账中重新查找。");
  },[allEntries,ledgerProject,view,projectId,user]);
  const currentAuction=currentEntry?.type==="valuation"?cash(currentEntry.auctionAmount):null;
  const currentComparison=currentEntry?.type==="valuation"?compareAuction(currentEntry.amount,currentEntry.auctionAmount):null;
  const currentDeadline=currentEntry?deadlineBucket(currentEntry,localDay):null;
  const updateProjects=scope.map(p=>({...p,access:user?.role==="client"?"viewer" as const:p.access}));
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
    try{await downloadCloudSource(projectId,source.sourceFileId,source.source?.split("/").pop()||"项目原件",source.sourceEtag,()=>principal.current===identity);}
    catch(err){setDialogError(why(err));}finally{setWorking(false);}
  }
  async function adopt(draft:Entry,cashConfirmation?:CashConfirmation){
    if(working||!draft.aiDraft)return;
    setWorking(true);setDialogError("");
    try{
      const {entry}=await request<{entry:Entry}>("ai-adopt",{projectId:draft.projectId,id:draft.id,...(cashConfirmation?{cashConfirmation,expectedActorId:user?.id}:{})});
      if(!entry?.id||entry.aiDraft)throw new Error("服务未返回已采纳的正式记录，请刷新核对。");
      setInspect(null);
      if(await load())setMessage(cashConfirmation?"已核对收付款并关联凭证。":"已采纳，记录已加入正式台账。");
    }catch(err){setDialogError(why(err));}finally{setWorking(false);}
  }
  const inspectEntry=(e:Entry)=>{setDialogError("");setInspect(e);};
  async function recordDecision(entry:Entry,status:string,legalDetails:LegalDetails){
    const result=await request<{entry:Entry}>("entries",{projectId:entry.projectId,id:entry.id,version:entry.version,status,legalDetails});
    if(!result.entry?.id)throw Error("服务未返回复核记录。");
    if(await load())inspectEntry(result.entry);
  }
  const writableOpinion=(entry:Entry)=>!!user&&roleWrites[user.role].includes("review")&&editable.some(p=>p.id===entry.projectId);
  async function submitOpinion(entry:Entry,assignment?:LegalDetails){
    if(working||!writableOpinion(entry))return;
    setWorking(true);setDialogError("");
    try{
      const res=await request<{entry:Entry}>("entries",{projectId:entry.projectId,type:"review",title:entry.title,date:today(),status:"待审查",source:entry.source,assignee:assignment?.assignee||"",dueDate:assignment?.dueDate||"",legalDetails:{opinionId:entry.id,submittedVersion:String(entry.version),reviewerId:assignment?.reviewerId||"",reviewNote:assignment?.reviewNote||""}});
      if(!res.entry?.id)throw Error("服务未返回送审记录。");
      setInspect(null);
      if(await load()){navigate("review",entry.projectId);inspectEntry(res.entry);setMessage("该版本已送审。");}
    }catch(e){setDialogError(why(e));}finally{setWorking(false);}
  }
  async function addProject(event:FormEvent){
    event.preventDefault();if(working)return;setWorking(true);setDialogError("");
    try{const {project}=await request<{project:Project}>("projects",{name:pName.trim(),description:pDescription.trim()});if(!project?.id)throw new Error("服务未返回项目编号。");setCreateProject(false);if(await load()){navigate("projects",project.id);setMessage("项目已创建。");}}
    catch(err){setDialogError(why(err));}finally{setWorking(false);}
  }
  if(initial||!user||user.status!=="active"){
    const pending=user?.status==="pending",disabled=user?.status==="disabled";
    return <main className="pw pw-gate"><section className="pw-panel"><Brand/><h1>{initial?"正在连接":pending?"账号待开通":disabled?"账号已停用":error?"连接未完成":"登录工作台"}</h1><p>{error||(pending?"请联系项目管理员审核账号并分配项目。":disabled?"请联系项目管理员核对账号状态。":initial?"正在核对云盘身份。":"使用项目云盘账号登录，查看你参与的项目。")}</p><div className="pw-actions">{!initial&&!user&&<Button primary onClick={login}>使用云盘账号登录 <ArrowRight size={16}/></Button>}{!initial&&(user||error)&&<Button onClick={()=>void load()}>刷新状态</Button>}{user&&<Button disabled={working} onClick={()=>void logout()}>退出账号</Button>}</div></section></main>;
  }
  const title=view==="investigation"&&selected?.caseWorkbench?"产品投向追踪":names.get(view)||"业务工作台";
  const activeProjects=projects.filter(p=>!p.training&&!p.archived);
  const archivedProjects=projects.filter(p=>!p.training&&p.archived);
  const trainingProjects=projects.filter(p=>p.training);
  const defaultOfficial=resolveProject(projects,"");
  const demo=!!(selected?.training&&loc.demo&&(view==="flow"||view==="valuation"||view==="asset"));
  const detailRow=(label:string,value:ReactNode)=><div key={label}><div className="pw-sub">{label}</div><p>{value}</p></div>;
  const cloud=(v:"project-files"|"evidence"|"followup"|"projects")=><CloudEvidence key={[user.id,user.role,selected?.id,selected?.access,v].join("/")} actor={user.id} projects={updateProjects} view={v} projectId={selected?.id} clientMode={user.role==="client"} onSessionChange={signOutLocal}/>;
  const newProjectButton=user.role==="manager"&&<Button onClick={()=>{setPName("");setPDescription("");setDialogError("");setCreateProject(true);}}>新建项目</Button>;
  let content:ReactNode=null;
  let assetActions:ReactNode=null;
  if(!projectsReady||(!dataAvailable&&view!=="overview"&&!(view==="followup"&&selected?.managedFiles)))content=<Empty>{loading?(projectsReady?"正在读取项目台账…":"正在读取项目…"):"资料未载入，请点击「刷新数据」重试。"}</Empty>;
  else if(!canReadType(user.role,view))content=<Empty>当前角色没有此业务模块的访问权限。</Empty>;
  else if(loc.project&&!selected)content=<Empty>此项目不存在或当前账号已无访问权限。 <button className="pw-link" onClick={()=>navigate("projects")}>返回项目台账</button></Empty>;
  else if(!selected&&view!=="flow"&&view!=="asset"&&view!=="valuation")content=<div className="pw-panel"><Empty>{trainingProjects.length?"尚未分配正式项目。可从导航中的「演练项目」进入演练。":"当前账号尚未加入项目。"}</Empty></div>;
  else if(view==="delivery"&&selected)content=<ReportDesk key={user.id+selected.id} projectId={selected.id} actorId={user.id} client={user.role==="client"} editable={canEdit(selected)} manager={!selected.archived&&selected.access==="manager"} request={request}/>;
  else if(view==="investigation"&&selected)content=<InvestigationDesk key={user.id+selected.id} projectId={selected.id} actorId={user.id} request={request}/>;
  else if(view==="overview")content=<div className="pw-stack">
    <WorkboardHome key={[user.id,user.role,projectId,...scope.map(p=>p.id+p.access)].join("/")} projects={scope} projectId={projectId} actorId={user.id} role={user.role} entries={dataAvailable?byProject:null} retryEntries={()=>void load()} request={request} inspect={inspectEntry}/>
  </div>;
  else if(view==="search"&&selected?.caseWorkbench)content=<CaseSearch modules={groups.flatMap(g=>g.items.filter(i=>i.id!=="event"&&(canReadType(user.role,i.id)||user.role==="client"&&isCaseDeskView(i.id))).map(i=>({...i,label:g.label})))} key={[user.id,projectId,manualRefresh].join("/")} project={projectId} actor={user.id} request={request} entries={byProject.filter(e=>canReadType(user.role,e.type))}/>;
  else if(view==="search"&&selected)content=<BusinessSearch key={user.id+"/"+projectId} project={selected} entries={[...byProject,...scopedDrafts]} open={hit=>{navigate(hit.view,hit.projectId);if(hit.entry)inspectEntry(hit.entry);}}/>;
  else if(view==="evidence"){
    content=<div className="pw-stack">{cloud(view)}
      {selected&&!selected.managedFiles&&!selected.archived&&selected.access==="manager"&&(user.role==="manager"||user.role==="admin")&&
        <details className="pw-panel pw-file-settings"><summary>原件同步设置</summary><SpaceSync key={user.id+selected.id} projectId={selected.id} drafts={scopedDrafts} labels={specs} request={request} onRefresh={load} onView={(type,projectId)=>navigate(type as Kind,projectId)}/></details>}
    </div>;
  }else if(view==="project-files"){
    if(selected?.managedFiles){
      content=<ManagedFiles key={[user.id,user.role,selected.id,selected.access,selected.archived,manualRefresh].join("/")} actorId={user.id} projectId={selected.id} caseMode={!!selected.caseWorkbench} internal={user.role!=="client"} onExpired={signOutLocal} onViewEvidence={user.role!=="client"?()=>navigate("evidence",selected.id):undefined}/>;
    }else content=cloud("project-files");
  }
  else if(view==="projects"&&selected){
    content=<DailyLedger key={[user.id,user.role,selected.id,selected.access].join("/")} project={selected} actor={user.id} role={user.role} localDay={localDay} onCreate={type=>setForm({type})} rows={byProject} drafts={scopedDrafts} inspect={inspectEntry} currentId={currentEntry?.id} onChanged={load}>{!selected.managedFiles&&cloud("projects")}</DailyLedger>;
  }else if(isLegalKind(view)){
    content=<LegalDesk key={user.id+projectId+view} kind={view} rows={moduleRows} drafts={moduleDrafts} internal={user.role!=="client"} today={localDay} inspect={inspectEntry} onCreate={writable.length?()=>setForm({type:view}):undefined} onExport={rows=>exportLedger(view,rows,projects)}/>;
  }else if(isKind(view)){
    const spec=specs[view],managedFollowup=view==="followup"&&!!selected?.managedFiles;
    content=<div className="pw-stack"><section className="pw-panel">
      <div className="pw-spread"><h2>{spec.unit}台账</h2><div className="pw-actions">
        <Button disabled={!filtered.length} onClick={()=>exportLedger(view,filtered,projects)}>导出正式记录</Button>
        {writable.length>0&&<Button primary onClick={()=>setForm({type:view})}>{managedFollowup?"新增正式记录":"新增"+spec.unit}</Button>}
      </div></div>
      <div className="pw-filters">
        <label>状态 <select value={status} onChange={e=>setStatus(e.target.value)}><option value="">全部状态</option>
          {Array.from(new Set([...moduleRows.map(e=>e.status),...(!managedFollowup&&moduleDrafts.length?["AI待核"]:[])].filter(Boolean))).map(s=>
            <option key={s} value={s}>{s==="AI待核"?"资料待核":s}</option>)}</select></label>
        {hasDeadlineFilter&&<label>办理期限 <select value={deadline} onChange={e=>setDeadline(e.target.value as Deadline|"")}>
          <option value="">全部期限</option>{(Object.keys(deadlineLabels) as Deadline[]).map(k=>
            <option key={k} value={k}>{deadlineLabels[k]}（正式 {matched.filter(r=>deadlineBucket(r,localDay)===k).length}{!managedFollowup&&matchedDrafts.length?" / 待核 "+matchedDrafts.filter(r=>deadlineBucket(r,localDay)===k).length:""}）</option>)}
        </select></label>}
        <input aria-label="检索当前台账" type="search" placeholder="查事项、经办人或来源" value={query} onChange={e=>setQuery(e.target.value)}/>
      </div>
      {status!=="AI待核"&&<><h3 className="pw-ledger-subheading">正式记录 <small>{filtered.length} 条</small></h3>
        <EntriesTable kind={view} oneProject={!!selected} items={filtered} projects={projects} inspect={inspectEntry} localDay={localDay}/>
      </>}
    </section>
      {!managedFollowup&&(filteredDrafts.length>0||status==="AI待核")&&<section className="pw-panel">
        <div className="pw-spread"><h2>资料待核</h2><small className="pw-hint">{filteredDrafts.length} 条</small></div>
        {filteredDrafts.length?<><p className="pw-hint">从项目资料自动提取。核对原文并采纳后记入正式台账。</p>
          <ul className="pw-list pw-draft-list">{filteredDrafts.map(d=><li key={d.id}>
            <button className="pw-link" onClick={()=>inspectEntry(d)}>{d.title}</button>
            <small className="pw-draft-meta">{[!selected&&projects.find(p=>p.id===d.projectId)?.name,d.source,d.location].filter(Boolean).join(" · ")}</small>
            {d.type==="flow"&&<p>{directionLabel(d.cashDirection)} {total([d])} 元{d.transferRef&&" · 流水号 "+d.transferRef}{d.cashReviewReason&&" · "+d.cashReviewReason}</p>}
            {d.dueDate&&<p>办理期限 <time dateTime={d.dueDate}>{d.dueDate}</time>{deadlineBucket(d,localDay)&&" · "+deadlineLabels[deadlineBucket(d,localDay)!]}</p>}
            {recordSources(d).length>1&&<small className="pw-draft-meta">{recordSources(d).length} 处原文依据</small>}
          </li>)}</ul>
        </>:<Empty>当前筛选条件下没有待核记录。</Empty>}
      </section>}
      {view==="flow"&&<><CashSummary rows={byProject} drafts={scopedDrafts} internal={user.role!=="client"}/></>}
      {view==="followup"&&!selected?.managedFiles&&cloud("followup")}</div>;
    if((view==="flow"||view==="asset"||view==="valuation")&&(demo||!selected?.managedFiles||(view==="flow"&&user.role==="client"&&moduleRows.length>0))){
      content=<AssetWorkspace key={[projectId,view,demo].join("/")} view={view} demo={demo} projectId={projectId} entries={byProject} onInspect={inspectEntry}>{content}</AssetWorkspace>;

    }
    if(view==="followup"&&selected?.managedFiles){
      content=<div className="pw-stack">
        <FollowupBoard key={[selected.id,user.id,user.role,selected.access,selected.archived].join("/")} projectId={selected.id}
          actorId={user.id} client={user.role==="client"} lawyer={user.role==="lawyer"} lead={user.role==="manager"||user.role==="admin"} draftCount={user.role==="client"?0:moduleDrafts.length} onExpired={signOutLocal}/>
        {(!selected.caseWorkbench||new URLSearchParams(window.location.search).get("legacy")==="1")&&(dataAvailable?<PreviousFollowup key={projectId} formal={moduleRows.length}>{content}</PreviousFollowup>:<p className="pw-status" role="status">跟进登记暂未载入。<button className="pw-link" onClick={()=>void load()}>重试</button></p>)}
      </div>;
    }
  }
  if(selected?.managedFiles&&dataAvailable&&!demo&&user.role==="client"&&["asset","valuation","flow"].includes(view)&&!moduleRows.length){
    content=<Empty>暂无已披露的{title}记录。</Empty>;
  }
  if(selected?.managedFiles&&dataAvailable&&!demo&&isAssetSection(view)&&canReadType(user.role,view)&&user.role!=="client"){
    const query=typeof window==="undefined"?new URLSearchParams():new URLSearchParams(window.location.search);
    const agent=<AssetAgentDesk key={[selected.id,user.id,view].join("/")} projectId={selected.id} actorId={user.id} section={view} request={request} onPosted={()=>{void load();}}/>;
    if(view==="flow"){
      const transactions=byProject.filter(e=>e.type==="flow"),candidates=scopedDrafts.filter(e=>e.type==="flow");
      const ledger=<section className="pw-panel"><div className="pw-spread"><h2>项目收付记录</h2><div className="pw-actions">
        <Button disabled={!transactions.length} onClick={()=>exportLedger("flow",transactions,projects)}>导出</Button>
        {writable.length>0&&<Button primary onClick={()=>setForm({type:"flow"})}>登记收付</Button>}</div></div>
        <EntriesTable kind="flow" oneProject items={transactions} projects={projects} inspect={inspectEntry} localDay={localDay}/></section>;
      const pending=<section className="pw-panel"><h2>项目收付待核线索</h2><EntriesTable kind="flow" oneProject items={candidates} projects={projects} inspect={inspectEntry} localDay={localDay}/></section>;
      content=<FundingBooks key={selected.id+"/"+user.id} projectId={projectId} actorId={user.id} request={request} product={agent} entries={<><FlowView book="entries" ledger projectId={projectId} actorId={user.id} onEntry={id=>{const item=transactions.find(t=>t.id===id);if(item)inspectEntry(item);}}/><details className="pw-panel"><summary>收付登记与导出</summary>{ledger}</details></>} entryReview={pending} pending={candidates.length}
        entryGraph={<FlowView book="entries" projectId={projectId} actorId={user.id} onEntry={id=>{const item=transactions.find(t=>t.id===id);if(item)inspectEntry(item);}} onReview={()=>{const url=new URL(location.href);url.searchParams.set("flowTab","review");history.replaceState(history.state,"",url);window.dispatchEvent(new PopStateEvent("popstate"));}}/>}
        bank={<ReconciliationDesk key={user.id+projectId} projectId={projectId} actorId={user.id} editable={canEdit(selected)}/>}/>;
    }else if(view==="investigation"){
      const historic=Boolean(query.get("register")==="1"||query.get("edge")||query.get("viewId")||query.get("file"));
      content=<div className="pw-stack">{agent}<LegacyAssetDesk key={view} label="人工调查与已保存的路径" initialOpen={historic}>{content}</LegacyAssetDesk></div>;
    }else{
      const registerOpen=query.get("assetPanel")==="register";
      const destination=new URLSearchParams(query);
      destination.set("view",view);destination.set("project",projectId);
      if(registerOpen)destination.delete("assetPanel");else destination.set("assetPanel","register");
      const hasRecords=moduleRows.length>0||moduleDrafts.length>0;
      assetActions=<div className="pw-actions">
        {(registerOpen||hasRecords)&&<a className="pw-link" href={"/workbench/?"+destination}>{registerOpen?(view==="asset"?"返回处置进度":"返回估值对照"):"登记台账"}</a>}
        {!registerOpen&&writable.length>0&&<Button primary onClick={()=>setForm({type:view})}>{view==="asset"?"登记处置":"登记估值"}</Button>}
      </div>;
      if(!registerOpen)content=agent;
    }
  }
  const viewArgs=new URLSearchParams(window.location.search);
  const useCase=!!(projectsReady&&selected?.caseWorkbench&&!demo&&viewArgs.get("legacy")!=="1");
  const legacyDesk=isCaseDeskView(view)&&((workingTab(viewArgs,window.location.hash)&&!(view==="opinion"&&viewArgs.has("review")&&!viewArgs.has("entry")))||viewArgs.get("caseBook")==="history");
  const caseLayout=useCase&&!legacyDesk&& !["delivery","evidence","event"].includes(view);
  if(useCase&&selected){
    if(view==="overview"||view==="followup"||view==="search"){
      content=<ClaimProgress key={[user.id,selected.id,view,manualRefresh].join("/")} projectId={selected.id} actorId={user.id} request={request} home={view!=="followup"}>{content}</ClaimProgress>;
    }else if(isCaseDeskView(view)&&(canReadType(user.role,view)||user.role==="client")){
      content=<CaseDesk canAdvise={canReadType(user.role,"opinion")&&canEdit(selected)} compose={preset=>setForm({type:"opinion",preset})} key={[user.id,selected.id,view,manualRefresh].join("/")} projectId={selected.id} actorId={user.id} client={user.role==="client"} view={view} rows={byProject} request={request}>{canReadType(user.role,view)?content:null}</CaseDesk>;
    }
  }
  if(caseLayout&&selected)return <CaseLayout key={user.id+selected.id+view} project={selected.id} projectName={selected.name}
    entries={ledgerProject===selected.id?byProject.filter(e=>e.projectId===selected.id&&canReadType(user.role,e.type)):[]}
    actor={user.id} role={user.role} view={view} logout={logout} request={request}>
    {(error||message)&&<p role={error?"alert":"status"}>{error||message}</p>}
    {content}
    {user.role!=="client"&&["overview","projects","review"].includes(view)&&
      <ProjectEvidence key={selected.id+user.id} project={selected.id} actor={user.id} request={request}/>}
  </CaseLayout>;
  return <div className="pw pw-layout" data-case-workspace={selected?.caseWorkbench||undefined} data-workspace={view}>
    <a className="pw-skip" href="#pw-page">跳至正文</a>
    <header className="pw-mast">
      <div className="pw-mast-brand"><button type="button" className="pw-menu-toggle" aria-label="导航菜单" aria-controls="pw-navigation" aria-expanded={mobile} onClick={()=>setMobile(!mobile)}><Menu size={19}/></button><Brand/></div>
      <div className="pw-mast-actions">
        {selected?.caseWorkbench&&<button type="button" className="pw-button" onClick={()=>navigate("search",selected.id)}><Search size={15}/>搜索</button>}
        {user.role==="admin"&&<a href="/workbench/admin" className="pw-btn-link" aria-label="管理后台"><Settings2 size={16}/><span>管理后台</span></a>}
        <button type="button" className="pw-button" aria-label={loading?"刷新中":"刷新数据"} disabled={loading} onClick={async()=>{if(await load())setManualRefresh(n=>n+1);}}><RefreshCw size={15}/><span>{loading?"刷新中":"刷新数据"}</span></button>
      </div>
    </header>
    <aside className={"pw-rail"+(mobile?" open":"")}>
      <nav id="pw-navigation" className="pw-nav" aria-label="主导航">{groups.map(g=><section key={g.label}><h2>{g.label}</h2>{g.items.filter(i=>(!selected?.caseWorkbench||i.id!=="event")&&(canReadType(user.role,i.id)||!!(selected?.caseWorkbench&&user.role==="client"&&isCaseDeskView(i.id)))).map(({id,name,icon:Icon})=><button key={id} aria-current={id===view?"page":undefined} onClick={()=>navigate(id,loc.project||projectId,demo&&(id==="flow"||id==="asset"||id==="valuation"))}><Icon size={17} strokeWidth={1.7}/>{selected?.caseWorkbench&&id==="investigation"?"产品投向追踪":name}</button>)}</section>)}
        {projectsReady&&archivedProjects.length>0&&<details className="pw-secondary-nav">
          <summary>归档项目</summary>
          {archivedProjects.map(p=><a key={p.id} href={"?"+new URLSearchParams({view,project:p.id})}>{p.name}</a>)}
        </details>}
        {projectsReady&&trainingProjects.length>0&&<details className="pw-secondary-nav" key={selected?.training?"training":"official"} open={selected?.training||undefined}>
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
      <div className="pw-main-content">
        <div className="pw-crumb">
          {projectsReady&&activeProjects.length>1&&!selected?.training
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
      <header className="pw-heading">
        <div className="pw-page-title"><h1>{title}</h1>{view==="projects"&&selected&&<span className="pw-project-code">{selected.id}</span>}</div>
        {assetActions}
        {view==="projects"&&dataAvailable&&newProjectButton}
        {demo&&<Button onClick={()=>navigate(view,projectId)}>返回项目数据</Button>}
      </header>
      {(error||message)&&<p className="pw-status" role={error?"alert":"status"}>{error||message}</p>}{content}</div></main>
    {createProject&&<Dialog title="新建项目" onClose={()=>{if(!working)setCreateProject(false)}}><form className="pw-form" onSubmit={addProject}><FormField label="项目名称" wide><input required maxLength={200} value={pName} onChange={e=>setPName(e.target.value)}/></FormField><FormField label="项目说明" wide><textarea value={pDescription} onChange={e=>setPDescription(e.target.value)}/></FormField>{dialogError&&<p role="alert" className="pw-status pw-wide">{dialogError}</p>}<button className="pw-button main" disabled={working||!pName.trim()}>创建项目</button></form></Dialog>}
    {form&&selected&&canEdit(selected)&&roleWrites[user.role].includes(form.type)&&<EntryForm key={form.entry?.id||form.type} kind={form.type} existing={form.entry} preset={form.preset} projects={scope} project={selected.id} actor={user.id} onWrite={save} onClose={()=>setForm(null)}/>}
    {currentEntry&&!form&&<Dialog record title={currentEntry.title} onClose={()=>{if(!working)setInspect(null);}}>{!currentEntry.aiDraft&&currentEntry.type==="claim"&&<ClaimPaper record={currentEntry} project={projects.find(p=>p.id===currentEntry.projectId)}/>}<div className="pw-stack"><div className="pw-summary">
      {currentEntry.aiDraft&&<div className="pw-wide"><span className="pw-tag quiet">资料自动提取 · 待核</span></div>}
      {detailRow("所属项目",projects.find(p=>p.id===currentEntry.projectId)?.name||currentEntry.projectId)}{detailRow("记录类型",specs[currentEntry.type].label)}{!currentEntry.aiDraft&&detailRow("办理状态",currentEntry.status||"—")}{detailRow("经办人",currentEntry.assignee||"—")}{detailRow(specs[currentEntry.type].date,currentEntry.date||"—")}{detailRow("办理期限",currentEntry.dueDate||"—")}
      {specs[currentEntry.type].amount&&detailRow(specs[currentEntry.type].amount+"（元）",total([currentEntry]))}
      {currentEntry.type==="flow"&&<>{detailRow("相对记账主体收付方向",directionLabel(confirmedDirection(currentEntry.status)||currentEntry.cashDirection))}{detailRow("交易流水号",currentEntry.transferRef||"—")}{currentEntry.cashReviewReason&&detailRow("金额核验提示",currentEntry.cashReviewReason)}</>}
      {currentEntry.type==="claim"&&detailRow("待核余额（元）",total([currentEntry],"outstandingAmount"))}
      {currentEntry.type==="valuation"&&<>{detailRow("起拍价（元）",currentAuction===null?"—":formattedCents(currentAuction))}{detailRow("参考价减起拍价（元）",currentComparison?formattedCents(currentComparison.delta):"—")}{detailRow("相对本条录入参考价",currentComparison?.rate||"—")}</>}
      {currentDeadline&&detailRow("期限提醒",deadlineLabels[currentDeadline])}
      {specs[currentEntry.type].parties?.map((l,i)=>detailRow(l,(i===0?currentEntry.fromParty:currentEntry.toParty)||"—"))}
      {user.role!=="client"&&currentEntry.fieldEvidence&&<FieldCitations entry={currentEntry}/>}
      <RecordEvidence entry={currentEntry} managed={!!selected?.managedFiles} busy={working} download={s=>void downloadOrigin(currentEntry.projectId,s)}/>
      {!currentEntry.aiDraft&&publishable.includes(currentEntry.type)&&user.role!=="client"&&detailRow("发布范围",currentEntry.clientVisible?"项目委托人可见":"仅项目业务成员可见")}{(!recordSources(currentEntry).length||!recordSources(currentEntry).some(s=>s.source===currentEntry.source))&&detailRow("来源依据",<Source value={currentEntry.source}/>)}</div><div>{detailRow(specs[currentEntry.type].notes,<span style={{whiteSpace:"pre-wrap"}}>{currentEntry.notes||"—"}</span>)}</div>
      {isLegalKind(currentEntry.type)&&<LegalDetail kind={currentEntry.type} row={currentEntry} internal={user.role!=="client"} openOpinion={byProject.some(e=>e.type==="opinion"&&e.id===currentEntry.legalDetails?.opinionId)?()=>{const opinion=byProject.find(e=>e.type==="opinion"&&e.id===currentEntry.legalDetails?.opinionId);if(opinion)inspectEntry(opinion);}:undefined}/>}
      {!currentEntry.aiDraft&&currentEntry.type==="review"&&writableOpinion(currentEntry)&&(!currentEntry.legalDetails?.reviewerId||currentEntry.legalDetails.reviewerId===user.id||user.role==="admin")&&<ReviewDecisionForm key={currentEntry.id+currentEntry.version} row={currentEntry} onDecide={(status,details)=>recordDecision(currentEntry,status,details)}/>}
      {!currentEntry.aiDraft&&currentEntry.type==="opinion"&&writableOpinion(currentEntry)&&<div className="pw-actions">{byProject.some(e=>e.type==="review"&&e.legalDetails?.opinionId===currentEntry.id&&e.legalDetails.submittedVersion===String(currentEntry.version))?<Button onClick={()=>{const target=byProject.find(e=>e.type==="review"&&e.legalDetails?.opinionId===currentEntry.id&&e.legalDetails.submittedVersion===String(currentEntry.version));if(target)inspectEntry(target);}}>查看本版复核记录</Button>:(!currentEntry.legalDetails?.assessment&&(recordSources(currentEntry).length>0||!currentEntry.notes?.trim()))?<Button onClick={()=>setForm({type:"opinion",entry:currentEntry})}>补充律师意见</Button>:<><Button disabled={working} onClick={()=>void submitOpinion(currentEntry)}>将当前版本送审</Button>{selected?.caseWorkbench&&<SubmitCaseReview project={currentEntry.projectId} actor={user.id} request={request} busy={working} submit={assignment=>void submitOpinion(currentEntry,assignment)}/>}</>}</div>}
      {!currentEntry.aiDraft&&currentEntry.type==="claim"&&<div><Button onClick={()=>window.print()}>打印申报工作底稿</Button></div>}{dialogError&&<p role="alert" className="pw-status">{dialogError}</p>}{roleWrites[user.role].includes(currentEntry.type)&&editable.some(p=>p.id===currentEntry.projectId)&&(currentEntry.aiDraft&&currentEntry.type==="followup"&&currentEntry.sourceFileId&&currentEntry.sourceEtag&&editable.some(p=>p.id===currentEntry.projectId&&p.managedFiles)?<CandidateFollowups projectId={currentEntry.projectId} fileId={currentEntry.sourceFileId} etag={currentEntry.sourceEtag} actorId={user.id} draftId={currentEntry.id} onAssigned={()=>{setInspect(null);void load();setMessage("已加入项目跟进。")}}/>:currentEntry.aiDraft&&currentEntry.type==="flow"?<ConfirmPayment key={currentEntry.id} entry={currentEntry} busy={working} confirm={value=>void adopt(currentEntry,value)} adopt={()=>void adopt(currentEntry)}/>:currentEntry.aiDraft?<Button primary disabled={working||currentEntry.cashConflict===true} onClick={()=>void adopt(currentEntry)}>{working?"正在采纳…":"已核对原文，采纳为正式记录"}</Button>:<div className="pw-actions"><Button primary onClick={()=>setForm({type:currentEntry.type,entry:currentEntry})}>编辑记录</Button><button className="pw-button danger" disabled={working} onClick={()=>void deleteEntry(currentEntry)}>删除记录</button></div>)}</div></Dialog>}
  </div>;
}
