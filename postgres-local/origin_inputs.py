"""Lossless field parsing shared by the local and packaged intake workers.

Accept only dates, amounts and anonymous identifiers stated in the evidence.
Ambiguous readings stay unresolved. No project-specific lookup or reference totals.
"""
import datetime
import hashlib
import calendar
import re
import unicodedata
import uuid
from collections import defaultdict
from decimal import Decimal as D
from center_parse import clean_number

# A malformed grouped token must never be retried at a shorter suffix.
NUM = r'(?:\d{1,3}(?:[,，]\d{3})+|\d{1,16})(?:[.．]\d{1,2})?'
TOKEN = r'(?<![\d.,．])(?<!\d，)' + NUM + r'(?!\d|[,，.．]\d)'
TIER = re.compile(
    rf'(?P<low>{TOKEN})(?P<unit>亿元|万元|元)[（(]含[）)]'
    rf'(?:以上|[-－—–~～至](?P<high>{NUM})(?P<unit2>亿元|万元|元)[（(]不含[）)])'
    r'(?:对应)?(?:年化收益率|预期年化收益率|年利率|收益率)?[：:]?'
    r'(?P<rate>\d{1,2}(?:\.\d{1,6})?)[%％]'
)
UNITS = {'元': 1, '万元': 10000, '亿元': 100000000}
ALIAS = r'(?:客户[A-Z][A-Z0-9]{0,7}|客户\d{1,6}|债权人\d{1,6}|匿[A-Z]{2}|匿(?!名)[一-龥])'
CODE = r'(?=[A-Z0-9_-]{1,24}(?![A-Z0-9_-]))(?=[A-Z0-9_-]*[A-Z])[A-Z0-9][A-Z0-9_-]*'
DATE = r'(\d{4})[-年/.](\d{1,2})[-月/.](\d{1,2})日?'

def compact(s):
    return re.sub(r'\s+', '', str(s))

def normalize_label(s):
    return re.sub(r'(?<!\d)0+(?=\d+号)', '', compact(s))

def amount(raw, unit='元'):
    raw = re.sub(r'^(?:人民币|[¥￥])', '', compact(raw))
    matched = re.fullmatch(rf'({NUM})(亿元|万元|元)?', raw)
    if not matched:
        return None
    num = D(clean_number(matched[1])) * UNITS[matched[2] or unit]
    if 0 < num < D('1e16'):
        return format(num, '.2f')

def iso_date(raw):
    m = re.fullmatch(DATE + r'(?:[T ]\d\d?:\d\d(?::\d\d(?:\.\d+)?)?)?', raw.strip())
    if not m:
        m = re.fullmatch(r'(\d{4})(\d\d)(\d\d)', raw.strip())
    if m:
        try:
            return datetime.date(*map(int, m.groups())).isoformat()
        except ValueError:
            return None

def normalize_code(code):
    return compact(code).upper().translate(str.maketrans('—–－‐‑', '-----'))

def contract_code(text, *, start_limit=None):
    # One full-code pattern for contracts and confirmations. Never append a tail
    # already consumed by a prefix or infer a full identifier from a suffix.
    s = normalize_code(text)
    code = re.search(r'(?:SYQZR-|(?:根据)?合同编号(?:为)?[:：]?)(\d{16}[A-Z0-9-]{0,15}?-E-\d{8}(?:[A-Z_-][A-Z0-9_-]{0,14}[A-Z0-9]|[A-Z])?)(?![A-Z0-9_-])', s)
    if code and (start_limit is None or code.start()<start_limit):
        return code[1]
    labeled = re.search(r'合同编号(?:为)?[:：]([A-Z0-9][A-Z0-9_-]{4,58}[A-Z0-9])(?![A-Z0-9_-])', s)
    if (labeled and (start_limit is None or labeled.start()<start_limit)
            and re.search(r'\d', labeled[1]) and not re.fullmatch(r'\d{16}',labeled[1])):
        return labeled[1]
    return None

