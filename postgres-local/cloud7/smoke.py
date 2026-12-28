"""Read-only deployment and API consistency checks, with no fixture totals in code.

The no-network release and activate hooks call cloud_smoke.py without arguments.
This verifies all registered databases in read-only transactions. It does not log
in, impersonate an operator, dispatch workers, or exercise the HTTP boundary.

For a separately authorized browser acceptance run, pass --snapshot and pipe one
JSON object per run via stdin: {"responses":{path:body,...}, "expected":{...}}.
Keys omit /api/ and use PATHS below. Capture revision_before before all other
responses and revision last, with the same project and scope throughout.
The optional expected metrics must come from an independent acceptance fixture.
Do not persist request headers, credentials or response bodies in the repository.
"""
import json
import sys
from decimal import Decimal, ROUND_HALF_UP
from datetime import date

PATHS = ('home', 'list/files', 'list/tasks', 'list/claims', 'origins', 'checks',
         'trace', 'revision_before', 'revision', 'incoming')


class Inconsistent(ValueError):
    """Stable diagnostic constants only."""


def require(condition, code):
    if not condition:
        raise Inconsistent(code)


def money(value):
    x = Decimal(str(value))
    require(x.is_finite(), 'nonfinite_amount')
    return x


def total(lines, key):
    return sum((money(x[key]) for x in lines if x.get(key) is not None), Decimal(0))


