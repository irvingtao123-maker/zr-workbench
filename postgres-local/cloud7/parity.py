import runner,origins,hashlib,json
from decimal import Decimal
with runner.connect(runner.main) as c:
 rows=c.execute("""select distinct on(v.sha256) v.sha256,r.data from desk.origin_record r join zr.version v on r.file=v.id
   where r.data ? 'kind' and v.id not in(select desk.inactive_sources())
   and not exists(select from zr.version n where n.prior=v.id)
   and r.rev=%s order by v.sha256,v.id""",(origins.REV,))
 book=origins.ledger([dict(x,file=h) for h,x in rows])
 def digest(r):
    keys='number product principal shares start rate payment proof paymentDay days interest subtotal'.split()
    return hashlib.sha256(json.dumps([r.get(k) for k in keys],default=str).encode()).hexdigest()
 print('book',len(book['rows']),book['total'],sum(bool(r.get('payment')) for r in book['rows']))
 print('signature',hashlib.sha256(''.join(sorted(map(digest,book['rows']))).encode()).hexdigest())
