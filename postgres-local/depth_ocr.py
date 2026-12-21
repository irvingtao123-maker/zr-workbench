from public_pages import *
from scan_local import recognize
import csv
def scan():
 ids=set()
 for r in csv.DictReader(next((ROOT/'outputs').glob('*十款*/检索记录/01*')).open(encoding='utf-8-sig')):
    if '厚熙108号' in clean(r['文件名或目录题名']) or '融盈安泰356号' in clean(r['文件名或目录题名']):ids.add(r['SHA256'])
 total=0
 for sha in sorted(ids):
    f=CACHE/(sha+'.gz')
    if not f.exists():continue
    with gzip.open(f,'rt') as fp:name,pg=json.load(fp)
    if not name.endswith('.pdf'):continue
    todo=[i for i,t in enumerate(pg,1) if len(t)<15]
    if not todo:continue
    data=(ROOT/name).read_bytes()
    if hashlib.sha256(data).hexdigest()!=sha:raise ValueError()
    ocr=recognize(data,'.pdf',todo)
    for i,text in ocr.items():
        if i in todo and clean(text):pg[i-1]=clean(text);total+=1
    with gzip.open(f.with_suffix('.tmp'),'wt') as fp:json.dump([name,pg],fp,ensure_ascii=False)
    f.with_suffix('.tmp').replace(f)
    (CACHE/(sha+'.ocrpages')).write_text(json.dumps(list(ocr)))
    print(name[-35:],len(todo),total,flush=True)
if __name__=='__main__':scan()
