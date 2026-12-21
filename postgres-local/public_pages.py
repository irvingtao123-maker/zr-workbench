"""Evidence-only index. No access to the workbook, case data or answer keys."""
import gzip,html,re,hashlib,json,os
from pathlib import Path
from io import BytesIO
ROOT=Path(os.getenv('ZR_PUBLIC_ROOT',Path(__file__).resolve().parent.parent))
CACHE=ROOT/'outputs'/'产品调查证据库'
def pages(data):
    if data.startswith(b'%PDF'):
        import pypdfium2 as pdf
        doc=pdf.PdfDocument(data)
        try:
            for page in doc:
                try:
                    with_text=page.get_textpage()
                    yield with_text.get_text_bounded()
                except Exception:yield ''
                finally:page.close()
        finally:doc.close()
    else:
        s=data.decode('utf8','replace')
        yield html.unescape(re.sub('<[^>]+>',' ',re.sub(r'<(script|style)\b.*?</\1>','',s,flags=re.S|re.I)))
def clean(t):return re.sub(r'\s+','',t).replace('\x00','')
def index():
    CACHE.mkdir(mode=0o700,parents=True,exist_ok=True)
    roots=[ROOT/'outputs'/s for s in ['中融信托公开资料核查-20261210/公开资料原文','中融公开投向深查-20261211/专项原文']]
    counts=[0]*4
    for root in roots:
        for f in sorted(root.rglob('*')):
            if f.suffix.lower() not in ('.pdf','.html') or f.is_symlink() or not f.is_file():continue
            data=f.read_bytes()
            digest=hashlib.sha256(data).hexdigest()
            dest=CACHE/(digest+'.gz')
            if dest.exists():continue
            try:
                texts=[clean(t) for t in pages(data)]
                with gzip.open(dest.with_suffix('.part'),'wt') as out:json.dump([str(f.relative_to(ROOT)),texts],out,ensure_ascii=False)
                dest.with_suffix('.part').replace(dest)
                counts[0]+=1;counts[1]+=len(texts);counts[2]+=sum(len(t)<15 for t in texts)
            except Exception:counts[3]+=1
            if counts[0]%100==0:print(counts,flush=True)
    print(counts)
if __name__=='__main__':index()
