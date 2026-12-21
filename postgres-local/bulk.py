"""One file per transaction. Relative source aliases do not create additional claims or versions."""
import re,unicodedata,hashlib
from flask import g,abort

def path_for(value,name):
    if not isinstance(value,str) or not value or len(value.encode())>2048:abort(400,'路径过长或为空')
    bits=value.split('/')
    if bits[0]=='工作台回收站':abort(400,'请更换目录名')
    if len(bits)>64 or bits[-1]!=name:abort(400,'请重新选择原始文件夹')
    for part in bits:
        if (not part or part.startswith(('.','~$')) or part!=part.strip() or len(part.encode())>255
            or not part.isprintable() or re.search(r'[:\\]|%[0-9a-fA-F]{2}',part)
            or part.lower() in ('desktop.ini','thumbs.db','__macosx')):
            abort(400,'目录中含无效名称或系统文件')
    return unicodedata.normalize('NFC',value)

def install(app,one,guard,register,validate,audit):
    @app.post('/api/files/<uuid:k>/retry-sync')
    def retry_delivery(k):
        guard('admin','operator')
        if not one("select desk.retry_delivery(%s) ok",(k,))['ok']:abort(409,'该文件当前无需重试')
        audit('重新同步',str(k))
        return dict(ok=True)

    def enqueue(file,path):
        if not one("select desk.queue_delivery(%s,%s) ok",(file,path))['ok']:
            abort(409,'目录已占用或未获得项目云盘写入授权')
        audit('登记原始目录',str(file))

    def accept(file,path,prior,stored=None):
        if g.user['level']=='operator' and not g.cloud and not re.fullmatch("zr_project_[a-f0-9]{12}",g.c.info.dbname):abort(403,'请使用项目云盘账号上传')
        from case_store import Original,save_stream,check
        import io
        name=file.filename if not stored else path.rsplit('/',1)[-1]
        dest=path_for(path,name)
        if stored:
            data=stored
        else:
            raw=file.read(52428801)
            if len(raw)>52428800:abort(413,'请使用分片上传')
            path_for(dest,name if dest==path else dest.rsplit('/',1)[-1])
            sha=save_stream(g.c.info.dbname,io.BytesIO(raw),len(raw),lambda p:check(name,p,validate))
            data=Original(sha,len(raw))
        digest=data.sha
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
        if prior:
            from archive_api import identify
            prior=identify(prior)
            old=one("""select edition,doc from zr.version where id=%s and not exists
                (select from zr.version n where n.prior=%s)""",(prior,prior))
            if not old:abort(409,'原件已有新版本，请刷新')
            src=one("""select coalesce((select path from desk.delivery where file=v.id order by created limit 1),
                case when l.space='本地案卷' then l.path end) path from zr.version v join zr.location l
                on l.file=v.id where v.doc=%s and v.edition=1""",(old['doc'],))
            prefix=((src or {}).get('path') or '').rpartition('/')[0]
            dest='/'.join(x for x in (prefix,'版本记录',str(old['doc']),str(old['edition']+1),name) if x)
            dest=path_for(dest,name)
        if one("""select 1 from (select path from desk.delivery where project_id=%s
                union all select path from zr.location where project_id=%s and space='本地案卷') q
                where starts_with(path,%s||'/') or starts_with(%s,path||'/') limit 1""",(g.p,g.p,dest,dest)):
            abort(409,'文件与文件夹重名，请核对目录')
        if one("select 1 from desk.removal where project_id=%s and path=%s and desired<>'恢复'",(g.p,dest)):
            abort(409,'同路径案卷在回收站，请先恢复或改名')
        existing=one("""select v.id,v.sha256,d.state from desk.delivery d join zr.version v on v.id=d.file
            where d.project_id=%s and d.path=%s union all select v.id,v.sha256,'已同步'
            from zr.location l join zr.version v on v.id=l.file where l.project_id=%s and l.space='本地案卷'
            and l.path=%s limit 1""",(g.p,dest,g.p,dest))
        if existing:
            if existing['sha256']!=digest:abort(409,'同路径已有不同内容，请核对原件后上传新版本或改名')
            return dict(file=existing['id'],status='已收录',sync=existing['state'])
        duplicate=one("""select v.id,exists(select from zr.version n where n.prior=v.id) stale
            from zr.version v where v.project_id=%s and v.sha256=%s order by stale,v.id limit 1""",(g.p,digest))
        if duplicate:
            if prior or duplicate['stale']:abort(409,'内容已在版本记录中，请核对原件')
            k=duplicate['id']
            status='合并来源'
        else:
            saved=register(name,data,prior,validated=True)
            k=saved['file']
            status='已收录新件'
        enqueue(k,dest)
        if not duplicate and name.lower().endswith('.zip'):
            if not one('select desk.open_pack(%s) ok',(k,))['ok']:abort(409,'压缩包登记异常')
        return dict(file=k,status=status,sync='本地保存' if g.c.info.dbname.startswith('zr_project_') else '待同步')
    return accept
