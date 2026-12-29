"""Project-bound downstream evidence and lawyer review."""
import io,datetime as dt,re,uuid
from flask import g,abort,send_file,request
from trace_data import data,D,digest,require_current_reports,project_trace_nodes
from archive_api import identify
PARENTS={'专户入账':(), '下游划付':('专户入账','下游划付'), '底层标的':('下游划付',),
 '权属负担':('底层标的',),'处置回款':('底层标的',),'财产线索':('底层标的','下游划付','权属负担','专户入账')}
MONEY=('专户入账','下游划付','处置回款')

def check_paid_by_day(lot,active,n):
    # Check every payment/receipt prefix: a late wire cannot back an early receipt,
    # even when the reviewer enters the earlier receipt last.
    payments=lot.get('payments')
    if not payments:return
    receipts=[x for x in active if x['lot']==n['lot'] and x['kind']=='专户入账' and x['id']!=n['id']]+[n]
    balance=D(0)
    events=[(p['paid_at'][:10],0,p['matched']) for p in payments]
    events.extend((r['day'],1,-r['amount']) for r in receipts)
    for day,kind,delta in sorted(events):
        balance+=delta
        if balance<0:abort(409,'该日累计专户入账超过已付款的本合同分摊金额')

def install_trace(app,rows,one,guard,field,audit,content):
    def scope_access():
        guard('admin','operator','lawyer')
        # Share the archive version/link lock. Never mix a new version with its predecessor's citation.
        one("select pg_advisory_xact_lock_shared(hashtextextended(%s,0))",('claims'+str(g.p),))

    def load_original(**pick):
        from trace_data import original_chain
        try:return original_chain(rows,g.p,**pick)
        except ValueError:abort(409,'本笔复核或付款依据已变更，请刷新后核查')

    @app.get('/api/trace/original/<uuid:file>')
    def original_trace(file):
        scope_access()
        result=load_original(file=file)
        if not result:abort(409,'本笔尚未完成复核入账，请稍后重试')
        result['reviews']=rows("""select node,actor,state,reason,to_char(created,'YYYY-MM-DD HH24:MI') at
          from desk.trace_review where project_id=%s and node=any(%s::uuid[]) order by created desc""",
          (g.p,[n['id'] for n in result['nodes']]))
        return result

    @app.get('/api/trace/scope')
    def scope():
        from trace_scope import scope_products
        scope_access()
        from trace_data import trace_index
        pick=request.args.get('pick')
        if pick is not None:
            if len(request.args.getlist('pick'))!=1:abort(400)
            if pick=='primary':
                # Same ordered, RLS-scoped series used by the ordinary trace
                # overview. No payment facts are emitted by this route.
                from trace_data import mapped_series
                choices=mapped_series(rows)
                pick=str(choices[0]['id']) if choices else 'first'
            elif pick not in ('all','first'):pick=str(identify(pick))
        supported={l['seq'] for l in trace_index(rows).values()}
        products=scope_products(rows,content,g.p,pick=pick)
        for p in products:
            p['mapped']=bool(p['seqs']) and set(p['seqs']).issubset(supported)
        return dict(products=products)

    @app.get('/api/trace/scope/<uuid:key>/<uuid:file>/<int:page>')
    def scope_page(key,file,page):
        from trace_scope import scope_image
        scope_access()
        out,located=scope_image(rows,content,g.p,key,file,page)
        audit('核对投资范围原页',str(file)+'/'+str(page))
        response=send_file(out,mimetype='image/png')
        response.headers['X-Hits']='1' if located else '0'
        return response

    def write_lock():
        one('select pg_advisory_xact_lock(hashtextextended(%s,0))',('claims'+str(g.p),))

    def get(series=None,lot=None):
        if lot is not None:
            current=load_original(lot=lot)
            if current:return current
        if series is None:
            series=identify(request.args['series']) if request.args.get('series') else None
        try:h=data(rows,series)
        except ValueError:abort(409,'关联批次已变化，请重新核对')
        if not h:abort(404)
        return h
    @app.get('/api/trace')
    def view():
        if request.args.get('view')=='review':
            # One SELECT, one MVCC snapshot, no file reads. Keep the same
            # project and role guards but don't wait for a background rebuild.
            # The detail route holds a shared lock across its multiple reads.
            # All writes below lock and re-evaluate the full chain.
            guard('admin','operator','lawyer')
            inbox=[]
            for n in project_trace_nodes(rows,g.p):
                if n['archived'] and g.user['level']!='lawyer' and not g.get('team_work'):continue
                item={k:n[k] for k in ('id','lot','parent','plan','day','label','state','author',
                                        'newer','stale','selection')}
                if n['stale'] and (g.user['level']=='lawyer' or g.get('team_work')):
                    # Review the registration itself without exposing a retired
                    # file, a download URL or the contents of an archived lot.
                    item['closeout']={k:n[k] for k in ('kind','ref','day','amount','archived',
                                                      'hasChildren','actor','opinion')}
                    item['closeout']['canAct']=(n['author']!=g.name and not n['hasChildren']
                                                and n['state'] in ('认可','待复核'))
                inbox.append(item)
            return dict(nodes=inbox)
        if g.user['level']!='reader':scope_access()
        series=identify(request.args['series']) if request.args.get('series') else None
        if request.args.get('seq'):
            seq=request.args['seq']
            if not re.fullmatch('[0-9]{1,9}',seq):abort(400)
            found=rows('select series from zr.line where project_id=%s and seq=%s',(g.p,int(seq)))
            if len(found)!=1:abort(409,'该序号对应申报笔次不唯一')
            series=found[0]['series']
        from trace_data import mapped_series
        if not mapped_series(rows):
            if series:abort(404)
            return dict(scopeOnly=True,plan=dict(id=None,raw_label=''),legs=[],nodes=[],reports=[],extra=[])
        h=get(series=series)
        from trace_data import verify_sources,bank_boxes
        def read(k):
            _,f=content(k)
            with f:return f.read()
        if g.user['level']!='reader':
            try:h['verification']=verify_sources(h,read,lambda k:bank_boxes(rows,k))
            except (ValueError,IndexError,KeyError,AttributeError,TypeError) as exc:
                # Only predeclared user messages can leave the server, never
                # parser exceptions, account numbers or the source document.
                reason=str(exc)
                known={'合同编号不符','投资范围依据不完整','投资范围定位缺失或不唯一',
                    '合同账户定位缺失或不唯一','信托财产专户定位缺失或不唯一',
                    '信托财产专户账号不完整或有多项','同页存在多项账号，请核对信托财产专户',
                    '未能核实信托财产专户用途','说明书明细不一致','合同版本需核对','回单或申报版本异常',
                    '批次金额不平','份额不连续','份额确认书需核对','份额确认编号或日期不符',
                    '份额确认数字不符','份额确认定位缺失或不唯一','管理报告产品定位缺失或不唯一',
                    '组合合计定位缺失或不唯一','组合明细不符','报告时点不符','专户或报告数量异常',
                    '报告版本需核对','报告金额比例不平','报告组合合计不符','组合明细重复'}
                if reason=='account unavailable':reason='收款账号或开户行待核实'
                elif reason not in known:reason='原件与登记信息不符'
                # A stale transfer proof cannot invalidate independently read contract pages.
                # Never return partially verified legs, totals or reports, even on the overview.
                if request.args.get('view')=='overview' and not series:
                    return dict(scopeOnly=True,plan=dict(id=None,raw_label=''),legs=[],nodes=[],
                                reports=[],extra=[],leads=h.get('leads',[]),
                                pendingSeries=str(h['plan']['id']),paymentWarning=reason)
                abort(409,reason+'，暂停展示，请重新核查')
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
        active=[x for x in h['nodes'] if x['state']=='认可' and not x['stale']]
        parent=next((x for x in active if x['id']==n['parent']),None)
        if n['parent']:
            if not parent or parent['lot']!=n['lot'] or parent['kind'] not in PARENTS[kind]:abort(409,'上游关系无效或不属于本笔')
            if n['day']<parent['day']:abort(400,'日期早于上游记录')
        elif kind not in ('财产线索','专户入账'):abort(400,'请先核对上游')
        if kind=='专户入账' and n['day']<lot['paid_at'][:10]:abort(400,'入账日期早于去账')
        if kind=='专户入账':check_paid_by_day(lot,active,n)
        if kind in MONEY:
            from trace_data import ensure_new_transfer
            ensure_new_transfer(rows,g.p,n,'trace')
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
        write_lock()
        pick=one('select c.series,l.id as lot from zr.lot l join zr.contract c on c.id=l.agreement where l.id=%s and l.project_id=%s',
                 (identify(field('lot')),g.p))
        if not pick:abort(404)
        h=get(pick['series'],pick['lot'])
        if h.get('original') and g.body.get('revision')!=h['revision']:abort(409,'本笔复核已更新，请刷新')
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
        write_lock()
        n=next((r for r in project_trace_nodes(rows,g.p) if r['id']==k),None)
        if not n:abort(404)
        if n['author']==g.name:abort(403)
        state=field('state')
        if g.body.get('staleOnly') and (not n['stale'] or state=='认可'):
            abort(409,'记录已变化，请刷新复核中心')
        if state in ('撤销','退回'):
            if n['state']!=('认可' if state=='撤销' else '待复核'):abort(409)
            if n['hasChildren']:abort(409,'先处理下游记录')
        elif state=='认可' and n['state']=='待复核':
            if n['stale']:abort(409,'证据或复核版本已变化，请重新登记')
            pick=one('''select c.series from zr.lot l join zr.contract c on c.id=l.agreement
                        where l.id=%s and l.project_id=%s''',(n['lot'],g.p))
            if not pick:abort(409)
            h=get(pick['series'],n['lot'])
            current=next((r for r in h['nodes'] if r['id']==k),None)
            if not current or current['stale']:abort(409,'请核对当前批次与原件')
            check(h,current,True)
        else:abort(409)
        reason=field('reason',1600)
        if state=='认可' and g.body.get('resolved') is True:reason='已核用途冲突 · '+reason
        g.c.execute('insert into desk.trace_review(project_id,node,rev,actor,state,reason) values(%s,%s,%s,%s,%s,%s)',(g.p,k,2 if state=='撤销' else 1,g.name,state,reason))
        audit('穿透复核 '+state,str(k))
        return dict(ok=True)
