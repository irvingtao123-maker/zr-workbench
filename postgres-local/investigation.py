import gzip
"""Local-only project investigation. Public sources only, independent of accounting."""
import json,time,logging,threading,hashlib,re,collections,datetime,os
import psycopg
from psycopg.types.json import Jsonb
from flask import request,g,abort,send_file
from probe8 import ROOT,CACHE,clean,discover,follow,docs
from pathlib import Path
BASE=Path.home()/"Library/Application Support/ZRLocalPG/projects"
import deepseek_local,public_cn
def prepare(c):
    import depth_worker
    depth_worker.prepare(c)
    c.execute("""create table if not exists desk.research_archive(section text,seq integer,payload jsonb not null,primary key(section,seq));
    create table if not exists desk.research_run(id bigserial primary key,product text not null,started timestamptz default now(),status text default '排队中',result jsonb);
    create unique index if not exists research_pending on desk.research_run(product) where status in ('排队中','调查中');
    create table if not exists desk.research_source(sha text primary key,title text not null,pages int);
    revoke all on desk.research_run,desk.research_archive,desk.research_source from public;
    create or replace function desk.investigate_uploaded() returns trigger language plpgsql security definer
    set search_path=pg_catalog as $$begin
       if new.data->>'kind' in ('合同','报告') and exists(select from desk.research_archive
         where section='产品总表' and replace(split_part(payload->'values'->>0,'·',1),' ','')=new.data->>'product')
         and not exists(select from desk.research_run where product=new.data->>'product' and started>now()-interval '3 minutes')
       then insert into desk.research_run(product) values(new.data->>'product') on conflict do nothing;
       end if;
       return new;
    end$$;
    create or replace trigger investigate_uploaded after insert on desk.origin_record for each row execute function desk.investigate_uploaded();
    grant select on desk.research_run,desk.research_archive,desk.research_source to zr_web;
    grant insert(product) on desk.research_run to zr_web;
    grant usage on sequence desk.research_run_id_seq to zr_web""")
def products(c):
    if os.getenv('ZR_RESEARCH_WORKER')=='1':
        return {r[0] for r in c.execute("select product from desk.research_scope")}
    from origins import REV
    return {r[0] for r in c.execute("""select distinct r.data->>'product' from desk.origin_record r join zr.version v on v.id=r.file
        where r.rev=%s and r.data->>'kind'='合同' and not exists(select from zr.version n where n.prior=v.id)
        and exists(select from desk.delivery y where y.file=v.id and not exists(select from desk.removal z where (z.project_id,z.path)=(y.project_id,y.path) and z.desired<>'恢复'))""",(REV,))}
def load():
    name=(BASE/'active-project').read_text().strip()
    if not re.fullmatch('zr_project_[a-f0-9]{12}',name):raise ValueError()
    path=next((ROOT/'outputs').glob('*全产品档案*/*产品档案.html'))
    data=json.loads(path.read_text().split('id="bookdata">')[1].split('</script>')[0])
    with psycopg.connect(dbname=name) as c:
        prepare(c)
        print(products(c),flush=True)
        with c.cursor() as cur:
            for t in data:
                cur.executemany('insert into desk.research_archive values(%s,%s,%s) on conflict(section,seq) do update set payload=excluded.payload',
                    [(t['title'],i,Jsonb(dict(values=r['v'],link=r.get('link',''),heads=t['heads']))) for i,r in enumerate(t['rows'])])
            cur.executemany('insert into desk.research_source values(%s,%s,%s) on conflict do nothing',[(sha,n,len(pg)) for sha,n,pg in docs()])
        print(c.execute('select count(*),sum(pages) from desk.research_source').fetchone())
def allowed(c):
    return {clean(v[0].split('·')[0]) for v in c.execute("select payload->'values'->>0 from desk.research_archive where section='产品总表'")}
