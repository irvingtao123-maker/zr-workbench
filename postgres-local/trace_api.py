"""Project-bound downstream evidence and lawyer review."""
import io,datetime as dt,re,uuid
from flask import g,abort,send_file
from trace_data import data,D,digest,require_current_reports
from archive_api import identify
PARENTS={'专户入账':(), '下游划付':('专户入账','下游划付'), '底层标的':('下游划付',),
 '权属负担':('底层标的',),'处置回款':('底层标的',),'财产线索':('底层标的','下游划付','权属负担','专户入账')}
MONEY=('专户入账','下游划付','处置回款')
def install_trace(app,rows,one,guard,field,audit,content):
    def scope_access():
        guard('admin','operator','lawyer')
        # Share the archive version/link lock. Never mix a new version with its predecessor's citation.
        one("select pg_advisory_xact_lock_shared(hashtextextended(%s,0))",('claims'+str(g.p),))

    @app.get('/api/trace/scope')
    def scope():
        from trace_scope import scope_products
        scope_access()
        return dict(products=scope_products(rows,content,g.p))

    @app.get('/api/trace/scope/<uuid:key>/<uuid:file>/<int:page>')
    def scope_page(key,file,page):
        from trace_scope import scope_image
        scope_access()
        out,located=scope_image(rows,content,g.p,key,file,page)
        audit('核对投资范围原页',str(file)+'/'+str(page))
        response=send_file(out,mimetype='image/png')
        response.headers['X-Hits']='1' if located else '0'
        return response

    def get(write=False):
        if write:
            one('select pg_advisory_xact_lock(hashtextextended(%s,0))',('claims'+str(g.p),))
        try:h=data(rows)
        except ValueError:abort(409,'关联批次已变化，请重新核对')
        if not h:abort(404)
        return h
    @app.get('/api/trace')
    def view():
        if not one('select 1 from zr.mapping where project_id=%s limit 1',(g.p,)):
            return dict(scopeOnly=True,plan=dict(id=None,raw_label=''),legs=[],nodes=[],reports=[],extra=[])
        h=get()
        from trace_data import verify_sources,bank_boxes
        def read(k):
            _,f=content(k)
            with f:return f.read()
        if g.user['level']!='reader':
            try:h['verification']=verify_sources(h,read,lambda k:bank_boxes(rows,k))
            except (ValueError,IndexError,KeyError,AttributeError):abort(409,'原件与登记信息不符，暂停展示，请重新核查')
        else:
            try:require_current_reports(h)
            except ValueError:abort(409,'报告版本已变化，请重新核对')
            h['verification']=None
        h['reviews']=rows('select node,actor,state,reason,to_char(created,\'YYYY-MM-DD HH24:MI\') at from desk.trace_review order by created desc',())
        return h
    @app.get('/api/trace/report/<key>')
    def report(key):
        guard('admin','operator','lawyer')
        row=one('select report from desk.trace_source where digest=%s',(key,))
        if not row:abort(404)
        if digest(row['report'])!=key:abort(409)
        audit('查阅历史线索报告',key)
        return send_file(io.BytesIO(row['report']),as_attachment=True,download_name='历史调查.md',mimetype='application/octet-stream')
    def check(h,n,approve=False):
        lot=next((x for x in h['legs'] if x['lot']==n['lot']),None)
        if not lot:abort(404)
        kind=n['kind']
        if kind not in PARENTS:abort(400)
        active=[x for x in h['nodes'] if x['state']=='认可']
        parent=next((x for x in active if x['id']==n['parent']),None)
        if n['parent']:
            if not parent or parent['lot']!=n['lot'] or parent['kind'] not in PARENTS[kind]:abort(409,'上游关系无效或不属于本笔')
            if n['day']<parent['day']:abort(400,'日期早于上游记录')
        elif kind not in ('财产线索','专户入账'):abort(400,'请先核对上游')
        if kind=='专户入账' and n['day']<lot['paid_at'][:10]:abort(400,'入账日期早于去账')
        if kind in MONEY:
            if any(x['kind'] in MONEY and x['ref']==n['ref'] and x['id']!=n.get('id') and x['state'] in ('认可','待复核') for x in h['nodes']):abort(409,'流水编号重复')
            if kind!='处置回款':
                pool=lot['matched'] if kind=='专户入账' else parent['amount']
                used=sum(x['amount'] for x in active if x['parent']==n['parent'] and x['lot']==n['lot'] and x['kind']==kind)
                if used+n['amount']>pool:abort(409,'超出本笔可归属金额')
        if kind=='底层标的' and any(x['parent']==n['parent'] for x in active if x['kind'] in ('下游划付','底层标的')):abort(409,'该划付已有去向，需按实际凭证拆分')
        if kind=='下游划付' and any(x['parent']==n['parent'] and x['kind']=='底层标的' for x in active):abort(409,'该笔已关联终点标的')
        if approve and kind=='专户入账' and lot['matching']=='conflict' and not g.body.get('resolved') is True:abort(409,'请说明用途冲突的核实依据并确认')
        seen=set()
        cur=n
        while cur:
            if cur['id'] in seen or len(seen)>25:abort(409)
            seen.add(cur['id'])
            if one('select id from version where prior=%s',(cur['file'],)):abort(409,'凭证已有新版，请核对')
            _,f=content(cur['file']);f.close()
            cur=next((r for r in active if r['id']==cur['parent']),None)
    @app.post('/api/trace')
    def submit():
        guard('admin','operator')
        h=get(True)
        kind=field('kind')
        try:day=dt.date.fromisoformat(field('day')).isoformat()
        except ValueError:abort(400)
        if day>dt.date.today().isoformat():abort(400)
        lead=field('lead',80,True) or None
        source=None
        if lead:
            source=next((s['digest'] for s in h['leads'] if any(x['key']==lead for x in s['entries'])),None)
            if not source or kind!='财产线索':abort(400)
        amount=None
        if kind in MONEY:
            raw=field('amount',24)
            if not re.fullmatch(r'[0-9]{1,20}(?:\.[0-9]{1,2})?',raw) or D(raw)<=0:abort(400,'人民币金额须大于零，最多两位小数')
            amount=D(raw)
        n=dict(id=uuid.uuid4(),project_id=g.p,plan=h['plan']['plan'],lot=identify(field('lot')),
            parent=identify(g.body['parent']) if g.body.get('parent') else None,kind=kind,day=day,
            ref=field('ref',100).strip().upper(),file=identify(field('file')),locator=field('locator',160),
            reason=field('reason',1600),author=g.name,lead=lead,source_digest=source,amount=amount,label=field('label',160))
        check(h,n)
        g.c.execute("""insert into desk.trace_node(id,project_id,plan,lot,parent,kind,day,ref,file,locator,reason,author,lead,source_digest,amount,label)
        values(%(id)s,%(project_id)s,%(plan)s,%(lot)s,%(parent)s,%(kind)s,%(day)s,%(ref)s,%(file)s,%(locator)s,%(reason)s,%(author)s,%(lead)s,%(source_digest)s,%(amount)s,%(label)s)""",n)
        audit('穿透登记 '+kind,str(n['id']))
        return dict(id=n['id'])
    @app.post('/api/trace/<uuid:k>')
    def review(k):
        guard('lawyer')
        h=get(True)
        n=next((r for r in h['nodes'] if r['id']==k),None)
        if not n:abort(404)
        if n['author']==g.name:abort(403)
        state=field('state')
        if state=='撤销':
            if n['state']!='认可' or any(x['parent']==k and x['state'] in ('认可','待复核') for x in h['nodes']):abort(409,'先处理下游记录')
        elif state in ('认可','退回') and n['state']=='待复核':
            if state=='认可':check(h,n,True)
        else:abort(409)
        reason=field('reason',1600)
        if state=='认可' and g.body.get('resolved') is True:reason='已核用途冲突 · '+reason
        g.c.execute('insert into desk.trace_review(project_id,node,rev,actor,state,reason) values(%s,%s,%s,%s,%s,%s)',(g.p,k,2 if state=='撤销' else 1,g.name,state,reason))
        audit('穿透复核 '+state,str(k))
        return dict(ok=True)
