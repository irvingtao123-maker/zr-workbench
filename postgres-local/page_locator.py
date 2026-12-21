"""Version-checked source preview and local bounding boxes, without trusting client-supplied offsets."""
from page_numbers import region
import io,re,unicodedata
from psycopg.types.json import Jsonb
from pathlib import Path
from flask import g,abort,send_file
import pypdfium2 as pdf
from PIL import ImageDraw
from pp_batch import render
from trace_data import PDF_LOCK
ALGORITHM='text-line-2'
def numeric(s):
    return unicodedata.normalize('NFKC',s).replace(',','').replace(' ','').replace('￥','')
def occurrences(s,raw):
    return list(re.finditer(r'(?<![\d.])'+re.escape(numeric(raw))+r'(?!\d|\.\d)',numeric(s)))
def boxes_for(boxes,raw):
    return [b for b in boxes if occurrences(b['text'],raw)]
def native(page,bitmap,raw,fragment,offset,line=None):
    tp=page.get_textpage()
    try:
        start=None
        if line:
            parts=tp.get_text_range().splitlines(keepends=True)
            if 0<line<=len(parts) and parts[line-1].rstrip('\r\n')==fragment and fragment[offset:offset+len(raw)]==raw:
                start=sum(map(len,parts[:line-1]))+offset
        finder=tp.search(raw)
        candidates=[]
        try:
            while hit:=finder.get_next():
                i,n=hit
                left=tp.get_text_range(max(i-18,0),min(i,18)) if i else ''
                score=0
                for a,b in zip(reversed(numeric(left)),reversed(numeric(fragment[:offset]))):
                    if a!=b:break
                    score+=1
                if i and tp.get_text_range(i-1,1) in '0123456789.,，':continue
                if i+n+1<tp.count_chars() and re.match(r'[.,，]\d',tp.get_text_range(i+n,2)):continue
                if i+n<tp.count_chars() and tp.get_text_range(i+n,1).isdigit():continue
                rects=[tp.get_charbox(j) for j in range(i,i+n)]
                conv=bitmap.get_posconv(page)
                xy=[conv.to_bitmap(x,y) for l,b,r,t in rects for x,y in ((l,b),(r,t))]
                xs,ys=zip(*xy)
                if start==i:score+=1000
                candidates.append((score,dict(x=min(xs),y=min(ys),w=max(xs)-min(xs),h=max(ys)-min(ys))))
                if len(candidates)>100:return []
        finally:finder.close()
        if not candidates:return []
        return [r for score,r in candidates if score==max(i[0] for i in candidates)]
    finally:tp.close()