def party_code(value, *, explicit=False):
    if re.fullmatch(ALIAS,value):return value
    if (re.fullmatch(CODE,value) and value not in {'UNKNOWN','NONE','NULL','NA','N-A'}
            and not re.search(r'\d{11}',value) and (explicit or re.search(r'\d',value))):
        return value

def anonymous_id(text, role='holder'):
    matches=anonymous_ids(text,role)
    return next(iter(matches)) if len(matches)==1 else None

def anonymous_ids(text, role='holder'):
    """Return only explicitly anonymized tokens, never a guessed person."""
    roles = {
        'holder': r'委托人|持有人|投资者|认购人|投资人|尊敬的',
        'payer': r'付款人|付款户名|付款方|付款人户名|汇款人',
        'buyer': r'受让人|受让方',
        'seller': r'转让人|转让方|出让人|出让方',
        'payee': r'收款人|收款方|收款户名|对方户名',
    }
    # Preserve field boundaries so a number at the start of the next cell
    # cannot become part of an alias in the previous cell.
    s = re.sub(r'\s+', ' ', str(text))
    found = {v for v in re.findall(rf'(?:{roles[role]})(?:名称|姓名|户名)?\s*[:：]?\s*({ALIAS}|{CODE})(?![A-Za-z0-9_-])',s)
             if party_code(v)}
    identity = '客户|' + roles[role] if role == 'holder' else roles[role]
    found.update(v for v in re.findall(rf'(?:{identity})(?:代号|编号|匿名码)\s*[:：]?\s*({ALIAS}|{CODE})(?![A-Za-z0-9_-])',s)
                 if party_code(v,explicit=True))
    if not found and role == 'holder' and not re.search('收款|付款|受让|转让|受益人|代理人|联系人',s):
        # Salutations and vertically laid-out anonymized copies can separate
        # field labels from aliases. Multiple different aliases are ambiguous.
        found.update(re.findall(r'((?:客户[A-Z][A-Z0-9]{0,7}|客户\d{1,6}|债权人\d{1,6}))(?![a-zA-Z0-9_-])', s))
    return found

def rate_period(text,match):
    clause=re.split(r'[。；;]',text[max(0,match.start()-80):match.start()])[-1]
    dates=re.search(rf'({DATE})(?:至|到|~|—)({DATE})',clause)
    if dates:return dates[1]+'至'+dates[5]
    # Product issuance labels identify a class, not an interest interval.
    # Exclude only explicit product nouns, never a generic "第N期" or "第N期信托收益".
    period=re.search(r'第[一二三四五六七八九十百0-9]{1,4}(?:计息期|期(?!信托(?:单元|单位|计划|产品))|年)|到期后|展期期间|延期期间|到期前',clause)
    return period[0] if period else None

def tiers_for(pages, principal):
    entries = []
    if not principal:
        return None, None, entries
    base = D(principal)
    for page, lines in pages.items():
        text = compact(''.join(lines)).split('本机原件提取')[0].replace('【', '').replace('】', '')
        for m in TIER.finditer(text):
            low = D(clean_number(m['low'])) * UNITS[m['unit']]
            high = D(clean_number(m['high'])) * UNITS[m['unit2']] if m['high'] else None
            if low <= base and (high is None or base < high):
                if re.search('示例[:：]|举例|例如|假设|演示',re.split('[。；;]',text[max(0,m.start()-45):m.start()])[-1]):continue
                entries.append(dict(rate=m['rate'],page=page,kind='档位',period=rate_period(text,m)))
    if len({D(r['rate']) for r in entries}) != 1:
        return None, None, entries
    item = min(entries, key=lambda x:x['page'])
    return item['rate'], item['page'], entries

FIXED_RATE=re.compile(r'(?:约定年利率|合同年利率|本合同年化收益率|适用年利率)(?:[:：]|为|是)?(\d{1,2}(?:\.\d{1,6})?)[%％]')
PRIORITY=re.compile(r'(?:^|[，,。；;])(?:应)?(?:以(约定年利率|合同年利率|本合同年化收益率|收益档位|档位利率|档位表)为准|'
                    r'(约定年利率|合同年利率|本合同年化收益率|收益档位|档位利率|档位表)优先适用)(?=$|[。；;])')

