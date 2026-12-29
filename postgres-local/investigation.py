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
    create table if not exists desk.asset_binding(
      project_id uuid,subject uuid,product text not null,caption text not null,
      file uuid,lot uuid,trace_node uuid,run_id bigint references desk.research_run(id),
      binding_id uuid default gen_random_uuid(),primary key(project_id,subject,binding_id),
      foreign key(project_id,subject) references desk.case_action(project_id,id),
      foreign key(project_id,file) references zr.version(project_id,id),
      foreign key(project_id,lot) references zr.lot(project_id,id),
      foreign key(project_id,trace_node) references desk.trace_node(project_id,id),
      check(num_nonnulls(file,lot,trace_node,run_id)=1));
    alter table desk.asset_binding add column if not exists binding_id uuid default gen_random_uuid();
    do $$begin
      if exists(select 1 from pg_constraint where conrelid='desk.asset_binding'::regclass
             and contype='p' and cardinality(conkey)=2) then
        alter table desk.asset_binding drop constraint asset_binding_pkey,
        add primary key(project_id,subject,binding_id);
      end if;
    end$$;
    create unique index if not exists binding_by_source on desk.asset_binding
      (project_id,subject,(coalesce(file::text,lot::text,trace_node::text,run_id::text)));
    revoke all on desk.asset_binding from public;
    alter table desk.asset_binding enable row level security;
    GRANT SELECT,INSERT ON desk.asset_binding TO zr_web;
    drop policy if exists binding_read on desk.asset_binding;
    create policy binding_read on desk.asset_binding for select to zr_web
      using(zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'));
    drop policy if exists binding_add on desk.asset_binding;
    create policy binding_add on desk.asset_binding for insert to zr_web
      with check(zr.allowed(project_id) and exists(select from desk.case_action a
        where (a.project_id,a.id)=(asset_binding.project_id,asset_binding.subject) and a.kind='调查记录'
          and a.author=(select login from desk.identity() where level in ('admin','operator'))));
    create or replace function desk.investigate_uploaded() returns trigger language plpgsql security definer
    set search_path=pg_catalog as $$begin
       if tg_op='UPDATE' and (old.data->>'product',old.data->>'kind')
            is not distinct from (new.data->>'product',new.data->>'kind') then return new; end if;
       if new.data->>'kind' in ('合同','报告') and length(trim(new.data->>'product')) between 2 and 80
         and not exists(select from desk.research_run where product=new.data->>'product' and started>now()-interval '3 minutes')
       then insert into desk.research_run(product) values(new.data->>'product') on conflict do nothing;
       end if;
       return new;
    end$$;
    create or replace trigger investigate_uploaded after insert or update of data on desk.origin_record for each row execute function desk.investigate_uploaded();
    grant select on desk.research_run,desk.research_archive,desk.research_source to zr_web;
    grant insert(product) on desk.research_run to zr_web;
    grant usage on sequence desk.research_run_id_seq to zr_web""")
    if c.info.dbname=='zr_workbench' and c.execute("select to_regprocedure('hub.project_member()')").fetchone()[0]:
        c.execute("""alter policy binding_add on desk.asset_binding with check(zr.allowed(project_id) and
         exists(select from desk.case_action a where (a.project_id,a.id)=(asset_binding.project_id,asset_binding.subject)
         and a.kind='调查记录' and a.author=(select login from desk.identity()
           where level in ('admin','operator') or (select hub.project_member()))))""")
def products(c):
    if os.getenv('ZR_RESEARCH_WORKER')=='1' and not c.info.dbname.startswith('zr_project_'):
        return {r[0] for r in c.execute("select product from desk.research_scope") if r[0]}
    # This service runs one project per database. Never use an old run as authorization.
    return {r[0] for r in c.execute("""select distinct facts->>'product' from desk.origin_claim_draft d
        join zr.version v on v.id=d.evidence and v.project_id=d.project_id
        where not exists(select from zr.version n where n.prior=v.id)
        and (not exists(select from desk.delivery y where y.file=v.id) or
             exists(select from desk.delivery y where y.file=v.id and not exists(select from desk.removal z
            where (z.project_id,z.path)=(y.project_id,y.path) and z.desired<>'恢复')))
        union select distinct regexp_replace(regexp_replace(p.name,'^中融[-－—–]?',''),'集合资金信托计划$','')
          from zr.line l join zr.tranche t on t.id=l.series join zr.product p on p.id=t.plan
          where l.origin is distinct from '原件复核'""") if r[0]}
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
def plan(seeds,edges,online=True):
    options={}
    for s in seeds:
        valid=[x for x in edges[s] if re.fullmatch(r'[\u4e00-\u9fa5]{2,4}\d{1,4}号',x) and not re.search('公告|证券|年度|办公|信托第',x)]
        options[s]=sorted(valid,key=lambda x:(abs(edges[s][x][1]-edges[s][x][2]),x))[:24]
    terms=collections.defaultdict(list)
    mode='本地排序'
    try:
        if online and any(options.values()):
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
def cited_hashes(value):
    """All document references, including bridge pages and registration-number pairs."""
    if isinstance(value,dict):
        for item in value.values():yield from cited_hashes(item)
    elif isinstance(value,(list,tuple)):
        for item in value:yield from cited_hashes(item)
    elif isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value):
        yield value

def run(c,jobs,online=True):
    if online:
        from regional8 import merged,court
        case=court()
    else:case=None
    results={}
    seeds=[x[1] for x in jobs]
    first,edges=discover(seeds)
    terms,mode=plan(seeds,edges,online)
    nexts=follow(terms,edges,first)
    from probe8 import holder_follow
    holders=holder_follow(first)
    extra=[]
    for i,s in jobs:
        try:
            web=public_cn.research(s,allowed_terms={s}) if online else dict(
                sources=[],notices=['仅检索本机已存公开原文，未向外部发送项目资料。'],complete=False)
        except Exception as e:
            web=dict(sources=[],notices=['巨潮检索失败，待重查'],complete=False)
        def best(items):
            result=[];seen=set()
            for x in sorted(items,key=lambda a:-a['score']):
                if x['sha'] in seen:continue
                result.append(x);seen.add(x['sha'])
                if len(result)>=24:break
            return result
        official=merged(s) if online else {}
        result=dict(holders=holders.get(s,[])[:80],official=official,court=case,first=best(first[s]),more=best(nexts[s]),terms=[k for k in terms if s in terms[k]],
            mode=mode,coverage=('公开原文、受托人公告、法院及巨潮' if online else '本机公开原文，未联网'),web=web,count=len(first[s]),documents=len(set(x['sha'] for x in first[s])))
        extra.extend((s,x['term'],x['via']) for x in result['more'])
        results[i]=result
    import depth_worker
    if online:
        # Include the current batch in the public-document fetch without publishing partial results.
        depth_worker.sweep(c,results.values())
    snapshots=depth_worker.build(c,extra,products=seeds,archive=online)
    for ident,product in jobs:
        results[ident]['depth']=snapshots.get(product,{})
    wanted=set(cited_hashes(results))
    with c.transaction():
        if wanted:
            for sha,title,pages in docs():
                if sha in wanted:
                    c.execute('insert into desk.research_source values(%s,%s,%s) on conflict do nothing',(sha,title,len(pages)))
                    wanted.remove(sha)
                    if not wanted:break
        for ident,product in jobs:
            result=results[ident]
            status='部分检索' if online or result['documents'] else '本机未命中，待补公开原文'
            c.execute("""update desk.research_run set result=%s,status=%s
                         where id=%s and product=%s and status='调查中'""",(Jsonb(result),status,ident,product))

def tick(name,cache_only=False):
    with psycopg.connect(dbname=name,autocommit=True) as c:
        if not c.execute("select pg_try_advisory_lock(hashtext('investigation8'))").fetchone()[0]:return
        archive=set() if cache_only else allowed(c)
        approved=products(c)
        c.execute("update desk.research_run set status='已暂停' where status in ('排队中','调查中') and not(product=any(%s::text[]))",(list(approved),))
        if not approved:return
        c.execute("update desk.research_run set status='中断' where status='调查中'")
        for p in sorted(approved & archive):
            if name=='zr_workbench' and not os.getenv('ZR_RESEARCH_WORKER'):continue
            c.execute("""insert into desk.research_run(product) select %s where not exists
                (select 1 from desk.research_run where product=%s and started>now()-interval '7 days') on conflict do nothing""",(p,p))
        jobs=c.execute("update desk.research_run set status='调查中' where status='排队中' and product=any(%s) returning id,product",(list(approved),)).fetchall()
        local=[(i,p) for i,p in jobs if p not in archive]
        if local:
            try:run(c,local,online=False)
            except Exception as exc:
                logging.warning('project public cache search %s',type(exc).__name__)
                c.execute("update desk.research_run set status='中断，待重查' where id=any(%s)",([i for i,p in local],))
        if any(p in archive for _,p in jobs):
            import subprocess,sys
            try:
                subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'worker',name],
                    check=True,timeout=1800,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            except (subprocess.SubprocessError,OSError):
                c.execute("update desk.research_run set status='中断，待重查' where status='调查中'")


def watch(preferred,registry):
    while True:
        try:
            for name in [*registry.copy(),'zr_workbench']:
                try:tick(name,cache_only=os.getenv('ZR_RESEARCH_WORKER')!='1')
                except Exception as exc:logging.warning('project research %s',type(exc).__name__)
        except Exception as e:logging.warning('public research %s',type(e).__name__)
        time.sleep(20)

PRIMARY_ROWS="""select regexp_replace(regexp_replace(p.name,'^中融[-－—–]?',''),'集合资金信托计划$','') product,
            l.seq,l.series::text series,l.principal::text principal from zr.line l join zr.tranche t on t.id=l.series and t.project_id=l.project_id
            join zr.product p on p.id=t.plan and p.project_id=t.project_id where l.project_id=%s and l.origin is distinct from '原件复核' order by l.seq"""

def split_runs(recent):
    runs=[];previous=[];results={}
    for row in recent:
        item=dict(row)
        result=item.pop('result')
        if item.pop('n')==1:
            runs.append(item)
            if result is not None:results[item['product']]=result
        else:previous.append(item)
    return runs,results,previous

def source_labels(c,payload):
    refs=sorted(set(cited_hashes(payload)))
    if not refs:return {}
    return {r['sha']:os.path.basename(r['title']) for r in c.execute(
        'select sha,title from desk.research_source where sha=any(%s::text[])',(refs,))}

def selected_book(book,product):
    # Match the contract tab's existing split and whitespace rules, including
    # numbered variants such as 1 and 11, without fuzzy product joins.
    def compact(value):
        return re.sub(r'[\t-\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]','',value)
    out={key:[item for item in book.get(key,[])
              if compact(item['values'][0].split('·')[0])==product]
         for key in ('合同与投向','公开线索','逐项补证')}
    leads=[compact(''.join(str(x) if x is not None else '' for x in item['values'][2:5]))
           for item in out['公开线索']]
    out['候选资产']=[item for item in book.get('候选资产',[])
                  if any(compact(item['values'][0]) in text for text in leads)]
    return out

def product_batch(catalog,detail):
    """Reproduce each single-product projection using one authorised database read."""
    batch={}
    for product,key in catalog.items():
        results={product:detail['results'][product]} if product in detail['results'] else {}
        refs=set(cited_hashes(results))
        batch[key]=dict(key=key,entity=detail['entity'],results=results,
            book=selected_book(detail['book'],product),
            runs=[r for r in detail['runs'] if r['product']==product],
            previous=[r for r in detail['previous'] if r['product']==product],
            depth=[dict(r,products=[product]) for r in detail['depth'] if product in r['products']],
            sources={sha:detail['sources'][sha] for sha in refs if sha in detail['sources']})
    return batch

def api(cloud=False):
    if g.user['level'] not in ('admin','operator') and not g.get('team_work'):abort(403)
    if cloud and not hasattr(g,'shadow'):
        from deployment import PROJECT
        if not PROJECT or str(g.p)!=str(PROJECT):abort(403)
    elif not cloud and not hasattr(g,'shadow') and g.c.info.dbname!='zr_workbench':abort(403)
    c=g.c
    official=c.execute(PRIMARY_ROWS,(g.p,)).fetchall()
    data=list(official)
    data+=c.execute("""select facts->>'product' product,evidence::text file,principal::text principal
        from desk.origin_claim_draft d join zr.version v on (v.project_id,v.id)=(d.project_id,d.evidence)
        where d.project_id=%s and not exists(select from zr.version n where n.prior=v.id)
          and (not exists(select from desk.delivery y where y.file=v.id) or
           exists(select from desk.delivery y where y.file=v.id and not exists(select from desk.removal z
              where (z.project_id,z.path)=(y.project_id,y.path) and z.desired<>'恢复')))""",(g.p,)).fetchall()
    visible={v['product'] for v in data if v.get('product')}
    def ledger():
        return c.execute("select count(*) lines,sum(principal)::text principal,sum(amount)::text amount from zr.line where project_id=%s",(g.p,)).fetchone()
    view=request.args.get('view')
    if view in ('summary','product','products'):
        expected={'view','key'} if view=='product' else {'view'}
        if (request.method!='GET' or set(request.args)!=expected
               or any(len(request.args.getlist(k))!=1 for k in expected)):abort(400)
        # Keys keep product names out of access logs. Always re-evaluate the
        # visible set above; neither the key nor an earlier run grants access.
        catalog={p:hashlib.sha256(p.encode()).hexdigest() for p in visible}
        if view=='summary':return dict(rows=official,ledger=ledger(),catalog=catalog,runs=[])
        if view=='products':
            # Larger projects keep the per-product path. Never accept a
            # caller-provided list of names for speculative reads.
            if len(catalog)>16:abort(413)
        else:
            key=request.args['key']
            if not re.fullmatch('[0-9a-f]{64}',key):abort(400)
            selected=[name for name,k in catalog.items() if k==key]
            if len(selected)!=1:abort(403)
            visible=set(selected)
    if request.method=='POST':
        s=g.body.get('product')
        if not isinstance(s,str):abort(400)
        if s not in visible:abort(403)
        cmd=c.execute("""insert into desk.research_run(product) select %s where not exists(select from desk.research_run
            where product=%s and status not like '中断%%' and status<>'已暂停' and started>now()-interval '3 minutes') on conflict do nothing""",(s,s))
        return {'ok':True,'queued':cmd.rowcount>0}
    if 'history' in request.args:
        product=request.args.get('product','')
        ident=request.args['history']
        if product not in visible:abort(403)
        if not re.fullmatch('[0-9]{1,18}',ident):abort(400)
        previous=c.execute("""select id::text id,product,status,started::text started,result-'depth' result,
            array(select jsonb_object_keys(result->'depth')) plans from desk.research_run
            where id=%s and product=%s and result is not null and status not in ('排队中','调查中')""",(int(ident),product)).fetchone()
        if not previous:abort(404)
        if request.args.get('labels')=='1':
            return dict(previous,sources=source_labels(c,previous['result']))
        return previous
    if 'depth' in request.args:
        plan=request.args['depth']
        run_id=request.args.get('run','')
        product=request.args.get('product','')
        if product not in visible:abort(403)
        if run_id:
            if not re.fullmatch('[0-9]{1,18}',run_id):abort(400)
            row=c.execute("""select result->'depth'->%s::text payload,started::text checked
                from desk.research_run where id=%s and product=%s and (result->'depth') ? %s""",
                (plan,int(run_id),product,plan)).fetchone()
        else:
            row=c.execute("""select payload,checked::text from desk.asset_path a join desk.asset_link l using(plan)
                where a.plan=%s and l.product=%s limit 1""",(plan,product)).fetchone()
        if not row:abort(404)
        if request.args.get('labels')=='1':
            return dict(row,sources=source_labels(c,row['payload']))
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
    if view=='product':book=selected_book(book,selected[0])
    # A pending or failed run must not inherit findings from the previous run.
    recent=c.execute("""with ranked as (
        select product,id,status,started,result,row_number() over(partition by product order by id desc) n
        from desk.research_run where product=any(%s::text[]))
        select product,id::text id,status,started::text started,n,
          result is not null and status not in ('排队中','调查中') as available,
          case when n=1 and status not in ('调查中','排队中') then result-'depth' end result,
          case when n=1 then array(select jsonb_object_keys(result->'depth')) end plans
        from ranked where n<=6 order by product,n""",(list(visible),))
    runs,results,previous=split_runs(recent)
    sources=(source_labels(c,results) if view in ('product','products') else
             {r['sha']:os.path.basename(r['title']) for r in c.execute('select sha,title from desk.research_source')})
    entity=c.execute("select payload->>'summary' as summary from desk.research_archive where section='主体核查'").fetchone()
    depth=c.execute("""select a.plan,array_agg(distinct l.product) as products,
        jsonb_array_length(a.payload->'links') as joins from desk.asset_path a
        join desk.asset_link l using(plan) where l.product=any(%s::text[]) group by a.plan order by a.plan""",(list(visible),)).fetchall()
    detail=dict(depth=depth,book=book,runs=runs,previous=previous,results=results,sources=sources,entity=entity['summary'] if entity else '')
    if view=='product':return dict(detail,key=key)
    if view=='products':return dict(rows=official,catalog=catalog,products=product_batch(catalog,detail))
    return dict(detail,rows=official,ledger=ledger())


if __name__=='__main__':
    import sys
    if len(sys.argv)!=3 or sys.argv[1]!='worker' or (sys.argv[2]!='zr_workbench' and sys.argv[2]!=(os.environ['PGDATABASE'] if os.getenv('ZR_RESEARCH_WORKER')=='1' else (BASE/'active-project').read_text().strip())):raise SystemExit(2)
    with psycopg.connect(dbname=sys.argv[2],autocommit=True) as c:
        jobs=c.execute("select id,product from desk.research_run where status='调查中' and product=any(%s::text[])",(list(allowed(c)&products(c)),)).fetchall()
        if jobs:run(c,jobs)
