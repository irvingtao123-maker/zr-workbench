"""Local, reproducible source ledger. Never consult a declaration or a calculation sheet."""
import uuid, re, collections, datetime, hashlib
from decimal import Decimal as D, ROUND_HALF_UP
from psycopg.types.json import Jsonb
from center_parse import ENGINE
from origin_inputs import (DATE, amount, anonymous_id, candidate_id, compact, confirmation,
    contract_code, labeled_principal, normalize_label, parse_document,
    product_name, contract_rates, institution, contract_period, reconcile_period, interest_basis, NUM, iso_date, payment_serial)
import fee_evidence, transfer_forms
from origin_inputs import anonymous_ids, payment_for
REV='orig-31:'+ENGINE
date=datetime.date.fromisoformat
def day(groups):
    try:return datetime.date(*map(int,groups)).isoformat()
    except (ValueError,TypeError):return None

def customer(name):
    return hashlib.sha256(name.encode()).hexdigest()[:8] if name else None

def transfer_terms(text):
    # Only explicit terms of a single, complete assignment. A date embedded
    # in the transaction ID does not establish the interest accrual date.
    conflicts=[]
    def unique(values,label):
        values=set(values)
        if len(values)==1 and None not in values:return values.pop()
        if values:conflicts.append(label+'待核')
    def money(labels):
        return unique((amount(n,u) for n,u in re.findall(rf'(?:{labels})[:：]?(?:人民币)?({NUM})(亿元|万元|元)',text)),labels.split('|')[0])
    def date_value(labels):
        return unique((iso_date(v) for v,*_ in re.findall(rf'(?:{labels})[:：]?({DATE}|\d{{8}})(?!\d)',text)),labels.split('|')[0])
    units=unique((amount(n,'万元' if u=='万份' else '元') for n,u in re.findall(
        rf'(?:受让份额|转让份额|过户份额)[:：]?({NUM})(万份|份)',text)),'受让份额')
    full=bool(re.search(r'(?:转让方式|转让范围|受让方式|受让范围)[:：]?(?:全额|全部|完整|100[%％])|本次(?:全部|全额)(?:受让|转让)',text)
              and not re.search(r'部分转让|部分受让|分次转让|多次转让|不属于全|非全|未全|分笔受让|未生效|已撤销|作废|样本|示例(?:合同|文本|文件|确认书)|填表示例',text))
    return dict(fullTransfer=full,priorHolder=anonymous_id(text,'seller'),price=money('转让对价|受让对价|转让价款|受让价款'),
                principal=money('受让本金|转让本金'),shares=units,acquired=date_value('转让确认日|受让确认日|过户日|过户确认日'),
                start=date_value('受让起息日|受让人起息日|受让计息起始日'),disputes=conflicts)

def subscription_notice(pages):
    """The signature page records a requested subscription, never the acquisition."""
    facts=[]
    for n,lines in pages.items():
        text=compact(''.join(lines)).split('本机原件提取')[0]
        if '签署页' not in text or '收益率公示表' not in text or re.search('作废|示例|撤销',text):continue
        product=product_name(text)
        if not product:continue
        for m in re.finditer(rf'(?:认购|申购)[^。]{{1,100}}?份额[:：]?({NUM})(万份|份)[,，]年化(?:预期|参考)收益率[:：]?(\d{{1,2}}(?:\.\d{{1,6}})?)[％%]',text):
            units=amount(m[1],'万元' if m[2]=='万份' else '元')
            if units:facts.append(dict(kind='签署公示表',page=n,product=product,units=units,quotedRate=m[3]))
    return facts[0] if len(facts)==1 else {}

def assignment_details(pages,product,number):
    quotes=[];assigned=[]
    for page,lines in pages.items():
        text=compact(''.join(lines)).split('本机原件提取')[0]
        for m in re.finditer(rf'转让价款_+元人民币[（(]大写[）)][，,]({NUM})_*元人民币[（(]小写[）)]',text):
            if amount(m[1]):quotes.append(dict(page=page,value=amount(m[1])))
        for m in re.finditer(rf'(?<![\d,.])({NUM})项下对应_*份信托单位[（(]以下简称[“"]转让标的[”"][）)]转让予受让方',text):
            assigned.append((page,amount(m[1])))
    details=dict(kind='转让协议',product=product,number=number,quotes=quotes)
    if assigned:
        details['assignedSources']=[dict(page=n,value=v) for n,v in assigned]
        if all(v for _,v in assigned) and len({v for _,v in assigned})==1:
            details.update(assignedPage=assigned[0][0],assignedUnits=assigned[0][1])
        else:details['assignmentConflict']=True
    return details

def parse(f,original=''):
    # PDF fragments preserve page numbers. A native first page is a better
    # reading of that page only, never a replacement for the whole document.
    pages=collections.defaultdict(list)
    for loc,text,*_ in f:
        where=re.match(r'第(\d+)页',loc)
        if not where:break
        pages[int(where[1])].append(text)
    else:
        if any(n!=1 for n in pages):
            result=bank_pages(pages,original)
            if result is not None:return result
    return single_document(f,original)

def bank_pages(pages,original):
    heads=[compact(''.join(lines))[:260] for lines in pages.values()]
    if not any(re.search('回单|汇款|交易金额|受理单|原交易流水号|冲正',h) for h in heads):return None
    if any(re.search('信托合同|份额确认书|转让确认书|转让协议|管理报告|特殊业务申请表|收益率公示表|生效裁判费用承担',h)
           for h in heads):return None
    entries=[];requests=[];reversals=[];missing=[]
    for n,lines in sorted(pages.items()):
        record=single_document([('第1页',t) for t in lines],original if n==1 else '')
        loc=f'第{n}页'
        if record.get('kind')=='付款':entries.append(dict(record,locator=loc))
        elif record.get('kind')=='受理':requests.append(dict(record,locator=loc))
        elif record.get('reversals'):
            reversals.extend(dict(x,locator=loc) for x in record['reversals'])
        else:missing.append(loc+' 回单状态或流水号待核')
    for entry in entries:
        if missing or (reversals and not entry.get('serialDigest')):entry['serialConflict']=True
    return dict(kind='流水表',entries=entries,requests=requests,reversals=reversals,
                unresolvedCount=len(missing),unresolved=missing[:30])

def single_document(f,original=''):
    record=_parse(f,original)
    if not record:return {}
    kind=record.get('kind')
    roles={'合同':('holder',),'份额':('holder',),'转让':('buyer','seller'),
           '转让协议':('buyer','seller'),'付款':('payer','payee'),'受理':('payer','payee')}
    if kind not in roles and kind!='转让申请':return record
    body='\n'.join(t for _,t,*_ in f)
    if kind in ('付款','受理'):
        body=(original or body).split('本机原件提取')[0]
    elif original:body+='\n'+original
    ambiguous=any(len(anonymous_ids(body,role))>1 for role in roles.get(kind,()))
    if kind in ('付款','受理'):
        if ambiguous:record['partyConflict']=True
        return record
    if ambiguous:
        record['partyConflict']=True
        record['owner']=None
    if '合同核验码' in body:
        tags=re.findall(r'合同核验码\s*[:：]\s*(K[A-F0-9]{16})(?![0-9A-Za-z_-])',body)
        if len(set(tags))==1 and len(tags)==body.count('合同核验码'):record['contractTag']=tags[0]
        else:record['tagInvalid']=True
    if (kind in ('合同','份额','转让','转让协议','转让申请') and not record.get('contractTag')
            and record.get('number','').startswith((record.get('product') or '')+'-E-')):
        record['tailOnly']=True
    if kind=='转让协议':
        record.update(owner=anonymous_id(body,'buyer'),priorHolder=anonymous_id(body,'seller'))
    return record

