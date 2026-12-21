export interface Source { rev:number; sha:string }
export interface Preview extends Source {
  file:string|null; prior:string|null; allowed:boolean; reason:string;
  title:string; edition:number|null; mode:'new'|'version'|'reuse'|null; superseded:boolean
}
export interface Result { file:string; edition:number; superseded:boolean }
export function confirmation(source:Source, plan:Preview) {
  if (!plan.allowed || plan.file || plan.superseded || !plan.mode ||
      !plan.edition || plan.rev !== source.rev || plan.sha !== source.sha ||
      !/^[0-9a-f]{64}$/.test(plan.sha) ||
      (plan.mode==='new' ? plan.prior!==null : !plan.prior)) {
    throw Error('文件或授权已变化，请刷新结果后再核对。')
  }
  return {rev:source.rev,sha:source.sha,prior:plan.prior,confirm:true}
}
