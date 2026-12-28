"""Reversible projections from current evidence. Only countersigned rows become claims."""
import datetime, hashlib, json, re, uuid
from decimal import Decimal as D, ROUND_HALF_UP
from psycopg import sql
from psycopg.types.json import Jsonb

TABLES='party product tranche contract lot position payment match_record claim sheet line calculation mapping anchor citation relation'.split()

def alias_document(parts,filename):
    """An explicit, anonymized crosswalk only. Never infer identity from an amount or a payer."""
    from origin_inputs import party_code,normalize_code
    if re.search('作废|样表|示例|模板|草稿|计算底稿|申报金额说明书',filename):return {}
    if not parts or not re.fullmatch('(?:脱敏)?客户(?:代号|编号)(?:对照表|对应表|映射表|对应说明)',str(parts[0][1]).strip()):
        return {}
    entries=[]
    missing=0
    def add(number,owner,locator):
        nonlocal missing
        number=normalize_code(number)
        if (not re.fullmatch(r'[一-龥A-Z0-9_-]{2,80}',number) or not re.search(r'[0-9]',number)
                or not party_code(owner,explicit=True)):
            missing+=1
            return
        entries.append(dict(number=number,owner=owner,locator=locator))
    sheets={}
    for locator,value,*_ in parts:
        value=str(value).strip()
        cell=re.fullmatch(r'(.+)!([AB])(\d+)',locator)
        if cell:
            sheets.setdefault(cell[1],{}).setdefault(int(cell[3]),{})[cell[2]]=value
            continue
        if locator==parts[0][0] and value==str(parts[0][1]).strip():continue
        item=re.fullmatch(r'合同编号\s*[:：]\s*([^\s，,；;]+)\s*[,，;；]\s*客户(?:代号|编号)\s*[:：]\s*([^\s。]+)。?',value)
        if item:add(item[1],item[2],locator)
        else:missing+=1
    for sheet,cells in sheets.items():
        if cells.pop(min(cells)).get('A')!=str(parts[0][1]).strip() or not cells:
            missing+=1
            continue
        header=cells.pop(min(cells))
        if header.get('A')!='合同编号' or header.get('B') not in ('客户编号','客户代号'):
            missing+=1
            continue
        for i,fields in cells.items():
            add(fields.get('A',''),fields.get('B',''),f'{sheet}!B{i}')
    return dict(kind='客户代号对照',entries=entries,unresolvedCount=missing)

def attach_alias(row,entries):
    if not entries:return
    row['ownerSources']=sorted(entries,key=lambda v:(v['file'],v['locator'],v['owner']))
    known={v['owner'] for v in entries}
    if row.get('owner'):known.add(row['owner'])
    if len(known)!=1:
        row['flags'].append('客户代号冲突')
        row['conflicts'].append('客户代号冲突')
        return
    if not row.get('owner'):
        row['ownerCandidate']=known.pop()
        row['flags'].append('对照表代号待核')

def prepare(c):
    c.execute("""create table if not exists desk.origin_review(
      project_id uuid references zr.project(id),number text not null,rev integer not null,
      fingerprint text not null,state text not null check(state in ('待律师复核','通过','退回')),
      actor text not null,principal_login text not null,reason text not null,fields jsonb not null,
      created timestamptz default clock_timestamp(),primary key(project_id,number,rev));
      alter table desk.origin_review enable row level security;
      grant select,insert on desk.origin_review to zr_web;
      drop policy if exists origin_view on desk.origin_review;
      create policy origin_view on desk.origin_review for select to zr_web using
        (zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'));
      drop policy if exists origin_vote on desk.origin_review;
      create policy origin_vote on desk.origin_review for insert to zr_web with check
        (zr.allowed(project_id) and actor=(select login from desk.identity()) and
        case when state='待律师复核' then (select level from desk.identity()) in ('admin','operator')
          else (select level from desk.identity())='lawyer' end);""")
    if c.info.dbname=='zr_workbench' and c.execute("select to_regprocedure('hub.project_member()')").fetchone()[0]:
        c.execute("""drop policy if exists origin_member on desk.origin_review;
        create policy origin_member on desk.origin_review for insert to zr_web with check
         (zr.allowed(project_id) and actor=(select login from desk.identity()) and principal_login=actor and (select hub.project_member()));
        create or replace trigger team_origin_check before insert on desk.origin_review for each row execute function desk.check_team_review()""")
    # Do not erase obsolete evidence. Hide the retired projections from every web query.
    for table in TABLES:
        c.execute(sql.SQL("""drop policy if exists origin_current on zr.{0};
          create policy origin_current on zr.{0} as restrictive for select to zr_web
          using(not exists(select from zr.object ob where ob.id={0}.id and ob.archived_at is not null))""").format(sql.Identifier(table)).as_string())