def _parse(f,original=''):
    pages=collections.defaultdict(list)
    for loc,t,*_ in f:
        m=re.search(r'第(\d+)页',loc)
        pages[int(m[1]) if m else 1].append(t)
    if '生效裁判费用承担' in compact(''.join(pages[1])):return fee_evidence.parse_award(pages)
    if fee_evidence.is_excerpt(pages):return fee_evidence.parse_evidence(pages)
    raw='\n'.join(pages[1])
    s=compact(original or raw).translate(str.maketrans('—–－‐‑', '-----')).replace('类-E-', '-E-')
    product=product_name(original or raw)
    nums=lambda t: [amount(x) for x in re.findall(r'(?<![\d,])\d{1,3}(?:,\d{3})+\.\d\d(?!\d)',t) if amount(x)]
    masked='脱敏文字副本' in s[:60] or '〔已遮蔽〕' in s[:500]
    tail=re.search(r'-E-(\d{8})(?![A-Za-z0-9_-])',s)
    number=contract_code(s,start_limit=800)
    if not number and masked and product and tail and tail.start()<600:number=product+'-E-'+tail[1]
    if '份额确认书' in s[:180] or '转让确认书' in s[:180]:
        body=''.join(compact(''.join(lines)).split('本机原件提取')[0] for lines in pages.values())
        body+=compact(original).split('本机原件提取')[0]
        if re.search(r'作废|撤销|未生效|失效|样本|样表|模板|填表示例|示例确认书|草稿|无效',body):return {}
    if '特殊业务申请表' in s[:150]:
        return transfer_forms.parse_application(pages,raw,product,number)
    from origin_inputs import NOT_DEBIT, REVERSED, payment_memo
    # OCR candidate summaries repeat numbers and sometimes alternate readings.
    # Use only the source portion for every field, including status and serial.
    bank=(original or raw).split('本机原件提取')[0]
    front=compact(bank)
    title=front[:110]
    # A contract can mention a bank's conditions or a sample debit. Never
    # change its classification based on instructions quoted in that text.
    bank_form=not re.search('信托合同|份额确认书|转让确认书|转让协议|管理报告',front[:260])
    acceptance=re.search(r'转账受理单|汇款受理单|银行受理单|^受理单|仅表明.{0,15}受理',front)
    if bank_form and (acceptance or ('受理单' in title and not re.search('去账|来账',title) and '回单' not in title)):
        head=re.split('提示[:：]',front)[0]
        when=re.search(DATE,head)
        vals={amount(v) for v in re.findall(r'(?<![\d,.])(?:'+NUM+r'(?=元)|\d+\.\d\d)(?![\d,.])',head) if amount(v)}
        vals.update(nums(head))
        if when and day(when.groups()) and len(vals)==1 and not re.search('失败|冲正|退款|撤销|退汇',front):
            return dict(kind='受理',value=vals.pop(),payer=anonymous_id(bank,'payer'),masked=masked,
                days=[day(when.groups())],**payment_memo(bank),payee=anonymous_id(bank,'payee'),
                recipientName=institution(head,True),locator='第1页')
        return {}
    slip=bank_form and re.search('回单|汇款|交易金额|原交易流水号|冲正',front)
    if slip and REVERSED.search(front):
        # An incoming credit or a zero-amount reversal can invalidate an
        # outgoing receipt in another file. Never book it as a fresh debit.
        prior=r'原(?:交易|银行)?(?:流水号|编号|参考号)'
        references=re.findall(prior+r'[:：\s]*([A-Za-z0-9-]+)(?![A-Za-z0-9*＊-])',bank)
        if re.search(prior,bank):
            serial=payment_serial(references[0]) if len(set(references))==1 and len(references)==len(re.findall(prior,bank)) else {}
        else:serial=payment_serial(bank,labelled=True)
        return dict(kind='流水表',entries=[],reversals=[dict(serial,locator='第1页')] if serial.get('serialDigest') else [],
                    unresolvedCount=0 if serial.get('serialDigest') else 1)
    if slip and (NOT_DEBIT.search(front) or
                 re.search(r'美元|港币|欧元|日元|USD|HKD|EUR|JPY|(?<!\d)[-−－][¥￥]?\d[\d,]*\.\d\d',front,re.I)):
        return {}
    if slip and masked and re.search(r'回单[（(]去账[）)]',title):
        when=re.search(r'交易时间.{0,65}?'+DATE,front)
        nums_found={amount(x) for x in re.findall(r'(?<![\d,.])(?:\d{1,16}|\d{1,3}(?:,\d{3})+)\.\d\d(?!\d)',front) if amount(x)}
        if when and day(when.groups()) and len(nums_found)==1:
            return dict(kind='付款',value=nums_found.pop(),payer=anonymous_id(bank,'payer'),masked=True,
                days=[day(when.groups())],**payment_memo(bank),locator='第1页',
                recipientName=institution(front,True),payee=anonymous_id(bank,'payee'),recipient=False,
                **payment_serial(bank,labelled=True))
    owner=anonymous_id('\n'.join(t for _,t,*_ in f))
    if '收益率公示表' in s[:290]:
        notice=subscription_notice(pages)
        if notice:return notice
    if product and number and '信托受益权转让协议' in s[:100] and '转让确认书' not in s[:180]:
        return assignment_details(pages,product,number)
    if product and number and '份额确认书' in s[:180]:
        who=re.search(r'尊敬的([\u4e00-\u9fff]{2,6})[:：]',s)
        if not masked and not owner and who:
            owner=customer(who[1])
        return dict(kind='份额',product=product,number=number,owner=owner,masked=masked,
                    **confirmation(s))
    if product and number and '转让确认书' in s[:180]:
        money=nums(original or raw)
        who=re.search(r'([一-龥]{2,6})\s+([一-龥]{2,6})\s+\d{4}\s+\d+\s+\d+\s+SYQZR',original or raw)
        buyer=anonymous_id(original or raw,'buyer')
        if not masked and not buyer and who:buyer=customer(who[2])
        terms=transfer_terms(s)
        terms['priorHolder']=anonymous_id(original or raw,'seller')
        issued_units=transfer_forms.confirmed_scope(s)
        if issued_units:
            terms['issuedUnits']=issued_units
            if terms['shares'] and D(terms['shares'])!=D(issued_units):terms['disputes'].append('确认书份额冲突')
            terms['shares']=issued_units
        if not terms['shares'] and not terms['fullTransfer'] and len(money)==1:
            terms['shares']=money[0]
        # The agreement date can precede issuance. Prefer the explicit dated
        # confirmation stamp only when the confirmation defines its effect.
        issued=re.search(r'公司[（(]签章[）)]_+年_+月_+日(\d{4})(\d{2})(\d{2})(?!\d)',s)
        if issued and '受让方自本确认书出具之日起享有' in s:
            effective=day(issued.groups())
            if terms['acquired'] and effective!=terms['acquired']:terms['disputes'].append('转让确认日冲突')
            elif effective:terms['acquired']=effective
        return dict(kind='转让',product=product,number=number,owner=buyer,masked=masked,**terms)
    if (product and number and '合同编号' in s[:260] and '信托合同' in s[:600]
            and not re.search('申报债权总额|债权申报表|计算底稿|合同样本|作废',s[:500])):
        contexts={}
        amounts=labeled_principal(pages,contexts)
        if not masked:
            for n,lines in pages.items():
                txt='\n'.join(lines)
                if n<max(pages)-10:continue
                values=nums(txt)
                if len(values)==2 and values[0]==values[1] and re.search('认购|委托人|身份证',txt):
                    amounts.setdefault(values[0],n)
                    contexts.setdefault(values[0],'重复金额 '+values[0]+' 元')
                    who=re.search(r'(?:^|\n)([\u4e00-\u9fff]{2,5})\s+[男女]',txt)
                    if who and not owner:owner=customer(who[1])
        principal=next(iter(amounts)) if len(amounts)==1 else None
        rate,rpage,matched,precedence=contract_rates(pages,principal)
        trustee=institution(''.join(t for _,t,*_ in f))
        trustee_page=next((n for n,lines in pages.items() if trustee and institution(''.join(lines))==trustee),None)
        return dict(kind='合同',product=product,trustee=trustee if trustee_page else None,number=number,page=amounts.get(principal,1),principal=principal,
            **({'trusteePage':trustee_page} if trustee_page else {}),
            **({'ratePriority':precedence} if precedence else {}),
            amountChoices=amounts,amountContexts=contexts,owner=owner,rate=rate,rpage=rpage,rateChoices=matched,masked=masked,
            **contract_period(pages),**interest_basis(pages),**transfer_forms.unit_basis(pages))
    if slip and re.search('去账|汇出|转出',front):
        dates=[day(x) for x in re.findall(DATE,front)]
        vals={amount(x) for x in re.findall(r'(?<![\d,.])\d[\d,]*\.\d\d(?!\d)',bank) if amount(x)}
        payer=re.search('付款户名\n([一-龥]{2,6})\n',bank)
        payer_id=anonymous_id(bank,'payer') or (customer(payer[1]) if payer and not masked else None)
        if len(vals)==1 and dates and payer_id:
            return dict(kind='付款',value=vals.pop(),payer=payer_id,days=list(dict.fromkeys(d for d in dates if d)),
                        recipientName=institution(front,True),payee=anonymous_id(bank,'payee'),locator='第1页',
                        **payment_memo(bank),**payment_serial(bank,labelled=True))
    if product and '管理报告' in s:return dict(kind='报告',product=product)
    return {}

