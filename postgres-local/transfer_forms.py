"""A transfer application is evidence of a request, never of its execution."""
import re
from decimal import Decimal

from origin_inputs import DATE, NUM, amount, anonymous_ids, compact, iso_date


def unit_basis(pages):
    """An explicit, invariant principal per unit, not a NAV or an example."""
    found = []
    for page, lines in pages.items():
        text = compact(''.join(lines)).split('本机原件提取')[0]
        for match in re.finditer(rf'每份信托单位的面值均为({NUM})元[,，]对应({NUM})元信托本金', text):
            if re.search(r'例[如示]|假设|不适用|不再', text[max(0,match.start()-20):match.start()]):
                continue
            if not re.match(r'[,，]在信托计划存续期间[,，]每份信托单位的面值及对应的信托本金不变[。.]',
                            text[match.end():]):
                continue
            value = amount(match[2])
            if not value or value != amount(match[1]):
                return dict(unitConflict=True,unitSources=[dict(page=page,value=match[2])])
            found.append((page, value))
    if len({v for _,v in found})>1:
        return dict(unitConflict=True,unitSources=[dict(page=n,value=v) for n,v in found])
    return dict(unitPage=found[0][0], unitPrincipal=found[0][1]) if found else {}


def confirmed_scope(text):
    """Only the issuer's operative language can document a complete conveyance."""
    hits = re.findall(rf'受让方自本确认书出具之日起享有该信托计划({NUM})项下_*份信托单位对应之信托受益权', text)
    if (len(hits) != 1 or '本司同意贵方提交的信托受益权转让申请' not in text
            or not re.search(r'转让方即不再享有编号为.{1,300}?项下的任何权利', text)
            or re.search('部分转让|部分受让|分次转让|多次转让|未生效|撤销|作废|样本|示例|模板', text)):
        return None
    return amount(hits[0])


def match_principal(row, copies, ref, agreements):
    """Corroborate the acquired principal separately from the purchase price."""
    units = {Decimal(q['assignedUnits']) for q in agreements if q.get('assignedUnits')}
    if row.get('shares'):
        units.add(Decimal(row['shares']))
    bases = {Decimal(q['unitPrincipal']) for q in copies if q.get('unitPrincipal')}
    if (len(units)>1 or len(bases)>1 or (units and bases and row.get('principal')
            and next(iter(units))*next(iter(bases)) != Decimal(row['principal']))):
        row['conflicts'].append('转让份额或对应本金不一致')
        row['flags'].append(row['conflicts'][-1])
        return
    if not ref.get('issuedUnits') or not ref.get('acquired') or not row.get('contractTag'):
        return
    if (len(copies) != 1 or len(agreements) != 1 or not row.get('unitPrincipal')
            or row.get('conflicts') or not row.get('principal')
            or not row.get('owner') or not row.get('originalOwner')
            or row['owner'] == row['originalOwner'] or row['originalOwner'] != row.get('priorHolder')):
        return
    agreement = agreements[0]
    if not agreement.get('assignedUnits') or any(
            agreement.get(k) != row.get(k) for k in ('owner', 'priorHolder', 'contractTag')):
        return
    units = Decimal(ref['issuedUnits'])
    principal = Decimal(row['unitPrincipal']) * units
    if (units != Decimal(agreement['assignedUnits']) or units != Decimal(row.get('shares') or 0)
            or principal != Decimal(row['principal'])
            or (ref.get('principal') and principal != Decimal(ref['principal']))):
        row['conflicts'].append('转让份额或对应本金不一致')
        row['flags'].append(row['conflicts'][-1])
        return
    row.update(fullTransfer=True, verifiedPrincipal=format(principal, '.2f'),
               assignedPage=agreement['assignedPage'], assignedFile=agreement['file'])


