"""Persistent local PP-OCRv6. Verified input bytes only, per-page restart points."""
import json,os,sys,time,hashlib,io
from pathlib import Path
BASE=Path.home()/'Library/Application Support/ZRLocalPG'
from deployment import OCR_ROOT as ROOT
OUT=BASE/'pp6-pages'
def render(data,ext,n):
    from PIL import Image,ImageOps
    if ext=='.pdf':
        import pypdfium2 as pdf
        with pdf.PdfDocument(data) as doc:
            p=doc[n-1]
            image=p.render(scale=1600/max(p.get_size())).to_pil().copy()
            p.close()
    else:
        with Image.open(io.BytesIO(data)) as im:
            if im.width*im.height>64000000:raise ValueError('pixels')
            image=ImageOps.exif_transpose(im)
    image.thumbnail((3500,3500))
    return image.convert('RGB')
def batch():
    sys.path.insert(0,str(ROOT/'lib'))
    import pp_fast
    infer=pp_fast.setup()
    from PIL import Image
    t=time.time();count=0
    for line in sys.stdin:
        item=json.loads(line)
        sha=item['sha'];path=OUT/(sha+'.input')
        try:
            data=path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=sha:raise ValueError()
            for n in item['pages']:
                dest=OUT/f'{sha}-{n}.json'
                if dest.exists():continue
                try:
                    im=render(data,item['ext'],n)
                    boxes=infer(im)
                    row=dict(sha=sha,page=n,width=im.width,height=im.height,boxes=boxes)
                    tmp=dest.with_suffix('.tmp')
                    tmp.write_text(json.dumps(row,ensure_ascii=False))
                    tmp.replace(dest)
                    count+=1
                    if count%10==0 or count<3:print('pages',count,'seconds',int(time.time()-t),flush=True)
                except Exception as e:print('page failure',type(e).__name__,flush=True)
        finally:path.unlink(missing_ok=True)
    print('done',count,flush=True)
def prepare():
    import psycopg,pypdfium2 as pdf,subprocess,collections,fcntl
    import service
    OUT.mkdir(mode=0o700,exist_ok=True)
    lock=(OUT/'run.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    with psycopg.connect(row_factory=psycopg.rows.dict_row) as c:
        rows=c.execute("""select distinct on(v.sha256) v.sha256,l.path,l.filename,v.size_bytes,exists(select from desk.pp_check p where p.file=v.id) bank
         from zr.version v join zr.location l on l.file=v.id where v.legacy_id is not null and lower(filename) ~ '[.](pdf|png|jpg|jpeg)$' order by v.sha256""").fetchall()
    todo=[];counts=collections.Counter()
    for r in sorted(rows,key=lambda x:(not x['bank'],x['filename'].lower().endswith('.pdf'))):
        ext=Path(r['filename']).suffix.lower()
        pages=[1]
        if ext=='.pdf':
            pages=[]
            with service.verified_file(r) as f, pdf.PdfDocument(f.read()) as doc:
                for j in range(len(doc)):
                    p=doc[j];tp=p.get_textpage()
                    text=tp.get_text_bounded()
                    if len(''.join(text.split()))<12:pages.append(j+1)
                    else:
                        for obj in p.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_IMAGE]):
                            x,y,xx,yy=obj.get_bounds()
                            if abs((xx-x)*(yy-y))>.65*p.get_width()*p.get_height():pages.append(j+1);break
                    tp.close();p.close()
        if pages:
            counts[ext]+=len(pages)
            todo.append((r,dict(sha=r['sha256'],ext=ext,pages=pages)))
    (OUT/'manifest.json').write_text(json.dumps([i for _,i in todo]))
    print('manifest',len(todo),counts,flush=True)
    cmd=[str(ROOT/'data/ocr-venv/bin/python'),'-B',str(Path(__file__).resolve()),'infer']
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,text=True,env=dict(os.environ,PYTHONPATH='',PADDLE_PDX_CACHE_HOME=str(BASE/'ppcache'),ZR_CORE='1',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')) as proc:
        for r,item in todo:
            if all((OUT/f"{item['sha']}-{n}.json").is_file() for n in item['pages']):continue
            with service.verified_file(r) as f:(OUT/(item['sha']+'.input')).write_bytes(f.read())
            print(json.dumps(item),file=proc.stdin,flush=True)
        proc.stdin.close()
        if proc.wait():raise RuntimeError('ocr')
if __name__=='__main__':
    os.umask(0o077)
    batch() if 'infer' in sys.argv else prepare()