def _choices(group, key):
    return {D(v[key]) if key in ('principal','rate','shares') else v[key] for v in group if v.get(key) is not None}

def _combine_contracts(group):
    """Do not let database UUID order decide a disputed business value."""
    copies=sorted(group,key=lambda r:(not r.get('principal'),not r.get('rate'),str(r['file'])))
    result=copies[0].copy()
    result.update(flags=[],conflicts=[],alternatives=[],paymentCandidates=[])
    if len(copies)>1:
        result['flags'].append('同编号多份合同')
        result['copies']=[v['file'] for v in copies[1:]]
    for field,note in [('principal','合同金额冲突'),('rate','利率冲突'),('owner','客户冲突'),('product','产品冲突'),('trustee','受托人冲突')]:
        options=_choices(copies,field)
        for row in copies:
            if field=='principal':options.update(D(v) for v in row.get('amountChoices',{}))
            if field=='rate':options.update(D(v['rate']) for v in row.get('rateChoices',[]) if not v.get('superseded'))
        if len(options)>1:
            result['conflicts'].append(note)
            if field=='product':result[field]='产品待核'
            else:result[field]=None
        elif options:
            source=next((v for v in copies if v.get(field) is not None),None)
            if source:
                result[field]=source[field]
                if field=='rate':
                    result.update(rpage=source.get('rpage'),rateFile=source['file'])
                if field=='trustee' and source.get('trusteePage'):
                    result.update(trusteePage=source['trusteePage'],trusteeFile=source['file'])
        else:
            result[field]=None
    if any(c.get('period') for row in copies for c in row.get('rateChoices',())):
        result['conflicts'].append('分期利率须逐段核实，不得用单一年率试算')
    if any(row.get('ratePriority') and not row.get('rate') for row in copies):
        result['conflicts'].append('利率优先条款待核')
    if any(row.get('ratePriority') for row in copies):
        result['prioritySources']=[dict(p,file=row['file']) for row in copies for p in row.get('ratePriority',())]
        result['flags'].append('核对利率优先条款')
    bases=_choices(copies,'basis')
    result['basisChoices']=[dict(t,file=a['file']) for a in copies for t in a.get('basisChoices',[])]
    result['basisConflict']=any(a.get('basisConflict') for a in copies) or len(bases)>1 or not bases.issubset({360,365,366})
    result['basis']=next(iter(bases)) if bases and not result['basisConflict'] else None
    if result['basisConflict']:result['conflicts'].append('计息年基数待核')
    result['flags'].extend(result['conflicts'])
    reconcile_period(result,copies)
    if result['conflicts']:
        result['conflictSources']=[{k:a.get(k) for k in ('file','product','owner','rate','principal','page','rpage','rateChoices','amountChoices','amountContexts')} for a in copies]
    if not result['principal']:result['flags'].append('本金待核')
    if not result['trustee']:result['flags'].append('受托人待核，须补充合同列明的申报相对方')
    return result

def _match_payment(x,payments,requests):
    from origin_inputs import NOT_DEBIT, REVERSED, payment_for
    transfer=x.get('source')=='转让'
    start=date(x['acquired'] if transfer else x['start'])
    payable=D(x['price'] if transfer else x['principal'])
    def in_range(p):
        # The suggestion window ranks same-amount receipts. It must not hide direct references.
        return [d for d in p['days'] if d and 0<=(start-date(d)).days<=7]
    def correct_product(p):
        if p.get('multipleProducts') or p.get('partyConflict'):return False
        memo=normalize_label(p.get('purpose',''))
        if not transfer and ('受让' in memo or '转让' in memo):return False
        if transfer and re.search('认购|申购',memo):return False
        return payment_for(p,x['product'])
    def compatible(p):
        return not (x.get('owner') and p.get('payer') and p['payer']!=x['owner'])
    def recipient_ok(p):
        if p.get('reversed') or REVERSED.search(p.get('purpose','')) or NOT_DEBIT.search(p.get('purpose','')):return False
        if p.get('payee') and p.get('recipientName'):return False
        if transfer:return bool(p.get('payee') and p['payee']==x['priorHolder'] and p.get('payer')==x['owner'])
        if x.get('trustee') and p.get('recipientName'):return x['trustee']==p['recipientName']
        return p.get('recipient') is True
    x['requests']=[p['file'] for p in requests if recipient_ok(p) and compatible(p) and correct_product(p) and
                   D(p['value'])==payable and in_range(p)]
    result=x['paymentCandidates']
    for p in payments:
        times=in_range(p)
        same=D(p['value'])==payable
        product=correct_product(p)
        delayed=not times
        if delayed:
            if not (product and (same or (x.get('owner') and p.get('payer')==x['owner']))):continue
            times=[d for d in p['days'] if d]
            if not times:continue
        if not same and not (product or (not p.get('purpose') and not p.get('memoKeys') and
                x.get('owner') and p.get('payer')==x['owner'] and recipient_ok(p))):continue
        if delayed and not same:continue
        if not compatible(p) and not (same and product):continue
        locator=p.get('locator','第1页')
        errors=[]
        if p.get('incomplete'):errors.append('付款证据解析不完整，请补齐原件')
        if p.get('partyConflict'):errors.append('付款或收款代号冲突')
        if p.get('serialConflict'):errors.append('交易流水号冲突，请核对全部版本')
        if p.get('duplicate'):errors.append('同一流水重复列示，仅保留原件入口')
        if p.get('serialMissing'):errors.append('同日同客同额缺流水号，请先排除重复列示')
        if delayed:errors.append('不在取得日前七天至取得日内')
        if p.get('reversed') or REVERSED.search(p.get('purpose','')):errors.append('退款或冲正，须核对原流水')
        if NOT_DEBIT.search(p.get('purpose','')) or '受理单' in p.get('purpose',''):errors.append('未证实实际去账')
        if not compatible(p):errors.append('付款人不符')
        if not product:
            issues=re.findall(r'\d{1,6}号',p.get('purpose',''))
            errors.append('用途待核'+('（回单列示'+'、'.join(issues)+'）' if issues else ''))
        if not recipient_ok(p) and not any('冲正' in e for e in errors):errors.append('收款方待核')
        if len({d for d in p['days'] if d})!=1:errors.append('交易日期不唯一')
        # Only an amount difference is resolvable by allocation. Never infer a
        # payer from the amount or allow a shared memo to override a conflict.
        allocatable=not errors and bool(p.get('payer')) and D(p['value'])>0
        if not same:errors.append('金额不同，核拆分或合并')
        reason='、'.join(errors) or ('付款人待核' if not x.get('owner') or not p.get('payer') else '候选匹配')
        result.append(dict(id=candidate_id(p['file'],locator),file=p['file'],locator=locator,
                           day=max(times),value=p['value'],payer=p.get('payer'),payee=p.get('payee'),reason=reason,
                           eligible=not errors,allocatable=allocatable,
                           reserveLegacy=not errors or errors==['金额不同，核拆分或合并'],
                           **({'serialDigest':p['serialDigest']} if p.get('serialDigest') else {})))
    result.sort(key=lambda r:(r['day'],r['id']),reverse=True)
    eligible=[p for p in result if p['eligible']]
    if len(eligible)>1:
        x['flags'].append('多笔同额，须核对全部流水')
    if not eligible and result:
        mismatch={e for r in result if same_amount(r,x) and '不在取得日' not in r['reason']
                  for e in r['reason'].split('、') if e.startswith('用途待核（') and e.endswith('）')}
        x['flags'].extend(sorted(mismatch) or ['用途或收款方待核' if len(result)==1 and same_amount(result[0],x) else '付款凭证需核对'])
        if len(result)==1:x['conflict']=result[0]['file']
    return [p['id'] for p in eligible]

