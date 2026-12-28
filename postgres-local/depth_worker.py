"""Evidence store for independent public leads. No raw project documents are exported."""
import re,hashlib,json,datetime,gzip,os
from public_pages import ROOT,CACHE,clean,pages
from asset_depth import walk,KEY
from psycopg.types.json import Jsonb
from public_cn import _fetch
def prepare(c):
 c.execute("""create table if not exists desk.asset_path(
 plan text primary key, payload jsonb not null, checked timestamptz default now());
 create table if not exists desk.asset_link(
 product text,plan text references desk.asset_path,source text,primary key(product,plan,source));
 create table if not exists desk.asset_fetch(
 url text primary key,sha text,status text,checked timestamptz default now());
 revoke all on desk.asset_path,desk.asset_link,desk.asset_fetch from public;
 grant select on desk.asset_path,desk.asset_link,desk.asset_fetch to zr_web""")

def register(c,data,url):
 if not data.startswith(b'%PDF'):raise ValueError()
 sha=hashlib.sha256(data).hexdigest()
 page_list=[clean(x) for x in pages(data)]
 if not any(page_list):raise ValueError()
 target=CACHE/'verified'/(sha+'.pdf')
 if not target.exists():target.write_bytes(data)
 cache=CACHE/(sha+'.gz')
 if not cache.exists():
    tmp=cache.with_suffix('.writing')
    with gzip.open(tmp,'wt') as f:json.dump([str(target.relative_to(ROOT)),page_list],f,ensure_ascii=False)
    tmp.replace(cache)
 c.execute('insert into desk.research_source values(%s,%s,%s) on conflict do nothing',(sha,str(target.relative_to(ROOT)),len(page_list)))
 c.execute("""insert into desk.asset_fetch values(%s,%s,'已归档',now()) on conflict(url)
 do update set sha=excluded.sha,status=excluded.status,checked=now()""",(url,sha))
 return sha

def collect(c,urls,limit=4):
 n=0
 for url in dict.fromkeys(urls):
    if not re.fullmatch(r'https://(?:www\.zritc\.com|static\.cninfo\.com\.cn|pccz\.court\.gov\.cn|static\.sse\.com\.cn)/[^?#\s]+\.pdf',url,re.I):continue
    if c.execute("select 1 from desk.asset_fetch where url=%s and (sha is not null or checked>now()-interval '1 day')",(url,)).fetchone():continue
    if n>=limit:break
    n+=1
    try:register(c,_fetch(url,18000000),url)
    except Exception:
        c.execute("""insert into desk.asset_fetch values(%s,null,'待重取',now()) on conflict(url) do update set status=excluded.status,checked=now()""",(url,))

def routes(c):
 links={}
 for r in c.execute("select payload->'values' from desk.research_archive where section='候选资产'"):
    links[clean(r[0][0])]=[]
 for r in c.execute("select payload->'values' from desk.research_archive where section='公开线索'"):
    v=r[0];s=clean(v[0]).split('·')[0]
    for t in links:
        if t and t in clean(''.join(str(x) for x in v[2:5])):links[t].append((s,str(v[5])))
 for (name,) in c.execute("select plan from desk.asset_path"):links.setdefault(name,[])
 return links

