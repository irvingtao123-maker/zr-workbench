"""Resumable worker. Only authorized internal filings persist. SQL trigger owns enqueue and retirement."""
import time,sys,os
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from hub_sync import PROJECT
import cloud_source,cloud_pipeline,semantic,semantic_worker

LIVE="""j.project_id=%(p)s AND j.fid=f.fid AND j.project_id=f.project_id AND f.project_id=b.project_id
 AND b.healthy AND b.checked>clock_timestamp()-interval '150 seconds'
 AND f.state='正常' AND f.local_id IS NULL
 AND (j.rev,j.sha,j.path,j.etag,j.bytes)=(f.rev,f.sha,f.path,f.etag,f.bytes)
 AND EXISTS(SELECT FROM unnest(f.acl) u WHERE b.members->u->>0 IN ('admin','lawyer')
            AND b.members->u->>1 IN ('manager','editor') AND u<>b.scope->>3)"""
class Retired(Exception):pass
def claim(c):
    return c.execute("""WITH take AS (
     SELECT j.id,b.scope FROM hub.job j,hub.file f,hub.binding b WHERE """+LIVE+"""
      AND j.state IN ('排队中','待重试','处理中') AND j.due<=clock_timestamp()
      ORDER BY j.due,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED)
     UPDATE hub.job q SET state='处理中',touched=clock_timestamp(),
       due=clock_timestamp()+interval '30 minutes',lease=gen_random_uuid()
     FROM take WHERE q.id=take.id RETURNING q.*,take.scope""",dict(p=PROJECT)).fetchone()
def auth(r):
    return dict(p=PROJECT,id=r['id'],lease=r['lease'])
def current(c,row):
    if not c.execute("""select 1 from hub.job j,hub.file f,hub.binding b where """+LIVE+
        """ and j.id=%(id)s and j.lease=%(lease)s""",auth(row)).fetchone():raise Retired()
def save(c,row,stage,summary,doc):
    state='已完成' if stage=='结束' else '排队中'
    item=c.execute("""update hub.job j set state=%(state)s,stage=%(stage)s,lease=null,
     detail='',summary=%(summary)s,extraction=%(doc)s,due=clock_timestamp(),touched=clock_timestamp(),attempts=0
     from hub.file f,hub.binding b where """+LIVE+"""
     and j.id=%(id)s and j.lease=%(lease)s returning j.id""",
     dict(auth(row),state=state,stage=stage,summary=Jsonb(summary),doc=Jsonb(doc))).fetchone()
    if not item:raise Retired()
def failed(c,row,why,permanent=False):
    stop=permanent or row['attempts']>=3
    c.execute("""UPDATE hub.job SET state=%(state)s,lease=null,attempts=attempts+1,detail=%(why)s,
        touched=clock_timestamp(),due=clock_timestamp()+interval '40 seconds'*(1<<least(attempts,4))
        WHERE project_id=%(p)s and id=%(id)s and lease=%(lease)s""",
        dict(auth(row),state='需处理' if stop else '待重试',why=why))
def read_bills(c):
    with semantic_worker.connect() as source:
        if source.info.dbname!=c.info.dbname:raise RuntimeError('scope')
        return source.execute("""select seq,label,amount,principal,interest,fee from zr.line
         where project_id=%s order by seq""",(PROJECT,)).fetchall()
def is_excluded(c,row):
    return c.execute("""select exists(select from hub.excluded where project_id=%s and sha=%s) or
        exists(select from hub.event where project_id=%s and snapshot->>'sha'=%s
          and snapshot->>'path' ~* %s) skip""",
        (PROJECT,row['sha'],PROJECT,row['sha'],cloud_pipeline.exclusion()+'|试用|测试|演练|ZR[-_ ]?QA|SYNTHETIC|FIXTURE|SAMPLE')).fetchone()['skip']
def duplicate(c,row):
    return c.execute("""select exists(select from zr.version where project_id=%s and sha256=%s)
        or exists(select from hub.job q join hub.job j on q.project_id=j.project_id and q.sha=j.sha and q.id<>j.id
        join hub.file f on f.project_id=j.project_id and f.fid=j.fid
        join hub.file f2 on f2.project_id=q.project_id and f2.fid=q.fid
        where j.id=%s and f.acl=f2.acl and (q.summary->>'policy')='DeepSeek V4 Pro') dupe""",
        (PROJECT,row['sha'],row['id'])).fetchone()['dupe']
def reuse(row,s,doc):
    if s['policy']!='等待脱敏判读' or not row.get('receipt_cache'):return
    for a in doc['amounts']:
        previous=row['receipt_cache'].get(a['fp'])
        if not previous or previous.get('model')!=semantic.MODEL:continue
        if previous.get('input')!=semantic.input_hash(cloud_pipeline.features(doc,a)):continue
        if not all(previous.get(k) in values for k,values in zip(('kind','link','next','risk'),semantic.ENUMS)):continue
        if not all(isinstance(previous.get(k),str) and len(previous[k])==64 for k in ('batch','response')):continue
        a['review']=previous
    s['reused']=s['reviewed']=sum('review' in a for a in doc['amounts'])
    if s['reviewed']==len(doc['amounts']):s['policy']='DeepSeek V4 Pro'