def same_amount(row,contract):
    return D(row['value'])==D(contract.get('price') or contract['principal'])

def unique_debits(rows):
    """Suggest only forced pairs from a complete one-to-one matching.

    A component with a spare receipt, a missing one, or a cycle is ambiguous.
    Keep all alternatives for review. No split, no booking, no nearest-date guess.
    """
    edges={}
    owners=collections.defaultdict(set)
    excluded=set()
    for row in rows:
        k=row['number']
        options={p['id'] for p in row['paymentCandidates'] if p['eligible']}
        if not options:continue
        edges[k]=options
        for i in options:owners[i].add(k)
        if (not row.get('owner') or row.get('pendingTransfer') or row['conflicts']
                or row.get('proofChoices') or any(p.get('payer')!=row['owner'] or not p['allocatable']
                    for p in row['paymentCandidates'] if p['eligible'])):
            excluded.add(k)
    suggestions={}
    unseen=set(edges)
    while unseen:
        seed=unseen.pop()
        group={seed}
        stack=[seed]
        while stack:
            for tx in edges[stack.pop()]:
                neighbours=owners[tx] & unseen
                unseen-=neighbours
                group.update(neighbours)
                stack.extend(neighbours)
        if len(group)<2 or group & excluded:continue
        pending={k:set(edges[k]) for k in group}
        if len(set().union(*pending.values()))!=len(group):continue
        pairs={}
        while pending:
            forced={k:next(iter(ids)) for k,ids in pending.items() if len(ids)==1}
            chosen=set(forced.values())
            if not forced or len(chosen)!=len(forced):break
            pairs.update(forced)
            pending={k:ids-chosen for k,ids in pending.items() if k not in forced}
        if not pending:suggestions.update(pairs)
    return suggestions

