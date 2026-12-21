"use client";
import {useEffect,useRef,useState} from "react";
import type {FlowEdge} from "./asset-register";

const colors = ['#327563', '#6486a6', '#ac8452', '#45888e', '#7b7d9f', '#85945c', '#ad776f', '#5285ac'];
function targetColor(id:string) {
  let hash = 0;
  for (const char of id) hash = (hash * 31 + char.codePointAt(0)!) >>> 0;
  return colors[hash % colors.length];
}

export default function TraceChart({edges,selected,pick,cash}:{edges:FlowEdge[];selected:string;pick:(key:string)=>void;cash:boolean}){
  const host=useRef<HTMLDivElement>(null);
  const [failed,fail]=useState(false);
  useEffect(()=>{
    const container=host.current;
    if(!container)return;
    const nodes=new Map(edges.flatMap(e=>[e.from,e.to]).map(n=>[n.id,n]));
    const targets=new Set(edges.map(e=>e.to.id));
    const rows=Math.max(nodes.size-targets.size,targets.size);
    container.style.height=Math.max(215,rows*30+32)+"px";
    let disposed=false,cleanup:()=>void;
    void import("./asset-chart/sankey.mjs").then(({init})=>{
      if(disposed)return;
      const chart=init(container,undefined,{renderer:"svg"});
      const draw=()=>{
        if(disposed||!container.clientWidth)return;
        const width=container.clientWidth,side=Math.min(142,Math.floor(width*.295));
        chart.resize();
        chart.setOption({animation:false,textStyle:{fontFamily:"system-ui, PingFang SC, sans-serif"},
          series:[{type:"sankey",left:side,right:side,top:14,bottom:14,
            nodeWidth:9,nodeGap:rows<4?20:13,draggable:false,layoutIterations:36,
            label:{distance:6,fontSize:width<430?11:12,color:"#254139",overflow:"truncate",
              width:side-8,formatter:({data}:{data:{title:string}})=>data.title},
            lineStyle:{curveness:.52},emphasis:{focus:"adjacency",lineStyle:{opacity:.8}},
            data:[...nodes.values()].map(n=>({id:n.id,name:n.id,title:n.label,depth:n.depth,itemStyle:{color:n.depth?targetColor(n.id):"#316a5d"},label:{position:n.depth?"right":"left"}})),
            links:edges.map(e=>({source:e.from.id,target:e.to.id,value:Number(e.amount),id:e.id,
              lineStyle:{color:targetColor(e.to.id),opacity:e.id===selected?.88:.34}}))
          }]},true);
      };
      const observer=new ResizeObserver(draw);
      cleanup=()=>{observer.disconnect();chart.dispose();};
      draw();observer.observe(container);
      chart.on("click",hit=>{
        const id=hit.data?.id;
        const path=edges.find(e=>hit.dataType==="edge"?e.id===id:e.from.id===id||e.to.id===id);
        if(path)pick(path.id);
      });
    }).catch(()=>{if(!disposed)fail(true);});
    return ()=>{disposed=true;cleanup?.();};
  },[edges,selected,pick]);
  return failed?<p role="status">桑基图暂未载入，可从下方明细查看每条记录。</p>:
    <div ref={host} data-tr-chart="" role="img" aria-label={(cash?"已核划款桑基图":"合同投向桑基图")+"，可在图后明细中逐条查看。"}/>;
}
