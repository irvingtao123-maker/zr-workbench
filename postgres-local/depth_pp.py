import sys
import pp_batch
sys.path.insert(0,str(pp_batch.ROOT/'lib'))
from public_pages import *
import pp_fast
if __name__=='__main__':
 run=pp_fast.setup()
 for f in sorted(CACHE.glob('*.ocrpages')):
    source=f.with_suffix('.gz')
    with gzip.open(source,'rt') as fp:n,pg=json.load(fp)
    data=(ROOT/n).read_bytes()
    if hashlib.sha256(data).hexdigest()!=f.stem:raise ValueError()
    for i in range(1,len(pg)+1):
        dest=CACHE/(f.stem+'-'+str(i)+'.boxes')
        if not dest.exists():dest.write_text(json.dumps(run(pp_batch.render(data,'.pdf',i)),ensure_ascii=False))
        text=clean(''.join(b['text'] for b in json.loads(dest.read_text())))
        if len(text)>len(pg[i-1]):pg[i-1]=text
    with gzip.open(source.with_suffix('.writing'),'wt') as fp:json.dump([n,pg],fp,ensure_ascii=False)
    source.with_suffix('.writing').replace(source)
    print(n[-24:],len(pg),flush=True)