def ledger(files,cut=None,extend=False):
    import origin_register
    files=list(files)
    aliases=collections.defaultdict(list)
    contracts=collections.defaultdict(list);refs=collections.defaultdict(list);pays=[];reports={};requests=[]
    reversed_serials=set()
    for r in files:
        if r['kind']=='客户代号对照':
            for item in r['entries']:
                aliases[item['number']].append(dict(item,file=r['file']))
        elif r['kind']=='受理' and not r.get('incomplete'):requests.append(r)
        elif r['kind']=='付款':pays.append(dict(r))
        elif r['kind']=='流水表':
            pays.extend(dict(p,file=r['file'],incomplete=bool(r.get('incomplete'))) for p in r['entries'])
            if not r.get('incomplete'):requests.extend(dict(p,file=r['file']) for p in r.get('requests',()))
            reversed_serials.update(n['serialDigest'] for n in r.get('reversals',()) if n.get('serialDigest'))
        elif r['kind']=='报告':reports.setdefault(r['product'],[]).append(r['file'])
        elif r['kind']=='合同':contracts[r['number']].append(r)
        elif r['kind'] in ('转让','份额'):refs[r['number']].append(r)
    labels={normalize_label(doc['product']) for group in contracts.values() for doc in group if doc.get('product')}
    requests=[dict(p) for p in requests]
    for p in pays+requests:
        if sum(payment_for(p,label) for label in labels)>1:p['multipleProducts']=True
    # The same bank transaction may appear in a statement and on a receipt.
    # Preserve all links, but never offer its amount twice. A missing serial
    # does not establish a duplicate, so demand evidence for ambiguous pairs.
    serials=collections.defaultdict(list)
    possible=collections.defaultdict(list)
    for p in pays:
        if p.get('serialDigest') in reversed_serials:p['reversed']=True
        if p.get('serialDigest'):serials[p['serialDigest']].append(p)
        if p.get('payer') and not p.get('reversed') and not re.search('退回|退款|冲正|撤销',p.get('purpose','')):
            for d in set(p['days']):
                if d:possible[(p['payer'],d,D(p['value']))].append(p)
    for group in possible.values():
        if len(group)>1 and any(not p.get('serialDigest') for p in group):
            for p in group:p['serialMissing']=True
    for group in serials.values():
        if len(group)<2:continue
        # For differing memo text, compare the actual product references. A
        # conflicting credit, date, counterparty or product blocks the group.
        def identity(p):
            from origin_inputs import payment_for
            memo=normalize_label(p.get('purpose',''))
            products=frozenset(normalize_label(r['product']) for group in contracts.values() for r in group
                               if r.get('product') and payment_for(p,r['product']))
            return (D(p['value']),frozenset(p['days']),p.get('payer'),p.get('payee'),p.get('recipientName'),
                    bool(p.get('recipient')),products,
                    frozenset(re.findall(r'[0-9]+号',memo)),bool(re.search('受让|转让',memo)))
        if len({identity(p) for p in group})>1 or any(
                p.get('reversed') or p.get('serialMissing') or p.get('serialConflict') or p.get('incomplete')
                or re.search('退回|退款|冲正|撤销',p.get('purpose',''))
                for p in group):
            for p in group:p['serialConflict']=True
        else:
            for p in sorted(group,key=lambda item:(str(item['file']),item.get('locator','')))[1:]:
                p['duplicate']=True
    notices=collections.defaultdict(list)
    agreements=collections.defaultdict(list)
    for doc in files:
        if doc.get('kind')=='签署公示表':notices[(doc['product'],D(doc['units']))].append(doc)
        if doc.get('kind')=='转让协议':agreements[(doc['product'],doc['number'])].append(doc)
    out=[];used=collections.Counter()
    for num,group in sorted(contracts.items()):
        x=_combine_contracts(group)
        flags=x['flags']
        out.append(x)
        linked=[r for r in files if r.get('number')==num and r['kind'] in ('合同','份额','转让','转让申请','转让协议')]
        def block(reason):
            if reason not in flags:flags.append(reason)
            if reason not in x['conflicts']:x['conflicts'].append(reason)
        incomplete=[r['file'] for r in files if r.get('incomplete') and
                    (r in linked or r.get('number')==num or any(t['file']==r['file'] for t in aliases.get(num,())))]
        if incomplete:
            x['incompleteFiles']=sorted(incomplete)
            block('关键证据解析不完整，请补齐原件后重核')
        if any(r.get('partyConflict') for r in linked):block('同一原件含多个当事人代号')
        if any(r.get('assignmentConflict') or r.get('unitConflict') for r in linked):
            block('协议份额或单位本金存在多个读数')
            x['unitConflicts']=[dict(q,file=r['file']) for r in linked
                                for q in r.get('assignedSources',[])+r.get('unitSources',[])]
        if any(r.get('tailOnly') for r in linked):block('仅有合同尾号，请补完整编号或合同核验码')
        if any(r.get('tagInvalid') for r in linked) or (any(r.get('contractTag') for r in linked) and
                len({r.get('contractTag') for r in linked})!=1):
            block('合同核验码缺失或不一致')
        if x['conflicts']:
            x['proofChoices']=sorted(r['file'] for r in linked if r['kind']!='合同')
        if x['conflicts']:continue
        candidates=sorted(refs[num],key=lambda r:str(r['file']))
        if not candidates and x.get('principal'):
            hints=notices.get((x['product'],D(x['principal'])))
            if hints:
                x['rateHints']=sorted(hints,key=lambda h:h['file'])
                flags.append('仅有同产品同份数的认购意向，须核取得凭证')
            # Do not invent a confirmation date or a position. A payment can be
            # independently corroborated even if the trust certificate is missing.
            if x['owner'] and x.get('trustee'):
                related=[dict(file=p['file'],day=p['days'][0],value=p['value']) for p in pays
                         if p.get('payer')==x['owner'] and p.get('recipientName')==x['trustee']
                         and not p.get('payee') and len(p['days'])==1 and p['days'][0]
                         and D(p['value'])==D(x['principal']) and payment_for(p,x['product'])
                         and not re.search('受让|转让|退款|冲正|撤销|退回',p.get('purpose',''))
                         and not any(p.get(k) for k in ('duplicate','reversed','serialConflict','serialMissing','partyConflict','multipleProducts','incomplete'))]
                if related:x['unconfirmedDebits']=sorted(related,key=lambda v:str(v['file']))
        if len(candidates)>1:
            x['proofChoices']=[v['file'] for v in candidates]
            unique={(v.get('principal'),v.get('shares'),v.get('kind'),v.get('start'),v.get('end'),
                     v.get('rate'),v.get('product'),v.get('owner'),v.get('price'),v.get('priorHolder'),v.get('acquired'),v.get('fullTransfer'),tuple(v.get('disputes',()))) for v in candidates}
            if len(unique)==1:
                flags.append('重复凭证待核');candidates=candidates[:1]
        if len(candidates)!=1:flags.append('份额凭证重复' if candidates else '缺份额凭证');continue
        ref=candidates[0]
        x.update(proof=ref['file'],source=ref['kind'])
        if ref['kind']=='份额' and not reconcile_period(x,group,ref):continue
        if ref.get('disputes'):
            flags.extend(ref['disputes']);x['conflicts'].extend(ref['disputes']);continue
        if ref['kind']=='转让':x.update(originalOwner=x['owner'],owner=ref.get('owner'))
        if ref['product']!=x['product'] or (ref.get('owner') and x['owner'] and ref['owner']!=x['owner']):
            flags.append('产品或客户冲突');x['conflicts'].append('产品或客户冲突');continue
        if not x['owner'] or not ref.get('owner'):
            flags.append('客户待核')
            if not x['owner'] and ref.get('owner'):x['owner']=ref['owner']
        if ref['kind']=='份额' and not x['principal'] and ref.get('principal') and ref.get('shares') and D(ref['principal'])==D(ref['shares']):
            x['principal']=ref['principal']
            flags.remove('本金待核')
            flags.append('金额取自份额凭证')
            x['principalFile']=ref['file']
        if ref['kind']=='转让':
            previous=len(flags)
            x.update({k:ref.get(k) for k in ('fullTransfer','price','priorHolder','acquired','shares','start')})
            for agreement in agreements[(x['product'],num)]:
                for field in ('owner','priorHolder'):
                    if agreement.get(field) and agreement[field]!=x.get(field):block('转让协议与确认书当事人不一致')
            quotes=sorted((dict(q,file=doc['file']) for doc in agreements[(x['product'],num)]
                           for q in doc['quotes']),key=lambda q:(q['file'],q['page']))
            if quotes:
                x['priceSources']=quotes
                prices={D(q['value']) for q in quotes}
                if len(prices)!=1 or (x['price'] and D(x['price']) not in prices):
                    flags.append('转让协议对价冲突');x['conflicts'].append('转让协议对价冲突')
                elif not x['price']:x['price']=quotes[0]['value']
            x['end']=x.get('contractEnd')
            transfer_forms.match_principal(x,group,ref,agreements[(x['product'],num)])
            if not x.get('verifiedPrincipal') and (not x.get('principal') or not ref.get('principal') or D(x['principal'])!=D(ref['principal'])):
                flags.append('受让本金待核')
                if x.get('principal') and ref.get('principal'):x['conflicts'].append('受让本金冲突')
            if not x['priorHolder'] or not x['owner'] or x['priorHolder']==x['owner'] or (x['originalOwner'] and x['priorHolder']!=x['originalOwner']):
                flags.append('转让双方待核')
            if not all(x[k] for k in ('fullTransfer','price','acquired','shares')):
                flags.append('核受让范围、份额、对价及起息')
            elif not x['start']:flags.append('缺受让计息依据，须核对前次分配及未付收益')
            if x['start'] and x['acquired'] and x['start']<x['acquired']:
                flags.append('受让前利息归属待核')
            if len(flags)>previous:
                if (not x['conflicts'] and x['owner'] and x['priorHolder'] and x['owner']!=x['priorHolder']
                        and x['priorHolder']==x.get('originalOwner') and x['price'] and x['acquired']):
                    used.update(_match_payment(x,pays,requests))
                    x['pendingTransfer']=True
                continue
        elif ref.get('principal') and (not ref.get('shares') or D(ref['principal'])!=D(ref['shares'])):
            flags.append('凭证金额与份额待核');continue
        if ref['kind']=='份额':
            if not ref.get('shares') or not x['principal'] or D(ref['shares'])!=D(x['principal']):
                flags.append('份额与本金待核');continue
            x.update(shares=ref['shares'],start=ref.get('start'),end=ref.get('end') or x.get('contractEnd'))
        if ref.get('rate'):
            if x['rate'] and D(ref['rate'])!=D(x['rate']):
                flags.append('利率冲突');x['conflicts'].append('利率冲突');x['rate']=None;continue
            x.update(rate=ref['rate'],rpage=None,rateFile=ref['file'])
        if not x['start']:flags.append('缺取得日');continue
        used.update(_match_payment(x,pays,requests))
        if not x['rate']:flags.append('缺利率');continue
        end=cut or x['end']
        if not end:flags.append('请选择截止日');continue
        if x['end'] and not extend:end=min(end,x['end'])
        days=(date(end)-date(x['start'])).days
        if days<0:flags.append('日期倒置');continue
        value=D(x['principal'])
        interest=(value*D(x['rate'])*days/(100*origin_register.year_basis(x))).quantize(D('.01'),rounding=ROUND_HALF_UP)
        x.update(days=days,until=end,interest=str(interest),subtotal=str(value+interest))
    request_count=collections.Counter(i for x in out for i in x.get('requests',[]))
    for x in out:
        origin_register.attach_alias(x,aliases.get(x['number']))
        if x.get('ownerSources') and x['conflicts']:x['paymentId']=None
        transfer_forms.attach_applications(x,files)
        fee_evidence.attach_evidence(x,files)
        fee_evidence.attach_award(x,files)
        if x['conflicts']:
            for field in ('days','until','interest','subtotal'):x.pop(field,None)
        owner=x.get('owner') or x.get('ownerCandidate')
        for candidate in x['paymentCandidates']:
            if x['conflicts']:
                candidate.update(eligible=False,reason='证据冲突，暂停匹配')
            if not owner or candidate.get('payer')!=owner or x.get('conflicts'):
                candidate['allocatable']=False
            if owner and candidate.get('payer') and candidate['payer']!=owner and candidate['eligible']:
                candidate.update(eligible=False,reason='付款人不符')
        ids=x.pop('requests',[])
        if len(ids)==1 and request_count[ids[0]]==1:x['accepted']=ids[0]
    suggestions=unique_debits(out)
    for x in out:
        suggestion=suggestions.get(x['number'])
        options=[r for r in x['paymentCandidates'] if r['eligible']]
        for r in options:
            if suggestion and r['id']!=suggestion:
                r.update(reason='另有合同优先匹配，分摊须核对',eligible=False)
            elif not suggestion and used[r['id']]>1:
                r.update(reason='多份合同共用候选，核对分摊',eligible=False)
        if suggestion:
            options=[r for r in options if r['id']==suggestion]
            x['flags']=[s for s in x['flags'] if s!='多笔同额，须核对全部流水']
            x['flags'].append('跨合同逐笔排除，同额去账待确认')
        if len(options)==1 and options[0]['eligible']:
            r=options[0]
            if x.get('pendingTransfer'):
                x['transferDebit']=r['file']
            else:
                x.update(payment=r['file'],paymentDay=r['day'],paymentId=r['id'],paymentLocator=r['locator'])
            if r['reason']=='付款人待核':x['flags'].append('付款人待核')
        elif options:x['flags'].append('付款多解')
        elif x['paymentCandidates']:x['flags'].append('付款待核')
        elif x.get('accepted'):x['flags'].append('仅受理，缺去账凭证')
        elif not x.get('unconfirmedDebits'):x['flags'].append('付款待核')
        if x.get('pendingTransfer'):
            for p in x['paymentCandidates']:
                p.update(eligible=False,allocatable=False,reason='受让依据待核 · '+p['reason'])
        x['alternatives']=list(dict.fromkeys(r['file'] for r in x['paymentCandidates'] if r['file']!=x.get('payment')))
    return dict(rows=out,reports=reports,total=str(sum(D(x['principal'] or 0) for x in out)),
        unmatched=sum(len(v) for k,v in refs.items() if k not in contracts))

