"""Generate unapproved hypotheses. Neither repeated sources nor aliases imply attribution."""
import hashlib,json,re,unicodedata
from collections import defaultdict,Counter
from pathlib import Path
from decimal import Decimal as D
from link_policy import TAGS
from psycopg.types.json import Jsonb
import govern,psycopg
from psycopg.rows import dict_row
from hub_sync import PROJECT
terms=json.loads(Path(__file__).with_name('semantic-terms.json').read_text())
VERSION='terms-2'

def source_order(row,prior):
    # Keep the previous review's evidence ID only if still an active copy of this fingerprint.
    return row['id']!=prior.get(row['fingerprint']),str(row['file']),str(row['id'])

def local_field(parts,pos,start,raw):
    # Only literal labels at this token can override the broad context. Never
    # look past a different number, a different column, or a page boundary.
    loc,text,mode=parts[pos]
    left=text[max(0,start-64):start]
    if pos and mode=='正文' and start<64 and parts[pos-1][2]==mode:
        prev=re.fullmatch(r'(.+) · 行(\d+)',parts[pos-1][0])
        line=re.fullmatch(r'(.+) · 行(\d+)',loc)
        if prev and line and line[1]==prev[1] and int(line[2])==int(prev[2])+1:
            left=(parts[pos-1][1][-64:]+left)[-64:]
    left=''.join(unicodedata.normalize('NFKC',left).split())
    left=re.sub(r'(?:为|[:])?(?:人民币|¥)?$', '', left)
    if left.endswith('暂合计'):return '合计','暂合计'
    if re.search(r'资金占用费(?:,?暂计至\d{4}年\d{1,2}月\d{1,2}日)?$',left):
        return '资金占用费','资金占用费'
    if left.endswith('实际冻结金额'):return '实际冻结金额','实际冻结金额'
    end=start+len(raw)
    right=''.join(text[end:end+24].split())
    if left.endswith(('以','以金额')) and re.match(r'(?:万|亿)?元为限(?:做|作|予以)?冻结',right):
        return '保全限额','冻结'

