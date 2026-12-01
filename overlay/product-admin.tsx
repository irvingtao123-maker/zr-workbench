"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ArrowLeft, ArrowRight, Check, ClipboardList, Folder, FolderOpen, Layers, LogOut, Plus, RefreshCw, Search, Settings, ShieldCheck, Users, X } from "lucide-react";
import "../admin.css";

type Role = "admin" | "manager" | "lawyer" | "client";
type Status = "pending" | "active" | "disabled";
type Access = "viewer" | "submitter" | "editor" | "manager";
type Account = {id: string; username: string; name: string; role: Role; status: Status; version: number};
type Project = {id: string; name: string; description: string; archived: boolean; version: number; managedFiles?:boolean; access: Access};
type Member = {userId: string; name: string; username: string; access: Access; version: number};
type Entry = {id: number | string; at: string | number; actorId: string; actorName: string; action: string; projectId?: string; entityId?: string; detail?: unknown};
type Lists = {users: Account[]; projects: Project[]; audit: Entry[]};
type Section = "accounts" | "projects" | "audit" | "service";
type Editor = {type: "user"; user: Account} | {type: "project"; project?: Project} | {type:"directory"} | null;
const roles: Record<Role,string> = {admin:"系统管理员",manager:"项目经理",lawyer:"律师",client:"委托人"};
const statuses: Record<Status,string> = {pending:"待审批",active:"已启用",disabled:"已停用"};
const accessNames: Record<Access,string> = {viewer:"查看",submitter:"查看并交资料",editor:"编辑",manager:"项目负责人"};
const sections = [{id:"accounts",title:"账号与授权",icon:Users},{id:"projects",title:"项目与成员",icon:FolderOpen},{id:"service",title:"服务配置",icon:Settings},{id:"audit",title:"操作审计",icon:ClipboardList}] as const;
const prefix = "/workbench-api/";
const returnUrl = "/workbench/admin";

class ApiError extends Error {
  constructor(message: string, public status: number) {super(message);}
}
async function api<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(prefix + path, {method: body ? "POST" : "GET", cache:"no-store", credentials:"same-origin",
    ...(body && {headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})});
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(typeof data?.error === "string" ? data.error : `服务器请求失败（${response.status}）`, response.status);
  if (data === null) throw new Error("服务器未返回有效数据，请刷新重试。");
  return data;
}
function errorText(error: unknown) {return error instanceof Error ? error.message : "操作失败，请重试。";}
function person(user: {name: string; username: string}) {return user.name || user.username || "未命名账号";}
function StatusTag({status}:{status: Status}) {return <span className={"adm-tag "+status}>{statuses[status]}</span>;}
function Empty({children}:{children:ReactNode}) {return <p className="adm-empty">{children}</p>;}

