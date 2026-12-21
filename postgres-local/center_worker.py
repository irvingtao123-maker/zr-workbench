import service,claims,psycopg,collections,sys,os,json,time,re
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from center_parse import ENGINE,fragments,extract,MODEL,suggest,classify_document
from hub_sync import PROJECT
from pathlib import Path

def checks(c):
    def rows(q):return c.execute(q).fetchall()
    def read(k):
        r=c.execute('select path,sha256,size_bytes from zr.location l join zr.version v on v.id=l.file where v.id=%s',(k,)).fetchone()
        return r,service.verified_file(r)
    result=claims.evaluate(rows,read)
    mapping=collections.defaultdict(dict)
    for l in result['lines']:
        i=l['seq']
        def add(k,pos,kind,amount):
            if pos in mapping[k]:raise ValueError('duplicate')
            mapping[k][pos]=dict(seq=i,kind=kind,amount=amount,checks=l['flags'])
        add(l['file'],f"表1行{l['row1']}列2",'申报金额',l['amount'])
        for j,(name,col) in enumerate([('本金',2),('利息',3),('诉讼费',6)]):
            add(l['file'],f"表2行{l['row2']}列{col}",name,l[['principal','interest','fee'][j]])
        for book in l['checks']:
            n=re.search(r'A(\d+)',book['cell'])[1]
            add(book['file'],'SU!J'+n,'底稿利息',book['interest'])
    return mapping,result['totals']

def upload_amounts(parts,held):
    """Use the same denomination boundaries as the managed cloud source."""
    import cloud_table
    risks=cloud_table.index(parts,lambda _:())
    for row in extract(parts,{},held=held,flag_foreign_headers=True):
        pos,start,raw,kind,unit,amount,seq,checks=row
        text=parts[pos][1]
        evidence,_=cloud_table.projected(parts,dict(pos=pos,checks=checks))
        if (risks.get(pos,((),False))[1]
                or (evidence is not parts and cloud_table.foreign(evidence[0][1]))
                or cloud_table.foreign(text[max(0,start-18):start+len(raw)+12])):
            yield (pos,start,raw,kind,'币种待核',None,seq,checks+['币种待复核'])
        else:
            yield row

