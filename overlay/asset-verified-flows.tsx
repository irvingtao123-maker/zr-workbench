"use client";

import {useEffect,useState} from "react";
import FlowView from "./asset-flow-view";

type Props={projectId:string;actorId:string};
const current=()=>typeof window==="undefined"?"":new URLSearchParams(location.search).get("verifiedScope")||"";

export default function VerifiedFlows({projectId,actorId}:Props){
  const [scope,setScope]=useState(current);
  useEffect(()=>{
    const sync=()=>setScope(current());
    window.addEventListener("popstate",sync);
    return ()=>window.removeEventListener("popstate",sync);
  },[]);
  function choose(value:string){
    const url=new URL(location.href);
    if(value)url.searchParams.set("verifiedScope",value);
    else url.searchParams.delete("verifiedScope");
    for(const key of ["flowAccount","flowEdge","flowOffset","flowObserver"])url.searchParams.delete(key);
    history.replaceState(history.state,"",url);
    setScope(value);
  }
  const bank="/workbench/?"+new URLSearchParams({view:"flow",project:projectId,caseDesk:"work",flowBook:"bank"});
  return <section className="ff-card ff-verified" aria-label="全项目资金核对">
    <header>
      <h2>银行流水与下游归属</h2>
      <div className="ff-actions"><a className="cv-link" href={bank}>核对银行凭证</a>
        <button type="button" className="cv-link" aria-expanded={!!scope} onClick={()=>choose(scope?"":"project")}>
          {scope?"收起资金核对":"查看已核流水及分摊"}
        </button>
      </div>
    </header>
    {scope&&<>
      <p>按已核交易汇总。同一笔的回单与流水只计一次，下一层划款单独列示。选择产品可登记下游归因、补证或撤回。</p>
      <FlowView book={scope==="project"?"project":"product"} productId={scope==="project"?"":scope}
        projectId={projectId} actorId={actorId} selectProduct={choose}/>
    </>}
  </section>;
}
