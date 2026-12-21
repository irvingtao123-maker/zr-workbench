"use client";

import {useEffect,useState} from "react";
import type {Network} from "./asset-relation-model";

export type RelationRequest=<T>(url:string,body?:object,signal?:AbortSignal)=>Promise<T>;

export function useRelationNetwork(project:string,actorId:string,request:RelationRequest){
  const [result,setResult]=useState<{project:string;actorId:string;network:Network|null;error:string}|null>(null);
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    let loading=false;
    async function load(){
      if(loading||document.visibilityState==="hidden")return;
      loading=true;
      try{
        const query=new URLSearchParams({projectId:project,expectedActorId:actorId,view:"relation-network"});
        const network=await request<Network>("investigation?"+query,undefined,controller.signal);
        if(network.actorId!==actorId)throw new Error("账号已切换，请刷新。");
        if(!controller.signal.aborted)setResult({project,actorId,network,error:""});
      }catch(error){
        if(!controller.signal.aborted)setResult({project,actorId,network:null,error:error instanceof Error?error.message:"投向关系读取失败。"});
      }finally{loading=false;}
    }
    void load();
    const timer=window.setInterval(load,20000);
    document.addEventListener("visibilitychange",load);
    return ()=>{controller.abort();window.clearInterval(timer);document.removeEventListener("visibilitychange",load);};
  },[project,actorId,request,revision]);
  const current=result?.project===project&&result.actorId===actorId?result:null;
  return {data:current?.network??null,error:current?.error||"",retry:()=>setRevision(v=>v+1)};
}