def fingerprint(row):
    # A user's choice of trial period is not evidence. Store it in the signed proposal.
    fields={k:v for k,v in row.items() if k not in
            ('review','task','days','interest','subtotal','until','flags','alternatives','legacyReason')}
    if 'paymentCandidates' in fields:
        # A reservation by another contract changes available credit, not the
        # evidence on this contract. Keep existing signed fingerprints stable.
        fields['paymentCandidates']=[{k:v for k,v in p.items() if k not in ('remaining','allocatable','reserveLegacy')}
                                     for p in fields['paymentCandidates']]
    for key in ('paymentCandidates','proofChoices','copies','conflictSources'):
        if key in fields:fields[key]=sorted(fields[key],key=lambda x:json.dumps(x,sort_keys=True,default=str))
    return hashlib.sha256(json.dumps(fields,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()

def year_basis(record):
    # Absent on historical submissions, which were always calculated on 365 days.
    basis=record.get('basis')
    if record.get('basisConflict'):
        raise ValueError('计息年基数冲突，请核对原件')
    if basis is None:return 365
    if str(basis) not in ('360','365','366'):
        raise ValueError('计息年基数无法确认')
    return int(basis)

def positive_decimal(value,scale=2):
    return bool(re.fullmatch(r'[0-9]{1,22}(?:\.[0-9]{1,'+str(scale)+'})?',str(value))) and D(str(value))>0

def valid_date(value):
    if not isinstance(value,str):return False
    try:return datetime.date.fromisoformat(value).isoformat()==value
    except ValueError:return False

def transfer_terms(row,payment_id,*,split=False):
    """Accept one full assignment. Purchase price, assigned principal and units are independent."""
    if row.get('source')!='转让':return {}
    if row.get('fullTransfer') is not True or len(row.get('proofChoices',()))>1:
        raise ValueError('部分转让或多次转让请逐笔核实，须有单笔完整受让依据')
    buyer,seller=row.get('owner'),row.get('priorHolder')
    if not buyer or not seller or buyer==seller or seller==row.get('trustee'):
        raise ValueError('须明确且区分转让方与受让方代号')
    if row.get('originalOwner') and row['originalOwner']!=seller:
        raise ValueError('转让方与原合同持有人不符')
    if not row.get('proof') or not row.get('acquired') or not row.get('start'):
        raise ValueError('请补齐转让确认书、转让确认日及起息日')
    if not valid_date(row['acquired']):raise ValueError('转让确认日无效')
    if not valid_date(row['start']) or row['start']<row['acquired']:
        raise ValueError('受让前利息归属待核')
    for key,label,scale in [('price','对价',2),('principal','受让本金',2),('shares','受让份额',16)]:
        if not positive_decimal(row.get(key),scale):
            raise ValueError('请核实转让凭证中的'+label)
    if not split:
        candidates=[p for p in row.get('paymentCandidates',()) if p.get('eligible') is True]
        if len(candidates)!=1 or not payment_id or candidates[0].get('id')!=payment_id:
            raise ValueError('请选择唯一受让付款或逐笔核对分摊')
    return {k:row[k] for k in ('source','fullTransfer','priorHolder','acquired','price','shares')}

def payment_parts(row,fields,*,check_available=False):
    """Return validated (payment id -> amount), in yuan. Never trust client totals."""
    transfer=row.get('source')=='转让'
    payable=row.get('price' if transfer else 'principal')
    if not positive_decimal(payable):raise ValueError('付款依据金额无效')
    split='allocations' in fields
    if split:
        parts=fields['allocations']
        if (fields.get('payment') or not isinstance(parts,list)
                or not parts or len(parts)>len(row.get('paymentCandidates',()))):
            raise ValueError('请选择单笔付款或提交本次分摊明细')
    else:
        parts=[{'id':fields.get('payment'),'portion':str(payable)}]
    options={p['id']:p for p in row.get('paymentCandidates',())}
    if len(options)!=len(row.get('paymentCandidates',())):
        raise ValueError('同一流水重复列示，请核对原件位置')
    out={}
    for item in parts:
        if (not isinstance(item,dict) or set(item)!={'id','portion'} or not isinstance(item['id'],str)
                or not isinstance(item['portion'],str) or not positive_decimal(item['portion'])):
            raise ValueError('每笔分摊须为正数，精确至分')
        tx=item['id']
        if tx in out:raise ValueError('同一笔流水只能列示一次')
        p=options.get(tx)
        if not p or not p.get('allocatable' if split else 'eligible'):
            raise ValueError('付款证据存在冲突或已变化，请核对原件及付款用途')
        if not p.get('payer') or p['payer']!=fields.get('owner'):
            raise ValueError('付款人代号缺失或与客户不符，须核对付款依据')
        if transfer:
            if not p.get('file') or not valid_date(p.get('day')) or not p.get('locator'):
                raise ValueError('请补齐转让付款的原件位置和日期')
            if p.get('payer')!=row.get('owner') or not p.get('payee') or p['payee']!=row.get('priorHolder'):
                raise ValueError('付款人须为受让人，收款人须为转让人')
            if not valid_date(row.get('acquired')) or p['day']>row['acquired']:
                raise ValueError('受让付款晚于确认日，须核对')
        amount=D(item['portion'])
        if (not positive_decimal(p['value']) or amount>D(p['value'])
                or (not split and amount!=D(p['value']))):
            raise ValueError('分摊金额不能超过去账金额，单笔须全额匹配')
        if check_available and amount>D(p.get('remaining',p['value'])):
            raise ValueError('流水可用余额不足，其他合同可能已送审或入账，请刷新')
        out[tx]=amount
    if sum(out.values(),D(0))!=D(payable):raise ValueError('本合同分摊合计必须等于应付金额')
    return out

def settlement(row,owner):
    """A trustee subscription and a secondary purchase cannot share a debit."""
    return (owner,row.get('trustee'),row.get('priorHolder') if row.get('source')=='转让' else None)

def annotate_allocations(rows,latest,legacy=()):
    """Under the project claims lock on writes. Pending and approved votes reserve money.

    Returned, superseded and missing contracts release their reservations. A
    restored version cannot resurrect a stale approval above the current cap.
    """
    reserved={}
    protected=set()
    for row in rows:
        number=row['number']
        for p in row.get('paymentCandidates',()):
            p.pop('remaining',None)
            # Even without a mapped customer, an older application can have
            # consumed this receipt. Eligibility is suppressed for *all*
            # contracts sharing it, so retain the pre-suppression signal.
            if number in legacy and (p.get('eligible') or p.get('allocatable') or p.get('reserveLegacy')):
                protected.add(p['id'])
        if number in legacy:continue
        vote=status(row,latest.get(number))
        if vote['state'] not in ('通过','待律师复核'):continue
        for tx,amount in payment_parts(row,vote['fields']).items():
            reserved.setdefault(tx,{})[number]=(amount,settlement(row,vote['fields']['owner']))
    for row in rows:
        owner=row.get('owner') or row.get('ownerCandidate')
        for p in row.get('paymentCandidates',()):
            others=[v for n,v in reserved.get(p['id'],{}).items() if n!=row['number']]
            free=D(p['value'])-sum((v[0] for v in others),D(0))
            if p['id'] in protected or any(parties!=settlement(row,owner) for _,parties in others):
                free=D(0)
            p['remaining']=format(max(D(0),free),'.2f')

def proposal(row,data):
    if row.get('incomplete') or row.get('incompleteFiles'):
        raise ValueError('关键证据解析不完整，请补齐原件后重核')
    if (not row.get('trustee') or not row.get('file') or row.get('trusteeConflict')
            or '待核' in row['trustee']):
        raise ValueError('须补齐合同受托人并核对项目申报相对方')
    basis=year_basis(row)
    transfer=transfer_terms(row,data.get('payment'),split='allocations' in data)
    if row.get('conflicts') or not all(row.get(k) for k in ('proof','shares','principal','start','rate','subtotal','until')):
        raise ValueError('请先补齐本金、份额、利率、起止日期并消除冲突')
    if not transfer and (D(row['principal'])!=D(row['shares']) or D(row['principal'])<=0):
        raise ValueError('份额与本金需要另核对')
    def field(k):
        v=data.get(k)
        if not isinstance(v,str) or not v.strip() or len(v)>80:raise ValueError('请补齐复核字段')
        return v.strip()
    owner=field('owner')
    source_owner=row.get('owner') or row.get('ownerCandidate')
    if not source_owner:raise ValueError('缺少匿名代号依据，请补传客户代号对照表')
    if source_owner!=owner:raise ValueError('客户代号与原件不一致')
    parts=payment_parts(row,data,check_available=True)
    if 'allocations' in data:
        transfer['allocations']=[dict(id=k,portion=format(v,'.2f')) for k,v in sorted(parts.items())]
    raw=field('fee')
    if not re.fullmatch(r'[0-9]{1,16}(?:\.[0-9]{1,2})?',raw):raise ValueError('费用须明确至分，无费用填 0')
    if D(raw):
        award=row.get('feeAward')
        if (not award or not award.get('file') or not award.get('page')
                or not positive_decimal(award.get('value')) or D(raw)!=D(award['value'])
                or data.get('feeFile')!=award['file']):
            raise ValueError('正数费用须与已核对的费用承担依据及金额一致，预缴或开票不能直接计入')
        transfer['feeFile']=award['file']
    days=(datetime.date.fromisoformat(row['until'])-datetime.date.fromisoformat(row['start'])).days
    interest=(D(row['principal'])*D(row['rate'])*days/(basis*100)).quantize(D('.01'),rounding=ROUND_HALF_UP)
    if days<0 or interest!=D(row['interest']):raise ValueError('计息区间已变化')
    return dict(transfer,owner=owner,payment=data.get('payment') or None,fee=raw,interest=str(interest),until=row['until'],basis=basis,
                amount=str(D(row['principal'])+interest+D(raw)),principal=row['principal'],start=row['start'],rate=row['rate'])

def reviews(c,pid):
    from psycopg.rows import dict_row
    with c.cursor(row_factory=dict_row) as cur:
        return {r['number']:r for r in cur.execute("""select distinct on(number) number,rev,state,fingerprint,
          principal_login,fields,reason from desk.origin_review where project_id=%s order by number,rev desc""",(pid,))}

def check_signed_fields(row,fields):
    """Replay the signed proposal at its own cutoff, never today's UI cutoff."""
    if (not isinstance(fields,dict) or not valid_date(fields.get('until')) or
            year_basis(fields)!=year_basis(row) or
            fields.get('start')!=row.get('start') or fields.get('principal')!=row.get('principal')
            or fields.get('rate')!=row.get('rate') or
            (fields.get('source')=='转让')!=(row.get('source')=='转让')):
        raise ValueError('复核时的计息依据已变化')
    if 'versions' in fields:
        import origin_lifecycle
        if fields['versions']!=origin_lifecycle.references(row):
            raise ValueError('复核时的原件版本已变化')
    replay=dict(row,until=fields['until'],interest=fields.get('interest'),subtotal=fields.get('amount'))
    expected=proposal(replay,fields)
    for key,value in expected.items():
        if key=='basis' and 'basis' not in fields:continue  # historic ACT/365
        if value!=fields.get(key):raise ValueError('原件、分摊或利息合计与复核记录不一致')

def status(row,old):
    fp=fingerprint(row)
    state=dict(rev=0,state='待经办',fingerprint=fp)
    if old:
        state['rev']=old['rev']
        try:
            fields=old.get('fields') or {}
            check_signed_fields(row,fields)
            consistent=True
        except (ValueError,TypeError,KeyError,ArithmeticError):
            consistent=False
        if old['fingerprint']==fp and (old['state']=='退回' or (
                consistent and (row.get('owner') or row.get('ownerCandidate')) and
                old['fields'].get('owner')==(row.get('owner') or row.get('ownerCandidate')))):
            state.update(old)
        else:state['state']='证据变化，需重核'
    if state['state']=='待律师复核':
        from flask import g,has_request_context
        if has_request_context():
            who=g.get('principal_login',g.get('name'))
            state['canReview']=bool(who and (g.get('user',{}).get('level')=='lawyer' or g.get('team_work'))
                                    and state.get('principal_login') and who!=state['principal_login'])
    return state

def decide(row):
    from flask import g,abort
    body=g.body
    item=row['review']
    if not all(body.get(k)==item[k] for k in ('fingerprint','rev')):abort(409,'证据或复核版本变化，请刷新')
    action=body.get('decision')
    actor=getattr(g,'principal_login',g.name)
    reason=body.get('reason')
    if not actor or (g.get('shadow') and not g.get('principal_login')):abort(403)
    if not isinstance(reason,str) or '\x00' in reason or not 5<=len(reason.strip())<=500:abort(400,'请填写核对依据及处理意见（5 至 500 字）')
    if action=='待律师复核':
        if (g.user['level'] not in ('operator','admin') and not g.get('team_work')) or item['state'] in ('通过','待律师复核'):abort(403)
        if not row.get('until') or not row.get('interest') or (
                body.get('displayUntil'),body.get('displayInterest'))!=(row['until'],row['interest']):
            abort(409,'试算日期或利息已变化，请刷新核对')
        try:fields=proposal(row,body)
        except ValueError as e:abort(409,str(e))
    elif action in ('通过','退回'):
        if ((g.user['level']!='lawyer' and not g.get('team_work')) or item['state']!='待律师复核' or
                not item.get('principal_login') or item['principal_login']==actor):abort(403)
        fields=item['fields']
        if action=='通过':
            try:check_signed_fields(row,fields)
            except (ValueError,TypeError,KeyError,ArithmeticError):abort(409,'签核明细与当前原件不一致，请刷新重核')
    else:abort(400)
    import origin_lifecycle
    fields=dict(fields,versions=origin_lifecycle.references(row))
    g.c.execute("""insert into desk.origin_review(project_id,number,rev,fingerprint,state,actor,principal_login,reason,fields)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (g.p,row['number'],item['rev']+1,item['fingerprint'],action,g.name,actor,reason.strip(),Jsonb(fields)))
    return dict(state=action)

def stable_sequences(pid,existing,numbers):
    """Caller holds the claims lock. Keep archived numbers reserved as well."""
    from collections import Counter
    by_id=dict(existing)
    highest=max(by_id.values(),default=0)
    used=Counter(by_id.values())
    result={}
    for number in sorted(numbers):
        ident=uuid.uuid5(pid,'line:origin:'+number)
        if ident in by_id and used[by_id[ident]]==1:
            result[number]=by_id[ident]
        else:
            highest+=1
            result[number]=highest
    return result

def sync(c,pid,book):
    import origins
    origins.check_counterparty(c,pid,book['rows'])
    old=reviews(c,pid)
    existing={i for i, in c.execute("select id from zr.object where project_id=%s and source_key like 'origin:%%' and archived_at is null",(pid,))}
    active=set()
    legacy=origins.legacy_scope(c,pid,book['rows'])
    annotate_allocations(book['rows'],old,legacy)
    def put(table,key,**values):
        assert table in TABLES
        key='origin:'+str(key)
        ident=uuid.uuid5(pid,table+':'+key)
        if ident in active:return ident
        active.add(ident)
        c.execute("""insert into zr.object as ob(id,project_id,kind,source_key) values(%s,%s,%s,%s)
           on conflict(id) do update set archived_at=null,rev=ob.rev+1 where ob.archived_at is not null""",(ident,pid,table,key))
        columns=sql.SQL(',').join(map(sql.Identifier,values))
        ex=sql.SQL(',').join(sql.SQL('excluded.{}').format(sql.Identifier(k)) for k in values)
        c.execute(sql.SQL("""insert into zr.{} as t(id,project_id,{}) values(%s,%s,{})
             on conflict(id) do update set ({})=row({}) where row({}) is distinct from row({})""").format(
             sql.Identifier(table),columns,sql.SQL(',').join(sql.Placeholder() for _ in values),columns,ex,
             sql.SQL(',').join(sql.SQL('t.{}').format(sql.Identifier(k)) for k in values),ex),
             (ident,pid,*values.values()))
        return ident
    def cite(dst,file,where,why):
        key=f'{dst}:{file}:{where}:{why}'
        digest=c.execute('select sha256 from zr.version where id=%s',(file,)).fetchone()[0]
        a=put('anchor',key,file=file,kind='原件位置',locator=where,digest=digest)
        b=put('citation',key,anchor_id=a,purpose=why,status='原件关联')
        rev=c.execute('select rev from zr.object where id=%s',(dst,)).fetchone()[0]
        put('relation',key,src=b,dst=dst,kind='引证',target_rev=rev,status='登记')
    counterparties={}
    sellers={}
    signed={}
    matches={}
    for row in book['rows']:
        n=row['number']
        vote=status(row,old.get(n))
        if n in legacy or vote['state']!='通过':continue
        fields=vote['fields']
        for txid,portion in payment_parts(row,fields,check_available=True).items():
            signed[txid]=fields['owner']
            if fields.get('source')=='转让':sellers[txid]=fields['priorHolder']
            counterparties[txid]=row.get('trustee')
            matches['origin:'+n+':'+txid]=portion
    # Release superseded allocations before the amount guard checks a new match.
    # Retain the evidence history, and never reverse an imported or manual match.
    c.execute("""update zr.match_record m set status='reversed' from zr.object o
         where m.id=o.id and o.project_id=%s and o.source_key like 'origin:%%'
           and m.status in ('已确认','confirmed') and not (o.source_key=any(%s::text[]))""",(pid,list(matches)))
    # A replacement approval can reuse the same contract and payment, but
    # lower its share. Release that prior amount before increasing another lot.
    if matches:
        c.execute("""update zr.match_record m set status='reversed' from zr.object o,
             unnest(%s::text[],%s::numeric[]) expected(key,portion)
             where m.id=o.id and o.project_id=%s and o.source_key=expected.key
             and m.status in ('已确认','confirmed') and m.portion<>expected.portion""",
             (list(matches),list(matches.values()),pid))
    def trustee(name):
        if not name:raise ValueError('不得以项目默认主体代替受托人')
        return put('party','trustee:'+name,name=name,kind='受托人',status='原件列示')
    recognized=set(signed.values())|set(sellers.values())
    def holder_party(name):
        return put('party','holder:'+name,name=name,kind='持有人',
                   status='已确认' if name in recognized else '待核')
    sequences=stable_sequences(pid,c.execute("select id,seq from zr.line where project_id=%s",(pid,)),
        [r['number'] for r in book['rows'] if r['number'] not in legacy and
         status(r,old.get(r['number']))['state']=='通过'])
    for r in book['rows']:
        number=r['number']
        if number in legacy:continue
        review=status(r,old.get(number))
        ok=review['state']=='通过'
        fields=review.get('fields',{}) if ok else {}
        state='已确认' if ok else '待核'
        holder=fields.get('owner') or r.get('owner')
        party=holder_party(holder) if holder else put('party','unknown:'+number,name='持有人待核',kind='持有人',status='待核')
        label=r.get('product') or '产品待核'
        against=(trustee(r['trustee']) if r.get('trustee') else
                 put('party','unknown-trustee',name='受托人待核',kind='受托人',status='待核'))
        product_key=label+(':'+r['trustee'] if r.get('trustee') else '')
        product=put('product',product_key,name=label,trustee=against)
        series=put('tranche',product_key,plan=product,raw_label=label,currency='CNY')
        contract=put('contract',number,series=series,holder=party,number=number,file=r['file'],status=state)
        cite(contract,r['file'],'第'+str(r.get('page') or 1)+'页','合同')
        if r.get('trusteeFile'):
            cite(contract,r['trusteeFile'],'第'+str(r['trusteePage'])+'页','合同受托人依据')
        for source in r.get('ownerSources',[]):
            cite(contract,source['file'],source['locator'],'匿名代号依据' if ok else '匿名代号待核')
        transfer=r.get('source')=='转让'
        acquired=r.get('acquired') if transfer else r.get('start')
        units=r.get('shares')
        price=r.get('price') if transfer else r.get('principal')
        if transfer:
            if not valid_date(acquired):acquired=None
            if not positive_decimal(units,16):units=None
            if not positive_decimal(price):price=None
        prior=holder_party(r['priorHolder']) if transfer and r.get('priorHolder') and r['priorHolder']!=holder else None
        lot=put('lot',number,agreement=contract,kind=r.get('source') or '取得方式待核',acquired=acquired,
                units=units,price=price,prior_holder=prior,status=state)
        for q in r.get('priceSources',()):
            cite(lot,q['file'],'第'+str(q['page'])+'页','转让协议对价')
        if r.get('verifiedPrincipal'):
            cite(lot,r['file'],'第'+str(r['unitPage'])+'页','单位对应本金')
            cite(lot,r['assignedFile'],'第'+str(r['assignedPage'])+'页','受让份额')
        for q in r.get('applicationSources',()):
            cite(lot,q['file'],'第'+str(q['page'])+'页','转让申请 · 非确认依据')
        for q in r.get('unconfirmedDebits',()):
            cite(contract,q['file'],'第1页','同户同额去账 · 份额待核')
        for q in r.get('feeSources',()):
            cite(contract,q['file'],'第'+str(q['page'])+'页',q['kind']+' · 费用待核')
            cite(contract,q['bridgeFile'],'第'+str(q['bridgePage'])+'页','诉状合同依据')
        if r.get('feeAward'):
            cite(contract,r['feeAward']['file'],'第'+str(r['feeAward']['page'])+'页','费用承担依据')
        if r.get('proof'):
            cite(lot,r['proof'],'第1页',r['source'])
            if units and acquired and (not transfer or (prior and holder and r.get('fullTransfer') is True)):
                put('position',number,series=series,holder=party,lot_id=lot,scope='本笔',day=acquired,kind=r['source'],
                    change=r['shares'],closing=r['shares'],status=state)
        for p in r.get('paymentCandidates',[]):
            if transfer and (not valid_date(p.get('day')) or not positive_decimal(p.get('value'))):continue
            if not p.get('day') or D(p['value'])<=0:continue
            txid=p['id']
            portion=matches.get('origin:'+number+':'+txid)
            chosen=portion is not None
            if txid in signed:
                payer=holder_party(signed[txid])
                payee=holder_party(sellers[txid]) if txid in sellers else trustee(counterparties[txid])
            else:
                payer=put('party','payer:'+txid,name=p.get('payer') or '付款人待核',kind='付款人',status='待核')
                payee=put('party','payee:'+txid,name='收款人待核',kind='收款人',status='待核')
            tx=put('payment',txid,occurred=p['day']+' 00:00:00+08',payer=payer,payee=payee,memo='见原件 '+p['locator'],
                currency='CNY',amount=p['value'],stage='转让对价' if txid in sellers else '付款凭证',dedup=txid)
            cite(tx,p['file'],p['locator'],'付款依据')
            put('match_record',number+':'+txid,tx=tx,lot_id=lot,kind='付款',
                portion=format(portion,'.2f') if chosen else p['value'],
                status='已确认' if chosen else ('candidate' if p['eligible'] or p.get('allocatable') else 'conflict'),
                reason='经办分摊、律师复核' if chosen and fields.get('allocations') else p['reason'])
        if not ok:continue
        seq=sequences[number]
        claim=put('claim',holder+':'+str(against),owner=party,against=against,basis='经办与律师核对的原件',currency='CNY')
        sheet=put('sheet',number,claim_id=claim,file=r['file'],declared=fields['amount'],note='逐笔复核记录')
        page=r.get('page') or 1
        line=put('line',number,sheet_id=sheet,seq=seq,label=label+' '+number,series=series,row1=page,row2=page,
            origin='原件复核',principal=fields['principal'],interest=fields['interest'],amount=fields['amount'],
            fee=fields['fee'],fee_raw=fields['fee'])
        if fields.get('feeFile'):
            cite(line,fields['feeFile'],'第'+str(r['feeAward']['page'])+'页','复核费用承担依据')
        elapsed=(datetime.date.fromisoformat(fields['until'])-datetime.date.fromisoformat(fields['start'])).days
        rate=D(fields['rate'])/100
        basis=year_basis(fields)
        put('calculation',number,claim_line=line,file=r.get('rateFile') or r['file'],
            cell='第'+str(r.get('rpage') or (1 if r.get('rateFile')==r.get('proof') else page))+'页',start=fields['start'],maturity=r.get('end'),cutoff=fields['until'],
            days=elapsed,rate=rate,base=basis,formula=f'本金 × 年率 × 实际天数 ÷ {basis}',rounding='逐笔四舍五入至分',
            raw=D(fields['principal'])*rate*elapsed/basis,rounded=fields['interest'],source_seq=seq,match_state='已复核')
        put('mapping',number,claim_line=line,lot_id=lot,portion=fields['principal'],units=r['shares'],reason='经办与律师复核',status=state)
        cite(line,r['file'],'第'+str(page)+'页','申报依据')
        if transfer: cite(line,r['proof'],'第1页','受让本金及起息依据')
    retired=existing-active
    if retired:
        c.execute('update zr.object set archived_at=now(),rev=rev+1 where project_id=%s and id=any(%s)',(pid,list(retired)))


def annotate(rows,pid,items):
    from origins import REV
    records=rows('''select r.file,r.data->>'kind' kind,r.data->>'unresolvedCount' unresolved,r.data->>'formCandidate' form_candidate,
      r.data->>'incomplete' incomplete,
      exists(select from zr.anchor a join zr.citation ci on ci.anchor_id=a.id
       join zr.relation l on l.src=ci.id join zr.line d on d.id=l.dst
       where a.file=r.file and d.origin='原件复核') approved
      from desk.origin_record r where r.project_id=%s and r.rev=%s''',(pid,REV))
    records={r['file']:r for r in records}
    for item in items:
        record=records.get(item['file'])
        if not record:continue
        kind=record['kind']
        if record.get('incomplete')=='true':status='解析不完整，请补传完整原件后复核'
        elif record['approved']:status='已复核入账'
        elif record.get('form_candidate')=='true':status='已识别申报表头，导出时核查空白项'
        elif record['unresolved'] and int(record['unresolved']):
            status='客户代号对照有未识别行' if kind=='客户代号对照' else '流水列或方向待核'
        elif kind=='合同':status='合同已识别，金额待核'
        elif kind:status=kind+' · 已提取，待核对'
        else:status='未提取建档要素'
        item['ledgerStatus']=status