def contract_rates(pages,principal):
    """Resolve only a single unqualified rate or an express, unique precedence clause."""
    _,_,choices=tiers_for(pages,principal)
    precedence=[]
    for n,lines in sorted(pages.items()):
        text=compact(''.join(lines)).split('本机原件提取')[0]
        for m in FIXED_RATE.finditer(text):
            if re.search('示例[:：]|举例|例如|假设|演示|不适用|不采用',re.split('[。；;]',text[max(0,m.start()-45):m.start()])[-1]):continue
            choices.append(dict(rate=m[1],page=n,kind='明示',period=rate_period(text,m)))
        for m in PRIORITY.finditer(text):
            clause=m[1] or m[2]
            precedence.append(dict(kind='档位' if '档位' in clause else '明示',page=n,clause=m[0].lstrip('，,。；;')))
    if not principal or not choices:return None,None,choices,precedence
    if any(c['period'] for c in choices):return None,None,choices,precedence
    priority={p['kind'] for p in precedence}
    if len(priority)>1:return None,None,choices,precedence
    relevant=[c for c in choices if not priority or c['kind'] in priority]
    if len({D(c['rate']) for c in relevant})!=1:return None,None,choices,precedence
    for c in choices:
        if c not in relevant:c['superseded']=True
    selected=min(relevant,key=lambda c:c['page'])
    return selected['rate'],selected['page'],choices,precedence

PRINCIPAL = re.compile(
    rf'(?P<label>小写[）)]?|认购本金|认购金额|合同金额|投资本金|委托金额|信托资金金额)'
    rf'[:：]?(?:人民币)?[¥￥]?(?P<value>{NUM})(?P<unit>亿元|万元|元)')
NON_PRINCIPAL = re.compile(
    r'(?:最低|最高|起始|起点|门槛|单笔下限|上限|下限|不少于|不低于|不超过|不高于|至少|至多|'
    r'举例|例如|示例(?:[:：]|$)|假设|假定|若|如果|假如|认购费|申购费|管理费|手续费|服务费|'
    r'目标规模|预计为人民币|最低募集|起购金额|违约金|补偿金|收益分配|违约赔偿|每份面值|信托计划规模|募集规模)')
BOUNDARY = re.compile(
    r'^(?:[/每]|[（(【]?(?:含|不含|含本数|不含本数)|及?以上|及?以下|起购|起售|起投|'
    r'(?:的|及其)?(?:正?整数倍|倍数)|(?:至|到|[-－—–~～])(?:人民币)?[¥￥]?\d)')

def labeled_principal(pages, contexts=None):
    """A tier boundary or an example is not a client's subscription."""
    found = {}
    for n, lines in pages.items():
        text = compact(''.join(lines)).split('本机原件提取')[0]
        if not re.search('信托资金|认购|投资本金|合同金额|委托金额',text):
            continue
        for m in PRINCIPAL.finditer(text):
            before = re.split(r'[。；;！!?？]',text[max(0,m.start()-64):m.start()])[-1]
            before = re.split(r'[，,](?=(?:本次|实际|委托人|投资人|认购人))',before)[-1]
            after = text[m.end():m.end()+24]
            if BOUNDARY.match(after) or NON_PRINCIPAL.search(before):
                continue
            if m['label'].startswith('小写'):
                # Currency-in-words and figures can be separated by a comma/newline.
                # Require a local principal label or the unambiguous money-box format.
                if not re.search('信托资金|认购|投资本金|合同金额|委托金额',before):
                    if m['unit']!='元' or not re.fullmatch(r'\d{1,3}(?:[,，]\d{3})+[.．]\d\d',m['value']):
                        continue
            val = amount(m['value'],m['unit'])
            if val and val not in found:
                found[val] = n
                if contexts is not None:
                    # Only the allowlisted label, digits, separators, currency and unit.
                    # Never include free text from the adjacent name or account cells.
                    contexts[val] = m[0]
    return found