def validate(snapshot, expected=None):
    home = snapshot['home']
    stats = home['stats']
    files = snapshot['list/files']['items']
    documents = {f['doc'] for f in files}
    require(len(documents) == len(files) == stats['docs'], 'document_count')
    task_data = snapshot['list/tasks']
    tasks = task_data['items']
    require(len({str(t['id']) for t in tasks}) == len(tasks), 'duplicate_task')
    pending = [t for t in tasks if t['status'] != '已完成']
    require(len(pending) == stats['pending'], 'pending_count')
    require(home['project'] == task_data['project'], 'project_progress')
    milestones = [(m['id'], sorted((str(t['id']),t['status']) for t in m['tasks'])) for m in home['milestones']]
    require(milestones and len({k for k,_ in milestones}) == len(milestones), 'milestone_count')
    require(milestones == [(m['id'], sorted((str(t['id']),t['status']) for t in m['tasks']))
                           for m in task_data['milestones']], 'milestone_links')
    rows = snapshot['list/claims']['items']
    require(len(rows) == stats['lines'], 'claim_count')
    require((stats['total'] is not None or not rows) and
            total(rows, 'amount') == money(stats['total'] or 0), 'claim_amount')
    legacy = [r for r in rows if r['origin'] != '原件复核']
    checks = snapshot['checks']
    require(len(legacy) == len(checks['lines']), 'check_count')
    if legacy:
        def row_signature(line):
            return (line['seq'], line['label'], money(line['principal']), money(line['interest']),
                    money(line['amount']), None if line['fee'] is None else money(line['fee']))
        require(sorted(map(row_signature,legacy),key=str)==sorted(map(row_signature,checks['lines']),key=str),
                'check_rows')
        for key in ('principal','amount','interest','fee'):
            require(total(legacy,key) == total(checks['lines'],key) == money(checks['totals'][key]),
                    'check_' + key)
        require(money(checks['totals']['gap']) ==
                money(checks['totals']['declared']) - total(legacy,'amount'), 'check_gap')
    book = snapshot['origins']
    drafts = book['rows']
    require(len({r['number'] for r in drafts}) == len(drafts) == home['drafts']['n'], 'draft_count')
    require(total(drafts,'principal') == money(book['total']) ==
            money(home['drafts']['principal'] or 0), 'draft_principal')
    payments = {}
    approvals = []
    for row in drafts:
        if row.get('interest') is not None:
            days = (date.fromisoformat(row['until']) - date.fromisoformat(row['start'])).days
            require(days >= 0 and days == row['days'], 'interest_days')
            base = row.get('basis') if row.get('basis') is not None else 365
            require(base in (360,365,366) and not row.get('basisConflict'),'invalid_basis')
            earned = (money(row['principal'])*money(row['rate'])*days/(100*base)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
            require(earned == money(row['interest']) and
                    money(row['subtotal']) == money(row['principal']) + earned, 'interest_and_subtotal')
        review = row['review']
        if review['state'] == '通过':
            fields = review['fields']
            transfer = fields.get('source')=='转让'
            require(transfer==(row.get('source')=='转让') and
                    fields.get('basis',365)==(row.get('basis') or 365),'signed_terms')
            due = money(fields['price'] if transfer else fields['principal'])
            split = 'allocations' in fields
            parts = fields.get('allocations', [dict(id=fields.get('payment'),portion=due)])
            require(parts and (not split or not fields.get('payment')) and
                    len({a['id'] for a in parts}) == len(parts) and total(parts,'portion')==due,'allocation_sum')
            for item in parts:
                tx,portion = item['id'],money(item['portion'])
                matches = [p for p in row['paymentCandidates'] if p['id']==tx]
                require(len(matches)==1 and matches[0].get('allocatable' if split else 'eligible'),
                        'payment_association')
                p = matches[0]
                cap = money(p['value'])
                require(portion>0 and portion==portion.quantize(Decimal('.01')) and (split or portion==cap)
                        and p.get('payer')==fields.get('owner') and
                        (not transfer or p.get('payee')==fields['priorHolder']), 'payment_association')
                owner = fields.get('owner'),row.get('trustee'),fields['priorHolder'] if transfer else None
                used,last,last_owner = payments.get(tx,(Decimal(0),cap,owner))
                require(last==cap and last_owner==owner and used+portion<=cap,'shared_payment')
                payments[tx] = used+portion,cap,owner
            require(money(fields['amount']) == money(fields['principal']) +
                    money(fields['interest']) + money(fields['fee']), 'approved_line_sum')
            approvals.append(fields)
    require(len(approvals)==book['confirmed'] and
            total(approvals,'amount')==money(book['confirmedTotal']), 'approved_total')
    def submitted(line):
        return tuple(money(line[key]) for key in ('principal','interest','fee','amount'))
    posted=[r for r in rows if r['origin']=='原件复核']
    require(sorted(map(submitted,posted))==sorted(map(submitted,approvals)), 'approved_posting')
    trace = snapshot['trace']
    legs = trace['legs']
    if trace.get('scopeOnly'):
        require(not legs and not trace['nodes'], 'scope_only')
    else:
        require(bool(legs) and [r['seq'] for r in legs] == trace['plan']['sequences'], 'trace_sequences')
        for key in ('amount','principal','interest','paid','change'):
            require(total(legs,key) == money(trace['totals'][key]), 'trace_' + key)
        require(total(legs,'amount')==total(legs,'principal')+total(legs,'interest')+
                money(trace['totals']['fee']), 'trace_sum')
    require(int(snapshot['revision']['rev'])>=0, 'revision')
    require(snapshot['revision_before']['rev']==snapshot['revision']['rev'], 'changed_revision')
    require(isinstance(snapshot['incoming']['items'], list), 'incoming')
    metrics = dict(docs=len(documents), lines=len(rows), pending=len(pending), milestones=len(milestones),
                   drafts=len(drafts), confirmed=len(approvals), trace=len(legs),
                   principal=total(drafts,'principal'), amount=total(rows,'amount'))
    for key,value in (expected or {}).items():
        require(key in metrics and money(value)==metrics[key], 'unexpected_metric')
    return metrics


def verify_database(connection):
    """Read the current projection as the existing builder, never via a login token."""
    from origins import REV
    connection.execute('set transaction isolation level repeatable read read only')
    projects = connection.execute('select id from zr.project').fetchall()
    require(len(projects)==1, 'invalid_project_scope')
    pid = projects[0][0]
    operator = connection.execute("""select count(*) from desk.account
        where project_id=%s and enabled and level='operator'""",(pid,)).fetchone()[0]
    require(operator > 0, 'no_operator')
    revision = connection.execute("select count(*) from desk.refresh_event").fetchall()
    require(len(revision)==1 and revision[0][0]>=0, 'revision')
    docs, versions, active = connection.execute("""
        select (select count(*) from zr.document where project_id=%s),
               count(*),count(distinct v.doc)
        from zr.version v where v.project_id=%s and not exists
         (select from zr.version newer where newer.prior=v.id)""",(pid,pid)).fetchone()
    require(docs==versions==active, 'document_count')
    # Use the accepted sources only; a recycled file must not keep a draft alive.
    drafts, invalid = connection.execute("""
        select count(*),count(*) filter(where v.id is null or r.file is null
            or r.data->>'kind' is distinct from '合同'
            or r.rev is distinct from %s
            or r.data->>'number' is distinct from d.contract_number
            or d.facts->>'number' is distinct from d.contract_number
            or d.facts->>'file' is distinct from d.evidence::text
            or d.principal is distinct from (d.facts->>'principal')::numeric
            or d.interest is distinct from (d.facts->>'interest')::numeric
            or (d.interest is not null and (d.principal is null or d.interest is distinct from
                round(d.principal*(d.facts->>'rate')::numeric*(d.facts->>'days')::integer/
                  (100*nullif(coalesce((d.facts->>'basis')::numeric,365),0)),2)
                or coalesce((d.facts->>'basis')::numeric,365) not in (360,365,366)
                or coalesce((d.facts->>'basisConflict')::boolean,false)
                or d.principal+d.interest is distinct from (d.facts->>'subtotal')::numeric))
            or v.id in (select desk.inactive_sources())
            or exists(select from zr.version newer where newer.prior=d.evidence))
        from desk.origin_claim_draft d
        left join zr.version v on (v.id,v.project_id)=(d.evidence,d.project_id)
        left join desk.origin_record r on (r.file,r.project_id)=(d.evidence,d.project_id)
        where d.project_id=%s""",(REV,pid)).fetchone()
    require(invalid==0, 'draft_sources_or_amounts')
    contracts = connection.execute("""
        select count(distinct r.data->>'number') from desk.origin_record r
        join zr.version v on (v.id,v.project_id)=(r.file,r.project_id)
        where r.project_id=%s and r.rev=%s and r.data->>'kind'='合同'
          and not exists(select from zr.version n where n.prior=v.id)
          and v.id not in (select desk.inactive_sources())
        """,(pid,REV)).fetchone()[0]
    require(drafts==contracts, 'missing_draft')
    approved, invalid = connection.execute("""
        select count(*),count(*) filter(where s.id is null or l.fee is null or
             l.amount is distinct from l.principal+l.interest+l.fee or
             s.declared is distinct from l.amount or d.evidence is null or
             d.principal is distinct from l.principal or a.state is distinct from '通过'
             or (a.fields->>'amount')::numeric is distinct from l.amount)
        from zr.line l join zr.object ob on ob.id=l.id and ob.archived_at is null
        left join zr.sheet s on (s.id,s.project_id)=(l.sheet_id,l.project_id)
        left join desk.origin_claim_draft d on (d.evidence,d.project_id)=(s.file,l.project_id)
        left join lateral (select state,fields from desk.origin_review
            where project_id=l.project_id and number=d.contract_number order by rev desc limit 1) a on true
        where l.project_id=%s and l.origin='原件复核'""",(pid,)).fetchone()
    require(invalid==0 and approved<=drafts, 'approved_amounts')
    return dict(docs=docs,drafts=drafts,confirmed=approved)


def main():
    if sys.argv[1:] == ['--snapshot']:
        data = json.load(sys.stdin,parse_float=Decimal)
        responses = data['responses']
        require(all(path in responses for path in PATHS), 'incomplete_snapshot')
        validate(responses, data.get('expected'))
        print('browser snapshot checks passed')
        return
    require(not sys.argv[1:], 'invalid_arguments')
    import runner
    names=runner.projects()
    require(bool(names) and len(set(names))==len(names), 'project_registry')
    for name in names:
        if name!=runner.main:
            runner.local_project.check(name)
        with runner.connect(name) as conn:
            verify_database(conn)
    print('read-only database checks passed', len(names))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        # Never emit private response fields, names or SQL arguments on failure.
        code = str(exc) if isinstance(exc, Inconsistent) else type(exc).__name__
        raise SystemExit('smoke failed: '+code) from None
