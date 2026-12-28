"""One local managed root. Keep cloud metadata separate from the original evidence register."""
from pathlib import Path
import json,subprocess,sys,time,collections
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
BASE=Path.home()/'Library/Application Support/ZRLocalPG'
ROOT=Path(__file__).resolve().parent
CONTAINER='zhongrong-opencloud-pilot-integration-1'
try:
    from deployment import PROJECT
except ModuleNotFoundError as e:
    if e.name!='deployment':raise
    from local_project_id import PROJECT
def fetch(scope,known):
    script='expected='+repr(scope)+'\nknown='+repr(known)+'\n'+(ROOT/'cloud_reader.py').read_text()
    r=subprocess.run(['/usr/local/bin/docker','exec','-i',CONTAINER,'python','-'],input=script,text=True,
        capture_output=True,check=True,timeout=420)
    return json.loads(r.stdout)

def apply(c,p,d):
    # Caller owns a project advisory lock. All changes and audit entries commit together.
    b=c.execute('select * from hub.binding where project_id=%s for update',(p,)).fetchone()
    if not b or b['scope']!=d['scope']:raise ValueError('binding')
    members=d['users']
    old={r['fid']:r for r in c.execute('select * from hub.file where project_id=%s',(p,))}
    paths=collections.defaultdict(list)
    for r in c.execute('select v.id,l.path,v.sha256 from zr.version v join zr.location l on v.id=l.file where v.project_id=%s and v.legacy_id is not null',(p,)):
        paths[r['sha256']].append((r['path'],r['id']))
    delivered={(r['fid'],r['path'],r['sha256']):r['file'] for r in c.execute(
        "select d.file,d.fid,d.path,v.sha256 from desk.delivery d join zr.version v on v.id=d.file "
        "where d.project_id=%s and d.state='已同步'",(p,))}
    import hashlib
    for fid,path,h in delivered:
        f=d['files'].get(fid)
        if f and f['sha']==h and f.get('path')=='工作台回收站/'+hashlib.sha256(fid.encode()).hexdigest()+'.bin' and c.execute(
            "select 1 from desk.removal where project_id=%s and path=%s",(p,path)).fetchone():
            del d['files'][fid]
    stats=collections.Counter(total=len(d['files']),members=len(members),linked=0,hashed=0)
    changes=[]
    access=b['members']!=members
    for k in sorted(old.keys()|d['files'].keys()):
        prev=old.get(k)
        f=d['files'].get(k)
        reasons=[]
        if f is None:
            if prev['state']=='已移出':continue
            state='待确认缺失' if prev['state']=='正常' else '已移出'
            row=dict(prev,state=state,acl=[],local_id=None)
            reasons=[state]
            access=True
        else:
            path=f.get('path',f['name'])
            if k!=f['id'] or not f['etag'] or not set(f['acl'])<=members.keys():raise ValueError('invalid manifest')
            ids=[i for a,i in paths[f['sha']] if path==a]
            local=ids[0] if len(ids)==1 else delivered.get((k,path,f['sha'])) if f['visibility']=='internal' else None
            stats['linked']+=int(local is not None)
            changed=not prev or (prev['etag'],prev['bytes'])!=(f['etag'],f['size']) or prev['state']!='正常'
            stats['hashed']+=int(changed)
            if not prev:reasons.append('新增')
            else:
                if prev['state']!='正常':reasons.append('恢复')
                if prev['path']!=path:reasons.append('移动或改名')
                if prev['sha']!=f['sha'] or prev['etag']!=f['etag']:reasons.append('换版')
                if prev['local_id']!=local:reasons.append('原卷关联变化')
                if prev['acl']!=f['acl'] or prev['visibility']!=f['visibility']:
                    reasons.append('权限变化')
            if not prev or '权限变化' in reasons:access=True
            row=dict(project_id=p,fid=k,path=path,etag=f['etag'],bytes=f['size'],sha=f['sha'],
                     rev=1 if not prev else prev['rev']+int('换版' in reasons),acl=f['acl'],
                     visibility=f['visibility'],state='正常',local_id=local)
        if reasons:
            stats.update(reasons)
            changes.append((row,'、'.join(reasons)))
    stats['unmatched']=stats['total']-stats['linked']
    stats['changed']=len(changes)
    stats['epoch']=b['epoch']+int(access)
    stats['membershipChanged']=b['members']!=members
    scan=c.execute("insert into hub.scan(project_id,outcome,stats) values(%s,'完成',%s) returning id",(p,Jsonb(dict(stats)))).fetchone()['id']
    for r,reason in changes:
        c.execute("""insert into hub.file values(%(project_id)s,%(fid)s,%(path)s,%(etag)s,%(bytes)s,%(sha)s,%(rev)s,%(acl)s,%(visibility)s,%(state)s,%(local_id)s)
        on conflict(project_id,fid) do update set path=excluded.path,etag=excluded.etag,bytes=excluded.bytes,
        sha=excluded.sha,rev=excluded.rev,acl=excluded.acl,visibility=excluded.visibility,state=excluded.state,local_id=excluded.local_id""",r)
        c.execute('insert into hub.event values(%s,%s,%s,%s,%s)',(p,r['fid'],scan,reason,Jsonb(json.loads(json.dumps(r,default=str)))))
    c.execute('update hub.binding set members=%s,epoch=%s,healthy=true,checked=clock_timestamp() where project_id=%s',
              (Jsonb(members),stats['epoch'],p))
    # A revoked project member must be rebound manually if later readmitted.
    allowed=[uid for uid,val in members.items() if val[0] in ('admin','lawyer') or val==['case_reader','viewer']]
    c.execute('delete from hub.principal where project_id=%s and not (subject=any(%s::text[]))',(p,allowed))
    if d.get('labels') and (ROOT/'team_labels.sql').is_file():
        c.execute('select hub.seed_labels(%s)',(Jsonb(d['labels']),))
    return dict(stats)