function Dialog({title,onClose,busy,children}:{title:string;onClose:()=>void;busy:boolean;children:ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(()=>{const dialog=ref.current;dialog?.showModal();return ()=>dialog?.close();},[]);
  return <dialog ref={ref} className="adm-dialog" aria-label={title} onCancel={event=>{event.preventDefault();if(!busy)onClose();}}>
    <div className="adm-title-row"><h2>{title}</h2><button className="adm-icon" type="button" aria-label="关闭" onClick={onClose} disabled={busy}><X size={18}/></button></div>
    {children}
  </dialog>;
}

function UserForm({user,busy,save}:{user:Account;busy:boolean;save:(role:Role,status:Status)=>void}) {
  const [role,setRole]=useState<Role>(user.role);
  const [status,setStatus]=useState<Status>(user.status==="pending"?"active":user.status);
  return <form className="adm-form" onSubmit={e=>{e.preventDefault();save(role,status);}}>
    <div className="adm-person"><span className="adm-initial">{person(user).slice(0,1)}</span><div><strong>{person(user)}</strong><small>{user.username}</small></div></div>
    <label>系统角色<select value={role} onChange={e=>setRole(e.target.value as Role)}>{Object.entries(roles).map(([v,t])=><option key={v} value={v}>{t}</option>)}</select></label>
    <label>账号状态<select value={status} onChange={e=>setStatus(e.target.value as Status)}>{Object.entries(statuses).map(([v,t])=><option key={v} value={v}>{t}</option>)}</select></label>
    {role==="admin"&&<p className="adm-note">系统管理员可审批账号、管理全部项目并查看操作审计。</p>}
    {status==="disabled"&&<p className="adm-note">保存后，此账号将失去工作台访问权限。</p>}
    <button className="adm-primary" disabled={busy} type="submit"><Check size={16}/>{busy?"正在保存…":user.status==="pending"&&status==="active"?"批准并启用":"保存授权"}</button>
  </form>;
}

function DirectoryForm({busy,save}:{busy:boolean;save:(body:object)=>void}){
  return <form className="adm-form" onSubmit={event=>{
    event.preventDefault();
    const form=event.currentTarget;
    const values=new FormData(form);
    const passwordField=form.elements.namedItem("password") as HTMLInputElement;
    const password=passwordField.value;
    passwordField.value="";
    save({username:String(values.get("username")||"").trim(),name:String(values.get("name")||"").trim(),email:String(values.get("email")||"").trim(),password});
  }}>
    <label>云盘账号<input name="username" autoComplete="off" required placeholder="登录用户名"/></label>
    <label>姓名<input name="name" autoComplete="off" required/></label>
    <label>邮箱<input name="email" type="email" autoComplete="off" required/></label>
    <label>初始密码<input name="password" type="password" autoComplete="new-password" minLength={12} required/><small>至少 12 个字符。提交后将清空密码输入框。</small></label>
    <p className="adm-note">账号创建后进入待审批列表，可继续配置系统角色及项目权限。</p>
    <button className="adm-primary" type="submit" disabled={busy}><Plus size={16}/>{busy?"正在创建…":"创建云盘账号"}</button>
  </form>;
}

function ProjectForm({project,busy,save}:{project?:Project;busy:boolean;save:(name:string,description:string,archived:boolean)=>void}) {
  const [name,setName]=useState(project?.name||"");
  const [description,setDescription]=useState(project?.description||"");
  const [archived,setArchived]=useState(!!project?.archived);
  return <form className="adm-form" onSubmit={e=>{e.preventDefault();if(name.trim())save(name.trim(),description.trim(),archived);}}>
    <label>项目名称<input required maxLength={240} disabled={project?.archived} value={name} onChange={e=>setName(e.target.value)} placeholder="输入项目名称"/></label>
    <label>项目说明<textarea maxLength={8000} disabled={project?.archived} value={description} onChange={e=>setDescription(e.target.value)} rows={3}/></label>
    {project&&<label>项目状态<select value={archived?"archived":"active"} onChange={e=>setArchived(e.target.value==="archived")}><option value="active">进行中</option><option value="archived">已归档</option></select></label>}
    <button className="adm-primary" type="submit" disabled={busy||!name.trim()||(project?.archived&&archived)}><Check size={16}/>{busy?"正在保存…":project?.archived?"恢复项目":project?"保存项目":"创建项目"}</button>
  </form>;
}

const auditActions:Record<string,string>={
  "user.register":"账号首次登录","user.bootstrap":"启用初始管理员","user.update":"更新账号授权","user.approve":"审批账号","user.disable":"停用账号",
  "project.create":"创建项目","project.update":"更新项目","project.archive":"归档项目","project.restore":"恢复项目",
  "member.add":"添加项目成员","member.update":"调整成员权限","member.remove":"移除项目成员",
  "record.create":"关联云盘文件","record.link":"关联云盘文件","record.analyze":"分析项目材料","task.update":"更新待办状态",
  "entry.create":"新增业务记录","entry.update":"更新业务记录","entry.delete":"删除业务记录",
  "user.profile":"同步账号信息","user.provision":"新建云盘账号","cloud.bind":"引用项目文件","cloud.analyze":"分析项目文件","cloud.task":"更新资料待办",
  "cloud.upload.request":"发起项目文件上传","cloud.upload":"上传项目文件","cloud.download":"下载项目文件",
  "cloud.visibility":"调整文件可见范围","node.create":"建立办理节点","node.publish":"发布节点进展",
  "node.submit":"提交办理事项","node.return":"退回补正","node.confirm":"确认事项完成","node.reassign":"移交经办人",
  "space.bind":"关联项目空间","space.update":"更改空间设置","space.reanalyze":"重新处理资料","space.analyze":"后台处理资料","ai.adopt":"采纳待核记录",
  "model.grant":"授权本版台账提取","model.revoke":"撤回本版台账提取","model.extract":"提取本版业务事项",
  "extraction.batch":"批量提取现有资料","extraction.enable":"开启目录自动提取","extraction.disable":"停用目录自动提取",
  "extraction.retry":"重试资料提取","extraction.cancel":"停止资料提取","asset.model.grant":"授权本版资产调查",
  "extraction.asset-batch":"批量授权资产调查","asset.model.revoke":"撤回资产调查授权","asset.assign-product":"确认产品归属",
};
function auditDetail(entry:Entry) {
  const detail=typeof entry.detail==="string"?entry.detail:"";
  if(entry.action==="user.update"){
    const labels:Record<string,string>={...roles,...statuses};
    return detail.replace(/\b[a-z]+\b/g,word=>labels[word]||word).replaceAll("/"," · ");
  }
  if(entry.action==="member.update"){
    const labels:Record<string,string>={...accessNames,remove:"移除"};
    return detail.replace(/\b(viewer|submitter|editor|manager|remove)$/,word=>labels[word]);
  }
  if(entry.action==="space.analyze"||entry.action==="cloud.analyze"){
    if(detail.startsWith("openai:"))return "OpenAI · "+detail.slice(7);
    if(detail.startsWith("deepseek:"))return "DeepSeek · "+detail.slice(9);
    if(detail.startsWith("local"))return "本地文字提取";
  }
  if(entry.action==="space.reanalyze")return detail==="整个空间"?"整个空间":"单份资料";
  if(entry.action==="ai.adopt")return "已转为正式记录";
  if(entry.action==="space.update"){
    return detail.replace(/启用=(True|False)/,(_,on)=>on==="True"?"自动同步开启":"自动同步关闭")
      .replace(/模型=(True|False)/,(_,on)=>on==="True"?"模型分析开启":"模型分析关闭").replace("记账主体=","记账主体：");
  }
  return detail;
}
const auditClock=new Intl.DateTimeFormat("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23",timeZone:"Asia/Shanghai"});
function dateLabel(value: string|number) {
  const d=new Date(typeof value==="number" && value<1e12?value*1000:value);
  return Number.isNaN(d.valueOf())?"时间未记录":auditClock.format(d);
}
function AuditList({data}:{data:Lists}) {
  const [query,setQuery]=useState("");
  const [limit,setLimit]=useState(25);
  const names=new Map(data.users.map(u=>[u.id,person(u)]));
  const projects=new Map(data.projects.map(p=>[p.id,p.name]));
  const term=query.trim().toLocaleLowerCase();
  const rows=data.audit.map(entry=>{
    const key=entry.action.replace(/_/g,".");
    const actor=(entry.actorName!==entry.actorId&&entry.actorName)||names.get(entry.actorId)||"姓名未记录";
    const action=auditActions[key]||key;
    const target=entry.entityId&&names.get(entry.entityId);
    const project=entry.projectId&&(projects.get(entry.projectId)||entry.projectId);
    const subject=[project,target].filter(Boolean).join(" · ");
    return {entry,actor,action,subject,detail:auditDetail(entry)};
  }).filter(row=>!term||[row.actor,row.action,row.subject,row.detail].some(value=>value.toLocaleLowerCase().includes(term)));
  return <section className="adm-panel"><div className="adm-toolbar"><h2>操作记录 <small>{rows.length}</small></h2><label className="adm-search"><Search size={15}/><input type="search" aria-label="检索操作记录" placeholder="操作人、项目或操作" value={query} onChange={e=>{setQuery(e.target.value);setLimit(25);}}/></label></div>
    {rows.length?<><div className="adm-table-wrap"><table className="adm-audit-table"><thead><tr><th>时间（北京时间）</th><th>操作</th><th>操作人</th><th>项目 / 对象</th><th>详情</th></tr></thead><tbody>{rows.slice(0,limit).map(({entry,actor,action,subject,detail})=>
      <tr key={entry.id}><td className="adm-date">{dateLabel(entry.at)}</td><td><strong>{action}</strong></td><td>{actor}{entry.action==="space.analyze"&&<small>同步授权人</small>}</td><td>{subject||"—"}</td><td className="adm-detail">{detail||"—"}
        {entry.entityId&&!names.has(entry.entityId)&&entry.entityId!==entry.projectId&&<details><summary>对象编号</summary><code>{entry.entityId}</code></details>}</td></tr>
    )}</tbody></table></div>{rows.length>limit&&<div className="adm-more"><button className="adm-secondary" onClick={()=>setLimit(limit+25)}>显示更多记录</button><small>已显示 {limit} / {rows.length}</small></div>}</>:<Empty>{term?"没有匹配的操作记录。":"暂无操作记录。"}</Empty>}
  </section>;
}