def norm(s):
    return re.sub(r'0+([1-9]\d*号)',r'\1',re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',s))).lower()
def classify(context,kind):
    for label,words in TAGS.items():
        for term in words+terms['terms'][label]:
            if term in context and term not in ('收益','回报','利得','律师费','仲裁费','公证费'):
                return label,term
    return kind,''
def matcher(bills):
    plans=defaultdict(set);values=defaultdict(list)
    for l in bills:
        plan=re.split(r'号',norm(l['label']).replace('受让',''))[0]
        if '号' in l['label']:plan+='号'
        else:plan=plan.replace('x类','')
        plans[plan].add(l['seq'])
        for key,title in [('principal','本金'),('amount','申报'),('interest','利息'),('fee','费用')]:
            if l[key] is not None:values[l[key]].append((l['seq'],title))
    def names(text):
        s=norm(text)
        return sorted(k for k in plans if k in s)
    def match(parts,path,pos,start,raw,kind,amount,header=None,pathnames=None):
        from page_numbers import region
        if parts[pos][2]=='OCR' and region(parts[pos][0]):
            tags={'诉讼请求暂合计':'合计','暂计资金占用费':'费用','起诉状付款陈述':'支付','计划实收信托':'总额'}
            return dict(tag=tags.get(kind,'金额'),word=kind,plans=[],basis='',status='背景或条款',
                        lines=[],same=[],related=[],peer_count=0,context=kind)
        if pathnames is None:pathnames=names(path)
        if header is None:header=names(''.join(x[1] for x in parts[:24])[:1800])
        part=parts[pos][1]
        context=' '.join([p[1][-70:] for p in parts[max(0,pos-2):pos]]+[part[max(0,start-65):start+len(raw)+20]])
        near=names(context)
        labels=near or header or pathnames
        where='邻近正文' if near else '文首' if header else '目录' if pathnames else ''
        field=local_field(parts,pos,start,raw)
        tag,word=field or classify(context,kind)
        v=amount
        # Preserve provenance and product hints, without turning a claim,
        # subtotal or restraint on property into evidence of a principal payment.
        matches=[] if field else values[v]
        rows_by_name=set().union(*(plans[l] for l in labels))
        eligible=[(n,k) for n,k in matches if n in rows_by_name]
        if v is None:status='缺单位或金额'
        elif field or tag in ['合同门槛','示例','费率条件','主体信息','余额','合计']:status='背景或条款'
        elif len(labels)>1:status='多产品待辨'
        elif len(eligible)==1 and where!='目录':status='产品及金额相符'
        elif eligible:status='多个可能或仅目录'
        elif labels and matches:status='产品与金额不一致'
        elif labels:status='仅产品关联'
        elif matches:status='仅同额'
        else:status='待补依据'
        data=dict(tag=tag,word=word,plans=labels,basis=where,status=status,lines=[n for n,k in eligible],
                  same=[f'#{n} {k}' for n,k in matches],related=[],context=context[-150:])
        return data
    return names,match

def upload_matcher(parts,path,names,match):
    """Bound a new document's associations to the same row, column and claim field."""
    import cloud_table
    table=cloud_table.index(parts,names)
    header=sorted({n for x in parts[:24] if x[2] not in ('单元格','表格') for n in names(x[1][:1800])})
    pathnames=names(path)
    fields={'本金':'本金','费用':'费用','利息':'利息','申报':'申报','诉讼费':'费用','申报债权总额':'申报'}
    def classify_upload(x):
        j=x['pos']
        args=x['offset_start'],x['raw'],x['kind'],x['amount']
        evidence,_=cloud_table.projected(parts,x)
        if evidence is parts:
            d=match(parts,path,j,*args,header,pathnames)
        else:
            labels,risk=table.get(j,([],False))
            restricted=[['产品',' '.join(labels),'表格']]+evidence
            d=match(restricted,'',2,*args,[],[])
            if risk or cloud_table.foreign(evidence[0][1]):
                d.update(status='缺单位或金额',lines=[],same=[])
        field=fields.get(x['kind'],fields.get(d['tag']))
        matches=[m for m in d['same'] if int(m.split()[0][1:]) in d['lines']]
        target=[m for m in matches if m.endswith(' '+field)] if field else matches
        if target and d['status'] in ('多个可能或仅目录','产品及金额相符'):
            d['lines']=sorted({int(m.split()[0][1:]) for m in target})
            if len(d['lines'])==1 and d['basis']!='目录' and field:
                d['status']='产品及金额相符'
        if matches and field and not target:
            d.update(status='产品与金额不一致',lines=[])
        if d['status'] in ('背景或条款','多产品待辨','缺单位或金额'):d['lines']=[]
        if x['unit']=='币种待核':d.update(status='缺单位或金额',lines=[],same=[])
        return d
    return classify_upload

def build(c,file=None):
    def rows(q,a=()):return c.execute(q,a).fetchall()
    if file is None:
        facts=govern.build(rows)
        targets={f['key'][1:] for f in facts['facts'] if f['kind']=='候选组'}
    bills=rows('select seq,label,amount,principal,interest,fee from zr.line where project_id=%s order by seq',(PROJECT,))
    names,match=matcher(bills)
    refs=defaultdict(list)
    if file is None:
        for x in rows('select * from desk.fact_source where seq is null order by id'):
            if x['fingerprint'] in targets:refs[x['file']].append(x)
    else:
        targets=set()
        for x in rows("""select a.*,v.sha256,encode(sha256(convert_to(jsonb_build_array(v.sha256,a.engine,a.pos,a.offset_start,
            a.raw,a.kind,a.unit,a.amount,a.seq)::text,'UTF8')),'hex') fingerprint
            from desk.current_amount a join zr.version v on v.id=a.file where a.file=%s and a.project_id=%s and a.seq is null
            and v.legacy_id is null and not exists(select from zr.version where prior=v.id) order by a.id""",(file,PROJECT)):
            refs[file].append(x);targets.add(x['fingerprint'])
    prior={r['fingerprint']:r['source'] for r in rows("""select fingerprint,source from desk.cross_link
            where project_id=%s and version='terms-1' and fingerprint=any(%s::text[])""",(PROJECT,sorted(targets)))}
    results={};groups=defaultdict(set)
    for r in rows("""select e.file,e.fragments,case when l.space='上传库' then l.filename else l.path end as path from desk.current_extraction e join zr.location l on l.file=e.file where e.file=any(%s::uuid[]) and e.engine='local-1' order by e.file,l.path,l.filename""",(list(refs),)):
        parts=r['fragments'];pathnames=names(r['path']);header=names(''.join(x[1] for x in parts[:24])[:1800])
        upload=upload_matcher(parts,r['path'],names,match) if file is not None else None
        for x in refs[r['file']]:
            fp=x['fingerprint'];pos=x['pos']
            data=upload(x) if upload else match(parts,r['path'],pos,x['offset_start'],x['raw'],x['kind'],x['amount'],header,pathnames)
            labels=data['plans']
            if fp not in results:results[fp]=(x,data)
            else:
                previous,old=results[fp]
                if source_order(x,prior)<source_order(previous,prior):results[fp]=(x,data)
                if labels!=old['plans'] or old['status']=='副本目录冲突':
                    results[fp][1].update(status='副本目录冲突',lines=[],plans=sorted(set(labels+old['plans'])))
    for fp,(x,d) in results.items():
        if x['amount'] and len(d['plans'])==1 and d['status'] not in ('背景或条款','副本目录冲突'):
            groups[(d['plans'][0],x['amount'])].add(fp)
    for pool in groups.values():
        for fp in pool:
            peers=sorted(f for f in pool if results[f][0]['sha256']!=results[fp][0]['sha256'])
            d=results[fp][1]
            d.update(related=peers[:12],peer_count=len(peers))
    assert targets==set(results)
    with c.cursor() as cur:
        cur.executemany('insert into desk.cross_link values(%s,%s,%s,%s,%s) on conflict do nothing',
            [(PROJECT,fp,x['id'],VERSION,Jsonb(d)) for fp,(x,d) in sorted(results.items())])
    stats=dict(total=len(results),model=terms['model'],types=Counter(d['status'] for x,d in results.values()),
        cross_document=sum(bool(d['related']) for x,d in results.values()),lexicon=sum(d['word'] in terms['terms'].get(d['tag'],[]) for x,d in results.values()))
    return stats
if __name__=='__main__':
    with psycopg.connect(row_factory=dict_row) as c:
        c.execute('set search_path=pg_catalog,zr')
        stats=build(c)
    print(stats)
    Path('relations-check.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2))