# Match a stated denominator, not an investment duration or the number of working days.
# A named method with a different numerator (30/360) cannot be treated as actual days/360.
_ACTUAL = r'(?:ACT(?:UAL)?|实际(?:计息|投资|持有|存续|占用|经过|运作)?(?:天数|日数))'
_BASE_NUM = r'(?:[0-9]{1,5}(?:\.[0-9]{1,4})?(?![.0-9])|ACT(?:UAL)?|实际(?:天数|日数)|当年(?:实际)?(?:天数|日数))'
_BASE_RULE = re.compile(
    rf'(?<![A-Z0-9])(?P<numerator>{_ACTUAL}|30E?\+?|30U)(?:/|÷|除以)(?P<denominator>{_BASE_NUM}(?:F(?:IXED)?|L)?)'
    rf'|(?:年化?利率|年化收益率|年利息率)(?:/|÷|除以)(?P<daily>{_BASE_NUM})'
    rf'|(?:计息年基数|年计息基数|年计息天数|计息年天数|计息基数|计息基础|计息年天数基准|计息年度天数)'
    rf'(?:为|按|是|采用|=|:)?【?(?P<explicit>(?!ACT){_BASE_NUM})'
    rf'|(?:每年|一年|全年|每一计息年|每个计息年度)(?:以|按|为|采用)?【?(?P<year>{_BASE_NUM})'
    rf'】?(?:个)?(?:自然|日历)?[天日](?:为|作为|进行|计算|折算)?(?:计息|计付利息|利息|计提利息)'
    rf'|(?:利息计算|计算利息|计息)(?:时|按|:|,)?(?:每年|一年|全年)(?:以|按|为)?【?(?P<annual>{_BASE_NUM})'
    rf'】?(?:个)?(?:自然|日历)?[天日]')
_BASE_SKIP = re.compile(
    r'业绩|演示|演算|举例|示例|例如|测算|假定|假设|模拟|参考收益|拟定|预测|年化展示|'
    r'管理费|托管费|保管费|销售费|服务费|违约金|罚息|借款利息|贷款利息|'
    r'(?:不|未|非)(?:以|按|采用|适用|使用)?$')

def interest_basis(pages):
    """Return evidence-only day-count choices. An absent method has no implied default."""
    choices=[]
    for page,parts in sorted(pages.items()):
        text=unicodedata.normalize('NFKC',compact(''.join(parts)).split('本机原件提取')[0]).upper()
        for segment in re.split(r'[。;!?]',text):
            for m in _BASE_RULE.finditer(segment):
                before=segment[max(0,m.start()-80):m.start()]
                if _BASE_SKIP.search(before):continue
                rest=segment[m.end():]
                if re.match(r'】?(?:个)?工作[日天]|[A-Z0-9]|[.]\d|(?:计算|表示|作为)?业绩',rest):continue
                raw=m[m.lastgroup]
                # A numeric fraction in a header/footer is normally pagination.
                # Only a recognized thirty-day convention is a financial method.
                if m['numerator']=='30' and raw not in ('360','365','366'):continue
                alternative=re.match(r'(?:天|日)?(?:[/、或]|,闰年(?:为|按)?)([0-9]{3})(?!\d)',rest)
                if alternative:
                    value=raw+'/'+alternative[1]
                elif m['numerator'] and m['numerator'].startswith('30'):
                    value=m['numerator']+'/'+raw
                elif raw in ('365F','365FIXED'):
                    value=365
                elif raw.isdigit():
                    value=int(raw)
                else:
                    value=(m['numerator']+'/' if m['numerator'] else '')+raw
                item=dict(value=value,page=page)
                if item not in choices:choices.append(item)
    values={x['value'] for x in choices}
    valid=len(values)==1 and values.issubset({360,365,366})
    return dict(basis=next(iter(values)) if valid else None,basisChoices=choices,
                basisConflict=bool(choices) and not valid)

PERIOD_DATE = re.compile(
    rf'(?P<field>起息日期?|计息起始日|计息开始日|到期日期?|计息截止日|计息终止日)'
    rf'(?:为|是)?[:：]?【?(?P<value>{DATE}|\d{{8}})(?!\d)')