def plan(seeds,edges):
    options={}
    for s in seeds:
        valid=[x for x in edges[s] if re.fullmatch(r'[\u4e00-\u9fa5]{2,4}\d{1,4}号',x) and not re.search('公告|证券|年度|办公|信托第',x)]
        options[s]=sorted(valid,key=lambda x:(abs(edges[s][x][1]-edges[s][x][2]),x))[:24]
    terms=collections.defaultdict(list)
    mode='本地排序'
    try:
        if any(options.values()):
            picked=deepseek_local.answer('仅在给定的公开产品简称候选中为每个入口挑选最多三个值得继续查上下层持仓的词，不推断资产归属。只返回 JSON 对象，键为入口，值为候选词数组。'+json.dumps(options,ensure_ascii=False))
            for s in seeds:
                for k in picked.get(s,[])[:3]:
                    if k in options[s] and s not in terms[k]:terms[k].append(s)
            if terms:mode='DeepSeek 候选排序'
    except Exception:mode='模型不可用，已用本地排序'
    for s in seeds:
        if not any(s in t for t in terms.values()):
            for k in options[s][:3]:terms[k].append(s)
    return terms,mode
def run(c,jobs):
    from regional8 import merged,court
    case=court()
    seeds=[x[1] for x in jobs]
    first,edges=discover(seeds)
    terms,mode=plan(seeds,edges)
    nexts=follow(terms,edges,first)
    from probe8 import holder_follow
    holders=holder_follow(first)
    extra=[]
    for i,s in jobs:
        try:
            web=public_cn.research(s,allowed_terms={s})
        except Exception as e:
            web=dict(sources=[],notices=['巨潮检索失败，待重查'],complete=False)
        def best(items):
            result=[];seen=set()
            for x in sorted(items,key=lambda a:-a['score']):
                if x['sha'] in seen:continue
                result.append(x);seen.add(x['sha'])
                if len(result)>=24:break
            return result
        official=merged(s)
        result=dict(holders=holders.get(s,[])[:80],official=official,court=case,first=best(first[s]),more=best(nexts[s]),terms=[k for k in terms if s in terms[k]],
            mode=mode,web=web,count=len(first[s]),documents=len(set(x['sha'] for x in first[s])))
        extra.extend((s,x['term'],x['via']) for x in result['more'])
        c.execute('update desk.research_run set result=%s where id=%s',(Jsonb(result),i))
        if __name__!='__main__':logging.info('public search completed')
    import depth_worker
    depth_worker.sweep(c)
    depth_worker.build(c,extra)
    c.execute("update desk.research_run set status='部分检索' where id=any(%s)",([i for i,s in jobs],))