function MemberList({project,accounts,report,onChanged}:{project:Project;accounts:Account[];report:(error:unknown)=>void;onChanged:()=>Promise<void>}) {
  const [members,setMembers]=useState<Member[]|null>(null);
  const [fault,setFault]=useState("");
  const [working,setWorking]=useState(false);
  const [selected,setSelected]=useState("");
  const [access,setAccess]=useState("viewer");
  const seq=useRef(0);
  const path="members?"+new URLSearchParams({projectId:project.id});
  const load=useCallback(async()=>{
    const n=++seq.current;
    setFault("");setMembers(null);
    try {const response=await api<{members:Member[]}>(path);if(n===seq.current)setMembers(response.members);}
    catch(e){if(n===seq.current){setFault(errorText(e));report(e);}}
  },[path,report]);
  useEffect(()=>{void load();return ()=>{seq.current++;};},[load]);
  async function change(userId:string,next:string,version:number) {
    if(working)return;
    setWorking(true);setFault("");
    try{
      const r=await api<{members:Member[]}>("members",{projectId:project.id,userId,access:next,version});
      setMembers(r.members);setSelected("");setAccess("viewer");await onChanged();
    }catch(e){setFault(errorText(e));report(e);}finally{setWorking(false);}
  }
  const available=accounts.filter(a=>a.status==="active"&&!members?.some(m=>m.userId===a.id));
  const selectedAccount=available.find(a=>a.id===selected);
  return <section className="adm-member-pane" aria-label="项目成员管理"><h3>{project.name} <span>成员权限</span></h3>
    {fault&&<p className="adm-error" role="alert">{fault} <button className="adm-link" onClick={()=>void load()}>刷新成员</button></p>}
    {members===null?!fault&&<Empty>正在读取成员…</Empty>:<>
      {members.length?<ul className="adm-members">{members.map(m=><li key={m.userId}><div><strong>{person(m)}</strong><small>{m.username}</small></div>
        {(m.access==="manager"||project.archived)?<span>{accessNames[m.access]}</span>:<div className="adm-member-ops">
          <select aria-label={person(m)+"的项目权限"} value={m.access} disabled={working} onChange={e=>void change(m.userId,e.target.value,m.version)}>
            <option value="viewer">查看</option>{project.managedFiles&&<option value="submitter">查看并交资料</option>}{accounts.find(a=>a.id===m.userId)?.role!=="client"&&<option value="editor">编辑</option>}
          </select>
          <button className="adm-link danger" disabled={working} onClick={()=>{if(window.confirm("从本项目移除 "+person(m)+"？"))void change(m.userId,"remove",m.version);}}>移除</button></div>}
      </li>)}</ul>:<Empty>暂无项目成员。</Empty>}
      {!project.archived&&<form className="adm-add-member" onSubmit={e=>{e.preventDefault();if(selectedAccount)void change(selected,access,0);}}>
        <label>添加已启用账号<select aria-label="选择项目成员" value={selected} onChange={e=>{setSelected(e.target.value);setAccess("viewer");}}><option value="">选择账号</option>{available.map(u=><option value={u.id} key={u.id}>{person(u)} · {u.username}</option>)}</select></label>
        <label>项目权限<select aria-label="新成员权限" value={access} onChange={e=>setAccess(e.target.value)}>
          <option value="viewer">查看</option>{project.managedFiles&&<option value="submitter">查看并交资料</option>}{selectedAccount?.role!=="client"&&<option value="editor">编辑</option>}
        </select></label>
        <button className="adm-secondary" disabled={working||!selectedAccount} type="submit"><Plus size={15}/>添加成员</button>
      </form>}
    </>}
  </section>;
}