PERIOD_LENGTH = re.compile(
    r'(?P<field>计息期限|合同期限|投资期限|持有期限|本笔期限|本期信托期限|信托期限|产品期限)'
    r'(?:为|是)?[:：]?【?(?P<length>\d{1,5})】?(?P<unit>个月|月|年|天|日)(?!至|到|以上|以下|起|以内|左右|内|之内|[+＋])')
PERIOD_SKIP = re.compile(r'例如|假设|示例|举例|假定|如遇|假如|预期|预计|暂定|拟定|最短|最长|延期|展期|延长|募集|底层|贷款|借款|融资|开放期|可选|信托计划|项目|目标资产')

def identity_period(prefix):
    # A signature form often prints the holder's document expiry (sometimes a range)
    # directly below their certificate type. Do not suppress an explicit investment label.
    return bool(re.search(r'(?:证件|文件|身份证(?:明)?|护照|营业执照|许可证|居住证|授权书|银行卡)(?:的|有效期|有效|证件|文件|证明){0,3}$', prefix))

def contract_period(pages):
    """Record explicit investor dates by page. Do not extrapolate from a product description."""
    facts=[]
    for page,parts in sorted(pages.items()):
        text=compact(''.join(parts)).split('本机原件提取')[0]
        for rule in (PERIOD_DATE,PERIOD_LENGTH):
            for m in rule.finditer(text):
                prefix=re.split('[，,。；;！？]',text[max(0,m.start()-24):m.start()])[-1]
                if PERIOD_SKIP.search(prefix) or identity_period(prefix):continue
                if rule is PERIOD_DATE:
                    field='起息日' if m['field'].startswith(('起息','计息起始','计息开始')) else '到期日'
                    value=iso_date(m['value'])
                else:
                    # Normalize equivalent calendar tenors. One month is not a fixed number of days.
                    field='期限'
                    length=int(m['length'])
                    value=(str(length)+'天' if m['unit'] in ('天','日') else
                           str(length*(12 if m['unit']=='年' else 1))+'个月') if length else None
                item=dict(field=field,page=page,value=value)
                if item not in facts:facts.append(item)
    return {'periodFacts':facts} if facts else {}

def reconcile_period(row,copies,proof=None):
    """Never let the ordering of same-number copies choose a disputed interest interval."""
    facts=[dict(f,file=c['file']) for c in copies for f in c.get('periodFacts',())]
    fields={'起息日':set(),'到期日':set(),'期限':set()}
    if facts:
        row['periodChoices']=sorted(facts,key=lambda v:(str(v['file']),v['page'],v['field'],v['value'] or ''))
        for f in facts:fields[f['field']].add(f['value'])
    contract_end=next(iter(fields['到期日'])) if len(fields['到期日'])==1 else None
    if proof:
        for k,name in [('start','起息日'),('end','到期日')]:
            if proof.get(k):fields[name].add(proof[k])
    def dispute(reason):
        for key in ('conflicts','flags'):
            if reason not in row[key]:row[key].append(reason)
    for key,values in fields.items():
        if None in values:dispute(key+'无效')
        if len(values)>1:dispute(key+'冲突')
    if row['conflicts']:return False
    if contract_end:row['contractEnd']=contract_end
    if fields['起息日'] and fields['到期日']:
        start,end=[datetime.date.fromisoformat(next(iter(fields[k]))) for k in ('起息日','到期日')]
        if end<start:dispute('日期倒置')
        elif fields['期限']:
            term=next(iter(fields['期限']))
            if term.endswith('天'):
                matches=(end-start).days==int(term[:-1])
            else:
                y,m=divmod(start.year*12+start.month-1+int(term[:-2]),12)
                matches=(end.year,end.month,end.day)==(y,m+1,min(start.day,calendar.monthrange(y,m+1)[1]))
            if not matches:dispute('期限与起止日冲突')
    return not row['conflicts']