def preview(data,ext,n,raw,frag,offset,boxes,line=None,manual=None,exact=None):
    marks=boxes_for(boxes,raw)
    if ext=='.pdf':
        with PDF_LOCK,pdf.PdfDocument(data) as doc:
            page=doc[n-1]
            bmp=page.render(scale=1600/max(page.get_size()))
            try:
                if not marks or line:marks=native(page,bmp,raw,frag,offset,line) or marks
                im=bmp.to_pil().convert('RGB')
            finally:bmp.close();page.close()
    else:im=render(data,ext,n)
    if exact:
        if not (0<=exact['x']<exact['x']+exact['w']<=im.width and 0<=exact['y']<exact['y']+exact['h']<=im.height):
            raise ValueError('numeric region outside original')
        marks=[exact]
    if manual:
        x0,y0,x1,y1=manual
        marks=[dict(x=x0*im.width//10000,y=y0*im.height//10000,w=(x1-x0)*im.width//10000,h=(y1-y0)*im.height//10000)]
    draw=ImageDraw.Draw(im,'RGBA')
    for b in marks:
        x,y,w,h=[b[k] for k in ('x','y','w','h')]
        draw.rectangle((max(0,x-5),max(0,y-5),x+w+5,y+h+5),fill=(255,204,35,62),outline=(210,48,16,255),width=3)
    out=io.BytesIO();im.save(out,'PNG');out.seek(0)
    return out,len(marks)

def install(app,one,rows,guard,field,audit,content):
    @app.post('/api/pp/find')
    def pp_find():
        guard('admin','operator','lawyer')
        term=numeric(field('term',60).strip())
        start=g.body.get('start',0)
        if not term or type(start)!=int or not 0<=start<=1000000:abort(400)
        result=rows("""select d.title,p.file,p.page,b.i-1 idx,b.line->>'text' note from desk.pp_page p
          join zr.version v on v.id=p.file and v.sha256=p.sha join zr.document d on d.id=v.doc
          cross join lateral jsonb_array_elements(p.boxes) with ordinality as b(line,i)
          where not exists(select from zr.version where prior=v.id)
          and strpos(translate(b.line->>'text',',， ￥',''),%s)>0 order by p.file,p.page,b.i offset %s limit 21""",(term,start))
        audit('复读文字检索')
        return dict(items=result[:20],more=len(result)>20)
    @app.get('/api/locate/<uuid:k>')
    def locate(k):
        guard('admin','operator','lawyer')
        r=one("""select a.file,a.offset_start,a.raw,e.fragments->a.pos frag from desk.current_amount a
          join desk.current_extraction e using(project_id,file,engine) join zr.version v on v.id=a.file
          where a.id=%s and v.sha256=e.sha and not exists(select from zr.version n where n.prior=v.id)""",(k,))
        if not r:abort(404)
        loc,text,mode=r['frag']
        if text[r['offset_start']:][:len(r['raw'])]!=r['raw']:abort(409)
        m=re.match(r'第(\d+)页|图片(\d+)',loc)
        if not m:abort(422,'请查看表格单元或段落')
        n=int(m[1] or m[2])
        meta,f=content(r['file'])
        with f:data=Path(f.name) if meta['space']=='原件库' and meta['filename'].lower().endswith('.pdf') and isinstance(f.name,str) else f.read()
        page=one('select boxes from desk.pp_page where file=%s and page=%s and sha=%s',(r['file'],n,meta['sha256']))
        match=re.search(r'行(\d+)',loc) if mode=='正文' else None
        latest=one('select box,state from desk.box_event where candidate=%s order by rev desc limit 1',(k,))
        manual=latest['box'] if latest and latest['state'] in ('送审','通过') else None
        out,count=preview(data,Path(meta['filename']).suffix.lower(),n,r['raw'],text,r['offset_start'],page['boxes'] if page else [],int(match[1]) if match else None,manual,region(loc) if mode=="OCR" else None)
        audit('金额原页定位',str(k))
        res=send_file(out,mimetype='image/png')
        res.headers['X-Hits']=str(count)
        if manual:res.headers['X-Mark']='approved' if latest['state']=='通过' else 'pending'
        return res
    @app.get('/api/pp/<uuid:file>/<int:n>')
    def pp_result(file,n):
        guard('admin','operator','lawyer')
        result=one("""select p.page,p.width,p.height,p.boxes from desk.pp_page p join zr.version v on v.id=p.file and v.sha256=p.sha
           where p.file=%s and p.page=%s and not exists(select from zr.version where prior=v.id)""",(file,n))
        if not result:abort(404)
        _,f=content(file);f.close()
        payment=one("""select distinct p.amount from zr.payment p join zr.relation r on r.dst=p.id
         join zr.citation c on c.id=r.src join zr.anchor a on a.id=c.anchor_id where a.file=%s and c.purpose='去账或受理影像待核'""",(file,))
        if payment:
            hits=[i for i,b in enumerate(result['boxes']) if occurrences(b['text'],format(payment['amount'],'.2f'))]
            if len(hits)==1:result['amountIndex']=hits[0]
        audit('查阅复读文字',str(file))
        return result
    @app.get('/api/pp/<uuid:file>/<int:n>/<int:idx>')
    def pp_region(file,n,idx):
        guard('admin','operator','lawyer')
        r=one("""select p.boxes->%s box from desk.pp_page p join zr.version v on v.id=p.file and p.sha=v.sha256
         where p.file=%s and p.page=%s and not exists(select from zr.version where prior=v.id)""",(idx,file,n))
        if not r or not r['box']:abort(404)
        meta,f=content(file)
        with f:data=Path(f.name) if meta['space']=='原件库' and meta['filename'].lower().endswith('.pdf') and isinstance(f.name,str) else f.read()
        with PDF_LOCK:im=render(data,Path(meta['filename']).suffix.lower(),n)
        b=r['box'];x,y,w,h=[b[k] for k in ('x','y','w','h')]
        ImageDraw.Draw(im,'RGBA').rectangle((x-4,y-4,x+w+4,y+h+4),fill=(255,204,35,62),outline=(210,48,16,255),width=3)
        out=io.BytesIO();im.save(out,'PNG');out.seek(0)
        audit('复读影像定位',str(file))
        res=send_file(out,mimetype='image/png')
        res.headers['X-Hits']='1'
        return res

    @app.post('/api/box/<uuid:k>')
    def correction(k):
        state=field('state')
        if state=='送审':guard('admin','operator')
        elif state in ('退回','通过','撤回'):guard('lawyer')
        else:abort(400)
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
        row=one("""select a.file from desk.current_amount a join desk.anchor_check p on a.id=p.candidate
           join zr.version v on a.file=v.id where a.id=%s and p.algorithm=%s and not exists(select from zr.version where prior=v.id)""",(k,ALGORITHM))
        if not row:abort(409,'此处尚无可核对的原页或版本已变更')
        _,f=content(row['file']);f.close()
        prev=one('select * from desk.box_event where candidate=%s order by rev desc limit 1',(k,))
        rev=prev['rev'] if prev else 0
        if g.body.get('rev')!=rev:abort(409)
        if state=='送审':
            if prev and prev['state'] not in ('撤回','退回'):abort(409)
            box=g.body.get('box')
            if not isinstance(box,list) or len(box)!=4 or not all(type(x)==int for x in box):abort(400)
            x,y,r,b=box
            if not (0<=x<r<=10000 and 0<=y<b<=10000):abort(400,'框选范围无效')
        else:
            if not prev or prev['state']!=('通过' if state=='撤回' else '送审'):abort(409)
            if prev['actor']==g.name and state!='撤回':abort(403)
            box=prev['box']
        g.c.execute("""insert into desk.box_event(project_id,candidate,rev,actor,state,reason,box)
          values(%s,%s,%s,%s,%s,%s,%s)""",(g.p,k,rev+1,g.name,state,field('reason',500),Jsonb(box)))
        audit('定位'+state,str(k))
        return dict(ok=True)
    @app.get('/api/pp/empty')
    def empty_pages():
        guard('admin','operator','lawyer')
        return dict(items=rows("""select p.file,p.page,d.title from desk.pp_page p join zr.version v on p.file=v.id and v.sha256=p.sha
           join zr.document d on d.id=v.doc where jsonb_array_length(p.boxes)=0 and not exists(select from zr.version where prior=v.id)
           order by p.file,p.page"""))
    @app.get('/api/pp/<uuid:file>/<int:n>/original')
    def original(file,n):
        guard('admin','operator','lawyer')
        r=one("""select p.sha from desk.pp_page p join zr.version v on p.file=v.id and v.sha256=p.sha
           where p.file=%s and p.page=%s and not exists(select from zr.version where prior=v.id)""",(file,n))
        if not r:abort(404)
        meta,f=content(file)
        with f:data=Path(f.name) if meta['space']=='原件库' and meta['filename'].lower().endswith('.pdf') and isinstance(f.name,str) else f.read()
        with PDF_LOCK:im=render(data,Path(meta['filename']).suffix.lower(),n)
        out=io.BytesIO();im.save(out,'PNG');out.seek(0)
        audit('核对原始扫描页',str(file))
        res=send_file(out,mimetype='image/png');res.headers['X-Hits']='0'
        return res
