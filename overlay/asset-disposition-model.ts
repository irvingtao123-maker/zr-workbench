import type {DeskSnapshot,Fact,Product,Source} from "./asset-agent-model";

type Task=NonNullable<DeskSnapshot["linkedTasks"]>[string];
export type Docket={
  id:string;name:string;owner:string;identified:boolean;rows:Fact[];
  days:{day:string;events:Fact[]}[];documents:number;openTasks:Task[];
};

export function dispositionSources(fact:Fact){
  const sources=new Map<string,Source>();
  for(const source of fact.sources){
    const key=JSON.stringify([source.fileId,source.etag,source.location,source.quote]);
    if(source.fileId&&source.etag&&!sources.has(key))sources.set(key,source);
  }
  return [...sources.values()];
}

const unspecified=/^(?:标的|资产|处置标的)?(?:待核(?:实)?|待确认|待明确|未明确|未注明|未载明|未知|不详)$/;

export function dispositionDockets(facts:Fact[],products:Product[],tasks:DeskSnapshot["linkedTasks"]={}){
  const catalog=new Map(products.map(p=>[p.id,p]));
  const groups=new Map<string,Docket>();
  const seen=new Set<string>();
  for(const fact of facts){
    if(fact.kind!=="disposal"||fact.status==="rejected"||seen.has(fact.id))continue;
    seen.add(fact.id);
    const name=(fact.subject||fact.target||"").trim();
    const identified=Boolean(name)&&!unspecified.test(name);
    const product=catalog.get(fact.productId);
    const own=fact.ownership==="公司固有";
    const owner=own?"公司固有":product?.name?(product.name+(fact.attributionBlocked||product.ambiguous?" · 归属待核":"")):fact.ownership||"归属待核";
    // Equal names alone cannot join cases across owners or unresolved product identities.
    const needsFile=fact.attributionBlocked||product?.ambiguous||(!own&&!product);
    const identity=identified?["asset",fact.productId,own?"company":"",name,needsFile?(fact.sources[0]?.fileId||fact.id):""]:["unassigned",fact.id];
    const id=JSON.stringify(identity);
    const group=groups.get(id)||{id,name:identified?name:"标的待核",identified,owner,rows:[],days:[],documents:0,openTasks:[]};
    group.rows.push(fact);
    groups.set(id,group);
  }
  for(const group of groups.values()){
    group.rows.sort((a,b)=>b.date.localeCompare(a.date)||a.label.localeCompare(b.label,"zh-CN")||a.id.localeCompare(b.id));
    const days=new Map<string,Fact[]>(), files=new Set<string>(), next=new Map<string,Task>();
    for(const f of group.rows){
      const sameDay=days.get(f.date)||[];
      sameDay.push(f);days.set(f.date,sameDay);
      for(const s of dispositionSources(f))files.add(s.fileId);
      const task=tasks[f.id];
      if(task&&task.state!=="done")next.set(task.task,task);
    }
    group.days=[...days].map(([day,events])=>({day,events}));
    group.documents=files.size;
    group.openTasks=[...next.values()].sort((a,b)=>Number(!a.dueDate)-Number(!b.dueDate)||a.dueDate.localeCompare(b.dueDate)||a.task.localeCompare(b.task));
  }
  return [...groups.values()].sort((a,b)=>Number(b.identified)-Number(a.identified)||b.rows[0].date.localeCompare(a.rows[0].date)||a.name.localeCompare(b.name,"zh-CN")||a.id.localeCompare(b.id));
}