function ServiceConfiguration({refreshToken}:{refreshToken:number}){
  const [service,setService]=useState<{provider:string;model:string;keyConfigured:boolean}|null>(null);
  const [error,setError]=useState("");
  useEffect(()=>{
    let current=true;
    setError("");setService(null);
    api<{provider:string;model:string;keyConfigured:boolean}>("service-config")
      .then(value=>{if(current)setService(value);})
      .catch(e=>{if(current)setError(errorText(e));});
    return ()=>{current=false;};
  },[refreshToken]);
  return <section className="adm-panel"><h2>外部资料提取</h2>
    {error?<p className="adm-error" role="alert">{error}</p>:service?<dl className="adm-service">
      <dt>服务商</dt><dd>{service.provider}</dd><dt>模型</dt><dd>{service.model}</dd>
      <dt>API 密钥</dt><dd>{service.keyConfigured?"已配置":"未配置或格式无效"}</dd>
    </dl>:<p role="status">正在读取服务配置…</p>}
  </section>;
}

export default function ProductAdmin(){
  const [section,setSection]=useState<Section>("accounts");
  const [me,setMe]=useState<Account|null|undefined>(undefined);
  const [lists,setLists]=useState<Lists|null>(null);
  const [loading,setLoading]=useState(true);
  const [fault,setFault]=useState("");
  const [feedback,setFeedback]=useState("");
  const [saving,setSaving]=useState(false);
  const [editor,setEditor]=useState<Editor>(null);
  const [search,setSearch]=useState("");
  const [filter,setFilter]=useState<Status|"all">("all");
  const [selectedProject,setSelectedProject]=useState("");
  const rev=useRef(0);
  const report=useCallback((e:unknown)=>{
    if(e instanceof ApiError&&[401,403].includes(e.status)){
      setLists(null);setEditor(null);setMe(e.status===401?null:undefined);
    }
    setFault(errorText(e));
  },[]);
  const refresh=useCallback(async()=>{
    const n=++rev.current;setLoading(true);setFault("");
    try{
      const {user}=await api<{user:Account}>("session");
      if(n!==rev.current)return;
      setMe(user);
      if(!user||user.role!=="admin"||user.status!=="active"){setLists(null);setEditor(null);return;}
      const [accounts,projects,log]=await Promise.all([api<{users:Account[]}>("users"),api<{projects:Project[]}>("projects"),api<{audit:Entry[]}>("audit")]);
      if(n===rev.current)setLists({users:accounts.users,projects:projects.projects,audit:log.audit});
    }catch(e){if(n===rev.current){setLists(null);report(e);}}finally{if(n===rev.current)setLoading(false);}
  },[report]);
  useEffect(()=>{void refresh();return ()=>{rev.current++;};},[refresh]);
  async function save(endpoint:string,body:object){
    if(saving)return;
    setSaving(true);setFault("");setFeedback("");
    try{
      await api(endpoint,body);setEditor(null);setFeedback("已保存。");await refresh();
    }catch(e){
      if(endpoint==="directory-users"&&e instanceof ApiError&&e.status===403){
        setFault("云盘目录权限不足。"+e.message);
      }else report(e);
    }finally{setSaving(false);}
  }
  async function logout(){
    setSaving(true);
    try{await api("logout",{});window.location.assign(returnUrl);}
    catch(e){report(e);setSaving(false);}
  }
  function navigate(value:Section){setSection(value);setSearch("");setFeedback("");setFault("");}
  const gate=(!me||me.status!=="active"||me.role!=="admin"||!lists);
  const query=search.trim().toLocaleLowerCase();
  const accountRows=lists?.users.filter(a=>(filter==="all"||a.status===filter)&&[a.username,a.name].some(s=>(s||"").toLocaleLowerCase().includes(query)))||[];
  const projectRows=lists?.projects.filter(p=>[p.id,p.name,p.description].some(s=>(s||"").toLocaleLowerCase().includes(query)))||[];
  const selected=lists?.projects.find(p=>p.id===selectedProject);
  const login=prefix+"login?"+new URLSearchParams({return:returnUrl});
  return <div className="adm-shell">
    <header className="adm-top"><a href="/workbench/" className="adm-brand"><Layers size={24}/><strong>中融项目工作台</strong></a><span className="adm-divider"/><span>管理后台</span>
      <div className="adm-top-right">{me&&<><span>{person(me)}</span><button className="adm-header-btn" disabled={saving} onClick={()=>void logout()} aria-label="退出登录"><LogOut size={16}/></button></>}</div></header>
    {gate?<main className="adm-gate"><ShieldCheck size={30}/><h1>{loading?"正在验证管理权限":!me&&me===null?"登录管理后台":me?.status==="pending"?"账号待审批":me?.status==="disabled"?"账号已停用":me&&me.role!=="admin"?"此账号没有管理权限":"暂时无法载入管理后台"}</h1>
      {!loading&&<>{fault&&<p role="alert">{fault}</p>}{me===null?<a className="adm-primary" href={login}>使用云盘账号登录 <ArrowRight size={16}/></a>:
      <><a className="adm-secondary" href="/workbench/">返回工作台</a><button className="adm-link" onClick={()=>void refresh()}>重新检查</button></>}</>}
    </main>:<>
      <aside className="adm-side"><nav aria-label="管理菜单">{sections.map(s=><button type="button" key={s.id} aria-current={section===s.id?"page":undefined} onClick={()=>navigate(s.id)}><s.icon size={18}/>{s.title}{s.id==="accounts"&&lists.users.some(a=>a.status==="pending")&&<b title="待审批">{lists.users.filter(a=>a.status==="pending").length}</b>}</button>)}</nav><a className="adm-back" href="/workbench/"><ArrowLeft size={16}/>返回工作台</a></aside>
      <main className="adm-main">
        <div className="adm-page-title"><h1>{sections.find(s=>s.id===section)?.title}</h1><div className="adm-row">
        <button className="adm-secondary" onClick={()=>void refresh()} disabled={loading||saving}><RefreshCw size={15}/>{loading?"刷新中":"刷新"}</button>
        {section==="accounts"&&<button className="adm-primary" onClick={()=>{setFault("");setEditor({type:"directory"});}}><Plus size={15}/>新建云盘账号</button>}
        {section==="projects"&&<button className="adm-primary" onClick={()=>{setFault("");setEditor({type:"project"});}}><Plus size={15}/>新建项目</button>}</div></div>
        {fault&&!editor&&<p className="adm-error" role="alert">{fault}</p>}{feedback&&!editor&&<p className="adm-feedback" role="status">{feedback}</p>}
        {section==="accounts"&&<section className="adm-panel"><div className="adm-toolbar"><div className="adm-segment" aria-label="账号状态筛选">{(["all","pending","active","disabled"] as const).map(k=><button key={k} aria-pressed={filter===k} onClick={()=>setFilter(k)}>{k==="all"?"全部":statuses[k]} <span>{k==="all"?lists.users.length:lists.users.filter(u=>u.status===k).length}</span></button>)}</div><label className="adm-search"><Search size={15}/><input aria-label="搜索账号" placeholder="搜索姓名或账号" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
          {accountRows.length?<div className="adm-table-wrap"><table className="adm-accounts-table"><thead><tr><th>账号</th><th>系统角色</th><th>状态</th><th>操作</th></tr></thead><tbody>{accountRows.map(u=><tr key={u.id}>
            <td><div className="adm-person"><span className="adm-initial">{person(u).slice(0,1)}</span><div><strong>{person(u)}</strong><small>{u.username}</small></div></div></td><td>{roles[u.role]}</td><td><StatusTag status={u.status}/></td>
            <td><button className="adm-link" onClick={()=>{setFault("");setEditor({type:"user",user:u});}}>{u.status==="pending"?"审批账号":"编辑授权"}</button></td></tr>)}</tbody></table></div>:<Empty>{query?"没有匹配的账号。":filter==="pending"?"暂无待审批账号。":"暂无此状态的账号。"}</Empty>}</section>}
        {section==="projects"&&<><section className="adm-panel"><div className="adm-toolbar"><h2>项目清单 <small>{lists.projects.length}</small></h2><label className="adm-search"><Search size={15}/><input aria-label="搜索项目" placeholder="搜索项目" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
          {projectRows.length?<div className="adm-table-wrap"><table className="adm-projects-table"><thead><tr><th>项目</th><th>状态</th><th>操作</th></tr></thead><tbody>{projectRows.map(p=><tr key={p.id} className={selectedProject===p.id?"adm-selected":""}><td><div className="adm-person"><Folder size={19}/><div><strong>{p.name}</strong><small>{p.description||p.id}</small></div></div></td>
            <td><span className={"adm-tag "+(p.archived?"disabled":"active")}>{p.archived?"已归档":"进行中"}</span></td><td><div className="adm-row"><button className="adm-link" onClick={()=>setSelectedProject(p.id)}>管理成员</button><button className="adm-link" onClick={()=>{setFault("");setEditor({type:"project",project:p});}}>编辑项目</button></div></td></tr>)}</tbody></table></div>:<Empty>{query?"没有匹配的项目。":"暂无项目，可创建首个项目。"}</Empty>}</section>
          {selected&&<MemberList key={selected.id} project={selected} accounts={lists.users} report={report} onChanged={refresh}/>}</>}
        {section==="audit"&&<AuditList data={lists}/>}
        {section==="service"&&<ServiceConfiguration refreshToken={rev.current}/>}
      </main>
    </>}
    {editor&&<Dialog title={editor.type==="directory"?"新建云盘账号":editor.type==="user"?(editor.user.status==="pending"?"审批账号":"编辑账号授权"):editor.project?"编辑项目":"新建项目"} busy={saving} onClose={()=>{setEditor(null);setFault("");}}>
      {fault&&<p className="adm-error" role="alert">{fault}</p>}
      {editor.type==="directory"?<DirectoryForm busy={saving} save={body=>void save("directory-users",body)}/>:
       editor.type==="user"?<UserForm user={editor.user} busy={saving} save={(role,status)=>void save("users",{id:editor.user.id,version:editor.user.version,role,status})}/>:
        <ProjectForm project={editor.project} busy={saving} save={(name,description,archived)=>{
          const project=editor.project;
          const body=project?{id:project.id,version:project.version,archived,...(!project.archived&&{name,description})}:{name,description};
          void save("projects",body);
        }}/>}
    </Dialog>}
  </div>;
}
