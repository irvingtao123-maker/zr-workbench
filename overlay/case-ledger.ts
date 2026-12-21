import type {ClaimItem} from "./asset-case-model";

export const normalize=(s:string)=>s.normalize("NFKC").toLocaleLowerCase().replace(/\s+/g,"");
export function cents(value?:string){
  const m=/^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec((value??"").trim().replaceAll(",",""));
  return m?BigInt(m[1]+m[2]+(m[3]||"").padEnd(2,"0")):null;
}
export function money(v:bigint|null){
  if(v===null)return "待核";
  const a=v<0n?-v:v;
  return (v<0n?"−":"")+(a/100n).toLocaleString("zh-CN")+"."+String(a%100n).padStart(2,"0");
}
export function sum(values:(bigint|null)[]){
  let total=0n;
  for(const v of values){if(v===null)return null; total+=v;}
  return total;
}
export function delta(a:bigint|null,b:bigint|null){
  if(a===null||b===null)return "待核";
  return a===b?"一致":(a>b?"多 ":"少 ")+money(a>b?a-b:b-a)+" 元";
}
export function ledgerLines(items:ClaimItem[]){
  return items.map(item=>{
    const product=item.name.replace(/^（受让）/,"");
    const subtotal=cents(item.amount);
    const components=cents(item.componentTotal)??sum([item.principal,item.interest,item.costs].map(cents));
    return {item,product,subtotal,components,difference:subtotal===null||components===null?null:subtotal-components};
  });
}
export function groupLines(lines:ReturnType<typeof ledgerLines>,term:string,differences:boolean){
  const query=normalize(term), groups=new Map<string,typeof lines>();
  for(const row of lines){
    if(differences&&!row.difference)continue;
    if(query&&!normalize(row.item.name).includes(query)&&![String(row.item.sequence),"第"+row.item.sequence+"笔"].includes(query))continue;
    if(!groups.has(row.product))groups.set(row.product,[]);
    groups.get(row.product)!.push(row);
  }
  return [...groups];
}
export type CaseRef={caseDoc?:string;caseLine?:string;caseEtag?:string;caseEvent?:string};
export function resolveLine<T extends {sequence:number}>(items:T[],ref:CaseRef,id?:string,etag?:string){
  if(!id||!etag||ref.caseDoc!==id||ref.caseEtag!==etag)return;
  const found=items.filter(r=>String(r.sequence)===ref.caseLine);
  return found.length===1?found[0]:undefined;
}
export const matters={filing:"债权申报",feedback:"债权审查与补正",meeting:"债权人会议",objection:"债权异议",property:"处置核查",distribution:"分配与受偿",followup:"申报后跟进"};
export function matterOf(row:{milestone?:string;stepId?:string;stage?:string}):keyof typeof matters|undefined {
  if(row.milestone==="claim-filing")return "filing";
  if(row.milestone==="claim-feedback")return row.stepId==="feedback-objection"?"objection":"feedback";
  if(row.milestone==="claim-meeting")return "meeting";
  if(row.stepId==="property-sale"||row.stepId==="property-question")return "property";
  if(row.stepId==="review-distribution"||row.stepId==="review-payment")return "distribution";
  if(!row.milestone&&(row.stage==="filing"||row.stage==="followup"||row.stage==="distribution"))return row.stage;
}
