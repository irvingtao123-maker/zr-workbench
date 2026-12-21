import json,re,hashlib,time
from urllib.parse import urlencode
from public_cn import _fetch
from public_pages import CACHE,clean
def lookup(name,channels=(80,81,82)):
    result={};missing=[]
    for channel in channels:
        total=1;size=1;page=1;seen=set()
        while (page-1)*size<total and page<=6:
            url='https://www.zritc.com/zrcf/gonggaosearch2022.jsp?'+urlencode(dict(docchannel=channel,doctitle=name,currpage=page))
            try:
                sig=hashlib.sha256(url.encode()).hexdigest()
                cache=CACHE/(sig+'.list')
                data=json.loads(cache.read_bytes() if cache.exists() and time.time()-cache.stat().st_mtime<600 else _fetch(url,2000000))
                rows=data['docData'];total=int(data['totalCount'])
                if page==1:size=max(1,len(rows))
                if total and not rows:raise ValueError()
                sig=hashlib.sha256(url.encode()).hexdigest()
                if not cache.exists() or time.time()-cache.stat().st_mtime>=600:cache.write_text(json.dumps(data,ensure_ascii=False))
                for k,title,d,href in rows:
                    seen.add(str(k))
                    link=href.replace('http:','https:')
                    if name in clean(title) and re.fullmatch('https://www[.]zritc[.]com/[^\\s]+',link):
                        result[str(k)]=dict(id=str(k),title=title,url=link,date=d[:10])
            except Exception:
                missing.append([channel,page])
                if page==1:break
            page+=1
            time.sleep(.35)
        if len(seen)<total:missing.append([channel,'缺 '+str(total-len(seen))+' 条'])
    return dict(items=sorted(result.values(),key=lambda x:x['date'],reverse=True),missing=missing)

def merged(name):
    from public_pages import ROOT
    result=lookup(name)
    byid={r['id']:r for r in result['items']}
    for path in (ROOT/'tmp'/'深查1220').glob('8?-'+name+'-*.json'):
        try:
            for k,title,d,href in json.loads(path.read_text())['docData']:
                link=href.replace('http:','https:')
                if name in clean(title) and re.fullmatch('https://www[.]zritc[.]com/[^\\s]+',link):
                    byid.setdefault(str(k),dict(id=str(k),title=title,date=d[:10],url=link,history=True))
        except (KeyError,ValueError,OSError):continue
    result['items']=sorted(byid.values(),key=lambda x:x['date'],reverse=True)
    return result

def court():
    from urllib.parse import urljoin,urlsplit
    base='https://pccz.court.gov.cn/pcajxxw/gkaj/gkajxq?id=ca75ad3801074f8a8cf2a81bd82596ad&lx=0'
    try:
        body=_fetch(base,3000000).decode('utf8','replace')
        if not re.search('中融国际信托|黑01破7号',body):raise ValueError()
        links={urljoin(base,x) for x in re.findall(r'[/\w-]+\.pdf',body,re.I)}
        return dict(url=base,files=sorted(x for x in links if urlsplit(x).hostname=='pccz.court.gov.cn'),status='已检查主案附件目录')
    except Exception:return dict(url=base,files=[],status='主案附件目录未取到')