def prepare(c):
    c.execute("""create table if not exists desk.origin_claim_draft(
        project_id uuid references zr.project(id), contract_number text not null,
        evidence uuid references zr.version(id), principal numeric, interest numeric,
        facts jsonb not null, primary key(project_id,contract_number));
        alter table desk.origin_claim_draft enable row level security;
        grant select on desk.origin_claim_draft to zr_web;
        drop policy if exists draft_read on desk.origin_claim_draft;
        create policy draft_read on desk.origin_claim_draft for select to zr_web
        using(zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'))""")

    c.execute("""create table if not exists desk.origin_record(
        file uuid primary key references zr.version(id), project_id uuid not null,
        rev text not null, data jsonb not null);
        alter table desk.origin_record enable row level security;
        grant select on desk.origin_record to zr_web;
        drop policy if exists origin_access on desk.origin_record;
        create policy origin_access on desk.origin_record for select to zr_web
          using(zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'))""")

def sync(c,pid,visible):
    import case_store,pypdfium2,origin_register
    from werkzeug.exceptions import HTTPException
    batch=c.execute("""select distinct on (v.id) v.id,v.sha256,v.size_bytes,e.fragments,l.filename,l.path,v.legacy_id,e.state
        from zr.version v join zr.location l on l.file=v.id join desk.extraction e on e.file=v.id
        and e.sha=v.sha256 and e.engine=%s where v.id=any(%s)
        and not exists(select from desk.origin_record r where r.file=v.id and r.rev=%s) order by v.id,l.path""",
        (ENGINE,list(visible),REV)).fetchall()
    for file,sha,size,f,name,path,legacy,state in batch:
        raw=''
        intro=''.join(t[1] for t in (f or [])[:16])
        if name.lower().endswith('.pdf') and ('份额确认书' in intro or '转让确认书' in intro or '去账' in intro or '受理单' in intro):
            try:
                if legacy is not None:
                    import service
                    fh=service.verified_file(dict(path=path,sha256=sha,size_bytes=size,filename=name))
                else:fh=case_store.fetch(c.info.dbname,sha,size)
                with fh as h,pypdfium2.PdfDocument(h) as doc:
                    pg=doc[0]
                    try:
                        tp=pg.get_textpage()
                        try:raw=tp.get_text_bounded()
                        finally:tp.close()
                    finally:pg.close()
            except (ValueError,OSError,pypdfium2.PdfiumError,HTTPException):pass
        data=origin_register.alias_document(f or [],name) or parse_document(f or [],name,raw,parse)
        if state!='已解析':
            data['incomplete']=True
        elif name.lower().endswith(('.docx','.xlsx')) and f:
            from form_export import looks_like_form,draft_reason
            if looks_like_form(f):
                data['formCandidate']=True
                data['draftReason']=draft_reason(f)
        # A notice may be embedded after the cover and the initial excerpt.
        if re.search(r'指定本案.{0,4}举证期限|收到本通知书之日起.{1,8}日|限期补正|限期提交|到庭时间|开庭时间|开庭日期|传票.{0,15}案号',re.sub(r'\s+','',''.join(x[1] for x in f or []))):
            data['deadline_check']=True
        c.execute("""insert into desk.origin_record values(%s,%s,%s,%s) on conflict(file)
            do update set data=excluded.data,rev=excluded.rev""",(file,pid,REV,Jsonb(data)))
    book=ledger([dict(r,file=str(i)) for i,r in c.execute(
        'select distinct on (v.sha256) r.file,r.data from desk.origin_record r join zr.version v on v.id=r.file where r.file=any(%s) and r.rev=%s and r.data ? %s order by v.sha256,v.id',
        (list(visible),REV,'kind'))])

    check_counterparty(c,pid,book['rows'])
    persist_drafts(c,pid,book)
    return book

def persist_drafts(c,pid,book):
    numbers=[]
    for row in book['rows']:
        numbers.append(row['number'])
        c.execute("""insert into desk.origin_claim_draft as d values(%s,%s,%s,%s,%s,%s)
            on conflict(project_id,contract_number) do update set evidence=excluded.evidence,
            principal=excluded.principal,interest=excluded.interest,facts=excluded.facts
            where d.facts is distinct from excluded.facts""",
            (pid,row['number'],row['file'],row.get('principal'),row.get('interest'),Jsonb(row)))
    c.execute('delete from desk.origin_claim_draft where project_id=%s and not(contract_number=any(%s::text[]))',(pid,numbers))

def review_files(c,pid):
    rows=c.execute('''select distinct on (v.sha256) v.id,r.data,e.state from zr.version v
        left join desk.origin_record r on r.file=v.id and r.rev=%s
        left join desk.current_extraction e on e.file=v.id and e.engine=%s
        where v.project_id=%s and not exists(select from zr.version n where n.prior=v.id) order by v.sha256,v.id''',(REV,ENGINE,pid)).fetchall()
    items=[dict(r['data'],file=str(r['id'])) for r in rows if r['data'] and 'kind' in r['data']]
    book=ledger(items)
    check_counterparty(c,pid,book['rows'])
    import origin_register
    latest=origin_register.reviews(c,pid)
    legacy=legacy_scope(c,pid,book['rows'])
    origin_register.annotate_allocations(book['rows'],latest,legacy)
    needed=set()
    seen={r.get(k) for r in book['rows'] for k in ('proof','payment')}
    signed_files=set()
    for r in book['rows']:
        approval=origin_register.status(r,latest.get(r['number']))
        if r['number'] not in legacy and approval['state'] in ('通过','待律师复核'):
            r['flags']=[]
            signed_files.add(r['file'])
            used=origin_register.payment_parts(r,approval['fields'])
            seen.update(p['file'] for p in r['paymentCandidates'] if p['id'] in used)
        elif r['flags']:needed.add(r['file'])
    seen.update(i for x in book['rows'] for i in x.get('alternatives',[]))
    needed.update(r['file'] for r in items if r['kind'] in ('份额','转让','付款','流水表') and (r['file'] not in seen or r.get('unresolvedCount')))
    deadlines={str(r['id']) for r in rows if (r['data'] or {}).get('deadline_check')}
    # Only unresolved draft rows belong to desk_queue's intake matching.
    book['rows']=[r for r in book['rows'] if r['file'] not in signed_files]
    return needed|deadlines|{str(r['id']) for r in rows if r['state']!='已解析'},book,deadlines

def check_counterparty(c,pid,rows):
    if not rows:return
    for entry in c.execute("""select a.name from zr.project p join zr.party a
        on a.id=p.debtor and a.project_id=p.id where p.id=%s""",(pid,)):
        name=entry['name'] if isinstance(entry,dict) else entry[0]
        if name=='相对方待核':return  # a new project requires evidence, never a default
        for row in rows:
            if row.get('trustee') and compact(row['trustee'])!=compact(name):
                row['trusteeConflict']=True
                for key in ('conflicts','flags'):
                    if '合同受托人与项目相对方不一致' not in row[key]:
                        row[key].append('合同受托人与项目相对方不一致')

