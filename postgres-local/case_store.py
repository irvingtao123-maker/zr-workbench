"""Content-addressed original store. All names below the private root are server generated."""
import os,hashlib,shutil,stat,io,zipfile,json,re,tempfile,time,fcntl
from pathlib import Path
from contextlib import contextmanager
from flask import abort
from werkzeug.exceptions import HTTPException

MiB=1024**2
CHUNK=16*MiB
LIMIT=10*1024*MiB
BASE=Path('/state') if Path(__file__).with_name('cloud_bridge_linux.py').exists() else Path.home()/'Library/Application Support/ZRLocalPG'
def root(db):
    if db!='zr_workbench' and not re.fullmatch('zr_desk_test_[a-z0-9_]+|zr_project_[a-f0-9]{12}',db):raise ValueError('unknown store')
    p=BASE/'case-files'/db
    for x in (p.parent,p):
        x.mkdir(mode=0o700,exist_ok=True)
        if x.is_symlink() or x.stat().st_uid!=os.getuid() or x.stat().st_mode&0o077:raise ValueError('storage permissions')
    return p

def blob(db,sha):
    if not re.fullmatch('[0-9a-f]{64}',sha):raise ValueError('digest')
    return root(db)/sha

def digest(f):
    f.seek(0)
    h=hashlib.file_digest(f,'sha256').hexdigest()
    f.seek(0)
    return h

def fetch(db,h,n):
    p=blob(db,h)
    f=open(p,'rb',opener=lambda path,flags:os.open(path,flags|os.O_NOFOLLOW))
    st=os.fstat(f.fileno())
    if not stat.S_ISREG(st.st_mode) or st.st_size!=n or digest(f)!=h:
        f.close()
        raise ValueError('original changed')
    return f

def capacity(db,n,duplicate=True):
    # Keep a system reserve and allow for a second copy on the same cloud volume.
    if shutil.disk_usage(root(db)).free<5*1024*MiB+n*(2 if duplicate else 1):
        raise NoSpace('存储空间不足，已暂停接收，请联系管理员扩容')

def publish(db,p,h):
    dest=blob(db,h)
    try:
        os.link(p,dest)
        os.chmod(dest,0o400)
        fd=os.open(dest.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
    except FileExistsError:
        fetch(db,h,p.stat().st_size).close()

def save_stream(db,stream,n,validate=None):
    capacity(db,n)
    with tempfile.NamedTemporaryFile(dir=root(db),prefix='put-') as f:
        h=hashlib.sha256()
        left=n
        while left:
            data=stream.read(min(left,MiB))
            if not data:raise ValueError('short input')
            h.update(data);f.write(data);left-=len(data)
        f.flush();os.fsync(f.fileno())
        path=Path(f.name)
        if validate:validate(path)
        publish(db,path,h.hexdigest())
        return h.hexdigest()

class NoSpace(HTTPException):
    code=507

class Original:
    def __init__(self,sha,n):
        self.sha=sha
        self.n=n
    def __len__(self):return self.n

def check(name,p,validate):
    ext=Path(name).suffix.lower()
    if not 0<p.stat().st_size<=LIMIT:abort(400,'文件为空或超过 10 GiB')
    if ext=='.pdf':
        with p.open('rb') as f:
            if f.read(5)!=b'%PDF-':abort(400,'请核对 PDF 格式')
    elif ext=='.zip':
        if not zipfile.is_zipfile(p):abort(400,'压缩包已损坏')
        with zipfile.ZipFile(p) as z:
            infos=z.infolist()
            if len(infos)>10000 or sum(x.file_size for x in infos)>20*1024*MiB:abort(400,'解压内容超过 20 GiB 或 1 万项')
            if any(x.flag_bits&1 for x in infos):abort(400,'请先解除压缩包密码')
    elif ext in ('.html','.htm','.txt'):
        with p.open('rb') as f:
            head=f.read(65536)
            if b'\0' in head:abort(400,'文本含二进制内容')
        if ext=='.txt' and p.stat().st_size<=16*MiB:validate(name,p.read_bytes())
    elif p.stat().st_size<=50*MiB:validate(name,p.read_bytes())
    elif ext in ('.docx','.xlsx','.pptx'):
        try:
            with zipfile.ZipFile(p) as z:
                if {'.docx':'word/document.xml','.xlsx':'xl/workbook.xml','.pptx':'ppt/presentation.xml'}[ext] not in z.namelist() or any(x.flag_bits&1 or 'vbaproject.bin' in x.filename.lower() for x in z.infolist()):abort(400,'不支持宏、加密或异常文档')
        except zipfile.BadZipFile:abort(400,'文档格式异常')
    elif ext in ('.jpg','.jpeg','.png'):
        from PIL import Image
        try:
            with Image.open(p,formats=['JPEG','PNG']) as img:
                if img.width*img.height>64000000:raise ValueError()
                img.verify()
        except Exception:abort(400,'图片损坏或像素过大')
    elif ext in ('.doc','.xls'):
        with p.open('rb') as f:
            if f.read(8)!=bytes.fromhex('d0cf11e0a1b11ae1'):abort(400,'文件格式异常')
    else:abort(400,'不支持此文件类型')

@contextmanager
def locked(p):
    with (p/'lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield

def write_json(p,data):
    stage=p.with_suffix('.part')
    with stage.open('w') as f:
        json.dump(data,f);f.flush();os.fsync(f.fileno())
    stage.replace(p)

def expire(db):
    for p in root(db).glob('transfer-*'):
        if p.is_dir() and not p.is_symlink() and time.time()-p.stat().st_mtime>7*86400:
            with locked(p):
                if time.time()-p.stat().st_mtime>7*86400:shutil.rmtree(p)

def cached_receipt(one,pid,m):
    """Serialize with archive/replace. A surviving alias cannot revive this path."""
    one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(pid),))
    path=m.get('delivered') if m['prior'] else m['path']
    if not path or not m.get('sha'):abort(409,'旧回执缺少内容校验，请重新选择原件')
    if one("select 1 from desk.removal where project_id=%s and path=%s and desired<>'恢复'",(pid,path)):
        abort(409,'同路径案卷在回收站，请先恢复或改名')
    row=one("""select coalesce(d.state,'已同步') as state
      from zr.version v left join desk.delivery d
        on (d.project_id,d.file,d.path)=(v.project_id,v.id,%s)
      where (v.project_id,v.id,v.sha256,v.size_bytes)=(%s,%s,%s,%s)
        and (d.file is not null or exists(select from zr.location l
          where (l.project_id,l.file,l.path,l.space)=(v.project_id,v.id,%s,'本地案卷')))
        and v.prior is not distinct from coalesce(%s::uuid,v.prior)
        and not exists(select from zr.version n where n.prior=v.id)""",
        (path,pid,m['receipt']['file'],m['sha'],m['n'],path,m['prior'] or None))
    if not row:abort(409,'原路径、内容或版本已变化，请刷新案卷后核对')
    return dict(m['receipt'],status='已收录',sync=row['state'])

