"use client";

import {useEffect,useMemo,useRef,useState} from "react";
import {ChevronLeft,ChevronRight} from "lucide-react";
import {money,previousValuation,states} from "./asset-agent-model";
import type {Fact,Product,Source} from "./asset-agent-model";
import {ValuationBars} from "./asset-inventory-detail";
import {competingValues,valuationAssets,valuationDate} from "./asset-valuation-model";
import type {ValuedAsset} from "./asset-valuation-model";
import "./asset-inventory-detail.css";
import "./asset-valuation-view.css";

type Props={records:Fact[];products:Product[];selected?:Fact;select:(id:string)=>void;clearSelection?:()=>void;focusId?:string;focusAsset?:(factId:string)=>void;href:(source:Source,factId:string)=>string};
type CompareProps=Pick<Props,"href">&{current:Fact;previous:Fact;change:string};

function PeriodComparison({current,previous,change,href}:CompareProps){
  const [agreed,setAgreed]=useState(false);
  return <section className="aa-period-compare av-comparison" aria-label="两期估值对照">
    <h4>两期{current.label}对照</h4>
    <div className="aa-period-pair">{[previous,current].map(f=><div key={f.id}><time dateTime={f.date}>{f.date}</time><strong>{money(f.amount)} {f.currency}</strong>
      <a href={href(f.sources[0],f.id)}>{f.sources[0].name} · {f.sources[0].location||"查看原件"}</a></div>)}</div>
    <label><input type="checkbox" checked={agreed} onChange={e=>setAgreed(e.target.checked)}/> 已核对两期原件，标的范围及计价口径一致</label>
    {agreed&&<><ValuationBars current={current} previous={previous}/><p role="status">本期较上期{change}</p></>}
  </section>;
}

function Observation({fact,active,select}:{fact:Fact;active:boolean;select:Props["select"]}){
  const amount=fact.amount?money(fact.amount):"金额待补";
  return <button className="av-value" type="button" data-state={fact.status} aria-pressed={active}
    aria-label={[fact.label,fact.date||"日期待核",amount,fact.currency,states[fact.status]||"待核","查依据"].filter(Boolean).join(" ")}
    onClick={()=>select(fact.id)}><strong>{amount}</strong><small>{states[fact.status]||"待核"}</small></button>;
}

function PriceSheet({asset,selected,select,href}:{asset:ValuedAsset}&Pick<Props,"selected"|"select"|"href">){
  const host=useRef<HTMLDivElement>(null),[capacity,setCapacity]=useState(3),[endDate,setEndDate]=useState<string|null>(null);
  useEffect(()=>{
    const node=host.current;if(!node)return;
    const measure=()=>{const width=node.clientWidth;setCapacity(Math.max(1,Math.min(5,Math.floor((width-(width<500?94:130))/128))));};
    measure();const observer=new ResizeObserver(measure);observer.observe(node);return()=>observer.disconnect();
  },[]);
  const dates=asset.dates;
  const lastIndex=dates.length-1;
  const selectionDate=selected?valuationDate(selected):null;
  const anchor=endDate===null?null:dates.indexOf(endDate);
  // Links to an earlier observation open the period containing that observation.
  const chosenEnd=anchor!==null&&anchor>=0?anchor:
    selectionDate!==null&&dates.indexOf(selectionDate)<dates.length-capacity?dates.indexOf(selectionDate):lastIndex;
  const end=Math.min(lastIndex,Math.max(capacity-1,chosenEnd)),start=Math.max(0,end-capacity+1);
  const visibleDates=dates.slice(start,end+1);
  const comparison=selected&&valuationDate(selected)?previousValuation(selected,asset.records.filter(f=>valuationDate(f))):null;
  function inspect(id:string){setEndDate(null);select(id);}
  return <div className="av-sheet" ref={host}>
    <header className="av-sheet-head"><div><h3>{asset.name}</h3><p>{asset.owner}</p></div>
      <span>{asset.records.length} 条记录 · {asset.files} 份原件</span></header>
    {dates.length>capacity&&<nav className="av-periods" aria-label="估值日期翻页">
      <button type="button" disabled={start===0} onClick={()=>setEndDate(dates[Math.max(capacity-1,start-1)])}><ChevronLeft size={14}/>较早日期</button>
      <span>{start+1}–{end+1} / {dates.length}</span>
      <button type="button" disabled={end===lastIndex} onClick={()=>setEndDate(dates[Math.min(lastIndex,end+capacity)])}>较近日期<ChevronRight size={14}/></button>
    </nav>}
    <div className="av-matrix-wrap"><table className="av-matrix" aria-label={asset.name+"的价格口径与日期"}>
      <thead><tr><th scope="col">价格口径</th>{visibleDates.map(d=><th key={d||"undated"} scope="col">{d?<time dateTime={d}>{d}</time>:"日期待核"}</th>)}</tr></thead>
      <tbody>{asset.series.map(lane=><tr key={lane.key}>
        <th scope="row"><strong>{lane.basis}</strong><small>{lane.currency||"币种待核"}</small></th>
        {visibleDates.map(day=>{
          const rows=lane.periods.get(day)||[];
          return <td key={day||"undated"}>{rows.length?<>{rows.map(f=><Observation key={f.id} fact={f} active={selected?.id===f.id} select={inspect}/>)}
            {competingValues(rows)&&<small className="av-conflict">同日多值</small>}</>:<span className="av-none" aria-label="该日没有记录">—</span>}</td>;
        })}
      </tr>)}</tbody>
    </table></div>
    {selected&&comparison&&<PeriodComparison key={JSON.stringify([selected.id,selected.amount,selected.sources,comparison.previous.id,comparison.previous.amount,comparison.previous.sources])}
      current={selected} previous={comparison.previous} change={comparison.change} href={href}/>}
  </div>;
}

export default function AssetValuationView({records,products,selected,select,clearSelection,focusId,focusAsset,href}:Props){
  const assets=useMemo(()=>valuationAssets(records,products),[records,products]);
  const [picked,setPicked]=useState("");
  const current=assets.find(a=>selected&&a.records.some(f=>f.id===selected.id))||
    assets.find(a=>focusId&&a.records.some(f=>f.id===focusId))||assets.find(a=>!focusAsset&&a.key===picked)||assets[0];
  if(!current)return <p className="aa-empty">当前范围暂无估值记录。</p>;
  return <section className="av-workspace" aria-label="估值记录">
    <nav className="av-index" aria-label="估值标的"><h3>标的 <small>{assets.length}</small></h3>
      <div>{assets.map(a=><button type="button" key={a.key} aria-pressed={a.key===current.key}
        onClick={()=>{if(a.key===current.key)return;if(focusAsset)focusAsset(a.records[0].id);else{setPicked(a.key);clearSelection?.();}}}>
        <strong>{a.name}</strong><span>{a.records.length} 条记录 · {a.lastDate||"日期待核"}</span></button>)}</div>
    </nav>
    <PriceSheet key={current.key} asset={current} selected={selected} select={select} href={href}/>
  </section>;
}