def legacy_scope(c,pid,rows):
    """Compare active identities, never use old declarations to supply a new amount.

    A mapped contract is authoritative. If an old claim lacks contract mappings,
    reserve the whole corresponding product, including its classes. An untyped
    historical claim must be reconciled in the older workflow first.
    """
    if not rows:return {}
    linked=c.execute("""select t.number,t.file,p.name from zr.contract t join zr.object o using(id,project_id)
        left join zr.tranche tr on tr.id=t.series and tr.project_id=t.project_id
        left join zr.product p on p.id=tr.plan and p.project_id=t.project_id
        where t.project_id=%s and o.archived_at is null and coalesce(o.source_key,'') not like 'origin:%%'""",(pid,))
    def cells(record):
        return tuple(record.values()) if isinstance(record,dict) else record
    def code(value):
        return normalize_label(value or '').upper().translate(str.maketrans('—–－‐‑','-----'))
    def family(label):
        stripped=re.sub(r'^(?:[（(]受让[）)]|中融[-－—–]?)+','',compact(label or ''))
        return re.split(r'(?<=号)|集合资金信托计划|[A-Z]类',normalize_label(stripped),1)[0]
    numbers=set()
    suffixes=set()
    def suffix(num):
        match=re.search(r'-E-(\d{8})$',code(num))
        return match[1] if match else None
    files=set()
    for entry in linked:
        num,source,plan=cells(entry)
        numbers.add(code(num))
        files.add(str(source))
        if suffix(num):suffixes.add((family(plan),suffix(num)))
    # A partial allocation is insufficient to rule out a duplicate.
    missing=c.execute("""select distinct p.name from zr.line l
        join zr.object o on o.id=l.id and o.project_id=l.project_id and o.archived_at is null
        left join zr.tranche t on t.id=l.series and t.project_id=l.project_id
        left join zr.product p on p.id=t.plan and p.project_id=l.project_id
        where l.project_id=%s and l.origin<>'原件复核' and
        (select case when bool_and(m.portion is not null) then sum(m.portion) end
          from zr.mapping m join zr.lot b on b.id=m.lot_id
          join zr.object mo on mo.id=m.id and mo.archived_at is null
          join zr.object bo on bo.id=b.id and bo.archived_at is null
          join zr.contract h on h.id=b.agreement join zr.object ho on ho.id=h.id
          where m.claim_line=l.id and m.project_id=l.project_id and ho.archived_at is null
          and coalesce(ho.source_key,'') not like 'origin:%%' and m.status in ('已确认','confirmed'))
        is distinct from l.principal""",(pid,))
    plans={family(cells(r)[0]) for r in missing}
    blocked={}
    for r in rows:
        n=r['number']
        if code(n) in numbers or files.intersection([str(r['file']),*map(str,r.get('copies',()))]):
            blocked[n]='已有合同台账，请核对原申报'
        elif suffix(n) and any(tail==suffix(n) and (not prod or not r.get('product') or prod==family(r['product']))
                               for prod,tail in suffixes):
            blocked[n]='同产品合同尾号重合，需核对完整编号'
        elif '' in plans or (plans and (not r.get('product') or family(r['product']) in plans)):
            blocked[n]='历史申报未逐份关联，需先排除重复'
    return blocked

def export_owner(row):
    review=row.get('review') or {}
    if review.get('state')=='通过':return review['fields']['owner']
    return row.get('owner') or row.get('ownerCandidate')

def export_scope(rows):
    # The representative file may still exist after an ownership correction
    # or after another contract is added. Bind downloads to the shown grouping.
    members=sorted((r['file'],r['number'],export_owner(r),r.get('trustee')) for r in rows)
    return hashlib.sha256(repr(members).encode()).hexdigest()

def households(rows):
    groups=collections.defaultdict(list)
    for row in rows:
        owner=export_owner(row)
        if (not owner or not row.get('trustee') or row.get('trusteeConflict')
                or row.get('incompleteFiles') or row.get('incomplete')
                or any(re.search('客户|当事人|受托人|合同核验码|转让双方',issue) for issue in row.get('conflicts',()))):
            return {}
        groups[(owner,row['trustee'])].append(row)
    return groups

def final_group(rows,reference,*,draft=False):
    from flask import abort
    if not draft and (not rows or any(r['review']['state']!='通过' for r in rows)):
        abort(409,'所有明细通过复核才可导出')
    groups=households(rows)
    if not groups:abort(409,'申报人或受托人尚未核清，请先补齐依据')
    if not reference and len(groups)==1:return rows
    for values in groups.values():
        if any(r['file']==reference for r in values):return values
    abort(409,'请选择已核对的申报人')

def posted_rows(c,pid,confirmed):
    """Match the actual current register before enabling signed exports."""
    if not confirmed:return 0
    records=c.execute("""select s.file,l.seq,l.principal,l.interest,l.fee,l.amount,p.name owner,
        k.start::text as start,k.cutoff::text as until,k.base,k.rate,h.number,
        b.price,b.acquired::text acquired,b.units,b.kind,prev.name seller,
        (select jsonb_agg(jsonb_build_array(t.dedup,m.portion::text,t.amount::text,
                 (t.occurred at time zone 'Asia/Shanghai')::date::text,
                 t.payer=cl.owner and t.payee=coalesce(b.prior_holder,cl.against)))
           from zr.match_record m join zr.payment t on t.id=m.tx and t.project_id=m.project_id
           where m.project_id=l.project_id and m.lot_id=b.id and m.status in ('已确认','confirmed')) debits
        from zr.line l join zr.sheet s on s.project_id=l.project_id and s.id=l.sheet_id
        join zr.claim cl on cl.id=s.claim_id and cl.project_id=l.project_id
        join zr.party p on p.id=cl.owner and p.project_id=l.project_id
        join zr.calculation k on k.claim_line=l.id and k.project_id=l.project_id
        join zr.mapping a on a.claim_line=l.id and a.project_id=l.project_id
            and a.status='已确认' and a.portion=l.principal
        join zr.lot b on b.id=a.lot_id and b.project_id=l.project_id and b.status='已确认' and b.units=a.units
        join zr.contract h on h.id=b.agreement and h.project_id=l.project_id and h.status='已确认'
            and h.file=s.file and h.holder=cl.owner and h.series=l.series
        join zr.position pos on pos.lot_id=b.id and pos.project_id=l.project_id and pos.holder=cl.owner
            and pos.series=l.series and pos.day=b.acquired and pos.closing=b.units and pos.status='已确认'
        left join zr.party prev on prev.project_id=l.project_id and prev.id=b.prior_holder
        where l.project_id=%s and l.origin='原件复核'""",(pid,)).fetchall()
    by_file=collections.defaultdict(list)
    for r in records:by_file[str(r['file'])].append(r)
    count=0
    for x in confirmed:
        x.pop('postedSeq',None)
        matches=by_file[x['file']]
        f=x['review']['fields']
        if len(matches)!=1:continue
        r=matches[0]
        transfer=f.get('source')=='转让'
        due=D(f['price'] if transfer else f['principal'])
        portions=f.get('allocations',[{'id':f.get('payment'),'portion':due}])
        expected={entry['id']:D(entry['portion']) for entry in portions}
        actual=r['debits'] or []
        payments={p['id']:p for p in x['paymentCandidates']}
        if (not expected or len(expected)!=len(portions) or len(expected)!=len(actual)
                or {item[0] for item in actual}!=set(expected) or sum(expected.values())!=due
                or any(not parties or tx not in payments or D(part)!=expected[tx]
                       or D(amount)!=D(payments[tx]['value']) or day!=payments[tx]['day']
                       for tx,part,amount,day,parties in actual)):
            continue
        if (r['number']==x['number'] and r['kind']==x['source'] and r['units']==D(x['shares'])
                and r['price']==due and r['seller']==(f['priorHolder'] if transfer else None)
                and r['acquired']==(f['acquired'] if transfer else f['start'])
                and all(r[k]==D(f[k]) for k in ('amount','fee','principal','interest'))
                and all(r[k]==f[k] for k in ('owner','start','until'))
                and r['base']==f.get('basis',365) and r['rate']==D(f['rate'])/100):
            x['postedSeq']=r['seq']
            count+=1
    return count