def tick(name):
    with psycopg.connect(dbname=name,autocommit=True) as c:
        if not c.execute("select pg_try_advisory_lock(hashtext('investigation8'))").fetchone()[0]:return
        approved=allowed(c)&products(c)
        c.execute("update desk.research_run set status='已暂停' where status in ('排队中','调查中') and not(product=any(%s::text[]))",(list(approved),))
        if not approved:return
        c.execute("update desk.research_run set status='中断' where status='调查中'")
        for p in sorted(approved):
            c.execute("""insert into desk.research_run(product) select %s where not exists
                (select 1 from desk.research_run where product=%s and started>now()-interval '7 days') on conflict do nothing""",(p,p))
        jobs=c.execute("update desk.research_run set status='调查中' where status='排队中' and product=any(%s) returning id,product",(list(approved),)).fetchall()
        if jobs:
            import subprocess,sys
            try:
                subprocess.run([sys.executable,'-B',str(ROOT/'postgres-local'/'investigation.py'),'worker',name],
                    check=True,timeout=1800,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            except (subprocess.SubprocessError,OSError):
                c.execute("update desk.research_run set status='中断，待重查' where status='调查中'")


def watch(preferred,registry):
    while True:
        try:
            name=preferred()
            if name in registry:tick(name)
        except Exception as e:logging.warning('public research %s',type(e).__name__)
        time.sleep(20)

def api(cloud=False):
    if g.user['level'] not in ('admin','operator'):abort(403)
    if cloud:
        from deployment import PROJECT
        if not PROJECT or str(g.p)!=str(PROJECT):abort(403)
        data=g.c.execute('''select regexp_replace(regexp_replace(p.name,'^中融[-－]',''),'集合资金信托计划$','') product,
            l.principal::text principal from zr.line l join zr.tranche t on t.id=l.series and t.project_id=l.project_id
            join zr.product p on p.id=t.plan and p.project_id=t.project_id where l.project_id=%s order by l.seq''',(g.p,)).fetchall()
    elif not hasattr(g,'shadow'):abort(403)
    c=g.c
    if request.method=='POST':
        s=g.body.get('product')
        if not isinstance(s,str):abort(400)
        if not cloud:
            import origins
            data=origins.endpoint()['rows']
        if s not in {v['product'] for v in data}:abort(403)
        if not c.execute("""select 1 from desk.research_archive where section='产品总表' and
            replace(split_part(payload->'values'->>0,'·',1),' ','')=%s""",(s,)).fetchone():abort(403)
        cmd=c.execute("""insert into desk.research_run(product) select %s where not exists(select from desk.research_run
            where product=%s and started>now()-interval '3 minutes') on conflict do nothing""",(s,s))
        return {'ok':True,'queued':cmd.rowcount>0}
    if 'depth' in request.args:
        plan=request.args['depth']
        row=c.execute("select payload,checked::text from desk.asset_path where plan=%s",(plan,)).fetchone()
        if not row:abort(404)
        return row
    sha=request.args.get('sha')
    if sha:
        if not re.fullmatch('[a-f0-9]{64}',sha):abort(400)
        item=c.execute('select title from desk.research_source where sha=%s',(sha,)).fetchone()
        if not item:abort(404)
        path=(ROOT/item['title'].replace('tmp/public8/verified/','outputs/产品调查证据库/verified/')).resolve()
        if not (path.is_relative_to(ROOT/'outputs') or path.is_relative_to(CACHE/'verified')) or not path.is_file():abort(404)
        if path.suffix.lower()!='.pdf' and hashlib.sha256(path.read_bytes()).hexdigest()!=sha:abort(409)
        if path.suffix.lower()=='.pdf':
            import io
            raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=sha:abort(409)
            return send_file(io.BytesIO(raw),mimetype='application/pdf',as_attachment=True,download_name=path.name)
        with gzip.open(CACHE/(sha+'.gz'),'rt') as f:return {'text':json.load(f)[1][0][:1000000]}
    rows=c.execute("""select section,payload from desk.research_archive where section in
        ('合同与投向','公开线索','逐项补证','候选资产','承诺与注意事项') order by seq""")
    book=collections.defaultdict(list)
    for r in rows:book[r['section']].append(r['payload'])
    runs=c.execute("""select distinct on(product) product,status,started::text from desk.research_run order by product,id desc""").fetchall()
    completed=c.execute("""select distinct on(product) product,result from desk.research_run where result is not null order by product,id desc""")
    results={r['product']:r['result'] for r in completed}
    sources={r['sha']:os.path.basename(r['title']) for r in c.execute('select sha,title from desk.research_source')}
    entity=c.execute("select payload->>'summary' as summary from desk.research_archive where section='主体核查'").fetchone()
    depth=c.execute("""select a.plan,array_agg(distinct l.product) as products,
        jsonb_array_length(a.payload->'links') as joins from desk.asset_path a
        left join desk.asset_link l using(plan) group by a.plan order by a.plan""").fetchall()
    return dict(rows=data if cloud else [],depth=depth,book=book,runs=runs,results=results,sources=sources,entity=entity['summary'] if entity else '')


if __name__=='__main__':
    import sys
    if len(sys.argv)!=3 or sys.argv[1]!='worker' or sys.argv[2]!=(os.environ['PGDATABASE'] if os.getenv('ZR_RESEARCH_WORKER')=='1' else (BASE/'active-project').read_text().strip()):raise SystemExit(2)
    with psycopg.connect(dbname=sys.argv[2],autocommit=True) as c:
        jobs=c.execute("select id,product from desk.research_run where status='调查中' and product=any(%s::text[])",(list(allowed(c)&products(c)),)).fetchall()
        if jobs:run(c,jobs)
