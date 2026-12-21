from pathlib import Path
import sys,os,json,subprocess,tempfile
from scan_local import BASE
from deployment import OCR_ROOT as ROOT
def pp(data,suffix):
    with tempfile.NamedTemporaryFile(dir=BASE,suffix=suffix) as t:
        t.write(data);t.flush()
        cmd=[str(ROOT/'data/ocr-venv/bin/python'),'-B',str(ROOT/'lib/ppocr_worker.py'),'image',t.name]
        r=subprocess.run(cmd,timeout=150,capture_output=True,env=dict(os.environ,PYTHONPATH='',PADDLE_PDX_CACHE_HOME=str(BASE/'ppcache'),PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK='True'))
        if r.returncode:raise RuntimeError('PP-OCR '+str(r.returncode))
        return json.loads(r.stdout)
if __name__=='__main__':
    import service,psycopg,re
    out=BASE/'pp-compare';out.mkdir(mode=0o700,exist_ok=True)
    with psycopg.connect(row_factory=psycopg.rows.dict_row) as c:
        rows=c.execute("""select distinct on (v.sha256) v.sha256,l.path,l.filename,v.size_bytes,o.text_content,p.amount,p.occurred
          from zr.payment p join zr.relation r on r.dst=p.id join zr.citation c on c.id=r.src join zr.anchor a on a.id=c.anchor_id
          join zr.version v on v.id=a.file join zr.location l on l.file=v.id left join desk.ocr_page o on o.file=v.id and o.page=1
          where c.purpose='去账或受理影像待核' order by v.sha256""").fetchall()
    assert len(rows)==6
    results=[]
    for r in rows:
        with service.verified_file(r) as f:data=f.read()
        dest=out/(r['sha256']+'.json')
        if not dest.exists():dest.write_text(json.dumps(pp(data,Path(r['filename']).suffix)))
        def score(text):
            compact=re.sub(r'[,，\s]','',text)
            return [bool(re.search(r'(?<!\d)'+re.escape(format(r['amount'],'.2f'))+r'(?!\d)',compact)),r['occurred'].strftime('%Y%m%d') in re.sub('[^0-9]','',compact)]
        results.append([score(r['text_content'] or ''),score('\n'.join(x['text'] for x in json.loads(dest.read_text())))])
        print(len(results),results[-1],flush=True)
    Path('pp-verification.json').write_text(json.dumps(results))
