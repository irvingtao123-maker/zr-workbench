"use client";

import {useEffect,useRef,useState,type FormEvent} from "react";
import {ArrowRight,ChevronRight,FileCheck,Files,Landmark,Plus,ScanSearch,X} from "lucide-react";
import type {ClaimSnapshot} from "./workboard-claim-progress";
import {caseHref} from "./asset-case-model";
import {fail,sourceHref,type Request,type Source} from "./workboard-model";
import {useRegister} from "./project-register";

const tracks={
  product:{label:"产品核对",unit:"期",icon:Files,group:"product",rule:"逐项核对产品身份、期次和原件，同名或期次不明时留待补证。"},
  claim:{label:"债权申报",unit:"笔",icon:Landmark,group:"claim",rule:"逐笔核对提交版本、金额和收件回执。仅有寄件底单不能确认收件，收件也不代表债权认可或到账。"},
  asset:{label:"财产核查",unit:"条",icon:ScanSearch,group:"asset",rule:"以核查结论和依据为准。未能证实的线索须在结论中注明，合同约定不能证明实际划款。"},
  delivery:{label:"复核交付",unit:"件",icon:FileCheck,group:"report",rule:"核对审定版本和交付凭证。仅有初稿或尚未交付时不可确认。"}
};
type Track=keyof typeof tracks;
const ids=Object.keys(tracks) as Track[];
const actions={"scope-add":"纳入范围","scope-submit":"提交凭证","scope-confirm":"复核通过","scope-return":"退回补正","scope-withdraw":"移出范围"};
type Action=keyof typeof actions;
const labels={pending:"待补录",submitted:"待复核",confirmed:"已核",returned:"待补正",stale:"依据待重核",withdrawn:"已移出"};
export type ScopeItem={id:string;track:Track;batch:string;code:string;title:string;status:keyof typeof labels;version:number;
  evidence:Source[];note:string;next:string;recorderId:string;recorderName:string;canRecord:boolean;canReview:boolean;
  history:{action:Action;actorName:string;at:string;note:string;next?:string}[]};
export type ProgressScope={unavailable?:boolean;canDefine:boolean;canRecord:boolean;items:ScopeItem[];files?:{id:string;etag:string;name:string}[]};
type Props={feed:ClaimSnapshot;request:Request;refresh:()=>Promise<void>};
const identity=(feed:ClaimSnapshot)=>({projectId:feed.project,expectedActorId:feed.actorId});
const time=(value:string)=>new Date(value).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
const total=(rows:ScopeItem[])=>rows.filter(r=>r.status!=="withdrawn").length;
const confirmed=(rows:ScopeItem[])=>rows.filter(r=>r.status==="confirmed").length;

export function scopeActivity(feed:ClaimSnapshot){
  return (feed.progressScope?.items||[]).flatMap(item=>item.history.map((h,i)=>({
    id:"scope-"+item.id+"-"+(item.history.length-i),itemId:item.id,scopeGroup:tracks[item.track].group,
    title:tracks[item.track].label+" · "+actions[h.action]+" · "+item.title,detail:[item.batch,item.code,h.note].filter(Boolean).join(" · "),
    actor:h.actorName,at:h.at,day:new Date(h.at).toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"}),ids:[] as string[]
  })));
}

function PickEvidence({feed,request,selected,set}:{feed:ClaimSnapshot;request:Request;selected:Source[];set:(s:Source[])=>void}){
  const [query,search]=useState("");
  const {data,error,refresh}=useRegister<ClaimSnapshot>(request,"claim-progress?"+new URLSearchParams({...identity(feed),includeFiles:"1"}),true);
  const files=data?.actorId===feed.actorId&&data.project===feed.project?data.progressScope?.files||[]:[];
  const matches=files.filter(f=>f.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())&&!selected.some(s=>s.fileId===f.id));
  return <div className="po-picker">
    {selected.map((ref,i)=><div key={ref.fileId} className="po-picked"><div><b>{ref.name}</b><button type="button" onClick={()=>set(selected.filter(s=>s.fileId!==ref.fileId))}>移除</button></div>
      <label>凭证位置<input required maxLength={300} placeholder="页码、条款或表格行号" value={ref.location}
        onChange={e=>set(selected.map((s,k)=>k===i?{...s,location:e.target.value}:s))}/></label></div>)}
    {error?<p role="alert">{error} <button type="button" onClick={()=>void refresh()}>重新读取</button></p>:!data?<p role="status">正在核对可选凭证…</p>:<>
      <label>搜索项目原件<input type="search" value={query} onChange={e=>search(e.target.value)} placeholder={"按文件名搜索 · 可选 "+files.length+" 份"}/></label>
      <div className="po-results">{matches.slice(0,15).map(f=><button type="button" key={f.id} onClick={()=>{
        set([...selected,{fileId:f.id,etag:f.etag,location:"",name:f.name}]);search("");
      }}><Plus size={14}/><span>{f.name}<small>版本 {f.etag}</small></span></button>)}
      {!matches.length&&<small>没有匹配的可用原件。</small>}</div>
      {matches.length>15&&<small>显示前 15 项，请输入更完整的文件名。</small>}
    </>}
  </div>;
}