def parse_application(pages, raw, product, number):
    """Read only the filled transfer section of a single special-business form."""
    if not product or not number:
        return {}
    body = '\n'.join(pages.get(1) or [raw]).split('本机原件提取')[0]
    # A PDF can break a grouped, explicitly labelled amount across two
    # lines. Repair only a complete thousands/decimal pattern with its unit.
    # Never join two free-standing amounts or cells separated by spaces.
    def rejoin(match):
        token = match['token']
        value = token.replace('\r', '').replace('\n', '')
        if re.fullmatch(r'\d{1,3}(?:[,，]\d{3})+[.．]\d{2}', value):
            return match[0].replace(token, value)
        return match[0]

    body = re.sub(r'(?:申请份额|存续份额|转让对价款?)\s*(?:小写)?[:：]?\s*(?:人民币)?'
                  r'(?P<token>[\d,，.．]{1,24}\r?\n[\d,，.．]{1,24})(?:万份|份|万元|元)', rejoin, body)
    text = compact(re.sub(r'(?<=\d)\s+(?=\d)', '|', body))
    if ('特殊业务申请表' not in text[:150] or '受益权转让' not in text
            or '合同编号' not in text or '转让方式' not in text
            or re.search('样本|样表|填表示例|模板|草稿|作废|已撤销|撤回申请|申请已撤回', text)):
        return {}
    # Every blank form also has subscription, redemption and refund rows.
    # Discard those before looking for requested units or consideration.
    section = re.split('申购金额|追加申购|赎回方式', text.split('转让方式', 1)[1], 1)[0]
    label_end = r'[:：]?(?:[（(]?小写[）)]?[:：]?)?'
    if not re.search(rf'(?:申请份额|转让对价款?){label_end}(?:人民币)?[0-9]', section):
        return {}

    disputes = []
    if text.count('特殊业务申请表') > 1 or any(
        '特殊业务申请表' in compact(''.join(lines)) for page, lines in pages.items() if page != 1
    ):
        disputes.append('同一文件含多份转让申请')
    if text.count('合同编号') > 1 or text.count('产品名称') > 1:
        disputes.append('转让申请合同或产品不唯一')
    # The two unmarked options often survive OCR even when the tick does not.
    # Never infer that the "全部" box is checked just because the label exists.
    if re.search(r'^(?:[:：]?部分|[^申]{0,20}[☑✔✓√]部分)', section):
        disputes.append('部分转让申请须逐笔核对')

    def unique(values, label):
        if len(values) == 1 and None not in values:
            return next(iter(values))
        if values:
            disputes.append('转让申请' + label + '待核')

    def units(source, field):
        matches = re.findall(rf'{field}{label_end}({NUM})(万份|份)', source)
        return unique({amount(n, '万元' if u == '万份' else '元') for n, u in matches}, field)

    requested = units(section, '申请份额')
    standing = units(text.split('转让方式', 1)[0], '存续份额')
    price = unique({amount(n, u) for n, u in re.findall(
        rf'转让对价款?{label_end}(?:人民币)?({NUM})(亿元|万元|元)', section)}, '对价')
    dates = re.finditer(rf'申请日期[:：]?({DATE}|\d{{8}})(?!\d)', text)
    applied = unique({iso_date(m[1]) for m in dates}, '日期')
    seller = unique(anonymous_ids(body, 'seller'), '转让方')
    buyer = unique(anonymous_ids(body, 'buyer'), '受让方')
    if seller and seller == buyer:
        disputes.append('转让申请双方相同')
    if requested and standing and Decimal(requested) > Decimal(standing):
        disputes.append('申请份额超过存续份额')
    if not requested or not price:
        disputes.append('转让申请份额或对价不完整')
    return dict(kind='转让申请', number=number, product=product, page=1, requested=requested,
                standing=standing, price=price, applied=applied, owner=buyer,
                priorHolder=seller, disputes=disputes)


def attach_applications(row, files):
    """Surface supporting versions and inconsistencies without filling in facts."""
    forms = sorted((doc for doc in files if doc.get('kind') == '转让申请'
                    and doc.get('number') and doc['number'] == row.get('number')),
                   key=lambda doc: str(doc['file']))
    if not forms:
        return
    keys = ('file', 'page', 'requested', 'standing', 'price', 'applied', 'owner', 'priorHolder', 'disputes')
    row['applicationSources'] = [{k: form.get(k) for k in keys} for form in forms]

    def block(message):
        for field in ('flags', 'conflicts'):
            if message not in row[field]:
                row[field].append(message)

    transfer = row.get('source') == '转让'
    if not transfer:
        block('有转让申请，缺转让确认书')
    for doc in forms:
        for issue in doc.get('disputes', ()):
            block(issue)
        if doc.get('product') != row.get('product'):
            block('转让申请产品冲突')
        if transfer and doc.get('applied') and row.get('acquired') and doc['applied'] > row['acquired']:
            block('申请日期晚于转让确认日')

    # Compare requests with each other, the contract, and the verified fields
    # if present. Never compare the price to the principal or infer a start date.
    fields = (
        ('owner', '受让方', [row.get('owner')] if transfer else []),
        ('priorHolder', '转让方', [row.get('priorHolder'), row.get('originalOwner')] if transfer else [row.get('owner')]),
        ('requested', '份额', [row.get('shares')] if transfer else []),
        ('standing', '存续份额', [row.get('shares')] if transfer and row.get('fullTransfer') else []),
        ('price', '对价', [row.get('price')] if transfer else []),
        ('applied', '日期', []),
    )
    for key, label, evidence in fields:
        values = [d[key] for d in forms if d.get(key)]
        if not values:
            continue
        values.extend(v for v in evidence if v)
        normalize = Decimal if key in ('requested', 'standing', 'price') else str
        if len(set(map(normalize, values))) > 1:
            block('转让申请' + label + '冲突')
