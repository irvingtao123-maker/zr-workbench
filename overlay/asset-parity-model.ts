// Only named instruments in an investment-scope clause are used for the coverage graph.
// A match is a citation to a permitted category, never a holding or an allocation amount.
const categories: [string,string,RegExp][] = [
  ['deposit', '存款与存单', /银行存款|定期存款|活期存款|大额可转让存单|大额存单/u],
  ['trust', '信托产品与受益权', /信托计划份额|其他信托计划|信托产品|信托受益权|信托计划受益权/u],
  ['asset-plan', '资产管理计划', /资产管理计划(?:收益权|份额)?|资管计划(?:收益权|份额)?/u],
  ['fund', '投资基金', /契约型基金(?:份额)?|货币市场基金|债券型?基金|证券投资基金|股权投资基金/u],
  ['bond', '债券与票据', /(?:场外债券|国债|中央银行票据|公司债券|企业债券|金融债券|金融债(?!券)|短期融资券|中期票据|(?:银行间市场|交易所)债券|债券)(?!型?(?:基金|证券投资基金)|逆回购|收益权|型(?:资产管理|资管)计划)/u],
  ['repo', '债券逆回购', /债券逆回购/u],
  ['bank-wealth', '银行理财产品', /(?:固定收益类)?银行理财产品/u],
  ['income-right', '收益权与附回购权益', /附(?:加)?回购的(?:债权或债权收益权|股权收益权|债权收益权|股权|债权)|债权收益权|股权收益权|份额收益权|(?:^|(?<=[、，：:）]))收益权(?=[、，；。]|$)/u],
  ['equity', '股权投资', /股权投资(?!基金|收益权|计划)|(?:^|(?<=[、，：:）]))股权(?=[、，；。]|$)/u],
  ['credit', '债权投资', /债权投资(?!基金|收益权|计划)|(?:^|(?<=[、，：:）]))债权(?=[、，；。]|$)/u],
  ['loan', '贷款', /(?:融资贷款|发放贷款|贷款)(?!收益权|资产支持证券)/u],
  ['partnership', '合伙企业份额', /有限合伙(?:企业)?份额/u],
  ['protection', '保障基金', /(?:信托业)?保障基金/u],
  ['pool', '资金池', /资金池/u],
];

const scopeLead = /投资范围(?:包括|为|是|如下)?\s*[：:]?|(?:信托资金|信托计划)(?:依法|主要|可)?(?:投资于|用于|运用于)|(?:可|允许)投资于/u;
const restricted = /不(?:得|能|可|应|允许|包括|投|涉及|纳入|作为|直接|间接|高于|超过|低于)|未(?:经|获|明确|约定|确定|涉及|纳入)|禁(?:止|投)|无权|除[^；。]{0,60}外|排除|仅在|以[^；。]{0,30}为前提|经[^；。]{0,35}(?:批准|同意|许可)|(?:须|需)[^；。]{0,30}(?:批准|同意|核准)|限制|上限/u;

