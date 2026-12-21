"""Authenticated archive operations registered from service.py."""
import io,hashlib,sys,uuid,zipfile,re,unicodedata
from pathlib import Path
from flask import g,request,abort
from psycopg.types.json import Jsonb
from psycopg import sql
from support.archive_classification import classify_document,NAMES
from support.research_sources import document_fragments,MAX_UPLOAD
from support.privacy_names import mask_text, PrivacyRulesUnavailable

def scrub(text):
    text=unicodedata.normalize('NFKC',text)
    try:
        text=mask_text(''.join(x for x in text if x=='\n' or not unicodedata.category(x).startswith('C')))
    except PrivacyRulesUnavailable:
        abort(503,'项目脱敏规则未就绪，已暂停共享')
    text=re.sub(r'[\w.+-]+@[\w.-]+','[邮箱]',text)
    text=re.sub(r'(?:\d[\s.()\-]*){7,}[\dXx]?','[号码]',text)
    return re.sub(r'(?:姓名|住址|地址|联系人|户名|签名|收件人|开户人|身份证号|法定代表人|电话|手机)[^\n]*','[个人信息]',text)

def validate(name,data):
    ext=Path(name).suffix.lower()
    if not name.strip() or len(name.encode())>240 or re.search(r'[/\\:\x00-\x1f\x7f\u202a-\u202e]',name):abort(400,'文件名不符合要求')
    if not 0<len(data)<=52428800:abort(400,'请上传非空且不超过 50 MiB 的文件')
    if ext in ('.docx','.xlsx','.pptx','.zip'):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                member={'.docx':'word/document.xml','.xlsx':'xl/workbook.xml','.pptx':'ppt/presentation.xml'}.get(ext)
                if member and member not in z.namelist():abort(400)
                if len(z.infolist())>3000 or sum(i.file_size for i in z.infolist())>128*1024**2:abort(400,'压缩内容超过限额')
                if any(i.flag_bits&1 or 'vbaproject.bin' in i.filename.lower() for i in z.infolist()):abort(400,'不支持加密包或宏')
        except zipfile.BadZipFile:abort(400,'文件格式与扩展名不符')
    elif ext in ('.jpg','.jpeg','.png'):
        from PIL import Image
        try:
            with Image.open(io.BytesIO(data),formats=['JPEG','PNG']) as img:
                if img.width*img.height>64000000 or getattr(img,'n_frames',1)!=1:raise ValueError()
                img.verify()
            with Image.open(io.BytesIO(data),formats=['JPEG','PNG']) as img:img.load()
        except (ValueError,Image.DecompressionBombError,OSError,SyntaxError):abort(400,'图片损坏、过大或格式不支持')
    elif ext in ('.html','.htm'):
        if b'\0' in data[:65536]:abort(400,'网页内容格式异常')
    elif ext=='.txt':
        try:data.decode('utf-8-sig')
        except UnicodeError:abort(400,'请使用 UTF-8 文本')
        if b'\0' in data:abort(400)
    else:
        ole=b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
        magic={'.pdf':b'%PDF-','.png':b'\x89PNG\r\n\x1a\n','.jpg':b'\xff\xd8\xff','.jpeg':b'\xff\xd8\xff','.doc':ole,'.xls':ole}
        if ext not in magic or not data.startswith(magic[ext]):abort(400,'不支持此文件或内容与扩展名不符')

def digest(data):return hashlib.sha256(data).hexdigest()

def identify(value):
    try:return uuid.UUID(str(value))
    except ValueError:abort(400)

TARGETS="""select id,concat('申报 #',seq,' · ',label) label from line
union all select id,'合同 · '||number from contract
union all select id,'任务 · '||title from task
union all select id,concat('付款 · ',occurred::date,' ',memo,' ',amount) from payment
union all select id,'差异 · '||kind from exception
union all select id,'期类 · '||raw_label from tranche
union all select id,'披露 · '||"end"::text from disclosure
union all select id,'条款 · '||section from clause
union all select id,'取得 · '||acquired::text from lot
union all select id,'份额 · '||day::text from position"""
FILES="""select v.id file,v.doc,d.title,d.kind,d.batch,v.edition,v.size_bytes,
 (select upper(substring(min(l.filename) from '[.]([a-zA-Z0-9]{1,5})$')) from location l
  where (l.project_id,l.file)=(v.project_id,v.id) having count(*)=1) as ext,
 (select count(*) from desk.note n where n.file=v.id) notes,
 coalesce(af.decision,v.classification)->>'status' state,coalesce(af.decision,v.classification)->>'code' automatic,
 (select code from desk.category where file=v.id order by revision desc limit 1) manual,
 (select count(*) from anchor a join citation c on c.anchor_id=a.id where a.file=v.id) citations
 from document d join version v on v.doc=d.id left join desk.auto_filing af on (af.file,af.sha)=(v.id,v.sha256)
 where not exists(select 1 from version newer where newer.prior=v.id)
 order by (v.legacy_id is null) desc,(select created_at from object where id=v.id) desc,d.title,v.id"""