function ScopeRow({feed,item,edit}:{feed:ClaimSnapshot;item:ScopeItem;edit:(action:Action)=>void}){
  return <details className="po-scope-item" data-scope-id={item.id}>
    <summary><span><b>{item.code} · {item.title}</b><small>{item.next||item.note}</small></span><span className={"po-badge "+item.status}>{labels[item.status]}</span></summary>
    {item.note&&<p>{item.note}</p>}
    {item.status==="stale"&&<p role="status">原件版本或访问状态无法确认，已暂时从已核数中扣除。请先刷新核对。</p>}
    {item.status==="submitted"&&item.recorderId===feed.actorId&&<p>已提交，等其他有编辑权限的项目成员复核。</p>}
    {item.evidence.map((ref,j)=><a key={j} href={sourceHref(feed.project,ref)} className="po-evidence" target="_blank" rel="noreferrer">
      {ref.name||"查看原件"} · {ref.location} · 版本 {ref.etag}</a>)}
    <div className="po-actions">
      {item.canRecord&&<button className="po-solid" onClick={()=>edit("scope-submit")}>补录凭证</button>}
      {item.canReview&&<><button className="po-solid" onClick={()=>edit("scope-confirm")}>复核通过</button>
        <button onClick={()=>edit("scope-return")}>退回补正</button></>}
      {feed.progressScope?.canDefine&&item.status!=="withdrawn"&&<button onClick={()=>edit("scope-withdraw")}>移出范围</button>}
    </div>
    <h4>办理历史</h4>
    {item.history.map((h,i)=><div key={i} className="po-history"><small>{time(h.at)}　{h.actorName} · {actions[h.action]}</small>
      {h.note&&<p>{h.note}</p>}{h.next&&<small>下一步　{h.next}</small>}</div>)}
  </details>;
}

function Amount({items,track}:{items:ScopeItem[];track:Track}){
  const n=total(items),yes=confirmed(items);
  return n?<span className="po-amount"><span><i style={{width:(100*yes/n)+"%"}}/></span>
    <span><b>{yes}</b> / {n} {tracks[track].unit}</span></span>:<span>范围待定</span>;
}

