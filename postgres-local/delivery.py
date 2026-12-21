"""Transactional outbox. One independent cloud delivery at a time."""
import io,shutil,contextlib,json,subprocess,hashlib
from hub_sync import ROOT

def send(plan,data):
    if (ROOT/'cloud_bridge_linux.py').is_file():
        import socket,struct
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1900)
            s.connect('/bridge/cloud.sock')
            from pathlib import Path
            ticket=Path('/model-socket/delivery.key').read_text().strip()
            s.sendall(json.dumps(dict(op='relocate' if 'trash' in plan else 'publish',plan=plan,ticket=ticket)).encode()+b'\n')
            if isinstance(data,bytes):s.sendall(data)
            else:
                while chunk:=data.read(1024**2):s.sendall(chunk)
            s.shutdown(socket.SHUT_WR)
            with s.makefile('rb') as f:
                n,=struct.unpack('!I',f.read(4))
                if not 0<n<=8192:raise ValueError('no receipt')
                return json.loads(f.read(n))
    from hub_sync import CONTAINER
    code="import sys,json\nplan=json.loads(sys.stdin.buffer.readline(32768))\nexpected=plan['scope']\n"
    code+=(ROOT/'cloud_reader.py').read_text().split('def listing():')[0]+(ROOT/'delivery_sink.py').read_text()
    proc=subprocess.Popen(['/usr/local/bin/docker','exec','-i',CONTAINER,'python','-c',code],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    import threading
    timer=threading.Timer(1900,proc.kill)
    timer.start()
    try:
        with proc.stdin as pipe:
            pipe.write(json.dumps(plan).encode()+b'\n')
            if isinstance(data,bytes):pipe.write(data)
            else:shutil.copyfileobj(data,pipe,1024**2)
        out=proc.stdout.read(8193)
        if proc.wait():raise ValueError('delivery')
        return json.loads(out)
    finally:
        timer.cancel()
        if proc.poll() is None:proc.kill();proc.wait()

def process(c,sender=send):
    with c.transaction():
        if not c.execute("select pg_try_advisory_xact_lock_shared(6781296033) ok").fetchone()['ok']:return False
        r=c.execute('select * from desk.delivery_work()').fetchone()
        if not r:return False
        try:
            plan={k:r[k] for k in ('scope','subject','path','sha')}
            n=r['size_bytes']
            if r['body'] is not None:
                data=r['body']
                if len(data)!=n or hashlib.sha256(data).hexdigest()!=r['sha']:raise ValueError('digest')
                stream=io.BytesIO(data)
            elif r['original']==r['sha']:
                import case_store
                stream=case_store.fetch(c.info.dbname,r['sha'],n)
            else:
                from service import verified_file
                stream=verified_file(dict(path=r['original'],sha256=r['sha'],size_bytes=n))
            with stream as f:
                receipt=sender(dict(plan,bytes=n),f.read() if n<=16*1024**2 else f)
            if receipt['state'] not in ('已同步','同名冲突'):raise ValueError('receipt')
        except Exception as e:
            print('同步稍后重试',type(e).__name__,flush=True)
            receipt=dict(state='重试中')
        if not c.execute('select desk.delivery_result(%s,%s,%s,%s,%s) ok',
            (r['file'],r['path'],receipt['state'],receipt.get('fid'),receipt.get('etag'))).fetchone()['ok']:
            raise RuntimeError('receipt rejected')
        return True

def relocate_one(c,transport=send):
    with c.transaction():
        if not c.execute("select pg_try_advisory_xact_lock_shared(6781296033) ok").fetchone()['ok']:return False
        r=c.execute("select * from desk.move_work()").fetchone()
        if not r:return False
        project=r.pop('project_id')
        try:
            receipt=transport(r,b'')
            state='已回收' if r['trash'] else '已恢复'
            if receipt['fid']!=r['fid'] or receipt['state']!=state:raise ValueError('receipt')
        except Exception as exc:
            print('回收站同步待核',type(exc).__name__,flush=True)
            c.execute("""update desk.removal set tries=tries+1,due=now()+interval '1 minute',
               status=case when tries>=3 then '需处理' else '重试中' end where project_id=%s and path=%s""",(project,r['path']))
        else:
            c.execute("update desk.removal set remote=%s,status=%s where project_id=%s and path=%s",(r['trash'],state,project,r['path']))
        return True