def retired_reviews(rows,latest):
    current={row['number'] for row in rows}
    return sorted(number for number,r in latest.items()
                  if number not in current and r['state'] in ('通过','待律师复核'))

def storage_only(size,filename,space):
    return bool(space=='原件库' and size and size>50*1024**2 and
                filename.lower().endswith(('.doc','.docx','.xls','.xlsx','.pptx','.jpg','.jpeg','.png')))

def endpoint():
    from flask import g,request,abort,send_file
    import origin_register
    if g.user['level'] not in ('admin','operator','lawyer'):abort(403)
    if request.method=='POST' or request.args.get('confirmed')=='1':
        g.c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
    cut=request.args.get('cutoff') or None
    if cut:
        try:cut=date(cut).isoformat()
        except ValueError:abort(400)
    rows=g.c.execute("""select distinct on (v.sha256) v.id,v.sha256,v.size_bytes,l.filename,r.data,l.path,v.legacy_id from zr.version v
        join zr.location l on l.file=v.id join desk.origin_record r on r.file=v.id
        where v.project_id=%s and r.rev=%s and not exists(select from zr.version n where n.prior=v.id)
        order by v.sha256,v.id,l.path""",(g.p,REV)).fetchall()
    result=ledger([dict(x['data'],file=str(x['id'])) for x in rows if x['data'] and 'kind' in x['data']],cut,request.args.get('extend')=='1')
    check_counterparty(g.c,g.p,result['rows'])
    waiting=g.c.execute("""select count(*) as n,
        jsonb_agg(jsonb_build_array(v.id,v.size_bytes,loc.filename,loc.space))
        filter(where v.legacy_id is null and v.size_bytes>52428800 and loc.filename is not null) as large
        from zr.version v left join lateral (
            select l.filename,l.space from zr.location l where l.file=v.id order by l.path limit 1
        ) loc on true where v.project_id=%s
        and not exists(select from zr.version n where n.prior=v.id)
        and not exists(select from desk.origin_record r where r.file=v.id and r.rev=%s)
        -- The archive itself is never parsed. An incomplete expansion must still block review.
        and not exists(select from desk.unpack u where u.file=v.id and u.project_id=v.project_id
                       and u.state='已展开' and u.total>0 and u.done=u.total and u.issues='[]'::jsonb
                       and u.total=(select count(*) from desk.member m where m.parent=u.file))""",(g.p,REV)).fetchone()
    result['storedOnly']=[i for i,size,name,space in waiting.get('large') or [] if storage_only(size,name,space)]
    pending=waiting['n']-len(result['storedOnly'])
    result['pending']=pending
    if pending and (request.method=='POST' or request.args.get('confirmed')=='1'):
        abort(409,'尚有案卷未完成建档，请先核对处理进度')
    latest=origin_register.reviews(g.c,g.p)
    legacy=legacy_scope(g.c,g.p,result['rows'])
    origin_register.annotate_allocations(result['rows'],latest,legacy)
    confirmed=[]
    for x in result['rows']:
        x['review']=origin_register.status(x,latest.get(x['number']))
        if x['number'] in legacy:
            x['legacyReason']=legacy[x['number']]
            x['review']={'state':'按原申报核对'}
        if x['review']['state']=='通过':confirmed.append(x)
        x['task']=str(uuid.uuid5(uuid.UUID(str(g.p)),'intake:'+x['file']))
    result['confirmed']=len(confirmed)
    result['retiredReviews']=retired_reviews(result['rows'],latest)
    result['posted']=posted_rows(g.c,g.p,confirmed)
    result['confirmedTotal']=str(sum(D(r['review']['fields']['amount']) for r in confirmed))
    result['legacy']=bool(g.c.execute("select 1 from zr.line where project_id=%s and origin<>'原件复核' limit 1",(g.p,)).fetchone())
    if request.method=='POST':
        row=next((x for x in result['rows'] if x['number']==g.body.get('number')),None)
        if not row:abort(409,'原件已变化')
        if row.get('legacyReason'):abort(409,row['legacyReason'])
        return origin_register.decide(row)
    templates={str(x['id']):x for x in rows if x['filename'].lower().endswith(('.docx','.xlsx'))
               and (x['data'] or {}).get('formCandidate') and x['size_bytes']<=50*1024**2}
    result['templateNames']={i:x['filename'] for i,x in templates.items()}
    result['templates']={i:x['filename'].split('.')[-1].lower() for i,x in templates.items()}
    result['draftReasons']={i:x['data']['draftReason'] for i,x in templates.items() if x['data'].get('draftReason')}
    which=request.args.get('template')
    available=[r for r in result['rows'] if not r.get('legacyReason')]
    groups=households(available)
    result['households']=[dict(owner=owner,trustee=trustee,file=values[0]['file'])
                          for (owner,trustee),values in groups.items()]
    result['exportScope']=export_scope(available)
    if not which:return result
    if which not in templates:abort(404)
    import case_store,form_export,io
    t=templates[which];ext=result['templates'][which]
    final=request.args.get('confirmed')=='1'
    if final and which in result['draftReasons']:abort(409,result['draftReasons'][which])
    if final and result['posted']!=len(confirmed):abort(409,'复核结果尚未与正式台账核对一致，请稍后刷新')
    if not available:abort(409,'请从既有申报流程导出')
    if pending:abort(409,'尚有案卷未完成建档，请先核对处理进度')
    selected=final_group(available,request.args.get('group'),draft=not final)
    if request.args.get('scope')!=result['exportScope']:
        abort(409,'申报分户已变化，请刷新核对后导出')
    lines=[dict(seq=i,label=r['product'],number=r['number'],owner=export_owner(r),principal=r['principal'],interest=r.get('interest'),
        calculated=r.get('subtotal'),amount=None,fee_raw=None,word_rate=D(r['rate'])/100 if r['rate'] else None,
        start=r.get('start'),until=r.get('until'),basis=r.get('basis'),maturity=r.get('end'),source=r.get('source'),
        term=next((f.get('value') for f in r.get('periodChoices',()) if f['field']=='期限' and not r.get('conflicts')),None),
        period=(r.get('start') or '')+' 至 '+(r.get('until') or '待核'),state='待核',recalc=r.get('interest'))
        for i,r in enumerate(selected,1)]
    applicant=export_owner(selected[0])
    if final:
        owners=set()
        for item,row in zip(lines,selected):
            fields=row['review']['fields']
            if D(fields['principal'])!=D(row['principal']):abort(409,'本金与复核版本不一致，请重新核对')
            owners.add(fields['owner'])
            item.update(owner=fields['owner'],principal=fields['principal'],fee_raw=fields['fee'],fee=D(fields['fee']),interest=D(fields['interest']),amount=D(fields['amount']),
                start=fields['start'],until=fields['until'],basis=fields.get('basis',365),word_rate=D(fields['rate'])/100,
                calculated=D(fields['amount']),recalc=D(fields['interest']),period=fields['start']+' 至 '+fields['until'],state='已复核')
        if len(owners)!=1:abort(409,'多名申报人请分户导出')
        applicant=owners.pop()
    try:
        if t['legacy_id'] is not None:
            from service import verified_file
            source=verified_file(t)
        else:source=case_store.fetch(g.c.info.dbname,t['sha256'],t['size_bytes'])
        with source as h:
            buf=form_export.export(h.read(),ext,lines,applicant=applicant,confirmed=final)
    except (KeyError,ValueError,OSError) as e:
        detail=str(e)
        if re.fullmatch(r'第 [0-9]+ 表[第 0-9行列A-Z:]*[\u4e00-\u9fff ，。]{1,70}',detail):abort(422,detail)
        abort(422,'无法安全填写或回读该模板，请核对表头、空行和合并单元格')
    return send_file(io.BytesIO(buf),as_attachment=True,download_name=('复核申报表.' if final else '待核草稿.')+ext)
