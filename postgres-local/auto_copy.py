"""Archive one eligible cloud version. A failed source cannot block later files."""
import hashlib,time
import cloud_source
from hub_sync import PROJECT
from cloud_pipeline import LOCAL_ONLY,clean

retry={}

def process(c,reader=cloud_source.read):
    now=time.monotonic()
    pending=c.execute("select * from hub.auto_candidate() where project_id=%s order by id",(PROJECT,)).fetchall()
    for job in list(retry):
        if retry[job]<=now:del retry[job]
    for row in pending:
        if row['id'] in retry or LOCAL_ONLY.search(clean(row['path'])):continue
        try:
            def read(probe):
                return reader(row,subject=row['subject'],probe=probe,write=True,archive=True)
            data=read(False)
            if len(data)!=row['bytes'] or hashlib.sha256(data).hexdigest()!=row['sha']:
                raise ValueError('changed')
            read(True)
            with c.transaction():
                c.execute("set local lock_timeout='3s'")
                result=c.execute("""select hub.auto_register(%(id)s,%(epoch)s,%(subject)s,
                    %(path)s,%(etag)s,%(contents)s) file""",dict(row,contents=data)).fetchone()
                if result['file']:return True
        except Exception as exc:
            print('归档等待重试',type(exc).__name__,getattr(exc,'sqlstate',''),flush=True)
        retry[row['id']]=time.monotonic()+90
    return False
