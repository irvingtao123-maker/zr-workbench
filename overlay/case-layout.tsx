"use client";

import {useEffect,useRef,useState,type ReactNode} from "react";
import {caseHref,type CaseRequest} from "./asset-case-model";
import {symbols} from "./case-icons";
import CaseSearch,{type SearchEntry} from "./case-search";
import "./case-reference.css";

const pages=[
  ["日常工作",[["overview","工作概览","layout-dashboard"],["projects","项目台账","briefcase-business"],["followup","项目跟进","calendar-days"],["project-files","项目资料","files"]]],
  ["资产与资金",[["investigation","产品投向追踪","network"],["asset","资产处置","landmark"],["valuation","资产估值","scale"]]],
  ["债权与法务",[["claim","债权申报","wallet"],["action","法律行动","notebook-pen"],["opinion","初步法律判断","file-search"],["review","审查与复核","file-check"]]]
] as const;
function Icon({name,size=18}:{name:string;size?:number}){
  return <svg className="sym" aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><use href={"#i-"+name}/></svg>;
}
// Account identity is independent of the modules that multiple roles can open.
const identities={
  admin:{avatar:"管",name:"系统管理员",view:"系统管理视角"},
  manager:{avatar:"项",name:"项目经理",view:"项目管理视角"},
  lawyer:{avatar:"律",name:"经办律师",view:"律师工作视角"},
  client:{avatar:"委",name:"委托人",view:"委托人视角"},
} as const;
type Props={actor:string;role:keyof typeof identities;project:string;projectName?:string;entries?:SearchEntry[];view:string;request:CaseRequest;logout:()=>void;children:ReactNode};
export default function CaseLayout({project,projectName,entries,actor,role,view,request,logout,children}:Props){
  const [mobile,setMobile]=useState(false),[dialog,setDialog]=useState<"search"|"account"|null>(view==="search"?"search":null);
  const modal=useRef<HTMLDialogElement>(null);
  const identity=identities[role];
  const canReadLegal=role==="lawyer"||role==="admin";
  const current=view==="flow"?"investigation":view==="search"?"overview":view;
  const visible=(id:string)=>canReadLegal||!["opinion","review"].includes(id);
  const modules=pages.flatMap(([label,items])=>items.filter(([id])=>visible(id)).map(([id,name])=>({id,label,name})));
  const selected=modules.find(m=>m.id===current);
  const projectHome=current==="overview"&&role!=="client";
  const title=selected?.name||"工作概览";
  useEffect(()=>{
    document.title=title+" · "+(projectName||project);
    const close=(event:KeyboardEvent)=>{if(event.key==="Escape")setMobile(false);};
    window.addEventListener("keydown",close);
    return ()=>window.removeEventListener("keydown",close);
  },[title,projectName,project]);
  useEffect(()=>{
    const d=modal.current;
    if(!dialog||!d)return;
    if(!d.open)d.showModal();
    if(dialog==="search")d.querySelector("input")?.focus();
  },[dialog]);
  function close(){modal.current?.close();setDialog(null);}
  const property=["asset","valuation"].includes(current)?new URLSearchParams(window.location.search):null;
  const navHref=(id:string)=>caseHref(project,id,property&&["asset","valuation"].includes(id)?Object.fromEntries([...property].filter(([key])=>["asset","caseAsset"].includes(key))):{});
  return <div className={"zr-workspace"+(mobile?" drawer-open":"")} data-workspace={view}>
    <svg width="0" height="0" aria-hidden="true" style={{position:"absolute",overflow:"hidden"}} dangerouslySetInnerHTML={{__html:symbols}}/>
    <a className="skip" href="#main">跳至正文</a>
    <button id="shade" aria-label="关闭导航" hidden={!mobile} onClick={()=>setMobile(false)}/>
    <aside id="rail">
      <header className="brandline"><div className="brandmark">鉴</div><div><strong>中融项目工作台</strong><span>{projectName||project}</span></div></header>
      <nav id="nav" aria-label="主导航">{pages.map(([label,items])=><section key={label}><h2>{label}</h2>{items.filter(([id])=>visible(id)).map(([id,name,symbol])=><a key={id} href={navHref(id)} aria-current={current===id?"page":undefined}><Icon name={symbol}/>{name}</a>)}</section>)}</nav>
      <footer className="who"><div className="avatar">{identity.avatar}</div><div><strong>{identity.name}</strong><small>{identity.view}</small></div>
        <button className="admin-link" id="team" aria-label="切换工作视角" title="切换工作视角" onClick={()=>{setMobile(false);setDialog("account")}}><Icon name="users" size={16}/></button></footer>
    </aside>
    <main id="main" tabIndex={-1}><header id="top">
      <div className="title-line"><button className="mobile-menu" aria-label="打开导航" aria-expanded={mobile} aria-controls="rail" id="menu" onClick={()=>setMobile(!mobile)}><Icon name="menu"/></button>
        <div><div className="crumb"><span>{projectHome?"日常工作":projectName||project}</span><b>/</b><span id="group">{projectHome?title:selected?.label||"日常工作"}</span></div><h1 id="heading">{projectHome?projectName||project:title}</h1></div>
      </div><div className="top-tools">{projectHome?<a className="po-follow-link" href={navHref("followup")}>项目跟进 <Icon name="arrow-right" size={15}/></a>:<span className="case-label"><i/>项目案卷</span>}<button className="search-trigger" id="search-button" aria-label="搜索案卷" onClick={()=>setDialog("search")}><Icon name="search" size={17}/><span>搜索</span></button></div>
    </header><div id="content" aria-live="off">{children}</div></main>
    <dialog id="detail" ref={modal} aria-labelledby="dialogtitle" onKeyDown={e=>{if(e.key==="Escape"){e.preventDefault();close()}}} onCancel={close} onClick={e=>{if(e.target===e.currentTarget)close()}}>
      <section className="dialoghead"><h2 id="dialogtitle">{dialog==="search"?"搜索案卷":"切换工作视角"}</h2><button className="close-button" aria-label="关闭详情" onClick={close}><Icon name="x"/></button></section>
      <div id="dialogbody">{dialog==="search"?<CaseSearch compact modules={modules} project={project} actor={actor} request={request} entries={view==="project-files"?undefined:entries} client={role==="client"}/>:dialog==="account"?<div className="case-role-list">
        <button className="result" onClick={close}><strong>{identity.name}</strong><small>当前账号</small></button>
        {role==="admin"&&<a className="result" href="/workbench/admin"><strong>管理后台</strong></a>}
        <button className="result" onClick={logout}><strong>退出并切换账号</strong></button>
      </div>:null}</div>
    </dialog>
  </div>;
}
