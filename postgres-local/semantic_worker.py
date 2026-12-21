"""Projected, read-only inference. Private keys are loaded by the dedicated transport only."""
import os,sys,collections,concurrent.futures as cf,psycopg,time
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from hub_sync import PROJECT,BASE
from semantic import MODEL,POLICY,input_hash,ask,validate,codes,dump,sha,payload
from govern import document_use,amount_use
def enabled(scope):
    if scope not in ('stock','increment'):return False
    path=BASE/('semantic-'+scope+'.enabled')
    try:
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'r') as f:
            import stat
            st=os.fstat(f.fileno())
            return stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_mode&0o077==0 and f.read(200).strip()==PROJECT+' '+POLICY+' '+MODEL
    except (OSError,UnicodeError):return False
def connect():
    return psycopg.connect(user='zr_extract',row_factory=dict_row,autocommit=True)
def versions(c):
    return c.execute("""select count(*) n,max(v.id::text) last,md5(string_agg(v.id::text,',' order by v.id)) h
       from zr.version v where project_id=%s and not exists(select from zr.version n where n.prior=v.id)""",(PROJECT,)).fetchone()['h']
def collect(c):
    return project_groups(c.execute)
def project_groups(query,active=None,profiles=None):
    from semantic import profile
    seen={}; pools=collections.defaultdict(list)
    docs={}; file_rows=collections.defaultdict(list)
    if active is None:active=query("""select k.fingerprint,k.source,k.data,a.file,a.engine,a.pos,a.offset_start,a.raw,a.amount,a.checks,v.sha256
        from desk.cross_link k join desk.current_amount a on a.id=k.source and a.project_id=k.project_id
        join zr.version v on v.id=a.file and v.project_id=k.project_id
        where not exists(select from desk.member m where m.file=v.id and v.legacy_id is null)
        and not exists(select from zr.location l where l.file=v.id and v.legacy_id is null and l.filename ~* '[.]html?$')
        and k.project_id=%s and k.version='terms-2' and not exists(select from zr.version where prior=v.id)
        order by k.fingerprint""",(PROJECT,))
    for a in active:
        fp=a['fingerprint'];d=a['data']
        if fp in seen:raise ValueError('duplicate key')
        seen[fp]=a;file_rows[a['file'],a['engine']].append(a)
        if a['amount'] and len(d['plans'])==1 and d['status'] not in ('背景或条款','副本目录冲突'):
            a['pool']=(a['amount'],d['plans'][0]);pools[a['pool']].append(a)
    # Evaluate the RLS-filtered calculation files once for the project instead of
    # re-reading every sheet and version for every document. No cross-request cache.
    for r in query("""with sheets as materialized (
         select distinct c.project_id,v.sha256 from zr.calculation c join zr.version v on c.file=v.id
         where c.project_id=%s)
        select e.file,e.engine,e.fragments,e.sha,(s.sha256 is not null) sheet,(ver.legacy_id is null) upload
        from desk.current_extraction e join zr.version ver on (ver.project_id,ver.id)=(e.project_id,e.file)
        left join sheets s on s.project_id=e.project_id and s.sha256=e.sha
        where e.project_id=%s and e.file=any(%s::uuid[])""",(PROJECT,PROJECT,list({k for k,t in file_rows}))):
        key=(r['file'],r['engine'])
        if key not in file_rows:continue
        from page_numbers import region
        p=r['fragments']
        end=len(p)
        while end and p[end-1][2]=='OCR' and region(p[end-1][0]):end-=1
        docs[key]=(p[:end],p)
        p=p[:end]
        role='计算底稿' if r['sheet'] else document_use(''.join(t[1] for t in p[:18]))
        for a in file_rows[key]:
            if a['sha256']!=r['sha']:raise ValueError('version')
            a['role']=role
            a['upload']=r['upload']
    output={}
    for fp,a in seen.items():
        p,all_parts=docs[a['file'],a['engine']]
        j=a['pos'];i=a['offset_start'];raw=a['raw'];role=a['role']
        if j>=len(p):
            # Only the transcribed field label contributes approved terms, never nearby rows.
            kind=a['data']['word']
            p=[[all_parts[j][0],kind+raw,'OCR']]
            j=0;i=len(kind)
            if kind.startswith(('诉请','诉讼请求','起诉状','合同出资','暂计')):role='起诉状'
        elif a['upload']:
            from cloud_table import projected
            p,j=projected(p,a)
        left=(''.join(t[1] for t in p[max(0,j-3):j])+p[j][1][:i])[-50:]
        right=(p[j][1][i+len(raw):]+''.join(t[1] for t in p[j+1:j+4]))[:55]
        usage=amount_use(role,left,right)
        if profiles is not None and a['data']['status']=='产品及金额相符':
            profiles[fp]=(role,usage)
        if role=='计算底稿' and not p[j][0].startswith('SU!C'):usage='上下文待核'
        other={x['role'] for x in pools.get(a.get('pool'),[]) if x['sha256']!=a['sha256']}
        v=validate(profile(a['data'],p,j,i,raw,a['amount'],role,usage,other))
        output[fp]=(a['source'],v,input_hash(v))
    return output
