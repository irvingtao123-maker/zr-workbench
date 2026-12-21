"use client";

import {useEffect,useRef,useState} from "react";
import type {ReactNode} from "react";
import {Download} from "lucide-react";
import {downloadResponse} from "./cloud-evidence";

export type ReadingCopy={id:string;published:string;stale:boolean};
type Doc={id:string;etag:string;visibility:string;readingCopy?:string};
type Line={location:string;text:string;page:number;intakePage?:number;intakeLocations?:string[]};
type Preview={lines:Line[];digest?:string;copyId?:string;actorId:string;etag?:string};
type Common={actor:string;project:string;manager:boolean;onSaved:()=>void};
const api="/workbench-api/";
const params=()=>new URLSearchParams(typeof window==="undefined"?"":window.location.search);

function locator(){
  const q=params(),location=q.get("location")||"";
  const label=/(?:^|[·\s])表\s*([12])\s*(?:·\s*)?(?:原表)?序号\s*(\d+)\s*$/.exec(location);
  const table=q.get("caseTable")||label?.[1],seq=q.get("caseSequence")||label?.[2];
  if(table||seq){
    if(!table||!seq||!/^([12])$/.test(table)||!/^\d{1,7}$/.test(seq)||!Number(seq)
      ||(location&&!label)||(label&&(table!==label[1]||Number(seq)!==Number(label[2]))))return "定位信息不一致";
    return "表 "+table+" 序号 "+Number(seq);
  }
  const page=/^第\s*(\d+)\s*页(?:\s*·\s*第\s*(\d+)\s*行)?$/.exec(location);
  return page?"第 "+Number(page[1])+" 页"+(page[2]?" · 第 "+Number(page[2])+" 行":""):location;
}

function locate(data:Preview,target:string,fromNote=false){
  const page=/^第 \d+ 页$/.test(target);
  const match=(key:string)=>key===target||(page&&key.startsWith(target+" · 第 "));
  const matches=target?data.lines.filter(line=>{
    // Project extraction refers to the uploaded file. An annotation refers to the displayed original label.
    if(!fromNote&&line.intakeLocations&&/^第 \d+ 页/.test(target))return line.intakeLocations.some(match);
    return match(line.location);
  }):[];
  const selected=matches.length===1||page?matches[0]:null;
  return {matches,selected};
}

function TextPreview({data,target,compact=false,fromNote=false}:{data:Preview;target:string;compact?:boolean;fromNote?:boolean}){
  const active=useRef<HTMLDivElement>(null);
  const {matches,selected}=locate(data,target,fromNote);
  const highlights=new Set(selected?matches:[]);
  const row=compact&&selected?/^表 ([12]) 序号 (\d+)$/.exec(target):null;
  const columns=row?.[1]==="1"?["信托产品名称","债权金额（元）"]:["信托产品名称","本金（元）","利息（元）","利率","起算时点","诉讼费"];
  const cells=selected?.text.split(/\s*\|\s*/)||[];
  const located=row&&cells.length===columns.length;
  useEffect(()=>{if(selected)active.current?.scrollIntoView({block:"center"});},[selected]);
  const paper=<div className={compact?"rc-paper case-excerpt-lines":"rc-paper"} tabIndex={0} aria-label="脱敏副本正文">
      {data.lines.map((line,i)=><div key={i} ref={line===selected?active:undefined}>
        <small>{line.location} · 副本第 {line.page} 页</small>
        <p>{highlights.has(line)?<mark>{line.text}</mark>:line.text}</p>
      </div>)}
    </div>;
  return <>
    {target&&!selected&&<p role="alert">未能在脱敏正文中唯一定位「{target}」。{matches.length>1?"同一位置对应多条记录。":"该版本缺少对应的定位信息。"}请核对材料版本或查看整份副本。</p>}
    {located?<section aria-live="polite" data-claim-source=""><h3>第 {row[1]} 表 · 原表序号 {row[2]}</h3>
      <p>副本第 {selected?.page} 页</p>
      <div className="case-grid-wrap" data-cl-located=""><table className="cv-table"><thead><tr>{columns.map(c=><th scope="col" key={c}>{c}</th>)}</tr></thead>
        <tbody><tr>{cells.map((c,i)=><td key={i}>{i===0?<mark>{c}</mark>:c}</td>)}</tr></tbody></table></div></section>:
      selected&&<p role="status">已定位到{target}，对应副本第 {Array.from(new Set(matches.map(m=>m.page))).join("、")} 页。</p>}
    {compact?<details className="case-excerpts" open={!located}><summary>正文摘录</summary>{paper}</details>:paper}
  </>;
}