def analyze(c,row,reader,do_infer):
    doc=row['extraction'];s=row['summary']
    if not all((doc,s,s.get('recognized'))) or s.get('policy')!='等待脱敏判读':raise ValueError('invalid job')
    if is_excluded(c,row) or duplicate(c,row):
        s['policy']='本地处理'
        save(c,row,'结束',s,doc);return
    # No inference for restored databases. Tests use an injected closed, offline stub.
    if do_infer is semantic_worker.infer:
        if c.info.dbname!='zr_workbench':raise RuntimeError('offline')
        if not semantic_worker.enabled('increment'):raise RuntimeError('authorization paused')
    batch=[a for a in doc['amounts'] if 'review' not in a][:32]
    if not batch:raise ValueError('empty')
    vectors=[cloud_pipeline.features(doc,a) for a in batch]
    digest=semantic.sha(semantic.dump(semantic.payload(vectors)))
    def verify_current():
        reader(row,probe=True)
        current(c,row)
    work=[(None,None,v,None) for v in vectors]
    if do_infer is semantic_worker.infer:
        receipt=do_infer(work,'increment',before_send=verify_current)
    else:
        verify_current()
        receipt=do_infer(work,'increment')
    answers,query_hash,result_hash,_=receipt
    if len(answers)!=len(batch) or query_hash!=digest or result_hash!=semantic.sha(semantic.dump(answers)):raise ValueError('receipt')
    for i,(a,v,ans) in enumerate(zip(batch,vectors,answers),1):
        a['review']=dict(**semantic.codes(ans),input=semantic.input_hash(v),batch=query_hash,response=result_hash,slot=i,model=semantic.MODEL)
    s['reviewed']=sum('review' in a for a in doc['amounts'])
    if s['reviewed']==len(doc['amounts']):s['policy']='DeepSeek V4 Pro'
    reader(row,probe=True)
    save(c,row,'结束' if s['policy']=='DeepSeek V4 Pro' else '判读',s,doc)
def run_one(c,reader=cloud_source.read,load_bills=read_bills,do_infer=semantic_worker.infer):
    row=claim(c)
    if not row:return False
    try:
        if row['stage']=='判读':
            analyze(c,row,reader,do_infer)
        else:
            if not 0<row['bytes']<=cloud_source.LIMIT:
                raise cloud_pipeline.NeedsReview('文件为空或超过 50 MiB，请分卷')
            data=reader(row)
            current(c,row)
            dupe=duplicate(c,row)
            s,doc=cloud_pipeline.parse(row,data,load_bills(c),excluded=is_excluded(c,row) or dupe)
            import filing
            def verify_filing():
                reader(row,probe=True)
                current(c,row)
                if is_excluded(c,row):raise Retired()
            decision=filing.classify(row['path'],doc['parts'],doc['pages'],
                allow_model=c.info.dbname=='zr_workbench' and s['policy']!='本地处理' and s['recognized'],
                verify=verify_filing)
            s['filing']=decision
            if decision['status']=='classified':
                s.update(code=decision['code'],category=filing.model.CATEGORIES[decision['code']])
                s['issues']=[x for x in s['issues'] if x!='文种需要人工确认']
            reuse(row,s,doc)
            if dupe:s['issues'].append('相同内容已在项目中登记，不能重复计入')
            reader(row,probe=True)
            save(c,row,'判读' if s['policy']=='等待脱敏判读' else '结束',s,doc)
    except Retired:
        # No lease, no write. If only the scan is stale, recovery will resume after it is healthy.
        c.execute("""update hub.job set state='排队中',due=clock_timestamp(),lease=null where
            project_id=%(p)s and id=%(id)s and lease=%(lease)s""",auth(row))
    except cloud_pipeline.NeedsReview as e:
        failed(c,row,str(e),True)
    except Exception as error:
        print('处理暂停',row['stage'],type(error).__name__,getattr(error,'sqlstate',''),flush=True)
        if isinstance(error,cloud_source.Unavailable):msg='原件、版本或权限待重新核对'
        elif row['stage']=='判读':msg='判读未完成，请核对授权、连接或可用额度'
        else:msg='请核对文件格式、清晰度和识别服务'
        failed(c,row,msg)
    return True

def loop(watch):
    import auto_copy,delivery
    with psycopg.connect(user='zr_sync',autocommit=True,row_factory=dict_row) as c:
        if c.info.dbname!='zr_workbench':raise RuntimeError('not live')
        if not c.execute('select pg_try_advisory_lock(hashtextextended(%s,0)) locked',('cloud-input'+PROJECT,)).fetchone()['locked']:return
        # The session owns the only worker lock. No live predecessor can commit with these leases.
        c.execute("update hub.job set state='排队中',due=now(),lease=null where project_id=%s and state='处理中'",(PROJECT,))
        while True:
            sent=delivery.relocate_one(c) or delivery.process(c)
            if not auto_copy.process(c) and not run_one(c) and not sent:
                if not watch:return
                time.sleep(5)
if __name__=='__main__':
    os.umask(0o077)
    watch=sys.argv[1:]==['watch']
    while True:
        try:loop(watch);break
        except Exception as e:
            print('服务等待恢复',type(e).__name__,getattr(e,'sqlstate',''),flush=True)
            if not watch:raise SystemExit(1)
            time.sleep(15)
