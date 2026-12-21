"""Bounded public investigation. Provenance first; never write to claims."""
import re,gzip,json,hashlib,collections
from public_pages import CACHE,ROOT,clean
PAT=re.compile(r'[\u4e00-\u9fa5]{2,6}\d{1,4}号|[（(]20\d\d[）)][\u4e00-\u9fa5\d]{1,10}\d+号|[\u4e00-\u9fa5]{4,18}(?:股份有限公司|有限责任公司|有限公司)|\d{1,3}(?:,\d{3}){2,}(?:\.\d\d)?')
RISK=re.compile('担保|质押|抵押|受让|清算|回购|债权|拍卖|冻结|处置|贷款|诉讼|执行|分配|申报|逾期|转让|投资')
def docs():
    corrections=CACHE/'页图复核.json'
    verified=json.loads(corrections.read_text()) if corrections.exists() else []
    for path in sorted(CACHE.glob('*.gz')):
        with gzip.open(path,'rt') as f:name,pg=json.load(f)
        for x in verified:
            if x['sha']==path.stem and 1<=x['page']<=len(pg):
                pg[x['page']-1]=pg[x['page']-1].replace(x['old'],x['new'])
        if name.lower().endswith(('.html','.htm')):
            pg=[re.split(r'上[一篇]+[条篇]?[：:]|下[一篇]+[条篇]?[：:]|相关链接[：:]|上一篇|下一篇',x)[0] for x in pg]
        yield path.stem,name,pg

def tokens(t):
    for m in PAT.finditer(t):
        k=re.split(r'中融|信托计划|以及|借款人|担保人|持有|通过|认购|购买|关于|简称|分别为|公司名称',m[0])[-1]
        if re.search(r'第\d+号$|公告|通知|文件|文号|编号|邮编|路\d+号|股份有限公司^',k):continue
        if len(k)>=4:yield k

def excerpt(text,pos,width):
    return text[max(pos-60,0):pos+width+105]
def discover(seeds):
    # Independent pass over all pages. Document names are never searched.
    first={s:[] for s in seeds};edges=collections.defaultdict(dict)
    rx=re.compile('|'.join(map(re.escape,seeds)))
    for sha,name,pg in docs():
        hits=collections.defaultdict(list)
        for page,t in enumerate(pg,1):
            for s in set(rx.findall(t)):
                pos=t.index(s)
                quote=excerpt(t,pos,len(s))
                hits[s].append((page,quote))
                first[s].append(dict(sha=sha,page=page,quote=quote,term=s,via='',score=len(set(RISK.findall(quote)))))
        if not hits:continue
        for page,t in enumerate(pg,1):
            candidates=set(tokens(t))
            # Product catalog menus and navigation are not transaction evidence.
            if len(re.findall('集合资金信托计划',t))>6 and '债权人' not in t:continue
            if not RISK.search(t):continue
            for term in sorted(candidates):
                if not term.endswith('号') and not RISK.search(t):continue
                if term.endswith('号') and not term.startswith(('（','(')) and not re.search(r'中融[-－—·–]?'+re.escape(term),t):continue
                for s,entries in hits.items():
                    if s in term or term in s:continue
                    start=min(entries,key=lambda e:abs(e[0]-page))[0]
                    if abs(start-page)>2 and not (term.endswith('号') and '信托计划' in t and '债权人' in t):continue
                    if '债权人' not in t and abs(start-page)>0 and not name.lower().endswith('.pdf'):continue
                    if start==page and abs(t.find(s)-t.find(term))>600 and '债权人' not in t:continue
                    if not any(word in t for word in ('本期持有','投资于','认购','购买','申报','回购','抵押','质押','债权人','受让','融资','贷款','逾期','诉讼','担保','清算','拍卖')):continue
                    edges[s].setdefault(term,(sha,start,page))
    for s in first:first[s].sort(key=lambda x:-x['score'])
    return first,edges

def follow(terms,edges,first):
    result=collections.defaultdict(list)
    if not terms:return result
    rx=re.compile('|'.join(map(re.escape,sorted(terms,key=lambda t:-len(t)))))
    for sha,name,pg in docs():
        for page,t in enumerate(pg,1):
            for term in set(rx.findall(t)):
                q=excerpt(t,t.index(term),len(term))
                if not RISK.search(q):continue
                for s in terms[term]:
                    src,p,p2=edges[s][term]
                    if sha==src:continue
                    result[s].append(dict(sha=sha,page=page,quote=q,term=term,via=src,start=p,bridge=p2,score=len(set(RISK.findall(q)))))
    return result

if __name__=='__main__':
    import sys
    seeds=sys.argv[1:]
    first,edges=discover(seeds)
    data={s:dict(matches=first[s],others=edges[s]) for s in seeds}
    (CACHE/'replay.json').write_text(json.dumps(data,ensure_ascii=False))
    for s in seeds:print(s,len(first[s]),len(edges[s]),list(edges[s])[:6])

def holder_follow(first):
    """Look for later issuer disclosures even if they omit the product."""
    byhash=collections.defaultdict(list)
    for s,hits in first.items():
        for x in hits:byhash[x['sha']].append((s,x['page']))
    issuers=collections.defaultdict(dict);filings=[]
    for sha,name,pg in docs():
        if not pg or not name.lower().endswith('.pdf'):continue
        h=pg[0][:650]
        m=re.search(r'([\u4e00-\u9fff]{2,22}股份有限公司)',h)
        if not m:continue
        who=re.split('证券简称|公告编号|公司名称|关于|公告：|公告|全文|股票简称|董事会',m[1])[-1]
        if len(who)<8:continue
        for s,p in byhash.get(sha,[]):issuers[who].setdefault(s,(sha,p))
        for i,t in enumerate(pg,1):
            hit=re.search('债权申报|申报债权|信托.{0,14}逾期|逾期.{0,15}信托|中融.{0,45}兑付|管理人.{0,30}申报',t)
            if hit:filings.append((who,sha,i,excerpt(t,hit.start(),len(hit[0]))))
    rows=collections.defaultdict(list)
    for who,sha,page,quote in filings:
        for s,(via,start) in issuers.get(who,{}).items():
            if sha!=via and not any(k==s for k,p in byhash.get(sha,[])):
                rows[s].append(dict(term=who,sha=sha,page=page,quote=quote,via=via,start=start,bridge=1))
    return rows