def process(c,r,mapping,cache):
    k=r['id'];sha=r['sha256']
    issues=[]
    cat=r['classification']
    import case_store,case_jobs
    if r['space']=='原件库':
        with case_store.fetch(c.info.dbname,sha,r['size_bytes']) as stream:
            ext=Path(r['filename']).suffix.lower()
            if ext=='.pdf':data=Path(stream.name)
            elif ext in ('.txt','.html','.htm'):
                data=stream.read(16*1024**2)
                if len(data)<r['size_bytes']:
                    issues.append('超出文本解析上限，仅提取开头')
                    if ext=='.txt':data=data.decode('utf-8-sig','ignore').encode()
                if b'\x00' in data:raise ValueError('invalid text')
            elif r['size_bytes']>50*1024**2:raise ValueError('请转换为 PDF 或拆分文档')
            else:data=stream.read()
    elif r['space']=='上传库':
        data=c.execute('select body from desk.content where file=%s',(k,)).fetchone()['body']
        if claims.sha(data)!=sha:raise ValueError('hash')
    else:
        with service.verified_file(r) as f:data=f.read()
    key=sha,Path(r['filename']).suffix.lower()
    scans=None
    if not r['legacy_id']:
        import pp_intake
        cached=pp_intake.page_cache(sha,1) if c.info.dbname.startswith('zr_project_') and key[1] in ('.jpg','.jpeg','.png') else None
        scans={1:cached} if cached else (case_jobs.scan(c,r,data) if key[1]=='.pdf' else pp_intake.infer(data,key[1]))
    if key not in cache:
        ocr={x['page']:x['text_content'] for x in c.execute('select page,text_content from desk.ocr_page where file=%s',(k,))}
        parts=[]
        try:
            length=0
            for loc,text,mode in fragments(data,r,ocr,issues,False,scans):
                clean=text.replace(chr(0),'').strip()
                if not clean:continue
                length+=len(clean)
                if length>4000000 or len(parts)>=100000:issues.append('超出容量，部分解析');break
                parts.append([loc,clean,mode])
        except Exception as e:issues.append('需人工转换 · '+type(e).__name__)
        sample='\n'.join(x[1] for x in parts[:150])[:12000]
        hint=classify_document('解析稿.txt',sample.encode()) if sample else {}
        try:ai=suggest(sample,True) if sample and r['legacy_id'] else ''
        except Exception:
            ai=''
            issues.append('本地模型暂不可用，已采用规则分类')
        if ocr.get(1) and r['legacy_id']:
            ai=suggest(ocr[1],True) or ai
        cache[key]=parts,issues,hint,ai
    parts,issues,hint,ai=cache[key]
    code=cat.get('code') or hint.get('code')
    if k in mapping:code='0401'
    category=dict(code=code,suggestions=list(dict.fromkeys(([ai] if ai else [])+(hint.get('candidates') or [])+(cat.get('candidates') or [])))[:4],
                  ai=ai,model=MODEL if ai else None,source='申报模板' if k in mapping else '原卷分类' if cat.get('code') else '解析文本' if code else '待人工确认')
    from page_numbers import prepare
    parts,issues,held=prepare(parts,scans,issues)
    if not r['legacy_id']:
        import filing
        if cat.get('rules')==1:
            decision=cat  # Already validated at cloud intake. Do not bill twice.
        else:
            source=c.execute("""select path,member from (
                 select path,false member,created from desk.delivery where file=%s
                 union all select path,true,null from desk.member where file=%s
                 ) a order by member,created,path limit 1""",(k,k)).fetchone()
            decision=filing.classify(source['path'] if source else r['filename'],parts,scans,allow_model=c.info.dbname=='zr_workbench' and key[1] not in ('.html','.htm') and not (source and source['member']))
            if (decision['status']!='classified' and cat.get('status')=='classified' and not filing.BLOCK.search(r['filename'])
                    and not r['filename'].lower().endswith('.zip') and decision.get('code') in (None,cat['code']) and parts):
                decision=cat
            if key[1]=='.pdf' and case_jobs.sections(c,k,parts):
                decision=dict(decision,code=None,status='unclassified',reason='含多种文书，请按页段核对')
            c.execute('''insert into desk.auto_filing(project_id,file,sha,decision)
              values(%s,%s,%s,%s) on conflict do nothing''',(PROJECT,k,sha,Jsonb(decision)))
        category.update(code=decision.get('code'),suggestions=decision.get('candidates',[]),source=decision.get('reason'))
    state='待转换' if not parts else '部分解析' if any(s.startswith(('第','需人工','超出')) for s in issues) else '已解析'
    amounts=list(extract(parts,mapping.get(k,{}),held=held) if r['legacy_id']
                 else upload_amounts(parts,held))
    if sum(x[6]!=None for x in amounts)!=len(mapping.get(k,{})):raise ValueError('missing anchor')
    if scans is not None:
        if c.execute('select 1 from zr.version where prior=%s',(k,)).fetchone():raise ValueError('superseded')
        for n,page in scans.items():
            c.execute('insert into desk.pp_page(project_id,file,sha,page,width,height,boxes) values(%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',
                (PROJECT,k,sha,n,page['width'],page['height'],Jsonb(page['boxes'])))
    c.execute('insert into desk.extraction(project_id,file,engine,sha,state,category,fragments,issues) values(%s,%s,%s,%s,%s,%s,%s,%s)',
              (PROJECT,k,ENGINE,sha,state,Jsonb(category),Jsonb(parts),Jsonb(issues)))
    with c.cursor() as cur:
        cur.executemany("""insert into desk.amount_candidate(project_id,file,engine,pos,offset_start,raw,kind,unit,amount,seq,checks)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",[(PROJECT,k,ENGINE,*a[:-1],Jsonb(a[-1])) for a in amounts])

    if scans is not None:
        pp_intake.index(c,k,PROJECT,data,key[1],parts,scans)
        if key[1]=='.zip':
            from recover import supplement
            supplement(c,r,data)

def run(initial=False):
    with psycopg.connect(row_factory=dict_row,autocommit=True,user=None if initial else 'zr_extract') as c:
        return ingest(c,initial)

def ingest(c,initial=False):
    if not c.execute("select pg_try_advisory_lock(hashtext('center_local')) ok").fetchone()['ok']:return
    if not initial:
        from case_jobs import expand
        expand(c)
    rows=c.execute("""select v.*,l.filename,l.path,l.space from zr.version v join zr.location l on l.file=v.id
        where v.project_id=%s and not exists(select from desk.extraction e where e.file=v.id and e.engine=%s)
        and not exists(select from zr.version n where n.prior=v.id)
        and (v.legacy_id is not null or lower(l.filename) not like '%%.zip') and (v.legacy_id is null or %s) order by v.sha256""",(PROJECT,ENGINE,initial)).fetchall()
    if not initial:
        from intake import process_queue
        return process_queue(c,rows,process)
    if not rows:return
    mapping={}
    if initial:
        c.execute('set search_path=pg_catalog,zr')
        mapping,totals=checks(c)
        print(totals,flush=True)
    cache={}
    for i,r in enumerate(rows):
        try:
            with c.transaction():process(c,r,mapping,cache)
        except Exception as e:
            if initial:raise
            print('待重试',type(e).__name__,flush=True)
        if len(cache)>45:cache.clear()
        if i%100==0:print('processed',i,flush=True)
    print('processed',len(rows),flush=True)

if __name__=='__main__':
    if 'initial' in sys.argv:run(True)
    else:
        while True:
            try:
                run()
                from intake import analyze
                analyze()
            except Exception as e:print('暂停',type(e).__name__,flush=True)
            if 'watch' not in sys.argv:break
            time.sleep(40)