def build(c,more=(),products=None,archive=True):
 links=routes(c) if archive else {}
 snapshots={}
 if products is not None:
    selected=set(products)
    links={k:[(p,src) for p,src in v if p in selected] for k,v in links.items()}
    links={k:v for k,v in links.items() if v}
 for s,t,src in more:
    if re.fullmatch('[一-龥]{2,8}\\d{1,4}号',t):links.setdefault(t,[]).append((s,src))
 if products is None:products=[s for (s,) in c.execute("select distinct product from desk.research_run")]
 for s in products:links.setdefault(s,[]).append((s,'本案产品名称'))
 if not links:return snapshots
 from liquidation8 import forecast
 from collections import defaultdict
 totals=defaultdict(dict)
 if archive and (CACHE/'liquidation-seeds.json').is_file():
    for x in forecast():totals[x['plan']].setdefault((x['sha'],x['amount']),x)
 results=walk(links)
 with c.transaction():
    for name,d in results.items():
        # Store only cited leads, never inferred income.
        names=d.pop('names',{})
        d['parties']=[]
        for nm,(sha,i,q) in names.items():
            if not re.fullmatch(r'[一-龥（）()]{3,24}(?:有限公司|有限责任公司)',nm):continue
            if re.search(r'银行|签订|股份有限公司.*公司|截至|按照|关于|合同|以下|担任|本公司|受托|项目公司|出资人|担保|发行|证券|信息披露|我司|管理人|融资人|资金|投向|借款|贷款|估值|审计|通知|申请|判决|支付|简称|\d',nm):continue
            if nm not in q or not re.search('发放|信托贷款|借款|融资人|推荐|共同出资|联合出资|抵押|质押|回购|受让|保证人|转让价款',q):continue
            d['parties'].append(dict(name=nm,sha=sha,page=i,quote=q))
            if len(d['parties'])>=5:break
        for category,hits in d['steps'].items():
            for item in hits:
                item['grade']='C' if item['basis']=='编号交叉' else ('D' if item['basis']=='邻近文字' else 'B')
                if (CACHE/(item['sha']+'.ocrpages')).exists():item['grade']='C'
        d['missing']=[k for k,v in d['steps'].items() if not v]
        d['distributions']=list(totals[name].values())
        d['conflicts']=d.get('conflicts',[])[:5]
        corrections=CACHE/'页图复核.json'
        if corrections.exists():
            for x in d['conflicts']:
                for y in json.loads(corrections.read_text()):
                    if (x['sha'],x['page'])==(y['sha'],y['page']) and y['new'] in x['quote']:x['review']=y['note']
        d['ocr']=sorted({h['sha'] for rows in d['steps'].values() for h in rows if (CACHE/(h['sha']+'.ocrpages')).exists()})
        c.execute("""insert into desk.asset_path values(%s,%s,now()) on conflict(plan)
         do update set payload=excluded.payload,checked=now()""",(name,Jsonb(d)))
        for p,src in links[name]:
            snapshots.setdefault(p,{})[name]=d
            c.execute("insert into desk.asset_link values(%s,%s,%s) on conflict do nothing",(p,name,src))
 return snapshots

def sweep(c,current=()):
 from regional8 import lookup
 from public_cn import _metadata,_document
 links=routes(c)
 urls=[]
 for result in [*current,*(r[0] for r in c.execute('select distinct on(product) result from desk.research_run where result is not null order by product,id desc'))]:
    urls.extend(t['url'] for t in result['web']['sources'])
    urls.extend(t['url'] for t in result.get('official',{}).get('items',[]) if not t.get('history') and '报告' in t['title'])
 collect(c,urls,12)
 if not links:return
 # Follow public execution numbers found in the previous pass, no personal terms.
 cases={}
 for plan,d in c.execute('select plan,payload from desk.asset_path order by plan'):
    for k in d.get('keys',{}):
        if re.fullmatch(r'[（(]20\d\d[）)][一-龥\d]{1,12}(?:执恢|执保|执异|执|民初|民终|破申|破)\d+号',k):cases[k]=plan
 pending=[]
 if not os.getenv("ZR_RESEARCH_WORKER"):c.execute("""create table if not exists desk.asset_query(term text primary key,checked timestamptz, hits integer,status text)""")
 prior=dict(c.execute("select term,checked from desk.asset_query").fetchall())
 for k in sorted(cases,key=lambda x:prior[x].timestamp() if x in prior else 0)[:6]:
    try:
        rows,_=_metadata([k],None)
        pending.extend(x['url'] for x in map(_document,rows) if x)
        c.execute("insert into desk.asset_query values(%s,now(),%s,'巨潮目录') on conflict(term) do update set checked=now(),hits=excluded.hits,status=excluded.status",(k,len(rows)))
    except Exception:
        c.execute("insert into desk.asset_query values(%s,now(),null,'检索失败') on conflict(term) do update set checked=now(),hits=null,status=excluded.status",(k,))
 collect(c,pending,5)