def confirmation(text):
    """Require labelled acquisition facts. Never pair unrelated repeated amounts or dates."""
    text = compact(text).split('本机原件提取')[0]
    conflicts = []

    def unique(values, field):
        present = {v for v in values if v is not None}
        if len(present)>1:
            conflicts.append(field+'冲突')
        if len(present)==1:
            return next(iter(present))

    def when(label):
        values = (m[1] for m in re.finditer(rf'(?:{label})[:：]?({DATE})',text)
                  if not identity_period(text[max(0,m.start()-24):m.start()]))
        return unique((iso_date(v) for v in values),label.split('|')[0])

    # A percentage is only a rate when the immediately adjacent label says so.
    rates = re.findall(r'(?:预期)?(?:年化收益率|年利率|收益率)[:：]?(\d{1,2}(?:\.\d{1,6})?)[%％]',text)
    rate = unique((D(r) for r in rates),'利率')
    choices = re.findall(
        rf'(?:认购金额|资金金额|申购金额|认购本金)(?:[（(]?小写[）)]?)?[:：]?'
        rf'([（(]币种[:：]人民币[)）]|人民币|[¥￥])?[:：]?({NUM})(?!\d|[,.，．]\d)(亿元|万元|元)?', text)
    principal = unique((amount(n,unit or '元') for currency,n,unit in choices if currency or unit),'凭证金额')
    qty = re.findall(rf'(?:份额份数|确认份额|持有份额|认购份额)[:：]?({NUM})(?!\d|[,.，．]\d)(万份|份)?',text)
    shares = unique((amount(n,'万元' if unit=='万份' else '元') for n,unit in qty),'份额')
    start = when('取得日|份额确认日|起息日')
    end = when('到期日')
    return dict(principal=principal,shares=shares,start=start,end=end,
                rate=format(rate,'f') if rate is not None else None,disputes=conflicts)

def institution(text, recipient=False):
    # Include the role in the match: a reference to some trust in a memo proves nothing.
    role = r'(?:收款人(?:户名|名称)?|对方户名|收款户名|收款方)' if recipient else r'(?:受托人(?:名称)?|受托机构|信托公司名称)'
    found = set(re.findall(role+r'[:：]?([\u4e00-\u9fff]{2,16}?信托(?:股份)?(?:有限责任|有限)?公司)',compact(text)))
    if not found and recipient:
        # Read a wrapped counterparty only for an outgoing bank slip with a displaced
        # recipient field. A company name elsewhere in a memo is not evidence.
        flat=compact(text)
        if re.search(r'(?:对方户名|收款户名|对方账号)(?:〔已遮蔽〕|已遮蔽)',flat) and '回单' in flat and '去账' in flat:
            found=set(re.findall(r'(?:汇款汇出|转账汇出|汇出汇款|转账|\d{2}:\d{2}:\d{2}(?!汇款汇出|转账|汇出汇款))([\u4e00-\u9fff]{2,16}?信托(?:股份)?(?:有限责任|有限)?公司)(?=〔已遮蔽〕|对方账号|收款账号)',flat))
    return next(iter(found)) if len(found)==1 else None

def product_name(head):
    text = compact(head)
    match = re.search(r'中融[-－—–]?([\u4e00-\u9fff]{2,12}(?:\d+号)?)集合资金信托计划',text)
    if match:
        return normalize_label(match[1])
    # Other issuers and other formats require an explicit product label.
    m = re.search(r'(?:产品名称|信托产品|信托计划名称|产品名)[:：]\s*([^\r\n，,；;。\t]{2,64})', head)
    if m:
        v = re.split(r'合同编号|认购本金|认购金额|信托资金|客户代号|取得日|年利率', m[1])[0]
        if v.strip():
            return normalize_label(v.strip())

def payment_serial(value,*,labelled=False):
    """Compare explicit bank identifiers only. Keep raw numbers out of the ledger."""
    text=unicodedata.normalize('NFKC',str(value)).upper().strip()
    if labelled:
        codes=re.findall(r'(?:交易流水号|银行流水号|流水编号|交易序号|交易编号|流水号|交易参考号)[:\s]*([A-Z0-9-]{6,80})(?![A-Z0-9*\-])',text)
    else:codes=[text] if text else []
    if not codes:return {}
    if len(set(codes))!=1:return dict(serialConflict=True)
    code=codes[0]
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9-]{5,79}',code) or not re.search(r'\d',code):return {}
    return dict(serialDigest=hashlib.sha256(('bank-v1:'+code).encode()).hexdigest())