export function contractScopes(quote:string) {
  if (typeof quote !== 'string' || !quote.trim()) return [];
  const found = new Map<string,{id:string;label:string;term:string}>();
  const withheld = new Set<string>();
  for (const sentence of quote.split(/[。！？\n]/u)) {
    const lead = scopeLead.exec(sentence);
    const fragments = sentence.split(/[；;]|[，,](?=(?:但|并|且)?(?:禁止|不得|不包括|未经|仅在|须经|除外))/u);
    let inScope = false;
    let restrictedList = false;
    for (let fragment of fragments) {
      const opening = scopeLead.exec(fragment);
      // Truncated text can end halfway through a compound such as 债券基金.
      if (/(?:…|\.{3})/.test(fragment)) fragment = fragment.replace(/[^、，,（(；;。]*(?:…|\.{3})[\s\S]*$/u, '');
      const hasLimit = restricted.test(fragment);
      if (opening) inScope = true;
      if (hasLimit || opening) restrictedList = hasLimit;
      const isRestricted = restrictedList;
      if (!isRestricted && (!lead || !inScope)) continue;
      const instruments = opening && !isRestricted ? fragment.slice(opening.index + opening[0].length) : fragment;
      for (const [id, label, pattern] of categories) {
        const match = pattern.exec(instruments);
        if (!match) continue;
        if (isRestricted) withheld.add(id);
        else if (!found.has(id)) found.set(id, {id, label, term: match[0]});
      }
    }
  }
  return [...found.values()].filter(scope => !withheld.has(scope.id));
}

import type {CaseProduct, CaseDocument, CaseClause} from "./asset-case-model";
import type {FlowEdge} from "./asset-register";

export const transferKinds = {
  subscription:"认购付款", investment:"对外投资划款", return:"回款", other:"其他划款"
};
export const materialKinds = {
  disclosure:"财产披露清单", title:"权属与权利负担", plan:"处置方案", auction:"挂牌或拍卖公告",
  deal:"成交文件", receipt:"处置款收款凭证", appraisal:"评估报告", comparable:"可比交易资料"
};
export type Source = Pick<CaseDocument,"id"|"etag"|"filename"|"sourcePath"> & {receipt:boolean};
type Link = {id:string;fileId:string;etag:string;ref:string;by:string;created:string};
export type Transfer = Link & {type:"transfer";kind:keyof typeof transferKinds;date:string;amount:string;
  payer:string;payee:string;serial:string;product:string;productId?:string;statement?:string;statementEtag?:string};
export type Material = Link & {type:"material";kind:keyof typeof materialKinds;asset:string;name:string};
export type Snapshot = {project:string;actorId:string;canEdit:boolean;files:Source[];links:(Transfer|Material)[];
  progress?:{stage:string;phase:string;meeting:string;meetingTitle?:string}};

function edge(id:string, from:string, to:string, amount:bigint):FlowEdge{
  return {id,from:{id:"pay:"+from,label:from,depth:0},to:{id:"recv:"+to,label:to,depth:1},amount,movements:[]};
}

export function clauseSources(product:CaseProduct,files:Map<string,CaseDocument>){
  const seen=new Set<string>();
  return (product.clauses??(product.clause?[product.clause]:[])).flatMap(clause=>{
    const doc=files.get(clause.doc);
    if(!doc||!clause.quote?.trim())return [];
    const key=JSON.stringify([doc.id,clause.location||clause.page,clause.quote]);
    if(seen.has(key))return [];
    seen.add(key);
    return [{doc,clause}];
  });
}

export function coverage(products:CaseProduct[],docs:CaseDocument[],chosen:string){
  const files=new Map(docs.map(d=>[d.id,d]));
  return products.flatMap((p,index)=>{
    if(p.ambiguous||p.status==="rejected"||(chosen&&chosen!==p.name))return [];
    // Count one permitted scope per product, but retain every visible citation.
    type Proof={doc:CaseDocument;clause:CaseClause;term:string};
    const byCategory=new Map<string,{edge:FlowEdge;sources:Proof[];index:number}>();
    const id=p.agentProductId||p.name;
    for(const {doc,clause} of clauseSources(p,files)){
      for(const scope of contractScopes(clause.quote)){
        const path=byCategory.get(scope.id)??{edge:{
          ...edge(JSON.stringify([id,scope.id]),p.name,scope.label,1n),
          from:{id:"p:"+id,label:p.name,depth:0},to:{id:"s-"+scope.id,label:scope.label,depth:1}
        },index,sources:[] as Proof[]};
        path.sources.push({doc,clause,term:scope.term});
        byCategory.set(scope.id,path);
      }
    }
    return [...byCategory.values()];
  });
}

export function payments(rows:Transfer[],product:string,kind:string){
  const grouped=new Map<string,{edge:FlowEdge;rows:Transfer[]}>();
  for(const row of rows){
    if((product&&row.product!==product)||row.kind!==kind)continue;
    const id=JSON.stringify([row.payer,row.payee]);
    const group=grouped.get(id)||{edge:edge(id,row.payer,row.payee,0n),rows:[] as Transfer[]};
    const [whole,fraction=""]=row.amount.split(".");
    group.edge.amount+=BigInt(whole+fraction.padEnd(2,"0"));
    group.rows.push(row);
    grouped.set(id,group);
  }
  return [...grouped.values()];
}

export function properties(rows:(Material|Transfer)[]){
  const assets=new Map<string,{id:string;name:string;materials:Material[]}>();
  for(const r of rows){
    if(r.type!=="material")continue;
    const asset=assets.get(r.asset)||{id:r.asset,name:r.name,materials:[] as Material[]};
    asset.materials.push(r);
    assets.set(r.asset,asset);
  }
  return [...assets.values()].sort((a,b)=>a.name.localeCompare(b.name,"zh-CN"));
}

export const propertyGuides:Record<"asset"|"valuation",{steps:[string,string][];materials:[string,string,Material["kind"][]][]}> = {
  asset: {
    steps: [
      ['核对财产披露','按清单确认标的名称、权属和披露来源。'],
      ['查阅处置方案','核对处置方式、标的范围和价格依据。'],
      ['跟踪处置轮次','采用拍卖时，逐轮记录公告、起拍价和结果。流拍后跟进下一轮安排。'],
      ['核实成交与收款','分别核对成交文件和管理人收款凭据。债权人受偿另看分配方案及到账凭证。']
    ],
    materials: [
      ['财产报告与标的清单','核对披露主体，区分公司固有财产、信托项下财产及归属待核的标的。',['disclosure']],
      ['权属与负担材料','核对所有权、抵押和查封等情况。',['title']],
      ['处置方案与各轮公告','查处置方式、轮次及安排。',['plan','auction']],
      ['成交文件与收款凭据','成交与收款分别取证。',['deal','receipt']]
    ]
  },
  valuation: {
    steps: [
      ['确定估值对象','区分整项资产、部分权益或一笔债权。'],
      ['统一比较口径','比较价格前，核对基准日、币种、计价单位和权利负担。'],
      ['核查价格差异','并列评估价、挂牌或起拍价、可比成交价，记录差异原因及待补依据。']
    ],
    materials: [
      ['标的范围与权属资料','确认权益比例、面积或债权范围。',['disclosure','title']],
      ['评估报告及附件','提取基准日、方法、假设和评估值。',['appraisal']],
      ['可比交易或拍卖记录','核对日期、标的条件及实际成交口径。',['comparable']],
      ['本标的各轮价格文件','区分起拍价、成交价，保留对应公告与轮次。',['auction','deal']]
    ]
  }
};

export function nextStep(rows:Material[],sale:boolean){
  const has=(kind:keyof typeof materialKinds)=>rows.some(m=>m.kind===kind);
  if(!sale){
    if(!rows.length)return ["待明确估值标的","先取得标的清单及权属资料"];
    if(has("appraisal"))return ["已关联评估报告","核对基准日、评估假设及可比条件"];
    return [has("comparable")?"已关联可比资料":"待补估值依据","补取评估报告与同类成交依据"];
  }
  if(has("receipt"))return ["已关联收款凭据","核对收款账户、到账日期及对应标的"];
  if(has("deal"))return ["已关联成交文件","核对成交条件及管理人收款凭据"];
  if(has("auction"))return ["已关联拍卖公告","核对本轮起拍价、拍卖日期及结果"];
  if(has("plan"))return ["已关联处置方案","核对处置方式及适用的标的范围"];
  if(has("disclosure"))return ["已关联财产披露","核对标的权属及后续处置方案"];
  return ["待取得财产披露","向经办团队核对最新财产披露"];
}
