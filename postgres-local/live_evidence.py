"""Read-through evidence ledger. Only current, visible, unadjudicated versions."""
import re, collections
from decimal import Decimal
from claims import product_key
from phase7 import scan, family
from center_parse import ENGINE

SOURCES="""
with scope as (select %s::uuid pid,%s::text engine),
visible as materialized (select id,project_id,doc,edition,sha256,prior,legacy_id from zr.version where project_id=(select pid from scope)),
linked as materialized (
 select distinct a.file from zr.anchor a join zr.citation c on c.anchor_id=a.id
 join zr.relation r on r.src=c.id join zr.line l on l.id=r.dst where a.project_id=(select pid from scope)),
latest as materialized (select v.* from visible v where v.legacy_id is null
 and not exists(select from linked a where a.file=v.id)
 and not exists(select from visible n where n.prior=v.id)),
counts as materialized (
 select file,count(*) hits from desk.current_amount
 where project_id=(select pid from scope) and engine=(select engine from scope)
   and file in (select id from latest) group by file)
select v.id file,v.edition,v.sha256,d.title,v.prior,e.state,
  (select string_agg(x->>1,E'\n' order by n) from jsonb_array_elements(e.fragments) with ordinality p(x,n) where n<=120) excerpt,
  coalesce(a.hits,0) hits
from latest v join zr.document d on d.id=v.doc
left join desk.current_extraction e on e.project_id=v.project_id and e.file=v.id
  and e.sha=v.sha256 and e.engine=(select engine from scope)
left join counts a on a.file=e.file
order by v.id
"""
VALUE=re.compile(r'(?<!\d)(本金|认购金额|付款金额|回款金额|交易金额|申报金额|评估价值|评估金额|处置金额|到账金额|合同金额|认购资金金额|份额金额)\s*[:：]?\s*(?:人民币|¥|￥)?\s*((?:\d{1,3}(?:,\d{3})+|\d{1,18})(?:\.\d{1,2})?)\s*(万元|元)(?![美港])')
def identify(text):
    text=text.split('本机原件提取的候选读数')[0]
    compact=re.sub(r'\s+','',text)
    if re.search('评估报告|估值报告',compact[:150]):kind='估值'
    elif re.search('资产处置|处置协议|处置回款',compact[:150]):kind='处置'
    elif re.search('法律意见书|律师意见',compact[:150]):kind='意见'
    elif re.search('民事起诉状|民事裁定书|民事判决书|授权委托书|开庭通知|会议通知|法院传票|案件受理通知',compact[:150]):kind='程序'
    elif re.search('申报回执|收件回执|申报受理回执',compact[:140]):kind='回执'
    elif '份额确认' in compact[:150]:kind='份额'
    elif re.search('回单|银行流水|转账凭证',compact[:150]):kind='付款'
    elif '合同' in compact[:150]:kind='合同'
    elif re.search('补正通知|补件通知',compact[:150]):kind='补正'
    else:kind='金额'
    values=set()
    for m in VALUE.finditer(text):
        if re.search('美元|港币|外币|USD|HKD|作废|撤销|未支付|示例',text[max(0,m.start()-30):m.end()+12]):continue
        values.add((m[1],Decimal(m[2].replace(',',''))*(10000 if m[3]=='万元' else 1)))
    extra=''
    try:fact=scan(text) if kind in ('付款','份额') else None
    except (ArithmeticError,ValueError):fact=None
    if fact:
        if not values:values.add(('认购金额' if kind=='份额' else '交易金额',fact[3]))
        extra=str(fact[2])+(f' · {fact[4]} 份' if fact[4] is not None else '')
    if kind=='金额' and not values:return
    return kind,sorted(values),extra

def project(rows,pid,lines):
    # RLS on both version and extraction is authoritative for recycle and restore.
    # Aggregate visible candidates once per request. Per-file correlated counts
    # would repeat the retirement, identity and permission checks for every PDF.
    bills=collections.defaultdict(list)
    for l in lines:bills[family(l['label'])].append(l)
    by_line=collections.defaultdict(list)
    items=[];groups=collections.defaultdict(list)
    for f in rows(SOURCES,(pid,ENGINE)):
        text=f.pop('excerpt') or ''
        info=identify(text)
        if not info and not f['prior']:continue
        kind,values,extra=info or ('换版',[],'需核对替换依据')
        norm=product_key(text)
        names=[k for k in bills if k and k in norm]
        choices=bills[names[0]] if len(names)==1 else []
        seqs=set(map(int,re.findall(r'第(\d{1,6})笔',norm)))
        if seqs:choices=[x for x in choices if x['seq'] in seqs]
        amounts={v for _,v in values}
        if len(choices)>1 and len(amounts)==1 and kind in ('合同','份额','付款'):
            choices=[l for l in choices if l['principal'] in amounts]
        link=choices[0] if len(choices)==1 else None
        status='关联待核' if link else '归属待核'
        if len(amounts)>1:status='多金额待核'
        if link and any(k in ('本金','认购金额','合同金额','申报金额') and v!=link['amount' if k=='申报金额' else 'principal'] for k,v in values):
            status='金额差异'
        if not text:status='待识别'
        node={'补正':'claim-feedback','估值':'property-evidence','处置':'property-evidence','意见':'M41','程序':'claim-meeting'}.get(kind,'claim-filing')
        found=re.search(r'(?:信托产品名称|产品名称|信托计划名称|产品名|信托产品)\s*[:：]\s*([^\r\n，,；;。]{2,55})',text)
        prod=found[1].strip() if found else (names[0] if len(names)==1 else '')
        if not prod:
            plan=re.search(r'(?:中融[-－—–]?)?([\u4e00-\u9fff]{2,10}\d+号)(?:集合资金信托计划|第\d+期)',norm[:300])
            if plan:prod=plan[1]
        summary='、'.join(f'{k} {v:,.2f} 元' for k,v in values[:4])
        item=dict(**f,urgent=bool(re.search('开庭通知|会议通知|法院传票|案件受理通知|限期|举证通知|应诉通知',text[:350])),fields=[dict(label=k,yuan=str(v)) for k,v in values],product=prod,kind=kind,node=node,seq=link['seq'] if link else None,
            status=status,summary=summary,extra=extra)
        # Match only a unique pair of the same product and matching visible ID.
        number=re.search(r'合同编号(?:为|[:：])?((?:〔已遮蔽〕)?[A-Za-z0-9-]{6,60})',re.sub(r'\s+','',text)[:500])
        if prod and number and kind in ('合同','份额'):
            groups[(prod,number[1])].append(item)
        items.append(item)
        if link:by_line[link['seq']].append(item)
    for pair in groups.values():
        if len(pair)==2 and {a['kind'] for a in pair}=={'合同','份额'}:
            for a,b in (pair,pair[::-1]):
                a['peer']=dict(file=b['file'],title=b['title'],kind=b['kind'])
    return items,by_line

def annotate(items,lines):
    for l in lines:
        additions=items.get(l['seq'],[])
        if not additions:continue
        for a in additions:
            if any(e['file']==a['file'] for e in l['evidence']):continue
            l['evidence'].append(dict(file=a['file'],title=a['title'],edition=a['edition'],sha256=a['sha256'],
                purpose='候选'+a['kind']+' · '+a['status'],locator=a['summary'] or a['extra'] or '核对原件',newer=False))
            if a['status'] in ('金额差异','多金额待核'):l['flags'].append('补充材料金额待核')
