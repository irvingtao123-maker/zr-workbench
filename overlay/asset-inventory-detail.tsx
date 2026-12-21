"use client";

import type {Fact} from "./asset-agent-model";
import {money} from "./asset-agent-model";

// The caller has already verified comparable basis, currency, date and numeric inputs.
export function ValuationBars({previous,current}:{previous:Fact;current:Fact}){
  const values=[previous,current];
  const scale=Math.max(...values.map(f=>(f.amount.split(".")[1]||"").length));
  const units=values.map(f=>{const [whole,fraction=""]=f.amount.split(".");return BigInt(whole+fraction.padEnd(scale,"0"));});
  const maximum=units[0]>units[1]?units[0]:units[1];
  return <figure className="aa-valuation-bars"><figcaption>同口径{current.label}（{current.currency}，从零起算）</figcaption>
    {values.map((f,i)=><div key={f.id}><time dateTime={f.date}>{f.date}</time><span aria-hidden="true"><i style={{width:(maximum?Number(units[i]*10000n/maximum)/100:0)+"%"}}/></span><b>{money(f.amount)}</b></div>)}
  </figure>;
}
