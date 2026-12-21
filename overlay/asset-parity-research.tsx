"use client";
import {useState,useEffect,useRef} from "react";
import type {DeskSnapshot} from "./asset-agent-model";
import type {CaseRequest} from "./asset-case-model";

const states:Record<string,string>={empty:"已完成",complete:"已完成",completed:"已完成",done:"已完成",failed:"检索失败",running:"检索中",queued:"排队中",cancelled:"已取消",success:"已完成",partial:"部分来源未完成",retry:"等待重试",error:"检索失败"};
type Props={project:string;actor:string;request:CaseRequest;initial:string;close:()=>void};
export default function Research({project,actor,request,initial,close}:Props){
  const dialog=useRef<HTMLDialogElement>(null);
  const [chosen,select]=useState(initial),[data,set]=useState<DeskSnapshot|null>(null),[error,fail]=useState("");
  const [revision,reload]=useState(0),[busy,wait]=useState(true);
  useEffect(()=>{dialog.current?.showModal();},[]);
  useEffect(()=>{
    const abort=new AbortController();
    const params=new URLSearchParams({projectId:project,expectedActorId:actor,view:"desk"});
    request<DeskSnapshot&{actorId:string}>("asset-agent?"+params,undefined,abort.signal).then(result=>{
      if(abort.signal.aborted)return;
      if(result.actorId!==actor)throw Error("账号已变化，请刷新工作台");
      set(result);
    }).catch(err=>{if(!abort.signal.aborted){set(null);fail(err.message);}})
      .finally(()=>{if(!abort.signal.aborted)wait(false);});
    return ()=>abort.abort();
  },[project,actor,request,revision]);
  const matches=data?.products?.filter(p=>!p.ambiguous&&(p.id===chosen||p.name===chosen));
  const product=matches?.length===1?matches[0]:undefined;
  const watch=product?data?.publicResearch?.[product.id]:undefined;
  const paused=watch?.state==="paused",runs=watch?.runs||[],hits=watch?.results?.sources||[];
  const refresh=()=>{wait(true);fail("");reload(i=>i+1);};
  async function change(action:string,fields:object={}){
    if(!product||busy)return;
    wait(true);fail("");
    try{
      await request("asset-agent",{projectId:project,expectedActorId:actor,requestId:crypto.randomUUID(),action,productId:product.id,revision:watch?.revision||0,...fields});
      reload(i=>i+1);
    }catch(e){wait(false);fail(e instanceof Error?e.message:"操作失败，请重试。");}
  }
  return <dialog className="cp-dialog" aria-label="持续调查" ref={dialog} onCancel={close}>
    <header><h2>持续调查</h2><button aria-label="关闭" onClick={close}>×</button></header>
    <div className="case-research" data-case-research="">
      {error&&<p role="alert">{error}</p>}
      {!data?busy?<p className="muted" role="status">正在读取检索记录…</p>:<button className="wk-text" onClick={refresh}>刷新</button>:<>
        <label>检索产品<select value={product?.id||""} disabled={busy} onChange={e=>{select(e.target.value);fail("");}}>
          {!product&&<option value="">请选择已明确期次的产品</option>}
          {data.products?.map(p=><option key={p.id} disabled={p.ambiguous} value={p.id}>{[p.name,p.term,p.code,p.ambiguous?"待核":""].filter(Boolean).join(" · ")}</option>)}</select></label>
        <div className="case-row"><strong>巨潮资讯公告</strong><span className="muted">{watch?.enabled?paused?"已暂停":watch.state==="finished"?"单次检索结束":watch.oneShot?"单次检索":"持续跟踪中":"尚未授权"}</span></div>
        {watch?.enabled&&<p className="muted">{watch.checkedAt&&"上次检索 "+watch.checkedAt}
          {!!watch.nextAt&&"　下次计划 "+new Date(watch.nextAt*1000).toLocaleString()}
          {!!watch.expires&&"　有效至 "+new Date(watch.expires*1000).toLocaleDateString()}</p>}
        {!product?<p className="muted">请先核对产品名称和原件版本。</p>:data.canManageResearch&&(watch?.enabled?
          <><p className="muted">获准检索词　{watch.terms?.join("、")||watch.query}</p>
          <div className="doc-actions">{watch.state!=="finished"&&<button className="soft-btn" disabled={busy} onClick={()=>void change(paused?"resume-public":"pause-public")}>{paused?"恢复跟踪":"暂停跟踪"}</button>}
            {!paused&&watch.state!=="finished"&&<button className="main-btn" disabled={busy} onClick={()=>void change("refresh-public")}>立即检索</button>}
            <button className="soft-btn" disabled={busy} onClick={()=>void change("revoke-public")}>撤销授权</button></div></>:
          <><p className="muted">仅向巨潮资讯发送公开产品名「{product.name}」，持续跟踪 30 天。</p>
            <button className="main-btn" disabled={busy} onClick={()=>void change("authorize-public",{query:product.name,terms:[],days:30})}>授权并跟踪此产品</button></>)}
        {watch?.detail&&<p>{watch.detail}</p>}
        <div className="case-row"><h3>检索记录</h3><button type="button" className="wk-text" disabled={busy} onClick={refresh}>刷新</button></div>
        {runs.length?runs.slice(0,12).map((r,i)=><div key={i} className="case-log"><b>{states[r.state]||r.state}</b><span>{r.at}</span><small>新增 {r.added} 条</small></div>):<p className="muted">尚无检索记录。</p>}
        <h3>公告线索</h3>{hits.length?hits.map(s=><div key={s.id} className="case-log">
          <b>{s.title}</b><small>{s.publishedAt}　{s.publisher}</small><p>{s.quote}</p>
          {s.url?.startsWith("https://static.cninfo.com.cn/")&&<a href={s.url+(s.page?"#page="+s.page:"")} target="_blank" rel="noopener noreferrer">查看公告摘录</a>}
          {s.alertKind&&<small>{{new:"新增",updated:"已变化",expired:"来源失效",duplicate:"转载"}[s.alertKind]} · {s.sourceCount||1} 处来源</small>}
          {s.task&&<p><a href={"/workbench/?"+new URLSearchParams({project,view:"followup",task:s.task.id})}>查阅核查任务 · {s.task.assigneeName}</a> {s.task.conclusion||"待核实"}</p>}
          {!s.decision&&s.sha256&&data.canEdit&&<form onSubmit={e=>{
            e.preventDefault();
            void change("decide-public",{sourceId:s.id,digest:s.sha256,decision:"accept",...Object.fromEntries(new FormData(e.currentTarget))});
          }}>
            <select aria-label="核查律师" name="assigneeId" defaultValue={actor}>{data.assignees.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select>
            <input type="date" aria-label="核查期限" name="dueDate"/><input name="requirement" aria-label="核查要求" placeholder="核查要求"/>
            <button className="wk-text" disabled={busy}>采纳并跟进</button>
            <button type="button" className="wk-text" disabled={busy} onClick={()=>void change("decide-public",{sourceId:s.id,digest:s.sha256,decision:"dismiss"})}>排除</button>
          </form>}
        </div>):<p className="muted">暂无公告线索。</p>}
      </>}
    </div></dialog>;
}
