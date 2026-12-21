"""Immutable packet members and restartable PDF analysis. Never execute HTML or ZIP content."""
import io,os,re,json,stat,zipfile,hashlib
from pathlib import Path
from html.parser import HTMLParser
from psycopg.types.json import Jsonb
import case_store as store

class Plain(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip=None
        self.text=[]
    def handle_starttag(self,tag,attrs):
        if self.skip:return
        if tag in ('style','head','script','iframe','noscript','template','object','svg'):self.skip=tag
        elif tag in ('p','br','div','tr','li','h1','h2','section'):self.text.append('\n')
        elif tag in ('td','th'):self.text.append(' ')
    def handle_endtag(self,tag):
        if self.skip==tag:self.skip=None
    def handle_data(self,s):
        if not self.skip:self.text.append(s)
def webpage(data):
    try:text=data.decode('utf-8-sig')
    except UnicodeError:text=data.decode('gb18030')
    parser=Plain()
    parser.feed(text)
    parser.close()
    return ''.join(parser.text)

def expand(c):
    from archive_api import validate
    from bulk import path_for
    db=c.info.dbname
    store.expire(db)
    r=c.execute("""select u.file,l.space,v.sha256,v.size_bytes from desk.unpack u
      join zr.version v on v.id=u.file join zr.location l on l.file=v.id
      where u.state in ('排队中','解析中') order by u.state desc,u.file limit 1""").fetchone()
    if not r:return
    k=r['file']
    if not c.execute("update desk.unpack set state='解析中' where file=%s and state in ('排队中','解析中') and file not in (select desk.bin_ids()) returning file",(k,)).fetchone():return
    errors=[];done=0
    try:
        if r['space']=='原件库':stream=store.fetch(db,r['sha256'],r['size_bytes'])
        else:
            data=c.execute("select body from desk.content where file=%s",(k,)).fetchone()['body']
            if hashlib.sha256(data).hexdigest()!=r['sha256']:raise ValueError()
            stream=io.BytesIO(data)
        with stream,zipfile.ZipFile(stream) as z:
            entries=[i for i in z.infolist() if not i.is_dir()]
            if not 0<len(entries)<=10000 or sum(i.file_size for i in entries)>20*1024**3:raise ValueError()
            c.execute('update desk.unpack set total=%s,done=0,issues=%s where file=%s',(len(entries),Jsonb([]),k))
            seen=set()
            completed={x['path'] for x in c.execute("select path from desk.member where parent=%s",(k,))}
            for number,i in enumerate(entries,1):
                try:
                    if (i.flag_bits&1 or stat.S_ISLNK(i.external_attr>>16) or not 0<i.file_size<=store.LIMIT
                            or i.file_size>max(16*store.MiB,500*i.compress_size) or i.orig_filename!=i.filename):raise ValueError()
                    name=i.filename
                    if not i.flag_bits&2048:
                        try:name=name.encode('cp437').decode('gb18030')
                        except UnicodeError:pass
                    rel=path_for(name,name.split('/')[-1])
                    if rel in seen or rel.lower().endswith('.zip'):raise ValueError()
                    seen.add(rel)
                    if rel not in completed:
                        with z.open(i) as f:
                            h=store.save_stream(db,f,i.file_size,lambda p:store.check(rel.split('/')[-1],p,validate))
                        if not c.execute('select desk.add_member(%s,%s,%s,%s) k',(k,rel,h,i.file_size)).fetchone()['k']:raise ValueError()
                    done+=1
                except Exception as exc:
                    if isinstance(exc,store.NoSpace):
                        errors.append('存储空间不足，扩容后可重试')
                        break
                    if len(errors)<25:errors.append('第%d项 · 格式、路径或容量需核对'%number)
                    if len(errors)<=2:print('包内文件待核',number,type(exc).__name__,flush=True)
                if number%20==0:c.execute('update desk.unpack set done=%s where file=%s',(done,k))
    except Exception as exc:
        print('包待核',type(exc).__name__,flush=True)
        errors.append('请核对原包、解压限额和可用空间')
    c.execute('update desk.unpack set state=%s,done=%s,issues=%s where file=%s',('需处理' if errors else '已展开',done,Jsonb(errors),k))

def slice_pdf(doc,first,stop):
    import pypdfium2 as pdf
    with pdf.PdfDocument.new() as piece:
        piece.import_pages(doc,list(range(first,stop)))
        import tempfile
        with tempfile.TemporaryFile() as f:
            piece.save(f)
            if f.tell()>96*store.MiB:raise ValueError('oversized PDF section')
            f.seek(0)
            return f.read()

def scan(c,r,data):
    import pp_intake,psycopg,pypdfium2 as pdf
    from hub_sync import PROJECT
    db=c.info.dbname
    folder=store.root(db)/('pages-'+r['sha256'])
    folder.mkdir(mode=0o700,exist_ok=True)
    used=0
    pages={}
    with pdf.PdfDocument(data) as doc,psycopg.connect(dbname=db,user='zr_extract' if db=='zr_workbench' else None,autocommit=True) as side:
        if db!='zr_workbench':side.execute("set session authorization zr_extract")
        n=len(doc)
        if not n:raise ValueError('no pages')
        def advance(done):
            side.execute("""insert into desk.page_run(project_id,file,total,done) values(%s,%s,%s,%s)
               on conflict(file) do update set done=excluded.done""",(PROJECT,r['id'],n,done))
        advance(0)
        for start in range(0,n,12):
            stop=min(n,start+12)
            p=folder/(str(start)+'.json')
            if p.is_file():result=json.loads(p.read_text())
            else:
                result={}
                def part(a,b):
                    try:chunk=slice_pdf(doc,a,b)
                    except Exception:
                        if b-a<=1:raise
                        part(a,(a+b)//2);part((a+b)//2,b);return
                    for index,v in pp_intake.infer(chunk,'.pdf').items():result[index+a-start]=v
                if db.startswith('zr_project_'):
                    for npage in range(start+1,stop+1):
                        cached=pp_intake.page_cache(r['sha256'],npage)
                        if cached:result[npage-start]=cached
                if not result:part(start,stop)
                else:
                    for i in range(start,stop):
                        if i+1-start not in result:part(i,i+1)
                store.write_json(p,result)
            used+=p.stat().st_size
            if used>80*store.MiB:raise ValueError('page output limit')
            for idx,v in result.items():
                number=int(idx)+start
                if not start<number<=stop:raise ValueError('page')
                pages[number]=dict(v,page=number)
            advance(stop)
    return pages

def sections(c,k,parts):
    import filing
    heads={}
    for loc,text,_ in parts:
        m=re.match(r'第(\d+)页',loc)
        if not m:continue
        n=int(m[1])
        heads[n]=(heads.get(n,'')+re.sub(r'\s+','',text[:90]))[:90]
    groups=[]
    for n,title in sorted(heads.items()):
        code=next((key for key,pat in filing.RULES if re.search(pat,title)),None)
        if code and (not groups or groups[-1]['code']!=code):
            if groups:groups[-1]['end']=n-1
            groups.append(dict(start=n,end=n,code=code,label=filing.model.CATEGORIES[code]))
        if groups:groups[-1]['end']=n
    c.execute('update desk.page_run set sections=%s where file=%s',(Jsonb(groups),k))
    return len(groups)>1

def progress(rows):
    out={}
    for r in rows("""select v.id,v.size_bytes,l.filename,exists(select from desk.member m where m.file=v.id) member,e.state parsed,u.state pack,u.done,u.total,u.issues,
        p.total pages,p.done scanned,p.sections,s.state task,s.reason,
        (select count(*) from desk.member m join desk.extraction z on z.file=m.file
          where m.parent=v.id and z.state='已解析') processed
        from zr.version v join zr.location l on l.file=v.id
        left join desk.unpack u on u.file=v.id left join desk.page_run p on p.file=v.id
        left join desk.intake_status s on s.file=v.id and s.stage='解析'
        left join desk.extraction e on e.file=v.id where v.legacy_id is null"""):
        label=r['parsed'] or r['task'] or '等待识别'
        detail=[]
        pack=r['filename'].lower().endswith('.zip')
        if pack:
            label=r['pack'] or '待展开'
            if r['total']:label+=f" {r['done']}/{r['total']} · 已解析 {r['processed']}"
            detail=r['issues'] or []
        elif r['pages']:
            if not r['parsed'] and not r['task']:label='识别中'
            label+=f" {r['scanned']}/{r['pages']} 页"
            detail=[f"第 {s['start']}–{s['end']} 页 · {s['label']}" for s in r['sections']]
        if r['reason'] and not pack:detail.append(r['reason'])
        out[r['id']]=dict(large=r['size_bytes']>50*store.MiB,localOnly=r["member"] or r["filename"].lower().endswith((".html",".htm")),processing=label,details=detail,packet=pack,expand=pack and r['pack'] in (None,'需处理'))
    return out
