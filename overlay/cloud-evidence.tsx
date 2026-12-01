"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { processingMessage } from "./processing-message";
import "./files.css";

type Note = { text: string; quote?: string; location?: string };
type Evidence = {
  fileId: string; projectId: string; name: string; etag: string; stale: boolean;
  method?: string; warnings?: string[]; summary?: string; findings?: Note[]; tasks?: (Note & { done: boolean })[];
};
type CloudUser = { id: string; name: string; username: string };
type Snapshot = { user: CloudUser; records: Evidence[] };
type CloudView = "project-files" | "evidence" | "followup" | "projects";

const api = "/workbench-api/";

export async function endCloudSession() {
  const response = await fetch(api + "logout", {
    method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { "Content-Type": "application/json" }, body: "{}",
  });
  if (!response.ok) throw new Error("云盘关联会话未能退出，请重试。");
}

export async function downloadCloudSource(projectId:string,fileId:string,name:string,etag:string|undefined,stillCurrent:()=>boolean) {
  const query=new URLSearchParams({projectId,fileId});
  if(etag)query.set("etag",etag);
  const response=await fetch(api+"source?"+query,{credentials:"same-origin",cache:"no-store"});
  await downloadResponse(response,name,stillCurrent);
}

export async function downloadResponse(response:Response,name:string,stillCurrent:()=>boolean) {
  if(!response.ok){
    const failure=await response.json().catch(()=>null);
    throw new Error(typeof failure?.error==="string"?failure.error:"无法下载原文，请核对云盘权限或版本（HTTP "+response.status+"）。");
  }
  const file=await response.blob();
  if(!stillCurrent())return;
  const encoded=response.headers.get("Content-Disposition")?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if(encoded){try{name=decodeURIComponent(encoded);}catch{/* Preserve the fallback name. */}}
  const url=URL.createObjectURL(file.slice(0,file.size,"application/octet-stream"));
  const link=document.createElement("a");
  link.href=url;link.download=name.replace(/[\\/]/g,"_")||"云盘原文";
  link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function quote(note: Note) {
  return (note.location || note.quote) && <small style={{display: "block", color: "#496052"}}>
    {note.location && <span>{note.location}　</span>}{note.quote && <q>{note.quote}</q>}
  </small>;
}

export default function CloudEvidence({ actor, projects, view, projectId, clientMode=false, onSessionChange }: {
  actor: string; projects: {id:string; name:string; access?:string; archived?:boolean; managedFiles?:boolean}[]; view: CloudView; projectId?: string; clientMode?: boolean; onSessionChange?: () => void;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [followupProject, setFollowupProject] = useState("");
  const sequence = useRef(0);
  const running = useRef(false);
  const mounted = useRef(false);
  const reload = useCallback(async () => {
    const n = ++sequence.current;
    try {
      const response = await fetch(api + "records" + (projectId ? "?" + new URLSearchParams({projectId}) : ""), {credentials: "same-origin", cache: "no-store"});
      if (!mounted.current || n !== sequence.current) return false;
      if (response.status === 401) {
        setSnapshot(null);
        setSignedOut(true);
        onSessionChange?.();
        return false;
      }
      if (!response.ok) throw new Error("云盘证据清单加载失败，请刷新重试。");
      const next: Snapshot = await response.json();
      if (next.user?.id !== actor || !Array.isArray(next.records)) throw new Error("云盘返回的账号或记录格式不完整。");
      if (!mounted.current || n !== sequence.current) return false;
      setSnapshot(next);
      setSignedOut(false);
      return true;
    } catch (error) {
      if (!mounted.current || n !== sequence.current) return false;
      setSnapshot(null);
      setSignedOut(false);
      setMessage(error instanceof Error ? error.message : "无法读取云盘记录。");
      return false;
    }
  }, [actor, onSessionChange, projectId]);

  useEffect(() => {
    mounted.current = true;
    void reload();
    const refreshOnFocus = () => { if (!running.current) void reload(); };
    window.addEventListener("focus", refreshOnFocus);
    return () => {
      mounted.current = false;
      sequence.current++;
      window.removeEventListener("focus", refreshOnFocus);
    };
  }, [reload]);

  function login() {
    const params = new URLSearchParams({cloudView: view});
    if (projectId) params.set("project", projectId);
    window.location.assign(api + "login?" + new URLSearchParams({return: "/workbench/?" + params}));
  }

  async function submit(path: string, payload: object, success: string) {
    if (!snapshot || running.current) return false;
    running.current = true;
    setBusy(true);
    setMessage("");
    let failure = "";
    try {
      const response = await fetch(api + path, {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        failure = typeof body?.error === "string" ? processingMessage(body.error) : "操作未完成（HTTP " + response.status + "）。";
      }
    } catch {
      failure = "请求中断，请核对云盘记录后再试。";
    }
    const updated = await reload();
    running.current = false;
    if (mounted.current) {
      setBusy(false);
      if (failure || updated) setMessage(failure || success);
    }
    return !failure && updated;
  }

  async function download(record: Evidence) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setMessage("");
    let outcome = "已将云盘原文交给浏览器下载。";
    try {
      await downloadCloudSource(record.projectId, record.fileId, record.name, record.etag, ()=>mounted.current);
    } catch (error) {
      outcome = error instanceof Error ? error.message : "云盘原文下载失败。";
    } finally {
      const updated = await reload();
      running.current = false;
      if (mounted.current) {
        setBusy(false);
        if (updated) setMessage(outcome);
      }
    }
  }

  const records = snapshot?.records || [];
  const selectedProject = projectId || (view === "followup" ? followupProject : "");
  const editable = projects.filter((p) => !p.archived && (p.access === "editor" || p.access === "manager") && (view !== "project-files" || !projectId || p.id === projectId));
  const visible = records.filter((record) => !selectedProject || record.projectId === selectedProject);
  const tasks = visible.flatMap((record) => record.tasks || []);
  const completed = tasks.filter((task) => task.done).length;
  const filesPage=view==="project-files";
  const currentProject=projects.find(p=>p.id===projectId);
  return <section className="pw-panel pw-file-library" aria-label="项目原件">
    <div className="pw-spread pw-file-heading">
      <h2>{filesPage?"已关联原件":view==="followup"?"原件与跟进事项":"项目原件"}</h2>
      {!signedOut&&<button type="button" className="pw-link" disabled={busy} onClick={()=>{setMessage("");void reload();}}>刷新目录</button>}
    </div>
    {signedOut&&<div className="pw-actions"><p>登录已到期，请重新登录以查看原件。</p><button type="button" className="pw-button main" disabled={busy} onClick={login}>重新登录工作台</button></div>}
    {!snapshot&&!signedOut&&!message&&<p role="status">正在核对原件读取权限…</p>}
    {(busy||message)&&<p role="status" className="pw-hint">{message||"正在处理…"}</p>}
    {filesPage&&<p className="pw-hint">此项目尚未开通工作台文件上传。可在这里下载已关联且有权查看的原件。</p>}
    {snapshot&&<div id="linked-cloud-files" aria-label="已关联的云盘文件">
      {view==="followup"&&!projectId&&<div className="pw-filters">
        <label>项目　<select value={followupProject} onChange={event=>setFollowupProject(event.target.value)}>
          <option value="">全部关联项目</option>
          {Array.from(new Set(records.map(r=>r.projectId))).map(id=><option key={id} value={id}>{projects.find(p=>p.id===id)?.name||id}</option>)}
        </select></label>
        {!clientMode&&<p className="pw-hint">待办 {tasks.length-completed} 项 · 已完成 {completed} 项</p>}
      </div>}
      <p className="pw-file-caption">{currentProject?.name || (selectedProject ? projects.find(p=>p.id===selectedProject)?.name||selectedProject : "全部可见项目")} · 已关联 {visible.length} 份原件</p>
      {!visible.length&&<p className="pw-empty">当前范围暂无可查看的原件。</p>}
      {visible.map((record) => {
        const identity = {fileId: record.fileId, projectId: record.projectId, etag: record.etag};
        const project = projects.find((item) => item.id === record.projectId);
        const canWrite = editable.some((p) => p.id === record.projectId);
        const state=record.stale?"原件已更新":record.method?"已提取":"待提取";
        const suffix=record.name.match(/\.([a-z0-9]{1,5})$/i)?.[1]?.toUpperCase() || "文件";
        return <details className="pw-file-row" key={JSON.stringify([record.projectId,record.fileId])}>
          <summary><span className="pw-file-type">{suffix}</span>
            <span className="pw-file-name"><strong>{record.name}</strong>{!selectedProject&&<small>{project?.name || record.projectId}</small>}</span>
            {!clientMode&&!filesPage&&<small className="pw-file-state">{state}</small>}</summary>
          <div className="pw-file-detail">
          <div className="pw-actions">
            <button className="pw-button" type="button" disabled={busy} onClick={()=>void download(record)}>下载原文</button>
            {!clientMode&&!filesPage&&canWrite&&<><button className="pw-button" type="button" disabled={busy} onClick={()=>void submit("analyze",{...identity,useModel:false},"原文摘录已更新。")}>摘录原文要点</button>
            {project?.managedFiles
              ? <a className="pw-link" href={"/workbench/?"+new URLSearchParams({view:"project-files",project:record.projectId,file:record.fileId,etag:record.etag})}>打开阅卷</a>
              : <button className="pw-button" type="button" disabled={busy} onClick={()=>{
                  if(window.confirm("将《"+record.name+"》的正文发送至外部服务，提取原文要点和待办？"))void submit("analyze",{...identity,useModel:true},"原文要点和待办已更新。");
                }}>提取要点与待办</button>}</>}
          </div>
          {!filesPage&&!clientMode && (record.stale
            ? <p role="status">云盘原件已更新，需重新提取后才能查看当前版本的摘录。</p>
            : <>
              {record.summary && <p>{record.summary}</p>}
              {!!record.warnings?.length && <div><h4>原文解析提示</h4><ul>{record.warnings.map((warning,index)=><li key={index}>{warning}</li>)}</ul></div>}
              {!!record.findings?.length && <><h4>证据摘录</h4><ul>{record.findings.map((note, index) => <li key={index}>{note.text}{quote(note)}</li>)}</ul></>}
              {!!record.tasks?.length && <><h4>跟进任务</h4>{record.tasks.map((note,index) => <div key={index}>
                <label><input type="checkbox" checked={note.done} disabled={busy || !canWrite} onChange={(event) =>
                  void submit("task", {...identity,index,done:event.target.checked}, "任务状态已保存。")} /> {note.text}</label>{quote(note)}
              </div>)}</>}
            </>)}
          <details className="pw-file-version"><summary>来源与版本</summary>
            <dl><dt>所属项目</dt><dd>{project?.name || record.projectId} · {record.projectId}</dd>
              {record.etag&&<><dt>原件版本</dt><dd><code>{record.etag}</code></dd></>}
              {!filesPage&&!clientMode&&record.method&&<><dt>处理方式</dt><dd>{record.method.startsWith("local")?"服务器摘录":"外部服务提取"}</dd></>}
            </dl>
          </details>
          </div>
        </details>;
      })}
    </div>}
  </section>;
}