type Compact={actions?:ReactNode;notes?:ReactNode;tags?:ReactNode;focus?:string};
export function ReadingTools({actor,project,manager,onSaved,doc,copy,automatic=false,compact}:Common & {doc?:Doc;copy?:ReadingCopy;automatic?:boolean;compact?:Compact}){
  const target=compact?.focus||((copy?automatic:doc&&params().get("etag")===doc.etag)?locator():"");
  const missingVersion=!!doc&&!!locator()&&!params().get("etag")&&!compact?.focus;
  const [preview,setPreview]=useState<Preview|null>(null),[terms,setTerms]=useState("");
  const [busy,setBusy]=useState(false),[message,setMessage]=useState(""),[reviewed,setReviewed]=useState(false);
  const [expanded,setExpanded]=useState(automatic||!!target);
  const [pdf,setPdf]=useState("");
  const request=useRef<AbortController|null>(null);
  const copyId=copy?.id||doc?.readingCopy;
  const origin=params().get("caseOrigin");
  const line=/^表 [12] 序号 (\d+)$/.exec(target)?.[1];
  const back=doc&&line&&!compact?.focus&&(origin==="claim"||origin==="projects")
    ?"/workbench/?"+new URLSearchParams({project,view:origin,doc:doc.id,version:doc.etag,line}):"";
  const pdfPage=pdf&&preview&&target?locate(preview,target).selected?.page:null;
  useEffect(()=>()=>{if(pdf)URL.revokeObjectURL(pdf);},[pdf]);

  async function run(action:"preview"|"download"|"share"|"revoke"|"open"){
    if(request.current)return;
    if(action==="revoke"&&!window.confirm("撤回此副本？项目成员将不能再从工作台查看或下载，已下载的文件不受影响。"))return;
    if(action==="share"&&!window.confirm("确认向项目全体成员（含委托人）共享已核对的脱敏副本？不会增加原件访问权限。"))return;
    const c=new AbortController();request.current=c;
    setBusy(true);setMessage("");setExpanded(true);
    if(action==="preview"){setPreview(null);setReviewed(false);setPdf("");}
    const query=new URLSearchParams({projectId:project,expectedActorId:actor});
    const init:RequestInit={cache:"no-store",signal:c.signal};
    let operation="managed-redact";
    const mode=action==="open"?"download":action;
    if(action==="revoke"||copy){
      operation=action==="revoke"?"managed-unshare":"managed-copy";
      query.set("copy",copyId||"");
      if(action==="revoke")init.method="POST";else query.set("mode",mode);
    }else if(doc){
      query.set("id",doc.id);query.set("etag",doc.etag);
      init.method="POST";init.headers={"Content-Type":"application/json"};
      init.body=JSON.stringify({action:mode,digest:preview?.digest,reviewed:reviewed||!!(compact&&preview&&action==="share"),
        terms:terms.split(/\r?\n/).map(word=>word.trim()).filter(Boolean)});
    }
    try{
      if(doc&&mode==="download"&&!preview){
        const original=JSON.parse(String(init.body));
        const check=await fetch(api+operation+"?"+query,{...init,body:JSON.stringify({...original,action:"preview"})});
        const result=await check.json();
        if(!check.ok||result.actorId!==actor||result.etag!==doc.etag||!result.digest)throw Error(result.error||"副本未就绪");
        init.body=JSON.stringify({...original,digest:result.digest});
      }
      const response=await fetch(api+operation+"?"+query,init);
      if(!response.ok)throw Error((await response.json().catch(()=>null))?.error||"副本读取失败，请刷新后重试。");
      if(mode==="download"){
        if(response.headers.get("Content-Type")!=="application/pdf")throw Error("未取得脱敏 PDF。");
        if(action==="open"){
          const blob=await response.blob();
          if(!c.signal.aborted)setPdf(URL.createObjectURL(blob));
        }else await downloadResponse(response,"案卷脱敏阅读副本.pdf",()=>!c.signal.aborted);
        return;
      }
      const data:Preview=await response.json();
      if(c.signal.aborted)return;
      if(data.actorId!==actor||(copy&&data.copyId!==copy.id)||(doc&&action!=="revoke"&&data.etag!==doc.etag))throw Error("账号或文件版本已变化，请刷新。");
      if(action==="preview")setPreview(data);
      else{
        setReviewed(false);setMessage(action==="share"?"已共享核对过的副本。":"已撤回工作台中的副本。");
        if(action==="revoke"){setPreview(null);setPdf("");}
        onSaved();
      }
    }catch(error){
      if(!c.signal.aborted){setMessage(error instanceof Error?error.message:"副本生成失败。");setPreview(null);setPdf("");}
    }finally{if(!c.signal.aborted){request.current=null;setBusy(false);}}
  }
  useEffect(()=>{
    if((automatic||target)&&!copy?.stale)void run("preview");
    return ()=>{request.current?.abort();request.current=null;};
  },[automatic,target,copy?.stale]);

  if(compact)return <>
    <div className="doc-actions"><button type="button" className="main-btn" disabled={busy} onClick={()=>void run("download")}><Download size={15}/>下载脱敏 PDF</button>
      <button type="button" className="soft-btn" disabled={busy} onClick={()=>void run("preview")}>预览脱敏副本</button>{compact.actions}</div>
    <span role="status" className="muted">{busy?"正在准备脱敏副本…":message}</span>
    {missingVersion&&<p role="alert">缺少文件版本，无法定位到原引用。请从台账或待办重新打开。</p>}
    {back&&<a className="pw-link" href={back}>返回{origin==="claim"?"债权申报":"项目台账"}第 {line} 笔</a>}
    {preview&&<TextPreview data={preview} target={target} compact fromNote={!!compact.focus}/>}
    {compact.notes}
    {compact.tags&&<details className="case-doc-settings"><summary>内部标签与共享设置</summary>{compact.tags}
      {manager&&doc&&<label><input type="checkbox" disabled={busy||(!copyId&&doc.visibility==="shared")} checked={!!copyId}
        onChange={()=>{if(copyId)void run("revoke");else if(preview)void run("share");else setMessage("请先预览脱敏副本并核对内容。");}}/>向委托人共享脱敏副本</label>}
      {manager&&doc?.visibility==="shared"&&<small>原件已对项目全体成员开放。</small>}
    </details>}
  </>;
  return <section className="rc-tools" aria-label="脱敏阅读副本">
    <div className="pw-actions">
      {!copy?.stale&&<button type="button" className="pw-button" disabled={busy} onClick={()=>void run("preview")}>{preview?"重新预览":"预览脱敏副本"}</button>}
      {copy?.stale&&<small>原件已变更，副本已失效</small>}
      {doc&&!expanded&&<button type="button" className="pw-link" onClick={()=>setExpanded(true)}>补充遮蔽词</button>}
      {preview&&<>
        <button type="button" className="pw-button" disabled={busy} onClick={()=>void run("download")}>下载脱敏 PDF</button>
        {pdf?<a className="pw-link" href={pdf+(pdfPage?"#page="+pdfPage:"")} target="_blank" rel="noopener noreferrer">在新窗口打开 PDF</a>:
          <button type="button" className="pw-link" disabled={busy} onClick={()=>void run("open")}>准备 PDF 预览</button>}
        <button type="button" className="pw-link" disabled={busy} onClick={()=>{setExpanded(false);setPreview(null);setPdf("");setReviewed(false);setTerms("");}}>收起副本</button>
      </>}
      {manager&&copyId&&<button type="button" className="pw-link" disabled={busy} onClick={()=>void run("revoke")}>撤回共享副本</button>}
    </div>
    {expanded&&doc&&<>
      <p className="pw-hint">仅保留重排文字，省略原图、印章和签名。自动遮蔽可能遗漏姓名、地址或扫描识别错误，请逐项核对。</p>
      <label>补充遮蔽词（每行一个）<textarea value={terms} disabled={busy} rows={2} maxLength={2000} autoComplete="off" spellCheck={false}
        onChange={e=>{setTerms(e.target.value);setPreview(null);setPdf("");setReviewed(false);}}/></label>
    </>}
    {(busy||message)&&<p role="status">{busy?"正在处理脱敏副本…":message}</p>}
    {expanded&&preview&&<TextPreview data={preview} target={target}/>}
    {doc&&manager&&preview&&!copyId&&(doc.visibility==="shared"?<p>原件已向全体项目成员开放，请先调整原件的可见范围。</p>:
      <div className="pw-actions"><label><input type="checkbox" disabled={busy} checked={reviewed} onChange={e=>setReviewed(e.target.checked)}/>我已逐项核对，确认可以向全体项目成员披露副本内容</label>
      <button type="button" className="pw-button main" disabled={busy||!reviewed} onClick={()=>void run("share")}>仅共享脱敏副本</button></div>)}
  </section>;
}

export function SharedCopies({copies,...props}:Common & {copies:ReadingCopy[]}){
  const wanted=params().get("readingCopy");
  if(!copies.length&&!wanted)return null;
  const list=wanted?copies.filter(c=>c.id===wanted):copies;
  return <section className="rc-shared"><div className="pw-spread"><h3>共享的脱敏副本</h3>
    {wanted&&<a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"project-files",project:props.project})}>返回全部资料</a>}</div>
    {wanted&&!list.length&&<p role="alert">该副本已失效、被撤回或不可访问。</p>}
    {list.map(copy=><div key={copy.id}><strong>阅读副本 · {copy.id.slice(0,6)}</strong>　<small>{new Date(copy.published).toLocaleString("zh-CN")}</small>
      <ReadingTools {...props} copy={copy} automatic={!!wanted}/></div>)}
  </section>;
}