def cycle(c,p,reader=fetch):
    b=c.execute('select scope from hub.binding where project_id=%s',(p,)).fetchone()
    if not b:raise ValueError('unbound')
    try:
        known={r['fid']:[r['etag'],r['bytes'],r['sha']] for r in c.execute("select * from hub.file where project_id=%s and state='正常'",(p,))}
        d=reader(b['scope'],known)
        with c.transaction():return apply(c,p,d)
    except Exception as error:
        with c.transaction():
            c.execute('update hub.binding set healthy=false,epoch=epoch+1 where project_id=%s',(p,))
            c.execute("insert into hub.scan(project_id,outcome,stats) values(%s,'暂停',%s)",(p,Jsonb({'error':type(error).__name__})))
        raise

def main(mode):
    with psycopg.connect(user=None if mode=="init" else "zr_sync",autocommit=True,row_factory=dict_row) as c:
        if not c.execute("select pg_try_advisory_lock(hashtextextended(%s,0)) ok",('hub'+PROJECT,)).fetchone()['ok']:
            raise RuntimeError('同步正在运行')
        if mode=='init':
            if c.execute('select 1 from hub.binding where project_id=%s',(PROJECT,)).fetchone():
                raise ValueError('already bound')
            d=fetch([], {})
            with c.transaction():
                c.execute("insert into hub.binding(project_id,scope,members) values(%s,%s,'{}')",(PROJECT,Jsonb(d['scope'])))
                print(apply(c,PROJECT,d))
                c.execute('update hub.binding set healthy=false where project_id=%s',(PROJECT,))
        # A stable two-pass inventory must not race our own publications.
        c.execute("select pg_advisory_lock(6781296033)")
        print(cycle(c,PROJECT),flush=True)

if __name__=='__main__':
    mode=sys.argv[1] if len(sys.argv)>1 else 'once'
    failures=0
    while True:
        try:
            main(mode)
            failures=0
        except Exception as e:
            failures=min(4,failures+1)
            print('暂停',type(e).__name__,flush=True)
            if mode!='watch':sys.exit(1)
        if mode!='watch':break
        time.sleep(min(60,5*2**(failures-1)) if failures else 60)
