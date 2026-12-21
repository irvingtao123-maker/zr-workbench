"""Offline, content-addressed Vision OCR. No extracted text in logs."""
import tempfile,hashlib,json,os,sys
from pathlib import Path
from support.redacted_copy import _ocr
from support.archive_classification import classify_document
BASE=Path.home()/'Library/Application Support/ZRLocalPG'
def recognize(data,suffix,pages):
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        path=Path(tmp)/('input'+suffix)
        path.write_bytes(data)
        return _ocr(path,pages,BASE)
def batch():
    import psycopg,collections
    from service import verified_file
    path=BASE/'ocr-stage'
    path.mkdir(mode=0o700,exist_ok=True)
    with psycopg.connect(row_factory=psycopg.rows.dict_row) as c:
        c.execute("set transaction read only")
        rows=c.execute("""select filename,sha256,size_bytes,path,classification->>'status' as state
          from zr.version v join zr.location l on l.file=v.id where legacy_id is not null and
          (lower(filename) ~ '[.](jpg|jpeg|png)$' or (lower(filename) like '%%.pdf' and classification->>'status'='unclassified'))
          order by sha256""").fetchall()
    stats=collections.Counter()
    for r in rows:
        ext=Path(r['filename']).suffix.lower()
        k=r['sha256']
        p=path/(k+'.json')
        if not p.exists():
            with verified_file(r) as f:result=recognize(f.read(),ext,[1])
            out={'sha':k,'text':result.get(1,'')}
            tmp=path/(k+'.tmp')
            tmp.write_text(json.dumps(out,ensure_ascii=False))
            tmp.replace(p)
            stats['processed']+=1
            if stats['processed']%30==0:print('processed',stats['processed'],flush=True)
        entry=json.loads(p.read_text())
        group='PDF' if ext=='.pdf' else 'image'
        stats[group]+=1
        if entry['text']:stats[group+' text']+=1
    print(dict(stats),flush=True)
if __name__=='__main__':
    os.umask(0o077)
    batch()
