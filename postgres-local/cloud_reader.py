"""Runs on stdin inside the existing local integration container. No token or file body leaves it."""
import sqlite3,server,managed_space as m,managed_workflow as workflow
import hashlib,json,os,re,concurrent.futures as futures
from xml.etree import ElementTree as ET

def require(ok):
    if not ok: raise ValueError("incomplete")
db=sqlite3.connect('file:'+server.DATABASE+'?mode=ro',uri=True)
db.row_factory=sqlite3.Row
pid=m.configured_project()
def binding():
    row=db.execute("""select b.spaceId,b.rootId from sync_bindings b join biz_projects p on p.id=b.projectId
    where b.projectId=? and b.id like 'managed-%' and b.enabled=1 and p.archived=0""",(pid,)).fetchall()
    require(len(row)==1 and not m.material_intake.protected(db,pid))
    return [pid,*row[0],os.environ['WORKBENCH_MANAGED_SERVICE_USER']]
scope=binding()
require(not expected or expected==scope)
space=workflow.project_cloud(db,pid,None)
require(space.approved is None and [space.space_id,space.root_id]==scope[1:3])
# Reject partial DAV multistatus responses even if the older parser skips a malformed child.
sync=m.space_sync
read=sync._read
def strict(*args,**kw):
    raw=read(*args,**kw)
    require(b'<!' not in raw.upper())
    for row in ET.fromstring(raw).findall(sync.DAV+'response'):
        props={p.tag:p for s in row.findall(sync.DAV+'propstat') if ' 200 ' in s.findtext(sync.DAV+'status','') for p in s.findall(sync.DAV+'prop/*')}
        require(sync.DAV+'resourcetype' in props and sync.OC+'fileid' in props and sync._id(props[sync.OC+'fileid'].text))
    return raw
sync._read=strict

def listing():
    stack=[()]
    seen={space.root_id}
    out={}
    while stack:
        crumbs=stack.pop()
        entries=space._entries(crumbs)
        require(sum(x['self'] for x in entries)==1)
        for x in entries:
            if x['self']: continue
            require(x['directChild'] and x['id'] not in seen)
            if not x['dir'] and re.fullmatch(r'\.workbench-upload-[a-f0-9]{48}\.tmp',x['name']):
                # The managed uploader publishes with MOVE. Staging files are not part
                # of the catalog. A formerly visible id must not vanish as a transient.
                require(x['id'] not in known)
                seen.add(x['id'])
                continue
            require(m.valid_name(x['name']))
            seen.add(x['id'])
            require(x['dir'] or (x['etag'] and x['size'] is not None))
        folders,files=space._children(crumbs,entries)
        stack.extend(folders)
        for f in files: out[f['id']]=f
    return out

def fingerprint(f):
    old=known.get(f['id'])
    if old and old[:2]==[f['etag'],f['size']]:return old[2]
    with space._open(f,f['etag']) as r:
        digest=hashlib.sha256()
        n=0
        while chunk:=r.read(262144):
            n+=len(chunk)
            digest.update(chunk)
        require(n==f['size'])
        return digest.hexdigest()
files=listing()
with futures.ThreadPoolExecutor(4) as pool:
    hashes=dict(zip(files,pool.map(fingerprint,files.values())))
if any(i not in known or known[i][0]!=f['etag'] for i,f in files.items()) or known.keys()!=files.keys():
    require(listing()==files)
db.execute('begin')
require(scope==binding())
users={}
for row in db.execute("select id,role,status from biz_users where status='active'"):
    actor=dict(row)
    projects=m.business._projects(db,actor,pid)
    if projects and not projects[0]["archived"]:users[row['id']]=[row['role'],projects[0]['access']]
for k,f in files.items():
    pol=m._policy(db,pid,k)
    f['sha']=hashes[k]
    f['acl']=sorted(uid for uid,(role,_) in users.items() if m._visible({'id':uid,'role':role},pol))
    f['visibility']=pol['visibility'] if pol else 'internal'
print(json.dumps(dict(scope=scope,users=users,labels={r[0]:r[1] for r in db.execute("select id,name from biz_users") if r[0] in users},files=files)))
