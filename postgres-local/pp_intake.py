"""Local page selection and OCR, with file bytes passed over stdin and no uploaded image on disk."""
import io,json,os,sys,subprocess,re
from pathlib import Path
from pp_batch import ROOT,BASE,render
def scan_pages(data,ext):
    if ext in ('.jpg','.jpeg','.png'):return [1]
    if ext!='.pdf':return []
    import pypdfium2 as pdf
    result=[]
    with pdf.PdfDocument(data) as doc:
        for i in range(len(doc)):
            p=doc[i]
            try:
                t=p.get_textpage()
                try:short=len(''.join(t.get_text_bounded().split()))<12
                finally:t.close()
                if short:result.append(i+1);continue
                for image in p.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_IMAGE]):
                    a,b,x,y=image.get_bounds()
                    if abs((x-a)*(y-b))>.65*p.get_width()*p.get_height():
                        result.append(i+1);break
            finally:p.close()
    return result
def infer(data,ext):
    pages=scan_pages(data,ext)
    if not pages:return {}
    result={}
    for offset in range(0,len(pages),32):
        batch=pages[offset:offset+32]
        args=[str(ROOT/'data/ocr-venv/bin/python'),'-B',str(Path(__file__).resolve()),ext,json.dumps(batch)]
        proc=subprocess.run(args,input=data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=120+len(batch)*25,
          check=True,env=dict(HOME=str(Path.home()),PATH='/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin',
             PYTHONPATH='',ZR_OCR_ROOT=str(ROOT),PADDLE_PDX_CACHE_HOME=str(BASE/'ppcache'),ZR_CORE='1',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1'))
        payload=json.loads(proc.stdout.split(b'ZR_PAGE_DATA\n')[-1])
        if [p['page'] for p in payload]!=batch:raise ValueError('OCR page mismatch')
        for p in payload:
            if not 0<p['width']<=3500 or not 0<p['height']<=3500:raise ValueError('dimensions')
            for b in p['boxes']:
                if not (b['text'].strip() and 0<=b['x']<b['x']+b['w']<=p['width'] and 0<=b['y']<b['y']+b['h']<=p['height']):raise ValueError('box')
            result[p['page']]=p
    diagnostics(data,ext,result)
    return result

def diagnostics(data,ext,pages):
    """Advisory second pass. Partial or unavailable output never replaces document text."""
    for p in pages.values():p.update(diagnostics=[],diagnostic_state='未运行')
    try:
        from pp_diag import priority,amount
        todo=sorted(((priority(p['boxes']),n) for n,p in pages.items()),key=lambda pair:(-pair[0],pair[1]))
        selected=[]
        for level,n in todo:
            if not level:continue
            p=pages[n];p['diagnostic_state']='超限'
            if len(selected)<12 and len(p['boxes'])<=1000:selected.append(n)
        if not selected:return
        payload=dict(size=len(data),ext=ext,pages=[pages[n] for n in selected])
        header=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()+b'\n'
        if len(header)>8*1024**2:return
        args=[str(ROOT/'data/ocr-venv/bin/python'),'-B',str(Path(__file__).with_name('pp_diag.py').resolve())]
        env=dict(HOME=str(Path.home()),PATH='/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin',
            PYTHONPATH='',ZR_OCR_ROOT=str(ROOT),OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1')
        try:
            result=subprocess.run(args,input=header+data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                timeout=125,env=env)
            output=result.stdout
            if result.returncode:
                for n in selected:pages[n]['diagnostic_state']='失败'
        except subprocess.TimeoutExpired as exc:output=exc.stdout or b''
        for line in output.splitlines():
            if not line.startswith(b'['):continue
            n,d=json.loads(line)
            if n not in selected or d['diagnostic_state'] not in ('完成','超限','失败'):continue
            hints=d['diagnostics']
            if not isinstance(hints,list) or len(hints)>24:continue
            p=pages[n]
            for b in hints:
                if set(b)!={'x','y','w','h','unit','reading','verified','issue','note'}:raise ValueError('fields')
                if any(type(b[key])!=int for key in ('x','y','w','h')):raise ValueError('dimensions')
                if not (0<=b['x']<b['x']+b['w']<=p['width'] and 0<=b['y']<b['y']+b['h']<=p['height']):raise ValueError('bounds')
                if b['unit'] not in ('元','份','待核') or type(b['verified'])!=bool:raise ValueError('unit')
                if not all(isinstance(b[k],str) and len(b[k])<=100 for k in ('reading','issue','note')):raise ValueError('text')
                if b['reading'] and amount(b['reading']) is None:raise ValueError('value')
                if b['verified'] and (b['unit']=='待核' or not b['reading']):raise ValueError('confirmation')
            p.update(diagnostics=hints,diagnostic_state=d['diagnostic_state'])
    except Exception:
        for p in pages.values():
            if p['diagnostic_state']!='完成':p['diagnostic_state']='失败'

def index(c,k,project,data,ext,parts,scans):
    from page_locator import ALGORITHM,boxes_for,native
    from page_numbers import region
    import pypdfium2 as pdf
    entries=[]
    targets={}
    for r in c.execute('select id,raw,pos,offset_start from desk.current_amount where file=%s and project_id=%s',(k,project)):
        loc,text,mode=parts[r['pos']]
        if text[r['offset_start']:][:len(r['raw'])]!=r['raw']:raise ValueError('anchor')
        m=re.match(r'第(\d+)页|图片(\d+)',loc)
        if m:targets.setdefault(int(m[1] or m[2]),[]).append((r,loc,text,mode))
    d=pdf.PdfDocument(data) if ext=='.pdf' and targets else None
    try:
        for n,group in targets.items():
            pg=d[n-1] if d else None
            bmp=pg.render(scale=.2) if pg else None
            try:
                for r,loc,text,mode in group:
                    area=region(loc)
                    marks=[area] if area else boxes_for(scans.get(n,{}).get('boxes',[]),r['raw'])
                    match=re.search(r'行(\d+)',loc) if mode=='正文' else None
                    if not area and pg and (match or not marks):
                        marks=native(pg,bmp,r['raw'],text,r['offset_start'],int(match[1]) if match else None) or marks
                    entries.append((project,r['id'],len(marks),ALGORITHM))
            finally:
                if bmp:bmp.close()
                if pg:pg.close()
    finally:
        if d:d.close()
    with c.cursor() as cur:
        cur.executemany('insert into desk.anchor_check values(%s,%s,%s,%s) on conflict do nothing',entries)
if __name__=='__main__':
    sys.path.insert(0,str(ROOT/'lib'))
    from pp_fast import setup
    forward=setup()
    ext=sys.argv[1]
    if ext not in ('.png','.jpg','.jpeg','.pdf'):raise ValueError('unsupported')
    buf=sys.stdin.buffer.read(52428801)
    if len(buf)>52428800:raise ValueError('size')
    out=[]
    for n in json.loads(sys.argv[2]):
        im=render(buf,ext,n)
        out.append(dict(page=n,width=im.width,height=im.height,boxes=forward(im)))
    print('ZR_PAGE_DATA')
    print(json.dumps(out))
