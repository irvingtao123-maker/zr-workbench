"""Create only. Verify the final object by its stable ID, ETag and full body."""
import io,hashlib,json,sys,re

def publish(space,plan,data,check):
    path=plan['path']
    parts=path.split('/')
    if (not 0<plan['bytes']<=10*1024**3 or (isinstance(data,bytes) and (len(data)!=plan['bytes'] or hashlib.sha256(data).hexdigest()!=plan['sha']))
            or len(parts)>64 or len(path.encode())>2048 or any(
            not p or p!=p.strip() or not p.isprintable() or len(p.encode())>255 or p.startswith(('.','~$'))
            or ':' in p or chr(92) in p or re.search('%[0-9a-fA-F]{2}',p) for p in parts)):
        raise ValueError('invalid delivery')
    crumbs=()
    parent='root'
    conflict=dict(state='同名冲突')
    for name in parts[:-1]:
        check(crumbs,None)
        folders,files=space._children(crumbs,space._entries(crumbs))
        if any(f['name']==name for f in files):return conflict
        found=[d for d in folders if d[-1][1]==name]
        if found:crumbs,=found
        else:
            folder=space.mkdir(parent,name,exist_ok=True)
            crumbs+=((folder['id'],name),)
        space._remember(crumbs)
        parent=crumbs[-1][0]
    check(crumbs,None)
    name=parts[-1]
    if 'trash' in plan:return relocate(space,plan,check,crumbs,name)
    folders,files=space._children(crumbs,space._entries(crumbs))
    if any(d[-1][1]==name for d in folders):return conflict
    found=[f for f in files if f['name']==name]
    if found:meta,=found
    else:
        check(crumbs,None)
        meta=space.upload(name,io.BytesIO(data) if isinstance(data,bytes) else data,plan['bytes'],parent)
    check(crumbs,meta['id'])
    if meta.get('path',meta['name'])!=path or meta['size']!=plan['bytes']:return conflict
    if not matches(space,meta,plan):return conflict
    check(crumbs,meta['id'])
    return dict(state='已同步',fid=meta['id'],etag=meta['etag'])

def managed_check(crumbs,fid):
    require(scope==binding() and scope==plan['scope'])
    private=m.folders.policies(db,pid)
    require(not any(k in private for k,_ in crumbs))
    if fid:
        pol=m._policy(db,pid,fid)
        require(not pol or pol['visibility']=='internal')
    if plan['subject'] is not None:
        u=db.execute("select id,role,status from biz_users where id=? and status='active' and role in ('admin','lawyer')",(plan['subject'],)).fetchone()
        require(u and u['id']!=scope[3])
        projects=m.business._projects(db,dict(u),pid)
        require(projects and not projects[0]['archived'])
        access=(u['role'],projects[0]['access'])
        require(access==('admin','manager') or access==('lawyer','editor'))



def matches(space,meta,plan):
    h=hashlib.sha256()
    with space._open(meta,meta['etag']) as r:
        while chunk:=r.read(1024**2):h.update(chunk)
    return meta['size']==plan['bytes'] and h.hexdigest()==plan['sha']

def relocate(space,plan,check,crumbs,name):
    fid=plan['fid']
    folder='工作台回收站'
    dest=((space.mkdir('root',folder,exist_ok=True)['id'],folder),)
    space._remember(dest)
    entry=hashlib.sha256(fid.encode()).hexdigest()+'.bin'
    if not plan['trash']:crumbs,name,dest,entry=dest,entry,crumbs,name
    def locate(c,n):
        check(c,fid)
        folders,files=space._children(c,space._entries(c))
        if any(d[-1][1]==n for d in folders):raise ValueError('occupied')
        found=[f for f in files if f['name']==n]
        if not found:return
        meta,=found
        if meta['id']!=fid or not matches(space,meta,plan):raise ValueError('changed')
        return meta
    target=locate(dest,entry)
    if not target:
        meta=locate(crumbs,name)
        if not meta:raise ValueError('missing')
        check(crumbs,fid)
        check(dest,None)
        headers={'Destination':'https://localhost:19200'+space._path(entry,dest),'Overwrite':'F','If-Match':meta['etag']}
        with space._cloud.response('MOVE',space._path(name,crumbs),headers=headers,accepted=(201,)):pass
        target=locate(dest,entry)
    if not target:raise ValueError('unconfirmed')
    return dict(fid=fid,state='已回收' if plan['trash'] else '已恢复')

if __name__=='__main__':
    receipt=publish(space,plan,sys.stdin.buffer,managed_check)
    while sys.stdin.buffer.read(1024**2):pass
    print(json.dumps(receipt))
