"""Offline, advisory amount re-reading. Images and recognized text only pass through pipes."""
import hashlib,io,json,os,re,stat,subprocess,sys,tempfile,unicodedata
from decimal import Decimal
from pathlib import Path
from pp_batch import BASE,ROOT,OUT,render
from cloud_table import foreign

def pp_recognizer():
    sys.path.extend([str(BASE/'fast-stage'),str(BASE/'fast-ocr')])
    import onnxruntime as ort,cv2,numpy as np,yaml
    cv2.setNumThreads(1)
    cfg=ort.SessionOptions();cfg.log_severity_level=3
    cfg.intra_op_num_threads=2;cfg.inter_op_num_threads=1
    cfg.add_session_config_entry('session.intra_op.allow_spinning','0')
    rec=ort.InferenceSession(str(OUT/'rec.onnx'),cfg,providers=['CPUExecutionProvider'])
    name=rec.get_inputs()[0].name
    path=ROOT/'data/ocr-models/PP-OCRv6_medium_rec_infer/inference.yml'
    chars=['']+yaml.safe_load(path.read_text())['PostProcess']['character_dict']+[' ']
    def run(images):
        results=[]
        for offset in range(0,len(images),8):
            crops=images[offset:offset+8]
            widths=[min(560,max(48,round(48*x.width/x.height))) for x in crops]
            width=max(160,((max(widths)+31)//32)*32)
            data=np.zeros((len(crops),3,48,width),dtype='f')
            for j,(crop,cw) in enumerate(zip(crops,widths)):
                arr=np.asarray(crop)[:,:,::-1]
                data[j,:,:,:cw]=cv2.resize(arr,(cw,48)).transpose(2,0,1).astype('f')/127.5-1
            for probs in rec.run(None,{name:data})[0]:
                ids=probs.argmax(1)
                mask=(ids>0)&np.r_[True,ids[1:]!=ids[:-1]]
                text=''.join(chars[j] for j in ids[mask]).strip()
                results.append((text,round(float(probs.max(1)[mask].min()),3) if mask.any() else 0))
        return results
    return run

# Only explicitly formatted amounts are eligible. Unformatted identifiers are never emitted.
AMOUNT=re.compile(r'(?:[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4}(?:\.[0-9]{2})?|[1-9][0-9]{2,11}\.[0-9]{2})')
NUMBERS=re.compile(r'(?<![0-9.,])[0-9][0-9,.]{3,}[0-9](?![0-9.,])')
BAD=re.compile(r'[0-9]{1,3}(?:[，,.][0-9]{2,5}){2,}')
def clean(s):return unicodedata.normalize('NFKC',s).strip()
def amount(s):
    if AMOUNT.fullmatch(s):return Decimal(s.replace(',',''))
def priority(boxes):
    """Broken groups take precedence over compressed prose. No filenames or document IDs."""
    low=0
    for b in boxes:
        if any(amount(v) is None for v in BAD.findall(b['text'])):return 2
        if b['w']>12*b['h'] and b.get('score',1)<.82 and len(b['text'])*b['h']*2<b['w']:low+=1
    return int(low>=3)

def vision_tool():
    source=Path(__file__).with_name('pp_numbers.swift')
    # Reuse a stable executable basename. During local tests the long hashed
    # names repeatedly took 16–17 s, even after compilation; the exact cause is unknown.
    folder=BASE/('vision-numbers-'+hashlib.sha256(source.read_bytes()).hexdigest()[:20])
    folder.mkdir(mode=0o700,exist_ok=True)
    info=folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:raise ValueError('unsafe cache')
    target=folder/'vision'
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=BASE) as temp:
            binary=Path(temp)/'vision'
            subprocess.run(['/usr/bin/swiftc','-module-cache-path',str(Path(temp)/'modules'),str(source),'-o',str(binary)],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=75,check=True)
            binary.chmod(0o700);os.replace(binary,target)
    info=target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:raise ValueError('unsafe tool')
    return target

def vision(tool,im):
    buf=io.BytesIO()
    im.save(buf,format='PNG')
    out=subprocess.run([str(tool)],input=buf.getvalue(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        timeout=20,check=True)
    if len(out.stdout)>1024**2:raise ValueError('oversize Vision result')
    return json.loads(out.stdout)

def context_risk(left,right,boxes,x,y,w,h):
    """A nearby sign, currency or unit rate can veto, never supply, a denomination."""
    def compact(t):return ''.join(clean(t).split())
    left,right=compact(left),compact(right)
    # Check both OCR sources. The main OCR may have split off a short sign
    # or currency into a separate box. Restrict neighbours to the same row.
    nearby=[]
    for b in boxes:
        vertical=min(y+h,b['y']+b['h'])-max(y,b['y'])
        gap=max(x-b['x']-b['w'],b['x']-x-w,0)
        if vertical<=0 or vertical<.40*min(h,b['h']) or gap>3*max(h,b['h']):continue
        nearby.append((b['x'],compact(b['text'])))
    parts=[left,right]+[t for _,t in sorted(nearby)]
    # Also catch a currency code or Chinese name spanning multiple boxes.
    if any(foreign(t) for t in parts+[''.join(parts[2:])]):
        return '币种存在冲突'
    if any(re.search(r'负|减去|扣减|冲减|冲销|退款|退回|抵扣|[-−—–﹣+]',t) for t in parts) or left.endswith('('):
        return '正负号或收支方向待核'
    if any(re.search(r'每(?:[万千百十]?[股份手张日年月人笔次个]|平方米)|单价|元[/∕⁄]|[/∕⁄][股份手年月日]|[%‰]',t) for t in parts):
        return '单价、比例或单位待核'
    if re.match(r'(?:元|份)?(?:[/∕⁄]|每|股|倍|万|亿|千|百)',right) or any(
            re.match(r'^(?:[/∕⁄]|倍|股|万[元份]|亿[元份]|千[元份])',t) for t in parts[2:]):
        return '单位或数量级待核'
    return ''

def amount_rows(im,boxes,values,size):
    # Locate one amount in a row using the independent detector. Re-read only the
    # number, trimming obvious vertical table rules that can be read as digit 1.
    import numpy as np
    cols=np.asarray(im.convert('L'))
    W,H=size
    for z in values:
        txt=clean(z['text'])
        if not 6<=len(txt)<=21 or not re.fullmatch('[0-9,.]+',txt) or not ({',','.'}&set(txt)):continue
        left,right=clean(z['left']),clean(z['right'])
        if re.search(r'[0-9.,]$|账号|电话|证件|编号|卡号|流水号|身份证|银行账户',left):continue
        if re.match(r'[0-9%‰年月日]|[,.][0-9]',right):continue
        x,y,w,h=(round(z[t]*dim) for t,dim in zip('xywh',(W,H,W,H)))
        if not (0<=x<x+w<=W and 0<=y<y+h<=H and 4<=h<=H*.2 and w>=h*1.5):continue
        local=[b for b in boxes if abs((b['y']+b['h']/2)-(y+h/2))<.70*max(h,b['h'])
               and min(x+w,b['x']+b['w'])-max(x,b['x'])>.50*min(w,b['w'])]
        unit=right[0] if right.startswith(('元','份')) else '待核'
        # A label may imply a reason to inspect the cell, but never its unit.
        nums=[t for b in local for t in NUMBERS.findall(clean(b['text']))]
        risk=context_risk(left,right,boxes,x,y,w,h)
        if not risk and txt in nums and amount(txt) is not None:continue
        if not risk and unit=='待核' and not any(BAD.search(b['text']) or (b['w']>2*w and b.get('score',1)<.95) for b in local):continue
        # Only the signalled area is re-read. Never queue small, unrelated dates.
        if amount(txt) is None and not any(BAD.search(t) for t in nums):continue
        issue=next((v for v in nums if BAD.search(v) and len(v)<=21 and not re.search(r'\d{8,}',v)),'原识别未给出完整读数')
        prior=any(amount(t) is not None for t in nums) or any(
            re.search(r'(?<![0-9,.])[0-9]+(?:\.[0-9]{1,3})?\s*(?:元|份)',clean(b['text'])) for b in local)
        # Search only the leading edge for a long rule, extending well beyond the number.
        X,Y=round(x*im.width/W),round(y*im.height/H)
        ww,hh=round(w*im.width/W),round(h*im.height/H)
        band=cols[max(0,Y-hh):Y+2*hh,X:X+max(1,ww//10)]
        edge=np.flatnonzero((band<140).mean(axis=0)>.87)
        cut=0
        if edge.size:
            cut=round((int(edge[-1])+2)*W/im.width)
            x+=cut;w-=cut
        yield (x,y,w,h,issue,txt,unit,prior,cut,z['score'],risk)

def read_rows(im,boxes,values,size,recognize):
    # Limit candidate count, batches and working memory even on dense financial tables.
    from itertools import islice
    W,H=size
    rows=list(islice(amount_rows(im,boxes,values,size),25))
    crops=[]
    for x,y,w,h,*_ in rows[:24]:
        for l,t,r,b in ((-1,-2,2,1),(-4,-4,5,2),(-2,-8,4,-1),(-4,-6,4,0)):
            crops.append(im.crop((max(0,round((x+l)*im.width/W)),max(0,round((y+t)*im.height/H)),
                    min(im.width,round((x+w+r)*im.width/W)),min(im.height,round((y+h+b)*im.height/H)))))
    results=recognize(crops) if crops else []
    if len(results)!=len(crops):raise ValueError('incomplete crops')
    readings={amount(t) for b in boxes for t in NUMBERS.findall(clean(b['text']))}
    output=[]
    for i,(x,y,w,h,issue,txt,unit,prior,cut,score,risk) in enumerate(rows[:24]):
        good=[clean(v) for v,conf in results[i*4:i*4+4] if conf>=.85 and amount(clean(v)) is not None]
        picks=set(good)
        alt=good[0] if len(picks)==1 else ''
        agree=bool(alt and amount(txt)==amount(alt) and score>=.5 and not cut)
        if agree:
            reading=txt
            note='Vision 与 PP-OCRv6 局部复读同值，待核原页及用途'
        elif len(good)>=2 and alt and (cut or amount(txt) is None):
            reading=alt
            note=('分列后' if cut else '')+'局部复读与整页结果不一致，须人工核对'
        elif amount(txt) is not None and not cut:
            reading=txt
            note='仅 Vision 读数或两次读数冲突，须人工核对'
        else:
            reading=''
            note='数字形态异常，无法可靠复读'
        if risk:
            unit='待核'
            note=risk+'，仅提示影像中的数字，不可直接折元'
        elif reading and reading==issue:continue
        verified=bool(agree and unit!='待核' and not prior and amount(reading) not in readings)
        output.append(dict(x=x,y=y,w=w,h=h,issue=issue,reading=reading,unit=unit,note=note,verified=verified))
    return dict(diagnostics=output,diagnostic_state='超限' if len(rows)>24 else '完成')

def diagnose(data,ext,p,tool,recognize):
    if ext=='.pdf':
        import pypdfium2 as pdf
        with pdf.PdfDocument(data) as doc:
            pg=doc[p['page']-1]
            try:im=pg.render(scale=2650/max(pg.get_size())).to_pil().convert('RGB')
            finally:pg.close()
    else:im=render(data,ext,p['page'])
    return read_rows(im,p['boxes'],vision(tool,im),(p['width'],p['height']),recognize)

def run():
    """Isolated process. Never allow a compiler or model error to drop PP output."""
    import time,fcntl
    header=sys.stdin.buffer.readline(8*1024*1024)
    if not header.endswith(b'\n'):raise ValueError('large hints')
    payload=json.loads(header)
    size=payload['size']
    if payload['ext'] not in ('.pdf','.png','.jpg','.jpeg') or not 0<size<=52428800:raise ValueError('bad input')
    pages=payload['pages']
    if not 1<=len(pages)<=12:raise ValueError('too many pages')
    data=sys.stdin.buffer.read(size+1)
    if len(data)!=size:raise ValueError('short input')
    # Serialize optional work across upload workers. No waiting when busy.
    with Path(__file__).open('rb') as locked:
        try:fcntl.flock(locked,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        tool=vision_tool()
        recognize=pp_recognizer()
        deadline=time.monotonic()+32
        for p in pages:
            if time.monotonic()>deadline:break
            try:d=diagnose(data,payload['ext'],p,tool,recognize)
            except Exception:
                d=dict(diagnostic_state='失败',diagnostics=[])
            print(json.dumps([p['page'],d],ensure_ascii=False),flush=True)

if __name__=='__main__':
    os.umask(0o077)
    run()