REVERSED = re.compile('退回|退款|冲正|撤销|退汇|冲销|已撤回|退票')
NOT_DEBIT = re.compile('失败|未成功|不成功|待处理|处理中|待扣款|未扣款|待付款|待复核|已拒绝|已取消|'
                       '未完成|已作废|非到账凭证|仅受理|仅表明.{0,15}受理|不代表.{0,10}入账成功|'
                       '来账|转入|收款入账|汇兑入账|未汇出|未转出|待汇出|待转出|已退回|未扣账|已驳回')

def _memo_key(label):
    return hashlib.sha256(('payment-label:'+label).encode()).hexdigest()

def payment_memo(value):
    """Index complete reference tokens rather than storing the receipt or a name.

    Isolated issue numbers matter: '示例1号、11号' cannot become '示例1号'.
    Preserve line/field boundaries before removing spaces from a product name.
    """
    text=unicodedata.normalize('NFKC',str(value))
    flat=normalize_label(text)
    markers=re.findall(r'受让|转让|认购|申购|(?<!\d)\d{1,6}号',flat)
    keys=set()
    # When the bank supplies actual memo fields, a matching product in a
    # counterparty or payment account is not a substitute for the memo.
    fields=re.findall(r'(?:交易用途|转账用途|用途|附言|摘要|备注)\s*:\s*([^\r\n;。]+)',text)
    for term in re.split(r'[\r\n，,。:;、|/和及或]+','|'.join(fields) if fields else text):
        term=normalize_label(term)
        # A payment verb, an amount or a labelled next field bounds a product.
        term=re.split(r'金额大写|交易金额|付款户名|收款户名|付款人|收款人|摘要信息|对方户名|人民币|[¥￥]|\d+\.\d{2}',term)[0]
        term=re.sub(r'(?:受让对价|转让价款|受让款|认购款|申购款|集合资金信托计划)$','',term)
        term=re.sub(r'^(?:交易用途|用途|附言|认购|申购|转账|购买|受让|投资|支付)+','',term)
        if re.fullmatch(r'[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9_-]{1,63}',term):
            keys.add(_memo_key(term))
    return dict(purpose='|'.join(markers),memoKeys=sorted(keys))

def payment_for(payment,label):
    label=normalize_label(label)
    if not label:return False
    memo=normalize_label(payment.get('purpose',''))
    if 'memoKeys' in payment:
        if _memo_key(label) not in payment['memoKeys']:return False
        return re.findall(r'\d+号',memo)==re.findall(r'\d+号',label)
    # Historical, unindexed records. Reject an extra issue even without a prefix.
    return label in memo and not re.search(r'\d+号',memo.replace(label,'',1))

HEADER = {
    'serial': {'交易流水号','银行流水号','流水编号','交易序号','交易编号','流水号','交易参考号'},
    'prior_serial': {'原交易流水号','原流水号','原交易编号','原交易参考号'},
    'date': {'交易日期','交易时间','记账日期','日期','转账日期','付款日期','交易日'},
    'value': {'金额','交易金额','发生额'},
    'out': {'付款金额','借方发生额','借方金额','支出金额','支出','转出金额','转出','汇出金额'},
    'direction': {'收支','收支方向','借贷标志','借贷方向','交易方向','交易类型','方向','借贷'},
    'purpose': {'转账用途','用途','交易摘要','交易用途','摘要','产品名称','附言','备注'},
    'payer': {'付款人','付款户名','付款人户名','付款方','客户代号','客户编号','付款人代号','付款人编号'},
    'recipient': {'收款方','收款人','收款人户名','收款户名','对方户名','对方名称','交易对手','收款人名称'},
    'currency': {'币别','币种','货币'},
    'status': {'交易状态','状态','交易结果'},
}
COLUMN = {t:k for k,names in HEADER.items() for t in names}
OUT = {'支出','借','借方','转出','汇出','付款','去账','付','借记'}

