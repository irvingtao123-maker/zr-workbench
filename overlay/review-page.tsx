"use client";

import {useEffect, useRef, useState} from "react";
import type {PointerEvent} from "react";

export type Rect = [number, number, number, number];
export type Anchor = {kind:"page"|"cell"|"passage"; purpose:string; quote:string; page?:number; rect?:Rect; start?:number};
type Page = {etag:string; actorId:string; page:number; pages:number; image:string};
type Props = {project:string; actor:string; file:string; etag:string; page:number; rect?:Rect;
  onPage:(page:number)=>void; onPick?:(page:number, rect?:Rect)=>void; onExpired:()=>void};

export default function ReviewPage({project,actor,file,etag,page,rect,onPage,onPick,onExpired}:Props){
  const [doc,setDoc]=useState<Page|null>(null),[error,setError]=useState(""),[retry,setRetry]=useState(0);
  const [pageInput,setPageInput]=useState(String(page));
  const [drag,setDrag]=useState<Rect|undefined>();
  const origin=useRef<[number,number]|null>(null);
  const controllerId=[file,etag,actor,project,page].join("|");
  const [loaded,setLoaded]=useState("");
  useEffect(()=>{
    setDoc(null);setError("");setDrag(undefined);setPageInput(String(page));origin.current=null;
    const ac=new AbortController();
    const q=new URLSearchParams({projectId:project,expectedActorId:actor,id:file,etag,page:String(page)});
    fetch("/workbench-api/managed-page?"+q,{signal:ac.signal,cache:"no-store"}).then(async r=>{
      const data=await r.json();
      if(ac.signal.aborted)return;
      if(r.status===401){onExpired();return;}
      if(!r.ok)throw new Error(data.error||"原页暂不可用");
      if(data.actorId!==actor||data.etag!==etag||data.page!==page)throw new Error("原件或身份已变化");
      setLoaded(controllerId);setDoc(data);
    }).catch(e=>{if(!ac.signal.aborted)setError(e instanceof Error?e.message:"无法读取原页");});
    return ()=>ac.abort();
  },[controllerId,page,file,actor,project,etag,retry,onExpired]);
  const current=loaded===controllerId?doc:null;
  function point(e:PointerEvent<HTMLDivElement>):[number,number]{
    const box=e.currentTarget.getBoundingClientRect();
    const clamp=(n:number)=>Math.max(0,Math.min(1,n));
    return [clamp((e.clientX-box.left)/box.width),clamp((e.clientY-box.top)/box.height)];
  }
  function boxFor(e:PointerEvent<HTMLDivElement>):Rect|undefined{
    if(!origin.current)return;
    const [x,y]=point(e),[left,top]=origin.current;
    return [Math.min(x,left),Math.min(y,top),Math.abs(x-left),Math.abs(y-top)];
  }
  const shown=drag||rect;
  return <div className="rf-original">
    <form className="rf-page-nav" onSubmit={e=>{e.preventDefault();if(Number.isInteger(Number(pageInput))&&Number(pageInput)>0)onPage(Number(pageInput));}}>
      <label>页码 <input aria-label="PDF 页码" type="number" required min="1" max={current?.pages||100000}
        value={pageInput} onChange={e=>setPageInput(e.target.value)}/></label>{current&&<span> / {current.pages}</span>}
      <button className="pw-link">跳转</button>
      <button type="button" className="pw-link" disabled={page<=1} onClick={()=>onPage(page-1)}>上一页</button>
      <button type="button" className="pw-link" disabled={!current||page>=current.pages} onClick={()=>onPage(page+1)}>下一页</button>
    </form>
    {error?<p className="rf-warning" role="alert">{error} <button type="button" className="pw-link" onClick={()=>setRetry(n=>n+1)}>重试</button></p>:
      !current?<p role="status">正在读取第 {page} 页…</p>:<>
        {onPick&&<div className="rf-page-tools"><span>拖选原页可记录区域</span><button className="pw-link" onClick={()=>onPick(page)}>引用整页</button></div>}
        <div className={"rf-page-canvas"+(onPick?" can-pick":"")} onPointerDown={e=>{
          if(!onPick||e.button!==0||!e.isPrimary)return;
          e.currentTarget.setPointerCapture(e.pointerId);origin.current=point(e);setDrag(undefined);
        }} onPointerMove={e=>{if(e.isPrimary&&origin.current)setDrag(boxFor(e));}}
          onPointerCancel={()=>{origin.current=null;setDrag(undefined);}}
          onPointerUp={e=>{
            if(!e.isPrimary||!origin.current)return;
            const box=boxFor(e);origin.current=null;setDrag(undefined);
            if(box&&box[2]>.003&&box[3]>.003)onPick?.(page,box);
          }}>
          <img draggable={false} src={current.image} alt={"原件第 "+page+" 页"}/>
          {shown&&<span className="rf-page-box" aria-label="原页引用区域" style={{left:shown[0]*100+"%",top:shown[1]*100+"%",width:shown[2]*100+"%",height:shown[3]*100+"%"}}/>}
        </div>
      </>}
  </div>;
}