def install(app,one,rows,guard,audit,accept,validate):
    from flask import request,g
    from bulk import path_for
    from psycopg.types.json import Jsonb
    import uuid
    def allowed():
        guard('admin','operator')
        if g.user['level']=='operator' and not g.cloud and not g.get('shadow'):abort(403,'请使用项目云盘账号')
        return g.c.info.dbname
    def owner():return [str(g.p),g.name]
    def directory(db,t):
        if not re.fullmatch('[0-9a-f]{64}',t):abort(400)
        return root(db)/('transfer-'+t)
    def manifest(p):
        if not (p/'meta').is_file():abort(409,'请重新选择原文件以续传')
        m=json.loads((p/'meta').read_text())
        if m['owner']!=owner():abort(403)
        return m
    @app.post('/api/transfers')
    def begin_transfer():
        db=allowed()
        n=g.body.get('size');path=g.body.get('path');hashes=g.body.get('hashes')
        if type(n)!=int or not 0<n<=LIMIT or not isinstance(path,str):abort(400,'单件上限 10 GiB')
        path=path_for(path,path.split('/')[-1])
        if not isinstance(hashes,list) or len(hashes)!=(n+CHUNK-1)//CHUNK or not all(isinstance(x,str) and re.fullmatch('[a-f0-9]{64}',x) for x in hashes):abort(400)
        prior=g.body.get('prior') or ''
        if prior:
            from archive_api import identify
            prior=str(identify(prior))
        data=dict(owner=owner(),path=path,n=n,hashes=hashes,prior=prior)
        token=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
        p=directory(db,token)
        p.mkdir(mode=0o700,exist_ok=True)
        with locked(p):
            if (p/'meta').exists():m=manifest(p)
            else:m=dict(data,done=[])
            if 'receipt' in m and not m.get('sha'):
                # Reassemble pre-upgrade receipts once; no fragment bytes were retained.
                m=dict(data,done=[])
            if 'receipt' in m:
                return dict(token=token,done=list(range(len(hashes))),receipt=cached_receipt(one,g.p,m))
            capacity(db,n+max(0,n-len(m['done'])*CHUNK),False)
            write_json(p/'meta',m)
            return dict(token=token,done=m['done'])
    @app.post('/api/transfers/<t>/<int:i>')
    def put_chunk(t,i):
        db=allowed();p=directory(db,t)
        if not p.is_dir():abort(404)
        m=manifest(p)
        if i>=len(m['hashes']):abort(400)
        n=min(CHUNK,m['n']-i*CHUNK)
        if request.content_length!=n:abort(400,'分片不完整')
        data=request.get_data(cache=False)
        if hashlib.sha256(data).hexdigest()!=m['hashes'][i]:abort(409,'分片校验失败')
        with locked(p):
            m=manifest(p)
            if i not in m['done'] and 'receipt' not in m:
                capacity(db,n,False)
                with (p/'body').open('r+b' if (p/'body').exists() else 'w+b') as f:
                    f.seek(i*CHUNK);f.write(data);f.flush();os.fsync(f.fileno())
                m['done'].append(i)
                write_json(p/'meta',m)
        return dict(ok=True)
    @app.post('/api/transfers/<t>/finish')
    def finish_transfer(t):
        db=allowed();p=directory(db,t)
        if not p.is_dir():abort(404)
        with locked(p):
            m=manifest(p)
            if 'receipt' in m:
                return cached_receipt(one,g.p,m)
            body=p/'body'
            if len(m['done'])!=len(m['hashes']) or body.stat().st_size!=m['n']:abort(409,'分片尚未传齐')
            name=m['path'].rsplit('/',1)[-1]
            h=hashlib.sha256()
            with body.open('rb') as f:
                for i,s in enumerate(m['hashes']):
                    data=f.read(CHUNK)
                    if hashlib.sha256(data).hexdigest()!=s:
                        m['done'].remove(i);write_json(p/'meta',m)
                        abort(409,'请重传异常分片')
                    h.update(data)
            capacity(db,m['n'],False)
            check(name,body,validate)
            sha=h.hexdigest()
            publish(db,body,sha)
            result=accept(None,m['path'],m['prior'],Original(sha,m['n']))
            if m['prior']:
                # The server chooses an edition-specific destination, not the client path.
                delivery=one("""select path from desk.delivery where project_id=%s and file=%s
                                order by created,path limit 1""",(g.p,result['file']))
                if not delivery:abort(409,'缺少新版本收录路径，请刷新核对')
                m['delivered']=delivery['path']
            # A receipt must never outlive a rolled-back PostgreSQL transaction.
            g.c.commit()
            result['file']=str(result['file'])
            write_json(p/'meta',dict(m,receipt=result,sha=sha))
            body.unlink(missing_ok=True)
            return result

    @app.get('/api/files/<uuid:k>/sources')
    def edition_sources(k):
        allowed()
        if not hasattr(g,'shadow'):abort(404)
        return dict(items=rows('''select d.file,d.path from zr.version v join zr.version z on z.doc=v.doc
            join desk.delivery d on d.file=z.id where v.id=%s and v.project_id=%s order by z.edition,d.path''',(k,g.p)))

    @app.get('/api/recycle')
    def recycle_list():
        allowed()
        return dict(items=rows("""select file,path,batch,desired,status,removed::text,
          removed<now()-interval '30 days' eligible from desk.removal where project_id=%s
          and (desired='回收' or desired='恢复' and status<>'已恢复')
          and (actor=%s or %s='admin') order by removed desc""",(g.p,g.name,g.user['level'])))
    @app.post('/api/recycle')
    def recycle():
        allowed()
        ids=g.body.get('items');op=g.body.get('action')
        if op not in ('回收','恢复','重试','封存') or not isinstance(ids,list) or not 1<=len(ids)<=5000:abort(400)
        if op=='封存' and g.user['level']!='admin':abort(403)
        for item in ids:
            if not isinstance(item,dict) or set(item)!={'path','file'} or not isinstance(item['path'],str):abort(400)
            from archive_api import identify
            identify(item['file'])
        if len(set(x['path'] for x in ids))!=len(ids):abort(400)
        batch=uuid.uuid4()
        query='select desk.origin_bin_action(%s,%s,%s) n' if app.config.get('UNIFIED_LOCAL') else 'select desk.bin_action(%s,%s,%s) n'
        n=one(query,(Jsonb(ids),op,batch))['n']
        if n==-1:abort(403,'仅允许操作本人上传的来源或由管理员处理')
        if n==-2:abort(409,'存在证据引用、任务、版本、复核记录或正在解压，未移除任何文件')
        if n!=len(ids):abort(409,'状态已变化，请刷新后重试')
        audit('案卷'+op,str(batch)+' / '+str(n))
        return dict(count=n)
    @app.post('/api/files/<uuid:k>/expand')
    def expand(k):
        allowed()
        if not one('select desk.open_pack(%s) ok',(k,))['ok']:abort(409,'压缩包不可处理或已排队')
        audit('申请解析压缩包',str(k))
        return dict(ok=True)
