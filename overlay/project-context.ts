type WorkspaceProject = {id:string; archived:boolean; training?:boolean};

export function resolveProject<T extends WorkspaceProject>(projects:T[], requestedId:string):T|undefined {
  if(requestedId)return projects.find(project=>project.id===requestedId);
  const official=projects.filter(project=>!project.training);
  return official.find(project=>!project.archived) ?? official[0];
}
