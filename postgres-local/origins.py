"""Local, reproducible source ledger. Never consult a declaration or a workbook."""
import uuid, re, collections, datetime, hashlib
from decimal import Decimal as D, ROUND_HALF_UP
from psycopg.types.json import Jsonb
from center_parse import ENGINE
REV='orig-9:'+ENGINE
date=datetime.date.fromisoformat
def day(groups):
    try:return datetime.date(*map(int,groups)).isoformat()
    except (ValueError,TypeError):return None

def customer(name):
    return hashlib.sha256(name.encode()).hexdigest()[:8] if name else None

def parse(f,original=''):
    pages=collections.defaultdict(list)
    for loc,t,*_ in f:
        m=re.search(r'第(\d+)页',loc)
        pages[int(m[1]) if m else 1].append(t)
    raw='\n'.join(pages[1])
    compact=lambda t:re.sub(r'\s+','',t)
    s=compact(original or raw).replace('—','-').replace('类-E-', '-E-')
    product=re.search(r'中融[-－—–]?([\u4e00-\u9fff]{2,8}(?:\d+号)?)集合资金信托计划',s)
    product=product[1] if product else None
    nums=lambda t: [x.replace(',','') for x in re.findall(r'\d{1,3}(?:,\d{3})+\.\d\d',t)]
    masked='脱敏文字副本' in s[:60]
    tail=re.search(r'-E-(\d{8})',s[:600])
    if masked and '受理单' in s[:100] and '来账' not in s[:100] and '去账' not in s[:100]:
        head=s.split('提示:')[0][:400]
        when=re.search(r'(20\d\d)[年/-](\d\d)[月/-](\d\d)',head)
        amount=set(re.findall(r'(?<![\d,])(\d{1,3}(?:,\d{3})+\.\d\d)',head))
        if when and day(when.groups()) and len(amount)==1 and '中融国际信托有限公司' in head and '受让' not in head:
            return dict(kind='受理',value=amount.pop().replace(',',''),payer=None,masked=True,
                days=[day(when.groups())],purpose=head)
    if masked and '回单(去账)' in s[:100]:
        front=s.split('本机原件提取')[0]
        when=re.search(r'交易时间.{0,65}?(\d{4})-(\d\d)-(\d\d)',front[:155])
        nums_found=set(re.findall(r'(?<![\d,.])(\d{5,}\.\d\d)(?!\d)',front))
        if when and day(when.groups()) and len(nums_found)==1 and '受让' not in front and '非到账凭证' not in front:
            return dict(kind='付款',value=nums_found.pop(),payer=None,masked=True,
                days=[day(when.groups())],purpose=front[:185],
                recipient='中融国际信托有限公司' in front or '本机收款专户比对记录' in front)
    if masked and product and tail:
        number=product+'-E-'+tail[1]
        if '份额确认书' in s[:110]:
            from phase7 import scan
            try:fact=scan(s)
            except (ValueError,ArithmeticError):return {}
            if not fact:return {}
            end=re.search(r'到期日(\d{4})年(\d+)月(\d+)日',s)
            rate=re.search(r'年化收益率(\d+\.\d+)%',s)
            return dict(kind='份额',product=product,number=number,owner=None,masked=True,
                principal=str(fact[3]),shares=str(fact[4]),start=str(fact[2]),
                rate=rate[1] if rate else None,end=day(end.groups()) if end else None)
        if '转让确认书' in s[:100]:
            vals=nums(s)
            return dict(kind='转让',product=product,number=number,owner=None,masked=True,
                shares=vals[0] if len(vals)==1 else None,start=None)
        if '合同编号' in s[:100] and '信托合同' in s[:500] and '登记系统' in s[:250]:
            amounts={}
            for n,lines in pages.items():
                txt=compact(''.join(lines))
                if '信托资金' not in txt and '认购' not in txt:continue
                for val in re.findall(r'小写[:：]?[¥￥]?(\d{1,3}(?:,\d{3})+\.\d\d)元',txt):
                    amounts[val.replace(',','')]=n
            amount=next(iter(amounts)) if len(amounts)==1 else None
            return dict(kind='合同',product=product,number=number,page=amounts.get(amount,1),principal=amount,
                owner=None,rate=None,rpage=None,masked=True)
    if s.startswith('合同编号') and '信托合同' in s[:500]:
        code=re.search(r'合同编号[:：]?(\d{16}[A-Za-z0-9-]*)',s)
        tail=re.search(r'-E-(\d{8})',s)
        if not (code and tail and product):return {}
        hits=[]; rates=[]; owner=None
        for n,lines in pages.items():
            txt='\n'.join(lines)
            if n<max(pages)-10:continue
            values=nums(txt)
            if len(values)==2 and values[0]==values[1] and D(values[0])>0 and re.search('认购|委托人|身份证',txt):
                hits.append((n,values[0]))
                who=re.search(r'(?:^|\n)([\u4e00-\u9fff]{2,5})\s+[男女]',txt)
                if who:owner=customer(who[1])
            for a,b,r in re.findall(r'(\d{1,7})万元（含）(?:以上|[-至](\d+)万元（不含）)(\d{1,2}(?:\.\d+)?)%',compact(txt).replace('【','').replace('】','')):
                rates.append((int(a),int(b) if b else None,r,n))
        n,money=hits[0] if len(hits)==1 else (1,None)
        tiers=[(r,p) for a,b,r,p in rates if money and a*10000<=D(money) and (not b or D(money)<b*10000)]
        rate,rpage=tiers[0] if len(tiers)==1 else (None,None)
        return dict(kind='合同',product=product,number=code[1]+'-E-'+tail[1],page=n,principal=money,rate=rate,rpage=rpage,owner=owner)
    if product and ('份额确认书' in s or '转让确认书' in s):
        transfer='转让确认书' in s
        key=re.search(r'(?:SYQZR-|根据合同编号为|合同编号[:：]?)(\d{16}[A-Za-z0-9-]{0,15}-E-\d{8})',s)
        if not key:return {}
        dates=[day(x) for x in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日',s)]
        money=nums(original or raw)
        if transfer:
            d=re.search(r'(\d{4})(\d\d)(\d\d)SYQZR-',s)
            who=re.search(r'([一-龥]{2,6})\s+([一-龥]{2,6})\s+\d{4}\s+\d+\s+\d+\s+SYQZR',original or raw)
            return dict(kind='转让',owner=customer(who[2]) if who else None,product=product,number=key[1],shares=money[-1] if money else None,start=day(d.groups()) if d else None)
        who=re.search(r'尊敬的([\u4e00-\u9fff]{2,6})[:：]',s)
        rate=re.findall(r'(\d{1,2}\.\d+)%',s)
        return dict(kind='份额',product=product,number=key[1],owner=customer(who[1]) if who else None,
            shares=money[0] if money and money.count(money[0])>=2 else None,
            start=dates[0] if dates else None,end=dates[2] if len(dates)==3 and '到期日' in s else None,
            rate=rate[0] if len(rate)==1 and '收益率' in s else None)
    if '中融' in s and re.search('回单|汇款|交易金额',s):
        dates=[day(x) for x in re.findall(r'(\d{4})[-年/](\d\d)[月/-](\d\d)',s)]
        vals=set(x.replace(',','') for x in re.findall(r'(?<!\d)\d[\d,]*\.\d\d(?!\d)',raw) if len(x)<28 and D(x.replace(',',''))>0)
        payer=re.search('付款户名\n([一-龥]{2,6})\n',raw)
        if len(vals)==1 and dates and payer and '非到账凭证' not in s and re.search('去账|汇出|转出',s) and re.search('(对方户名|收款户名)中融国际信托',s):
            return dict(kind='付款',value=vals.pop(),payer=customer(payer[1]),days=dates[-1:],purpose=s[:1200])
    if product and '管理报告' in s:return dict(kind='报告',product=product)
    return {}

def ledger(files,cut=None,extend=False):
    contracts=collections.defaultdict(list);refs=collections.defaultdict(list);pays=[];reports={};requests=[]
    for r in files:
        if r['kind']=='受理':requests.append(r)
        elif r['kind']=='付款':pays.append(r)
        elif r['kind']=='报告':reports.setdefault(r['product'],[]).append(r['file'])
        else:(contracts if r['kind']=='合同' else refs)[r['number']].append(r)
    out=[];used=collections.Counter()
    for num,group in sorted(contracts.items()):
        group.sort(key=lambda r:(not r['principal'],r['file']))
        x=group[0].copy()
        flags=x['flags']=[]
        out.append(x)
        if len(group)>1:
            flags.append('同编号多份合同')
            if len({v['principal'] for v in group if v['principal']})>1:
                flags.append('合同金额冲突');x['principal']=None
            x['copies']=[v['file'] for v in group[1:]]
        if not x['principal']:flags.append('本金待核')
        candidates=refs[num]
        if x.get('masked') and len(candidates)>1:
            unique={(v.get('principal'),v.get('shares'),v.get('kind'),v.get('start'),v.get('end'),v.get('rate')) for v in candidates}
            if len(unique)==1:
                flags.append('重复凭证待核');candidates=candidates[:1]
        if len(candidates)!=1:flags.append('份额凭证重复' if candidates else '缺份额凭证');continue
        ref=candidates[0]
        x.update(proof=ref['file'],source=ref['kind'])
        if ref['kind']=='转让':x.update(originalOwner=x['owner'],owner=ref.get('owner'))
        if ref['product']!=x['product'] or (ref.get('owner') and x['owner'] and ref['owner']!=x['owner']):
            flags.append('产品或客户冲突');continue
        if not x['owner'] or not ref.get('owner'):
            flags.append('客户待核')
            if not (x.get('masked') and ref.get('masked')):continue
            if not x['principal'] and '合同金额冲突' not in flags and ref.get('principal') and ref['principal']==ref['shares']:
                x['principal']=ref['principal']
                flags.remove('本金待核')
                flags.append('金额取自份额凭证')
            elif ref['kind']=='转让':
                if x['principal']!=ref['shares']:flags.append('份额与本金待核')
                x['shares']=ref['shares']
                flags.append('核受让对价及起息');continue
        if ref.get('principal') and ref['principal']!=ref.get('shares'):
            flags.append('凭证金额与份额待核');continue
        if not ref['shares'] or ref['shares']!=x['principal']:
            flags.append('份额与本金待核');continue
        x.update(shares=ref['shares'],start=ref['start'],end=ref.get('end'))
        if ref['kind']=='转让':flags.append('核受让对价及起息');continue
        if ref.get('rate'):
            if x['rate'] and D(ref['rate'])!=D(x['rate']):flags.append('利率冲突');x['rate']=None;continue
            x.update(rate=ref['rate'],rpage=None)
        if not x['start']:flags.append('缺取得日');continue
        accepted=[p for p in requests if x.get('masked') and x['product'] in p['purpose'] and p['value']==x['principal']
            and 0<=(date(x['start'])-date(p['days'][0])).days<=7]
        if accepted:
            last=max(p['days'][0] for p in accepted)
            x['requests']=[p['file'] for p in accepted if p['days'][0]==last]
        near=[p for p in pays if p['value']==x['principal'] and p['payer']==x['owner']
            and any(d and 0<=(date(x['start'])-date(d)).days<=7 for d in p['days'])]
        matches=[p for p in near if x['product'] in p['purpose'] and p.get('recipient',True)]
        # Retain every plausible receipt. Prefer one exact-day match, then the nearest prior day.
        if len(matches)>1 and all(p['days'][0] for p in matches):
            latest=max(p['days'][0] for p in matches if p['days'][0])
            matches=[p for p in matches if p['days'][0]==latest]
            flags.append('多笔同额，按最近交易日推荐')
        x['alternatives']=[p['file'] for p in matches]
        if not matches and near:
            x['alternatives']=[p['file'] for p in near]
        options=[p['file'] for p in matches]
        if not options and len(near)==1:
            flags.append('用途或收款方待核')
            x['conflict']=near[0]['file']
        used.update(options)
        x['options']=options
        if not x['rate']:flags.append('缺利率');continue
        end=cut or x['end']
        if not end:flags.append('请选择截止日');continue
        if x['end'] and not extend:end=min(end,x['end'])
        days=(date(end)-date(x['start'])).days
        if days<0:flags.append('日期倒置');continue
        value=D(x['principal'])
        interest=(value*D(x['rate'])*days/36500).quantize(D('.01'),rounding=ROUND_HALF_UP)
        x.update(days=days,until=end,interest=str(interest),subtotal=str(value+interest))
    request_count=collections.Counter(i for x in out for i in x.get('requests',[]))
    for x in out:
        ids=x.pop('requests',[])
        if len(ids)==1 and request_count[ids[0]]==1:x['accepted']=ids[0]
        opts=x.pop('options',[])
        if len(opts)==1 and used[opts[0]]==1:x['payment']=opts[0]
        else:x['flags'].append('付款多解' if opts else ('仅受理，缺去账凭证' if x.get('accepted') else '付款待核'))
        if x.get('payment'):
            r=next(p for p in pays if p['file']==x['payment'])
            x['paymentDay']=r['days'][0]
            x['alternatives']=[]
    return dict(rows=out,reports=reports,total=str(sum(D(x['principal'] or 0) for x in out)),
        unmatched=sum(len(v) for k,v in refs.items() if k not in contracts))


def prepare(c):
    c.execute("""create table if not exists desk.origin_record(
        file uuid primary key references zr.version(id), project_id uuid not null,
        rev text not null, data jsonb not null);
        alter table desk.origin_record enable row level security;
        grant select on desk.origin_record to zr_web;
        drop policy if exists origin_access on desk.origin_record;
        create policy origin_access on desk.origin_record for select to zr_web
          using(zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'))""")

def sync(c,pid,visible):
    import case_store,pypdfium2
    batch=c.execute("""select v.id,v.sha256,v.size_bytes,e.fragments,l.filename
        from zr.version v join zr.location l on l.file=v.id join desk.extraction e on e.file=v.id
        and e.sha=v.sha256 and e.engine=%s where v.id=any(%s)
        and not exists(select from desk.origin_record r where r.file=v.id and r.rev=%s)""",
        (ENGINE,list(visible),REV)).fetchall()
    for file,sha,size,f,name in batch:
        raw=''
        intro=''.join(t[1] for t in (f or [])[:16])
        if name.lower().endswith('.pdf') and ('份额确认书' in intro or '转让确认书' in intro or '去账' in intro or '受理单' in intro):
            try:
                with case_store.fetch(c.info.dbname,sha,size) as h,pypdfium2.PdfDocument(h) as doc:
                    pg=doc[0]
                    try:
                        tp=pg.get_textpage()
                        try:raw=tp.get_text_bounded()
                        finally:tp.close()
                    finally:pg.close()
            except (ValueError,OSError,pypdfium2.PdfiumError):pass
        data=parse(f or [],raw) if name.lower().endswith(('.pdf','.png','.jpg','.jpeg')) else {}
        # A notice may be embedded after the cover and the initial excerpt.
        if re.search(r'指定本案.{0,4}举证期限|收到本通知书之日起.{1,8}日|限期补正|限期提交|到庭时间|开庭时间|开庭日期|传票.{0,15}案号',re.sub(r'\s+','',''.join(x[1] for x in f or []))):
            data['deadline_check']=True
        if data.get('kind') in ('付款','受理'):
            data['purpose']='|'.join(re.findall(r'[\u4e00-\u9fff]{2,20}(?:\d{1,3}号)?',data['purpose']))
        c.execute("""insert into desk.origin_record values(%s,%s,%s,%s) on conflict(file)
            do update set data=excluded.data,rev=excluded.rev""",(file,pid,REV,Jsonb(data)))
    return ledger([dict(r,file=str(i)) for i,r in c.execute(
        'select file,data from desk.origin_record where file=any(%s) and rev=%s and data ? %s',
        (list(visible),REV,'kind'))])

def review_files(c,pid):
    rows=c.execute('''select v.id,r.data,e.state from zr.version v
        left join desk.origin_record r on r.file=v.id and r.rev=%s
        left join desk.current_extraction e on e.file=v.id and e.engine=%s
        where v.project_id=%s and not exists(select from zr.version n where n.prior=v.id)''',(REV,ENGINE,pid)).fetchall()
    items=[dict(r['data'],file=str(r['id'])) for r in rows if r['data'] and 'kind' in r['data']]
    book=ledger(items)
    needed={r['file'] for r in book['rows'] if r['flags']}
    seen={r.get(k) for r in book['rows'] for k in ('proof','payment')}
    seen.update(i for x in book['rows'] for i in x.get('alternatives',[]))
    needed.update(r['file'] for r in items if r['kind'] in ('份额','转让','付款') and r['file'] not in seen)
    deadlines={str(r['id']) for r in rows if (r['data'] or {}).get('deadline_check')}
    return needed|deadlines|{str(r['id']) for r in rows if r['state']!='已解析'},book,deadlines

def endpoint():
    from flask import g,request,abort,send_file
    if not hasattr(g,'shadow') or g.user['level'] not in ('admin','operator'):abort(403)
    cut=request.args.get('cutoff') or None
    if cut:
        try:cut=date(cut).isoformat()
        except ValueError:abort(400)
    rows=g.c.execute("""select v.id,v.sha256,v.size_bytes,l.filename,r.data from zr.version v
        join zr.location l on l.file=v.id join desk.origin_record r on r.file=v.id
        where v.project_id=%s and r.rev=%s and not exists(select from zr.version n where n.prior=v.id)
        order by v.id""",(g.p,REV)).fetchall()
    result=ledger([dict(x['data'],file=str(x['id'])) for x in rows if x['data'] and 'kind' in x['data']],cut,request.args.get('extend')=='1')
    for x in result['rows']:
        x['task']=str(uuid.uuid5(uuid.UUID(str(g.p)),'intake:'+x['file']))
    templates={str(x['id']):x for x in rows if re.search(r'模板.*\.(xlsx|docx)$',x['filename'],re.I) and x['size_bytes']<=5*1024**2}
    result['templates']={i:x['filename'].split('.')[-1].lower() for i,x in templates.items()}
    which=request.args.get('template')
    if not which:return result
    if which not in templates:abort(404)
    import case_store,form_export,io
    t=templates[which];ext=result['templates'][which]
    lines=[dict(seq=i,label=r['product']+' '+r['number'],principal=r['principal'],interest=r.get('interest'),
        calculated=r.get('subtotal'),amount=None,fee_raw=None,word_rate=D(r['rate'])/100 if r['rate'] else None,
        period=(r.get('start') or '')+' 至 '+(r.get('until') or '待核'),state='待核',recalc=r.get('interest'))
        for i,r in enumerate(result['rows'],1)]
    try:
        with case_store.fetch(g.c.info.dbname,t['sha256'],t['size_bytes']) as h:
            buf=form_export.export(h.read(),ext,lines)
    except (KeyError,ValueError,OSError):abort(422)
    return send_file(io.BytesIO(buf),as_attachment=True,download_name='待核草稿.'+ext)

