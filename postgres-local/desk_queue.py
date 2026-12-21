"""Consolidate automatic work at read time. Never discard a manual disposition."""
import collections,re
from phase7 import family
import origins

def compact(c,pid,tasks,extras,actions):
    active,book,deadlines=origins.review_files(c,pid)
    lines=c.execute("""select l.seq,l.label,l.principal,min(k.start)::text start,count(distinct k.start) dates
        from zr.line l left join zr.calculation k on k.claim_line=l.id group by l.id""").fetchall()
    byseq={t['seq']:t for t in tasks if t['step']=='filing-reconcile' and t['seq'] and t['status']=='待办理'}
    candidates={}
    for r in book['rows']:
        eligible=[l for l in lines if family(l['label'])==r['product'] and r['principal'] and l['principal']==origins.D(r['principal'])]
        if len(eligible)>1 and r.get('start'):
            eligible=[l for l in eligible if l['dates']==1 and l['start']==r['start']]
        if len(eligible)==1:candidates[r['file']]=eligible[0]['seq']
    counts=collections.Counter(candidates.values())
    assigned={str(a['file']) for a in actions if a['state'] in ('通过','待律师复核','已签收','接收')}
    intake={str(t['file']):t for t in tasks if t['step']=='intake-review'}
    for file in deadlines:
        t=intake.get(file)
        if t and t['rev']==1:t['title']='核实送达日、期限及办理结果 · '+str(t['document'])
    for r in book['rows']:
        if r['file'] in deadlines:continue
        seq=candidates.get(r['file'])
        target=byseq.get(seq)
        src=intake.get(r['file'])
        if not target or counts[seq]!=1 or not src or src['rev']!=1 or src['assignee']!=target['assignee'] or src['due']:continue
        if target['rev']!=1:continue
        active.discard(r['file'])
        target['merged']=[dict(file=r['file'],title='合同 '+r['number'][-8:])]
        for key,label in [('proof','份额凭证'),('payment','去账回单'),('accepted','受理单'),('conflict','疑点回单')]:
            if r.get(key):target['merged'].append(dict(file=r[key],title=label))
        flags=[f for f in r['flags'] if f not in ('客户待核','请选择截止日','缺利率')]
        prior=target['title'].split(' · ')[-1].split('、')
        flags+=[f for f in prior if f not in ('付款缺失或多解','合同缺失或多解','核对持有人与凭证')]
        target['title']=f"第{seq}笔 · {r['product']} · "+('、'.join(dict.fromkeys(flags)) or '最终确认')
    for x in extras:
        file=str(x['file'])
        if x['status'] in ('金额差异','待识别') or x['kind']=='换版':active.add(file)
        elif file not in assigned and (x['kind'] in ('补正','回执','处置','估值','意见') or
            (x['kind']=='程序' and x.get('urgent'))):active.add(file)
    return [t for t in tasks if t['step']!='intake-review' or t['rev']>1 or t['due'] or
        t['status']!='待办理' or str(t['file']) in active]