EVIDENCE="""select d.title,v.edition,o.id target_id,exists(select from version newer where newer.prior=v.id) superseded,a.locator,c.purpose,c.status,o.kind as subject,a.file,
 coalesce(t.label,o.kind) as target,r.target_rev,o.rev from citation c join anchor a on a.id=c.anchor_id
 join version v on v.id=a.file join document d on d.id=v.doc join relation r on r.src=c.id
 join object o on o.id=r.dst left join ("""+TARGETS+""") t on t.id=o.id order by
 (select created_at from object where id=c.id) desc,d.title,a.locator"""

def install(app,one,rows,guard,field,audit,verified_file,queries):
    queries.update(files=FILES,evidence=EVIDENCE)
    def add(entity,**values):
        k=uuid.uuid4()
        g.c.execute("insert into object(id,project_id,kind) values(%s,%s,%s)",(k,g.p,entity))
        values.update(project_id=g.p,id=k)
        g.c.execute(sql.SQL('insert into {} ({}) values ({})').format(sql.Identifier(entity),
            sql.SQL(',').join(map(sql.Identifier,values)),sql.SQL(',').join([sql.Placeholder()]*len(values))),tuple(values.values()))
        return k

    def content(k):
        r=one("""select filename,path,sha256,size_bytes,space from location join version on version.id=location.file where file=%s""",(k,))
        if not r:abort(404)
        if r['space']=='原件库':
            from case_store import fetch
            try:return r,fetch(g.c.info.dbname,r['sha256'],r['size_bytes'])
            except (OSError,ValueError):abort(409,'原件校验失败，请核对备份')
        if r['space']=='上传库':
            item=one('select body from desk.content where file=%s',(k,))
            if not item or digest(item['body'])!=r['sha256'] or len(item['body'])!=r['size_bytes']:abort(409,'上传件校验失败')
            return r,io.BytesIO(item['body'])
        try:return r,verified_file(r)
        except OSError:abort(409,'请核查原件位置')

    def lock(key):
        one('select pg_advisory_xact_lock(hashtextextended(%s,0))',(str(g.p)+str(key),))

    @app.post('/api/upload')
    def upload():
        guard('admin','operator')
        f=request.files.get('file')
        if not f or len(request.files.getlist('file'))!=1:abort(400)
        if 'relative' in request.form:
            if set(request.files)!={'file'} or set(request.form)-{'relative','prior'} or len(request.form.getlist('relative'))!=1:abort(400)
            return bulk_accept(f,request.form['relative'],request.form.get('prior'))
        name=f.filename
        data=f.read(52428801)
        return register(name,data,request.form.get('prior'))

    def register(name,data,prior,*,cloud=False,validated=False):
        if not validated:validate(name,data)
        from case_store import Original
        external=isinstance(data,Original)
        sha=data.sha if external else digest(data)
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
        lock(sha)
        if one('select id from version where sha256=%s',(sha,)):abort(409,'内容已在本项目登记，请使用已有版本')
        if prior:
            prior=identify(prior)
            lock(prior)
            old=one('select doc,edition from version where id=%s',(prior,))
            if not old:abort(404)
            if one('select id from version where prior=%s',(prior,)):abort(409,'已有新版本，请刷新后核对')
            doc,n=old['doc'],old['edition']+1
        else:
            prior=None
            doc=add('document',title=name,kind=Path(name).suffix[1:].upper(),batch='云盘归档' if cloud else '工作台上传',access='内部')
            n=1
        initial=external and len(data)<=1024**2 and name.lower().endswith('.txt')
        if initial:
            from case_store import fetch
            with fetch(g.c.info.dbname,sha,len(data)) as f:sample=f.read()
        try:result=classify_document(name,sample) if initial else {'status':'unclassified','reason':'待后台解析'} if external or name.lower().endswith(('.html','.htm','.zip')) else classify_document(name,data)
        except (ValueError,RuntimeError,zipfile.BadZipFile,KeyError,UnicodeError):result={'status':'unclassified','reason':'正文无法解析，请人工核对'}
        k=add('version',doc=doc,edition=n,prior=prior,sha256=sha,signed='未核',readable='上传件',size_bytes=len(data),classification=Jsonb(result))
        add('location',file=k,space='原件库' if external else '上传库',path=sha if external else str(k),filename=name)
        if not external:g.c.execute('insert into desk.content(project_id,file,body) values(%s,%s,%s)',(g.p,k,data))
        if not cloud:audit('上传版本' if prior else '上传案卷',str(k))
        return dict(file=k,edition=n,classification=result)

    from bulk import install as install_bulk
    bulk_accept=install_bulk(app,one,guard,register,validate,audit)
    import case_store
    case_store.install(app,one,rows,guard,audit,bulk_accept,validate)
    from cloud_archive import install as install_cloud_archive
    install_cloud_archive(app,one,rows,guard,audit,register,content)

    @app.get('/api/files/<uuid:k>/history')
    def history(k):
        versions=rows("""select v.id file,v.edition,v.sha256,v.prior,coalesce(af.decision,v.classification) classification,l.filename,
            to_char(o.created_at,'YYYY-MM-DD HH24:MI') created,
            (select count(*) from anchor a join citation c on a.id=c.anchor_id where a.file=v.id) citations
            from version v join location l on l.file=v.id join object o on o.id=v.id left join desk.auto_filing af on (af.file,af.sha)=(v.id,v.sha256)
            where v.doc=(select doc from version where id=%s) order by v.edition desc""",(k,))
        if not versions:abort(404)
        return dict(versions=versions,names=NAMES,changes=rows("select code,revision,author,to_char(at,'YYYY-MM-DD HH24:MI') as at from desk.category where file=%s order by revision desc",(k,)),
            links=rows('select locator,purpose,target from ('+EVIDENCE+') x where file=%s',(k,)))

    @app.post('/api/files/<uuid:k>/category')
    def category(k):
        guard('admin','operator')
        code=field('code')
        if code not in NAMES:abort(400)
        lock(k)
        if one('select id from version where prior=%s',(k,)):abort(409,'已有新版本，请刷新后核对')
        if not one('select id from version where id=%s',(k,)):abort(404)
        n=one('select count(*) n from desk.category where file=%s',(k,))['n']
        if g.body.get('revision')!=n:abort(409)
        g.c.execute('insert into desk.category(project_id,file,revision,code,author) values(%s,%s,%s,%s,%s)',(g.p,k,n+1,code,g.name))
        audit('人工归档 '+code,str(k))
        return dict(ok=True)

    @app.get('/api/targets')
    def targets():
        return dict(items=rows('select t.*,o.rev from ('+TARGETS+') t join object o on o.id=t.id order by label'))

    @app.post('/api/files/<uuid:k>/link')
    def link(k):
        guard('admin','operator')
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
        dst=identify(field('target'))
        loc=field('locator',160).strip()
        purpose=field('purpose',240).strip()
        lock(k)
        if one('select id from version where prior=%s',(k,)):abort(409,'已有新版本，请刷新后核对')
        target=one('select o.rev from object o join ('+TARGETS+') t on t.id=o.id where o.id=%s',(dst,))
        if not target:abort(404)
        if one("select kind from object where id=%s",(dst,))['kind']=='task':
            target=one('select rev from object where id=%s for update',(dst,))
        if target['rev']!=g.body.get('rev'):abort(409)
        if one("""select 1 from anchor a join citation c on c.anchor_id=a.id join relation r on r.src=c.id
            where a.file=%s and a.locator=%s and r.dst=%s and c.purpose=%s and r.target_rev=%s""",(k,loc,dst,purpose,target['rev'])):abort(409,'该证据已关联')
        r,f=content(k)
        f.close()
        anchor=add('anchor',file=k,kind='原件位置',locator=loc,digest=r['sha256'])
        citation=add('citation',anchor_id=anchor,purpose=purpose,status='待核读')
        add('relation',src=citation,dst=dst,kind='引证',target_rev=target['rev'],status='登记')
        audit('关联证据',str(citation))
        return dict(id=citation)

    @app.get('/api/files/<uuid:k>/preview')
    def preview(k):
        guard('admin')
        r,f=content(k)
        warnings=[]
        with f:
            try:
                text='\n'.join(line for _,line in document_fragments(r['filename'],f.read(MAX_UPLOAD+1),warnings,reading=True))
            except (ValueError,OSError,KeyError,RuntimeError,zipfile.BadZipFile):
                text=''
        if len(text)>80000:warnings.append('仅截取前 8 万字')
        if not text.strip():abort(422,'没有可用文字层，请上传核对过的文字版本')
        audit('预览脱敏稿',str(k))
        return dict(text=scrub(text[:80000])[:80000],warnings=warnings,
            guests=rows("select login from desk.account where project_id=%s and enabled and level='guest' order by login",(g.p,)))

    @app.post('/api/files/<uuid:k>/share')
    def share(k):
        guard('admin')
        guest=field('guest',32)
        days=g.body.get('days')
        if type(days)!=int or days not in (1,7,30) or g.body.get('confirmed') is not True:abort(400)
        if not one("select login from desk.account where project_id=%s and enabled and level='guest' and login=%s for share",(g.p,guest)):abort(403)
        body=field('text',80000).strip()
        if scrub(body)!=body:abort(400,'仍含识别到的个人信息，请再次脱敏')
        r,f=content(k)
        f.close()
        if r['size_bytes']>MAX_UPLOAD or Path(r['filename']).suffix.lower() not in ('.docx','.xlsx','.pdf','.txt'):abort(422,'此格式不支持文字共享')
        if not one("select 1 from desk.log where actor=%s and project_id=%s and target=%s and action='预览脱敏稿' and at>now()-interval '30 minutes'",(g.name,g.p,str(k))):abort(409,'请重新预览并核对本版脱敏稿')
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
        if one('select 1 from version where prior=%s',(k,)):abort(409,'原件已换版')
        item=one("""insert into desk.release_draft(project_id,file,author,recipient,body,digest,days)
        values(%s,%s,%s,%s,%s,%s,%s) returning id""",(g.p,k,g.name,guest,body,digest(body.encode()),days))
        audit('脱敏文字送审',str(item['id']))
        return item

    @app.get('/api/releases')
    def release_queue():
        guard('admin','lawyer')
        audit('核查客户稿队列')
        return dict(items=rows("""select x.id,x.author,x.file,d.title,x.body,x.days,x.recipient,v.edition,r.decision,r.reason,r.actor,
           exists(select from version where prior=x.file) stale,
           not exists(select from desk.account where login=x.recipient and project_id=x.project_id and level='guest' and enabled) blocked,
           exists(select from desk.shared where draft=x.id) published
           from desk.release_draft x join version v on v.id=x.file join document d on d.id=v.doc
           left join desk.release_review r on r.draft=x.id order by x.created desc"""))

    @app.post('/api/releases/<uuid:k>')
    def release_review(k):
        action=field('decision')
        if action=='发布':guard('admin')
        elif action in ('通过','退回'):guard('lawyer')
        else:abort(400)
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
        d=one("""select d.*,r.decision from desk.release_draft d left join desk.release_review r on r.draft=d.id
            where d.id=%s""",(k,))
        if not d:abort(404)
        if action!='退回':
            if one('select 1 from version where prior=%s',(d['file'],)):abort(409,'原件已换版')
            if not one("select login from desk.account where project_id=%s and enabled and level='guest' and login=%s for share",(g.p,d['recipient'])):abort(409)
            if one("""select 1 from desk.log where project_id=%s and target=%s and action='disable' and at>=%s""",(g.p,d['recipient'],d['created'])):abort(409,'接收人的权限已变化，请重新送审')
            if scrub(d['body'])!=d['body'] or digest(d['body'].encode())!=d['digest']:abort(409)
            _,f=content(d['file']);f.close()
        if action!='发布':
            if d['decision'] or d['author']==g.name:abort(409)
            g.c.execute("insert into desk.release_review(project_id,draft,actor,decision,reason) values(%s,%s,%s,%s,%s)",(g.p,k,g.name,action,field('reason',1000)))
            audit('脱敏稿'+action,str(k))
            return dict(ok=True)
        if d['decision']!='通过' or d['author']!=g.name:abort(409)
        item=one("""insert into desk.shared(project_id,file,author,recipient,body,digest,expires,draft)
            values(%s,%s,%s,%s,%s,%s,now()+make_interval(days=>%s),%s) on conflict do nothing returning id""",
            (g.p,d['file'],g.name,d['recipient'],d['body'],d['digest'],d['days'],k))
        if not item:abort(409)
        audit('共享脱敏文字给 '+d['recipient'],str(item['id']))
        return item

    @app.get('/api/shares')
    def shares():
        guard('guest','admin')
        meta="id,to_char(expires,'YYYY-MM-DD HH24:MI') expires"
        if g.user['level']=='guest':
            return dict(items=rows('select '+meta+' from desk.shared order by created desc'))
        return dict(items=rows("""select s.id,d.title,v.edition,s.recipient,to_char(s.expires,'YYYY-MM-DD HH24:MI') expires,
        case when revoked is not null then '已撤销' when expires<=now() then '已过期' else '有效' end status
        from desk.shared s join version v on v.id=s.file join document d on d.id=v.doc order by created desc"""))

    @app.get('/api/shares/<uuid:k>')
    def read_share(k):
        guard('guest','admin')
        r=one('select body,digest from desk.shared where id=%s',(k,))
        if not r:abort(404)
        if digest(r['body'].encode())!=r['digest']:abort(409)
        audit('查看脱敏副本',str(k))
        return dict(text=r['body'])

    @app.post('/api/shares/<uuid:k>/revoke')
    def revoke(k):
        guard('admin')
        if not one('update desk.shared set revoked=now() where id=%s and revoked is null returning id',(k,)):abort(404)
        audit('撤销共享',str(k))
        return dict(ok=True)
    return content
