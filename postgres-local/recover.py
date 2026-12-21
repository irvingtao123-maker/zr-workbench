"""Recover old missing page text and resolve ZIP members by hash without extracting to disk."""
from pathlib import Path
from collections import Counter
from psycopg.types.json import Jsonb
from hub_sync import PROJECT
import zipfile,io,re,hashlib,service,semantic_worker
from center_parse import extract
def contents(data):
    items=[]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos=[x for x in z.infolist() if not x.is_dir()]
        if len(infos)>3000 or sum(x.file_size for x in infos)>128*1024**2:raise ValueError('ZIP limit')
        for i,x in enumerate(infos,1):
            if x.flag_bits&1 or x.file_size>52428800:raise ValueError('restricted')
            items.append(dict(item=i,sha=hashlib.sha256(z.read(x)).hexdigest()))
    return items
def supplement(c,r,data=None):
    ext=Path(r['filename']).suffix.lower()
    file=r['id']
    items=[]
    if ext=='.zip':
        if data is None:
            with service.verified_file(r) as f:data=f.read()
        items=contents(data)
        label='压缩包核对'
    else:
        if not r['legacy_id']:return
        missing=set()
        for issue in r['issues']:
            m=re.match(r'第(\d+)页文字不足',issue)
            if m:missing.add(int(m[1]))
        for p in c.execute('select page,boxes from desk.pp_page where file=%s and sha=%s order by page',(file,r['sha256'])):
            n=p['page']
            if r['state']!='待转换' and n not in missing:continue
            parts=[[f"第{n}页 · 行{i+1}",b['text'],'OCR'] for i,b in enumerate(p['boxes'])]
            hits=[dict(idx=x[0],raw=x[2],unit=x[4],kind=x[3],amount=None if x[5] is None else str(x[5])) for x in extract(parts,{})]
            items.append(dict(page=n,boxes=len(parts),hits=hits))
        if not items:return
        label='复读补充' if any(x['boxes'] for x in items) else '原页待查'
    c.execute("""insert into desk.recovery(project_id,file,sha,label,items) values(%s,%s,%s,%s,%s)
        on conflict do nothing""",(PROJECT,file,r['sha256'],label,Jsonb(items)))
def run():
    with semantic_worker.connect() as c,c.transaction():
        data=c.execute("""select v.id,v.legacy_id,v.size_bytes,v.sha256,l.filename,l.path,e.issues,e.state
           from zr.version v join zr.location l on v.id=l.file join desk.extraction e on v.id=e.file and v.sha256=e.sha
           where v.project_id=%s and v.legacy_id is not null and e.state!='已解析'
           and not exists(select from zr.version newer where newer.prior=v.id)
           and not exists(select from desk.recovery where file=v.id)""",(PROJECT,)).fetchall()
        for r in data:
            with service.verified_file(r) as f:supplement(c,r,f.read() if r['filename'].lower().endswith('.zip') else None)
        active={r['sha256'] for r in c.execute('select sha256 from zr.version v where project_id=%s and not exists(select from zr.version n where n.prior=v.id)',(PROJECT,))}
        counts=Counter()
        for r in c.execute("select label,items from desk.recovery where project_id=%s",(PROJECT,)):
            counts[r['label']]+=1
            for item in r['items']:
                if 'sha' in item:
                    counts['zip_members']+=1
                    counts['existing']+=item['sha'] in active
                else:
                    counts['pages']+=1
                    counts['empty']+=not item['boxes']
                    counts['amount_hints']+=len(item['hits'])
        print(counts)
if __name__=='__main__':run()