def bank_rows(parts):
    """Recognize outgoing rows only, preserving real sheet/cell coordinates."""
    rows = defaultdict(dict)
    for where,text,*_ in parts:
        m = re.fullmatch(r'(.+)!([A-Z]+)(\d+)',where)
        if not m:
            continue
        rows[m[1],int(m[3])][m[2]] = str(text).strip()
    headers = {}
    entries = []
    reversals = []
    exceptions = []
    for (sheet,n),row in sorted(rows.items()):
        keys = defaultdict(list)
        for col,text in row.items():
            field = COLUMN.get(re.sub(r'(?:[（(/]?(?:人民币)?(?:万元|元|CNY)[）)]?)$', '', compact(text)))
            if field:
                keys[field].append(col)
        if 'date' in keys and ('out' in keys or 'value' in keys):
            headers.pop(sheet,None)
            if len(keys['date']) != 1 or len(keys['out'] or keys['value']) != 1 or not (keys['out'] or keys['direction']):
                exceptions.append(f'{sheet}!{n} 流水列或收支方向待核')
                continue
            if any(len(keys[k]) > 1 for k in ('direction','payer','recipient','currency','status','serial','prior_serial')):
                exceptions.append(f'{sheet}!{n} 流水字段重复')
                continue
            col = (keys['out'] or keys['value'])[0]
            coded=bool(keys['payer'] and re.search('代号|编号',row[keys['payer'][0]]))
            headers[sheet] = (keys,col,'万元' if '万元' in row[col] else '元',coded)
            continue
        if sheet not in headers:
            continue
        fields,col,unit,coded = headers[sheet]
        def read(field):
            return ' '.join(row.get(c,'') for c in fields[field]).strip()
        # Credits, negative amounts, or missing debit amounts are normal on
        # reversals. Record these notices before filtering completed debits.
        state=compact(read('status')+read('direction')+read('purpose'))
        if REVERSED.search(state):
            serial=payment_serial(read('prior_serial') or read('serial'))
            if serial:
                reversals.append(dict(serial,locator=f'{sheet}!{col}{n}'))
            else:
                exceptions.append(f'{sheet}!{n} 退款或冲正缺少可核对的原交易编号')
            continue
        if not row.get(col) or not read('date') or NOT_DEBIT.search(state) or '受理单' in state:
            continue
        if fields['direction'] and read('direction') not in OUT:
            continue
        if read('status') and read('status') not in {'交易成功','已完成','成功','已转出','已汇出','正常','已付款'}:
            continue
        if read('currency').upper() not in {'','人民币','元','人民币元','CNY','RMB'}:
            continue
        when = iso_date(read('date'))
        value = amount(row[col],unit)
        where = f'{sheet}!{col}{n}'
        if not when or not value:
            exceptions.append(where+' 日期或金额待核')
            continue
        payer = party_code(read('payer'),explicit=coded)
        entries.append(dict(kind='付款',value=value,payer=payer,masked=True,days=[when],locator=where,
                            **payment_memo('|'.join(row.get(c,'') for c in fields['purpose'])),
                            recipient=False,recipientName=institution('收款人：'+read('recipient'),True),
                            payee=party_code(read('recipient')),
                            **payment_serial(read('serial'))))
    if entries or exceptions or reversals:
        return {'kind':'流水表','entries':entries,'reversals':reversals,'unresolved':exceptions[:30],
                'unresolvedCount':len(exceptions)}
    return {}

def parse_document(fragments, filename, original, parse):
    if re.search(r'模板|样表|空白表|计算底稿|申报金额说明书|作废|已撤销|未生效|已失效',filename):
        return {}
    ext = filename.lower().rsplit('.',1)[-1]
    if ext in ('xlsx','xls'):
        return bank_rows(fragments)
    if ext in ('pdf','png','jpg','jpeg','doc','docx','txt'):
        return parse(fragments, original)
    return {}

def candidate_id(file, locator):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,'payment:'+str(file)+'#'+locator))