export default function ProgressScopePanel({feed,request,refresh}:Props){
  const data=feed.progressScope,items=data?.items||[];
  const initialId=new URLSearchParams(window.location.search).get("scopeItem");
  const initial=initialId?items.find(i=>i.id===initialId):undefined;
  const batches=Array.from(new Set(items.map(i=>i.batch))).reverse();
  const [preferred,setBatch]=useState(initial?.batch||"");
  const batch=batches.includes(preferred)?preferred:batches.find(b=>items.some(i=>i.batch===b&&i.status!=="withdrawn"))||batches[0]||"";
  const [track,setTrack]=useState<Track>(initial?.track||"product"),[opened,setOpen]=useState(!!initial);
  const [edit,start]=useState<{action:Action;item?:ScopeItem}>();
  const [busy,setBusy]=useState(false),[feedback,setFeedback]=useState(""),[error,setError]=useState("");
  const [refs,setRefs]=useState<Source[]>([]);
  const [q,setQ]=useState("");
  const [state,setState]=useState("");
  const dialog=useRef<HTMLDialogElement>(null),last=useRef({key:"",id:""});
  useEffect(()=>{
    if(opened&&data&&!dialog.current?.open){
      dialog.current?.showModal();
      const row=[...dialog.current?.querySelectorAll("details")||[]].find(el=>el.dataset.scopeId===initial?.id);
      if(row){row.open=true;row.scrollIntoView({block:"nearest"});}
    }
  },[opened,!!data]);
  if(!data)return null;
  const group=(t:Track)=>items.filter(i=>i.track===t&&i.batch===batch);
  const active=group(track),meta=tracks[track];
  const matches=active.filter(i=>(!state||i.status===state)&&(i.code+" "+i.title).toLocaleLowerCase().includes(q.trim().toLocaleLowerCase()));
  const change=(id:Track)=>{
    setTrack(id);setQ("");setState("");setFeedback("");setError("");start(undefined);setRefs([]);
  };
  const setEdit=(action?:Action,item?:ScopeItem)=>{
    start(action?{action,item}:undefined);setRefs([]);setError("");setFeedback("");
    dialog.current?.scrollTo(0,0);
  };
  const open=(id:Track,add=false)=>{change(id);if(add)setEdit("scope-add");setOpen(true);};
  const close=()=>{if(!busy){dialog.current?.close();setOpen(false);}};
  const selectBatch=batches.length>0&&<select aria-label="核查批次" value={batch} onChange={e=>{setBatch(e.target.value);change(track);}}>
    {batches.map(b=><option key={b}>{b}</option>)}</select>;
  const taskLink=(id:Track)=>caseHref(feed.project,"followup",{fpGroup:tracks[id].group,...(batch?{fpBatch:batch}:{})});
  async function save(e:FormEvent<HTMLFormElement>){
    e.preventDefault();if(busy||!edit)return;
    const form=new FormData(e.currentTarget),value=(key:string)=>String(form.get(key)||"").trim();
    const {action,item}=edit,adding=action==="scope-add",submitting=action==="scope-submit";
    if(submitting&&(!refs.length||refs.some(r=>!r.location.trim()))){setError("请选择可核对的原件并逐份填写位置。");return;}
    const payload={...identity(feed),action,...(adding?{batch:value("batch"),code:value("code"),title:value("title"),track}:
      {id:item?.id,version:item?.version,note:value("note")}),
      ...(adding||submitting||action==="scope-return"?{next:value("next")}:{}),
      ...(submitting?{evidence:refs.map(({fileId,etag,location})=>({fileId,etag,location:location.trim()}))}:{})};
    const key=JSON.stringify(payload);
    if(key!==last.current.key)last.current={key,id:crypto.randomUUID()};
    setBusy(true);setError("");
    try{
      const result=await request<{ok:boolean;id:string}>("claim-progress",{...payload,requestId:last.current.id});
      if(!result?.ok||!result.id)throw Error("未能确认保存结果，请刷新核对。");
      await refresh();
      if(adding)setBatch(value("batch"));
      last.current={key:"",id:""};setEdit();setState("");setQ("");setFeedback("已保存 · "+actions[action]);
    }catch(err){setError(fail(err));}finally{setBusy(false);}
  }
  const blocked=data.unavailable===true;
  return <section className={"po-box po-scope"+(items.length?"":" po-unset")} aria-label="各项工作进展">
    <header><h2>各项工作进展</h2><div className="po-tools">
      {selectBatch}
      {data.canDefine?<button onClick={()=>open(track,true)}><Plus size={14}/>登记核查范围</button>:<button onClick={()=>open(track)}>核查明细 <ChevronRight size={14}/></button>}
    </div></header>
    {blocked&&<p role="alert" className="po-note">暂无法核对凭证版本，已暂停汇总。<button onClick={()=>void refresh()}>重新核对</button></p>}
    {!items.length?<p className="po-unset-info">尚未登记核查范围，分别按产品期次、申报笔次、财产线索和交付件核对。</p>:<>
      <div className="po-track po-caption"><span>工作事项</span><span>已核 / 本批范围</span><span>目前进展</span><span>下一步</span><span/></div>
      {ids.map(id=>{
        const info=tracks[id],Icon=info.icon,all=group(id),openRows=all.filter(i=>!["confirmed","withdrawn"].includes(i.status));
        const latest=all.filter(i=>i.status!=="withdrawn").sort((a,b)=>(b.history[0]?.at||"").localeCompare(a.history[0]?.at||""))[0];
        const next=openRows.find(i=>i.next)?.next,stale=openRows.some(i=>i.status==="stale");
        const nextLabel=blocked?"重新核对凭证":stale?"核对失效依据":next||(!total(all)?"确定核查对象":!openRows.length?"本批已核完":openRows.some(i=>i.status==="submitted")?"复核已提交的凭证":"补充办理依据");
        return <button key={id} className="po-track" onClick={()=>open(id)}>
          <b><Icon size={17}/>{info.label}</b>{blocked?<span>暂无法核对</span>:<Amount track={id} items={all}/>}
          <span>{latest?(labels[latest.status]+" · "+latest.title):"本批暂无对象"}</span>
          <span>{nextLabel}</span><ChevronRight size={15}/></button>;
      })}
    </>}
    <dialog className="po-dialog" ref={dialog} aria-labelledby="po-scope-title" onCancel={e=>{e.preventDefault();close();}}>
      {opened&&<>
        <header><h2 id="po-scope-title">{edit?actions[edit.action]:"专项核查明细"}</h2>
          <button aria-label="关闭核查" disabled={busy} onClick={close}><X size={20}/></button></header>
        <div className="po-inside">
        {edit?<form onSubmit={save} key={edit.action+(edit.item?.id||"")}>
          <fieldset disabled={busy}>
          {edit.action==="scope-add"?<>
            <label>工作事项<select value={track} onChange={e=>setTrack(e.target.value as Track)}>{ids.map(id=><option key={id} value={id}>{tracks[id].label}</option>)}</select></label>
            <label>核查批次名称<input name="batch" list="po-batches" defaultValue={batch} maxLength={80} required placeholder="输入新批次或选择已有批次"/></label>
            <datalist id="po-batches">{batches.map(b=><option key={b} value={b}/>)}</datalist>
            <label>对象编号<input name="code" maxLength={80} required placeholder="本专项同一批次内唯一"/></label>
            <label>核查对象<input name="title" maxLength={160} required placeholder="填写脱敏后的名称或摘要"/></label>
            <p>每次纳入一个对象，增加本批核查范围。多人共同办理的同一对象只需登记一次。</p>
          </>:<>
            <h3>{edit.item?.code} · {edit.item?.title}</h3>
            <p>{edit.item?.batch}　/　{meta.label}</p>
            {edit.action==="scope-submit"?<PickEvidence feed={feed} request={request} selected={refs} set={setRefs}/>:
            edit.item?.evidence.map((ref,j)=><a className="po-evidence" key={j} href={sourceHref(feed.project,ref)} target="_blank" rel="noreferrer">{ref.name||"查看凭证"} · {ref.location} · 版本 {ref.etag}</a>)}
            {edit.action==="scope-withdraw"&&<p className="po-warning">本项将移出本批统计范围，既有办理历史仍保留。</p>}
            <label>{edit.action==="scope-withdraw"?"移出原因":edit.action==="scope-return"?"退回原因":edit.action==="scope-confirm"?"复核意见":"补录说明"}
              <textarea name="note" rows={3} required maxLength={1500}/></label>
          </>}
          {["scope-add","scope-submit","scope-return"].includes(edit.action)&&<label>下一步（选填）<input name="next" maxLength={400}/></label>}
          <div className="po-rule">{meta.rule}</div>
          {error&&<p role="alert">{error}</p>}
          <div className="po-actions"><button className="po-solid" type="submit">{busy?"保存中…":actions[edit.action]}</button>
            <button type="button" onClick={()=>setEdit()}>取消</button></div>
          </fieldset>
        </form>:<>
          <div className="po-tools"><select aria-label="查看专项" value={track} onChange={e=>change(e.target.value as Track)}>{ids.map(id=><option key={id} value={id}>{tracks[id].label}</option>)}</select>{selectBatch}</div>
          {!blocked?<Amount track={track} items={active}/>:<p role="alert">暂无法核对，稍后重试。</p>}
          <p className="po-rule">{meta.rule}</p>
          <div className="po-actions">{data.canDefine&&<button className="po-solid" onClick={()=>setEdit("scope-add")}><Plus size={15}/>新增核查对象</button>}
            <a href={taskLink(track)}>{batch?"查看本批关联事项":"查看本专项全部事项"} <ArrowRight size={14}/></a>
          </div>
          {feedback&&<p role="status">{feedback}</p>}
          <div className="po-tools"><input type="search" aria-label="核查对象检索" value={q} onChange={e=>setQ(e.target.value)} placeholder="搜索编号或名称"/>
            <select aria-label="核查状态" value={state} onChange={e=>setState(e.target.value)}><option value="">全部状态</option>
              {Object.entries(labels).map(([key,name])=><option key={key} value={key}>{name}</option>)}</select></div>
          {!matches.length&&<p>当前范围内没有核查对象。</p>}
          {matches.map(item=><ScopeRow key={item.id} feed={feed} item={item} edit={action=>setEdit(action,item)}/>)}
        </>}
        </div>
      </>}
    </dialog>
  </section>;
}