def active_model_count(c):
    # Re-compute current inputs. Old predictions are retained for audit only.
    with c.cursor(row_factory=dict_row) as cur:
        groups=project_groups(cur.execute)
        return len(groups)-len(pending(cur,groups))

def pending(c,groups):
    done={(r['fingerprint'],r['input_hash']):r['source'] for r in c.execute("""select fingerprint,source,input_hash from desk.model_review
              where project_id=%s and policy=%s and model=%s""",(PROJECT,POLICY,MODEL))}
    # A receipt's unique key excludes source. Stop before any billable request on a mismatch.
    if any(done.get((fp,row[-1]),row[0])!=row[0] for fp,row in groups.items()):
        raise ValueError('review source changed')
    return [(fp,*row) for fp,row in groups.items() if (fp,row[-1]) not in done]
def write(c,work,reply,revision):
    answers,batch,response,tokens=reply
    if len(answers)!=len(work):raise ValueError('missing analysis')
    if len({key for key,*_ in work})!=len(work):raise ValueError('duplicate work')
    for (_,_,v,h),answer in zip(work,answers):
        if h!=input_hash(v):raise ValueError('invalid projection')
        codes(answer)
    if batch!=sha(dump(payload([w[2] for w in work]))) or response!=sha(dump(answers)):raise ValueError('hash mismatch')
    with c.transaction(),c.cursor() as cur:
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+PROJECT,))
        if versions(c)!=revision:raise RuntimeError('version changed')
        cur.executemany("""insert into desk.model_review(project_id,fingerprint,source,policy,model,input_hash,batch_hash,response_hash,slot,result)
            values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing""",
            [(PROJECT,fp,source,POLICY,MODEL,key,batch,response,i,Jsonb(answer)) for i,((fp,source,v,key),answer) in enumerate(zip(work,answers),1)])
        if cur.rowcount not in (0,len(work)):raise ValueError('partial batch')
        return cur.rowcount
def infer(work,scope,*,before_send=None):
    for attempt in range(3):
        if not enabled(scope):raise RuntimeError('scope disabled')
        # A revoked document is terminal for this attempt, never a transport error.
        if before_send is not None:before_send()
        try:return ask([item[2] for item in work])
        except Exception as exc:
            if attempt==2 or str(exc) in ('DeepSeek HTTP 401','DeepSeek HTTP 402','DeepSeek HTTP 403'):raise
            time.sleep(2**attempt)
def run(c,mode='check',expected=None):
    if not c.execute("select pg_try_advisory_lock(hashtext('zr_model_batch')) ok").fetchone()['ok']:raise RuntimeError('busy')
    try:
        revision=versions(c)
        groups=collect(c)
        if expected is not None and len(groups)!=expected:raise ValueError('组数变化')
        todo=pending(c,groups)
        print('validated',len(groups),'pending',len(todo),'policy',POLICY,'model',MODEL,flush=True)
        if not todo or mode=='check':return len(todo)
        if c.info.dbname!='zr_workbench':raise RuntimeError('non-live database')
        scope='increment' if mode=='watch' else 'stock'
        if not enabled(scope):raise RuntimeError('scope disabled')
        if mode=='pilot':todo=todo[:8]
        elif mode not in ('all','watch'):raise ValueError('mode')
        batches=[todo[i:i+32] for i in range(0,len(todo),32)]
        count=0;tokens=0;started=time.monotonic()
        # Bound in-flight requests. Commit only on complete valid batches, stop scheduling on fatal errors.
        with cf.ThreadPoolExecutor(max_workers=5) as pool:
            while batches:
                if revision!=versions(c):raise RuntimeError('version changed')
                work,batches=batches[:5],batches[5:]
                futures={pool.submit(infer,b,scope):b for b in work}
                for fut in cf.as_completed(futures):
                    b=futures[fut]
                    try:reply=fut.result()
                    except (ValueError,KeyError,TypeError,IndexError):
                        if len(b)==1:raise
                        n=len(b)//2
                        batches.extend([b[:n],b[n:]])
                        continue
                    count+=write(c,b,reply,revision)
                    tokens+=reply[-1]
                print('committed',count,'of',len(todo),'tokens',tokens,'elapsed',round(time.monotonic()-started),flush=True)
        left=len(pending(c,groups))
        print('pending',left,flush=True)
        return left
    finally:c.execute("select pg_advisory_unlock(hashtext('zr_model_batch'))")
if __name__=='__main__':
    os.umask(0o077)
    with connect() as c:
        mode=sys.argv[1] if len(sys.argv)>1 else 'check'
        run(c,mode,5171 if mode in ('pilot','all') else None)
