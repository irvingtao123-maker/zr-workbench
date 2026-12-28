"""One current object in the managed project. Never trust a client-provided path, URL or ETag."""
from hashlib import sha256
import subprocess
from hub_sync import CONTAINER,ROOT

LIMIT=50*1024*1024
class Unavailable(Exception):pass
def read(row,subject=None,probe=False,write=False,*,archive=False):
    if not 0<row['bytes']<=LIMIT:raise Unavailable()
    # The verified server-side manifest is data, not executable input.
    expected={k:row[k] for k in ('scope','fid','path','etag','bytes','sha')}
    expected.update(subject=subject,probe=probe,write=write,archive=archive)
    prelude=(ROOT/'cloud_reader.py').read_text().split('def listing():')[0]
    code='plan='+repr(expected)+'\nexpected=plan["scope"]\n'+prelude+r"""
import sys
parts=plan['path'].split('/')
require(len(parts)<=64 and all(m.valid_name(p) for p in parts))
crumbs=()
for name in parts[:-1]:
    dirs,_=space._children(crumbs,space._entries(crumbs))
    crumbs,=[d for d in dirs if d[-1][1]==name]
_,files=space._children(crumbs,space._entries(crumbs))
item,=[f for f in files if f['id']==plan['fid']]
require(item.get('path',item['name'])==plan['path'] and item['etag']==plan['etag'] and item['size']==plan['bytes'])
def verify():
    require(scope==binding())
    pol=m._policy(db,pid,item['id'])
    if plan['archive']:
        require(plan['subject'] and plan['write'] and (not pol or pol['visibility']=='internal'))
    manager=False
    for u in db.execute("select id,role,status from biz_users where status='active' and role in ('admin','lawyer')"):
        if not plan['archive'] and plan['subject'] is not None and u['id']!=plan['subject']:continue
        if u['id']==scope[3]:continue
        user=dict(u)
        projects=m.business._projects(db,user,pid)
        if plan['archive'] and projects:
            require(not projects[0]['archived'] and m._visible(user,pol))
            if u['id']==plan['subject']:
                manager=(u['role'],projects[0]['access']) in (('admin','manager'),('lawyer','editor'))
            continue
        if projects and not projects[0]['archived'] and m._visible(user,pol):
            if projects[0]['access'] in ('manager','editor'):return
            if plan['subject'] is not None and not plan['write'] and projects[0]['access']=='viewer':return
    require(plan['archive'] and manager)
verify()
if not plan['probe']:
    with space._open(item,plan['etag']) as resp:
        data=resp.read(plan['bytes']+1)
    require(len(data)==plan['bytes'] and hashlib.sha256(data).hexdigest()==plan['sha'])
    verify()
    sys.stdout.buffer.write(data)
else:
    sys.stdout.buffer.write(b'verified')
"""
    result=subprocess.run(['/usr/local/bin/docker','exec','-i',CONTAINER,'python','-'],input=code.encode(),capture_output=True,timeout=10 if archive and probe else 110)
    data=result.stdout
    if result.returncode:raise Unavailable()
    if probe:
        if data!=b'verified':raise Unavailable()
        return
    if len(data)!=expected['bytes'] or sha256(data).hexdigest()!=expected['sha']:raise Unavailable()
    return data
