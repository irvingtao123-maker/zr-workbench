"""Project-scoped procedural register. Source records stay immutable; corrections are new events."""
from datetime import date
from decimal import Decimal as D
import re,json,uuid
from flask import g,abort,request,send_file
import io
from psycopg.types.json import Jsonb
from govern import build,digest,target_revision
from archive_api import identify
KINDS={
 '委托授权':[], '沟通':[], '实际递交':['委托授权','补正通知'], '收件回执':['实际递交','委托授权'],
 '审查反馈':['收件回执'],'补正通知':['审查反馈','收件回执'],'补件办理':['补正通知'],
 '确认总额':['审查反馈','收件回执'],'确认明细':['确认总额'],
 '会议通知':[],'改期通知':['会议通知','改期通知'],'会议结果':['会议通知','改期通知'],
 '分配方案':['确认总额'],'到账核销':['分配方案'],'冲正':['到账核销'],
 '调查记录':[],'权属登记':['调查记录'],'权利负担':['权属登记'],'评估':['权属登记'],
 '处置成交':['权属登记','评估'],'处置回款':['处置成交'],
 '律师意见':['审查反馈','会议结果','调查记录','权属登记','补正通知','确认总额'],
 '通报定稿':['委托授权'],'送达登记':['通报定稿'],'内部移交':['委托授权']}
ASSET_KINDS={'调查记录','权属登记','权利负担','评估','处置成交','处置回款'}
ASSET_PURPOSES=['财产披露清单','权属与权利负担','处置方案','挂牌或拍卖公告','成交文件','处置款收款凭证','评估报告','可比交易资料']
OTHER_PURPOSES=['事实依据','程序文书','沟通记录','审查材料']
MONEY={'实际递交','确认总额','确认明细','分配方案','到账核销','冲正','评估','处置成交','处置回款'}
LIMIT={'确认明细','到账核销','冲正','处置回款'}
def register(rows):
    actions=rows("""select a.*,a.day::text day_text,a.due::text due_text,d.title source,v.sha256,
       exists(select from zr.version n where n.prior=a.file) newer
       from desk.case_action a join zr.version v on a.file=v.id join zr.document d on d.id=v.doc order by a.created,a.id""")
    hist=rows("""select subject,rev,decision,actor,reason,to_char(created,'YYYY-MM-DD HH24:MI') at from desk.case_step order by rev desc""")
    steps={}
    for z in hist:steps.setdefault(z['subject'],[]).append(z)
    by={}
    for a in actions:
        a['day']=a.pop('day_text');a['due']=a.pop('due_text')
        a['unconfirmed_day']=a['kind']=='收件回执' and by.get(a['parent'],{}).get('kind')=='委托授权'
        a['history']=steps.get(a['id'],[])
        a['rev']=len(a['history'])
        a['state']=a['history'][0]['decision'] if a['rev'] else '待律师复核'
        if a['state'] not in ('撤回','退回') and (a['newer'] or (a['parent'] and by.get(a['parent'],{}).get('state') not in ('通过','已签收','接收'))):a['state']='需重核'
        by[a['id']]=a
    return by

def totals(by):
    active=[r for r in by.values() if r['state']=='通过']
    def amount(k):
        vals=[x['amount'] for x in active if x['kind']==k]
        return sum(vals) if vals else None
    paid=amount('到账核销')
    return {'确认总额':amount('确认总额'),'分配方案':amount('分配方案'),'实收净额':paid-(amount('冲正') or 0) if paid is not None else None,'处置回款':amount('处置回款')}

def validate(a,by):
    k=a['kind'];p=by.get(a['parent'])
    if KINDS[k]:
        if not p or p['kind'] not in KINDS[k] or p['state']!='通过':abort(409,'请先复核前序事项')
        if a['day']<p['day']:abort(400,'日期早于前序事项')
    elif a['parent']:abort(400)
    active=[x for x in by.values() if x['id']!=a.get('id') and x['state'] in ('通过','待律师复核','接收','已签收')]
    siblings=[x for x in active if x['parent']==a['parent'] and x['kind']==k]
    if k=='会议通知' and any(x['day']==a['day'] and x['due']==a['due'] and x['file']==a['file'] and x['locator']==a['locator'] for x in siblings):
        abort(409,'此会议依据与日期已经派工')
    if k=='确认总额' and any(x['kind']==k for x in active):abort(409,'本请求已有有效确认总额，更新前先撤回旧版')
    if k=='确认明细' and any(x['seq']==a['seq'] for x in siblings):abort(409,'该行已有确认明细')
    if k in ('会议结果','改期通知') and any(x['parent']==a['parent'] and x['kind'] in ('会议结果','改期通知') for x in active):abort(409,'请核对最新通知')
    if k in ('到账核销','处置回款') and any(x['kind'] in ('到账核销','处置回款') and x['ref']==a['ref'] for x in active):abort(409,'交易编号已登记')
    if k in LIMIT or k=='分配方案':
        used=sum(x['amount'] for x in siblings)
        if k=='到账核销':
            used-=sum(x['amount'] for x in active if x['kind']=='冲正' and x['state']=='通过' and x['parent'] in {r['id'] for r in siblings})
        if used+a['amount']>p['amount']:abort(409,'超过前序可用金额，请核查分批与冲正记录')

def install(app,one,rows,guard,field,audit,content):
    def lock():
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
    def verify(k):
        if one('select id from zr.version where prior=%s',(k,)):abort(409,'依据已换版')
        _,f=content(k);f.close()
    def target(kind,subject):
        if kind=='金额':
            return target_revision(rows,subject)
        if kind!='程序':abort(400)
        a=register(rows).get(identify(subject))
        if not a:abort(404)
        return a['rev'],digest([a['id'],a['sha256'],a['rev'],a['state']])
    @app.get('/api/follow/<kind>/<subject>')
    def follow_detail(kind,subject):
        guard('admin','operator','lawyer')
        rev,stamp=target(kind,subject)
        return dict(rev=rev,stamp=stamp,people=rows("select login from desk.account where project_id=%s and enabled and level in ('operator','admin')",(g.p,)),
            items=rows("""select t.id,t.title,t.status,coalesce(p.assignee,f.assignee) assignee,
             f.deadline::text,coalesce(p.reason,f.reason) reason,f.stamp=%s fresh,
             f.assignee original_assignee,f.reason original_reason
             from desk.follow_link f join zr.task t on t.id=f.task
             left join lateral (select assignee,reason from desk.task_plan tp
                where tp.project_id=f.project_id and tp.task=f.task order by tp.rev desc limit 1) p on true
             where f.kind=%s and f.subject=%s order by f.created desc""",(stamp,kind,subject)))
    @app.post('/api/follow/<kind>/<subject>')
    def follow(kind,subject):
        guard('admin','operator');lock()
        rev,stamp=target(kind,subject)
        if g.body.get('stamp')!=stamp or g.body.get('rev')!=rev:abort(409)
        person=field('assignee',32)
        if not one("select login from desk.account where project_id=%s and enabled and login=%s and level in ('operator','admin') for share",(g.p,person)):abort(403)
        if one("""select task from desk.follow_link f join task t on t.id=f.task
          where f.kind=%s and f.subject=%s and f.stamp=%s and t.status<>'已完成'""",(kind,subject,stamp)):abort(409,'当前版本已有补证任务，请核对已有分工')
        try:due=date.fromisoformat(field('due')) if g.body.get('due') else None
        except ValueError:abort(400)
        k=uuid.uuid4()
        g.c.execute("insert into object(id,project_id,kind) values(%s,%s,'task')",(k,g.p))
        g.c.execute("""insert into task(id,project_id,title,owner,step,status)
          select %s,id,%s,lead,'补证','待办理' from project where id=%s""",(k,field('title',180),g.p))
        g.c.execute("""insert into desk.follow_link(project_id,task,subject,rev,stamp,kind,assignee,deadline,reason,author)
          values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,k,subject,rev,stamp,kind,person,due,field('reason',500),g.name))
        audit('登记补证任务',str(k))
        return dict(id=k)
    @app.get('/api/tasks/<uuid:k>/history')
    def task_history(k):
        guard('admin','operator','lawyer')
        return dict(plans=rows("""select p.rev,p.assignee,p.deadline::text due,p.reason,p.actor,p.file,l.seq,d.title document,v.edition,
            to_char(p.created,'YYYY-MM-DD HH24:MI') at from desk.task_plan p left join zr.line l on l.id=p.claim_line
            left join zr.version v on v.id=p.file left join zr.document d on d.id=v.doc where p.task=%s
            union all
            select 1,f.assignee,f.deadline::text,f.reason,f.author,null,null,null,null,
            to_char(f.created,'YYYY-MM-DD HH24:MI') from desk.follow_link f where f.task=%s
            order by rev desc""",(k,k)),
            items=rows("""select rev,status,outcome,minutes,actor,to_char(created,'YYYY-MM-DD HH24:MI') at
            from desk.follow_log where task=%s order by rev desc""",(k,)))

    def materials(subject=None):
        return rows("""select m.subject,m.rev,m.file,m.purpose,m.locator,m.actor,m.removed,m.reason,
            to_char(m.created at time zone 'Asia/Shanghai','YYYY-MM-DD HH24:MI') at,d.title,v.edition,
            exists(select from zr.version n where n.project_id=m.project_id and n.prior=m.file) newer
            from desk.case_material m join zr.version v on v.project_id=m.project_id and v.id=m.file
            join zr.document d on d.project_id=v.project_id and d.id=v.doc
            where m.project_id=%s""" + (" and m.subject=%s" if subject else "")+" order by m.rev",
            (g.p,subject) if subject else (g.p,))

    @app.post('/api/procedure/<uuid:k>/materials')
    def link_material(k):
        guard('admin','operator')
        lock()
        record=register(rows).get(k)
        if not record:abort(404)
        history=materials(k)
        for key,value in [('rev',len(history)),('subjectRev',record['rev'])]:
            if type(g.body.get(key)) is not int or g.body[key]!=value:abort(409,'事项或材料已变化，请刷新后核对')
        hidden={m['removed'] for m in history if m['removed']}
        active=[m for m in history if not m['removed'] and m['rev'] not in hidden]
        remove=g.body.get('removed')
        reason=None
        if remove is not None:
            if type(remove) is not int:abort(400)
            m=next((m for m in active if m['rev']==remove),None)
            if not m:abort(409,'请核对当前关联')
            reason=field('reason',300).strip()
            file,purpose,locator=m['file'],m['purpose'],m['locator']
        else:
            if record['state'] in ('需重核','撤回','退回'):abort(409,'请核对有效事项')
            purpose=field('purpose',32).strip()
            if purpose not in (ASSET_PURPOSES if record['kind'] in ASSET_KINDS else OTHER_PURPOSES):abort(400)
            file=identify(field('file'))
            locator=field('locator',150).strip()
            if any((m['file'],m['purpose'],m['locator'])==(file,purpose,locator) for m in active):
                abort(409,'该材料和定位已关联')
            if not one('select id from zr.version where project_id=%s and id=%s',(g.p,file)):abort(404)
            verify(file)
        rev=len(history)+1
        g.c.execute("""insert into desk.case_material(project_id,subject,rev,file,purpose,locator,removed,reason,actor)
              values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,k,rev,file,purpose,locator,remove,reason,g.name))
        audit('解除事项材料关联' if remove else '关联事项材料',str(k))
        return dict(rev=rev)

    @app.get('/api/procedure')
    def procedure():
        guard('admin','operator','lawyer')
        by=register(rows)
        for a in by.values():
            a['purposes']=ASSET_PURPOSES if a['kind'] in ASSET_KINDS else OTHER_PURPOSES
            a['materials']=[]
        if by:
            for m in materials():
                if m['subject'] in by:by[m['subject']]['materials'].append(m)
        return dict(items=list(by.values())[::-1],totals=totals(by),kinds=KINDS,amounts=sorted(MONEY),
          people=rows("select login from desk.account where enabled and level in ('admin','operator','lawyer') and project_id=%s order by login",(g.p,)),
          files=rows("""select v.id,d.title,v.edition from zr.version v join zr.document d on d.id=v.doc
            where not exists(select from zr.version where prior=v.id) order by d.title"""))
    @app.post('/api/procedure')
    def create_action():
        guard('admin','operator')
        lock()
        kind=field('kind')
        if kind not in KINDS:abort(400)
        a=dict(kind=kind,file=identify(field('file')),title=field('title',160).strip(),ref=re.sub(r'\s+','',field('ref',100)).upper(),
               note=field('note',1200),locator=field('locator',150),parent=identify(g.body['parent']) if g.body.get('parent') else None,
               amount=None,owner=field('owner',32,True) or None,seq=None)
        try:
            a['day']=date.fromisoformat(field('day')).isoformat()
            a['due']=date.fromisoformat(field('due')).isoformat() if g.body.get('due') else None
        except ValueError:abort(400)
        if a['due'] and a['due']<a['day']:abort(400)
        if a['day']>date.today().isoformat():abort(400,'已发生事项请按实际日期登记')
        if kind=='收件回执' and a['parent'] and one("select 1 from desk.case_action where id=%s and kind='委托授权'",(a['parent'],)) and g.body.get('unknown_day')!='on':
            abort(400,'如缺实交日期，请确认仅按回执补录')
        if kind in ('会议通知','改期通知','补正通知') and not (a['due'] and a['owner']):abort(400,'请指定经办人和依据记载的日期')
        if kind=='内部移交' and (not a['owner'] or a['owner']==g.name):abort(400,'需指定另一位接手人')
        if a['owner'] and not one("select login from desk.account where project_id=%s and enabled and level in ('admin','operator','lawyer') and login=%s",(g.p,a['owner'])):abort(403)
        if kind in MONEY and (kind!='实际递交' or g.body.get('amount')):
            s=field('amount')
            if not re.fullmatch(r'\d{1,20}(?:\.\d{1,2})?',s) or (D(s)==0 and kind not in ('确认明细','确认总额')):abort(400)
            a['amount']=D(s)
        elif g.body.get('amount'):abort(400)
        if kind=='确认明细' or (kind=='律师意见' and g.body.get('seq')):
            if not field('seq').isascii() or not field('seq').isdigit() or len(field('seq'))>5:abort(400)
            a['seq']=int(field('seq'))
            if len(rows('select id from zr.line where project_id=%s and seq=%s',(g.p,a['seq'])))!=1:abort(400,'请选择有效且唯一的申报笔次')
        validate(a,register(rows));verify(a['file'])
        a.update(project=g.p,author=g.name)
        saved=one("""insert into desk.case_action(project_id,author,kind,file,title,ref,note,locator,parent,amount,owner,seq,day,due)
         values(%(project)s,%(author)s,%(kind)s,%(file)s,%(title)s,%(ref)s,%(note)s,%(locator)s,%(parent)s,%(amount)s,%(owner)s,%(seq)s,%(day)s,%(due)s)
         on conflict do nothing returning id""",a)
        if not saved:abort(409,'同类编号已登记')
        audit('登记'+kind,str(saved['id']))
        return saved
    @app.post('/api/procedure/<uuid:k>')
    def case_review(k):
        decision=field('decision')
        if decision=='接收':guard('admin','operator','lawyer')
        else:guard('lawyer')
        lock();by=register(rows);a=by.get(k)
        if not a:abort(404)
        if a['rev']!=g.body.get('rev'):abort(409)
        if decision=='接收':
            if a['kind']!='内部移交' or a['owner']!=g.name or a['state']!='通过':abort(403)
        elif decision=='已签收':
            if a['kind']!='送达登记' or a['state']!='通过':abort(409)
        elif decision=='撤回':
            if a['state'] not in ('通过','已签收','接收','需重核'):abort(409)
            if any(x['parent']==k and x['state'] in ('通过','已签收','接收','待律师复核') for x in by.values()):abort(409,'请先处理下游事项')
        elif decision in ('通过','退回'):
            if a['author']==g.name:abort(403)
            if a['state']!='待律师复核':abort(409)
        else:abort(400)
        if decision in ('通过','已签收','接收'):
            validate(a,by)
            cur=a
            while cur:
                verify(cur['file']);cur=by.get(cur['parent'])
        if decision=='撤回' and a['kind']=='冲正':
            receipt=by.get(a['parent'])
            if receipt and receipt['state']=='通过':
                replacement=dict(by)
                del replacement[k]
                validate(receipt,replacement)
        g.c.execute('insert into desk.case_step(project_id,subject,rev,actor,decision,reason) values(%s,%s,%s,%s,%s,%s)',
          (g.p,k,a['rev']+1,g.name,decision,field('reason',1000)))
        audit('事项'+decision,str(k));return dict(ok=True)
    def summary():
        by=register(rows);facts=build(rows)
        entries=[dict(key=f['key'],label=f['label'],value=f['chosen'],rev=f['rev'],choice=f['choice']) for f in facts['facts'] if f['state']=='通过']
        contributions=[{k:f[k] for k in ('key','label','source','amount','state','chosen','rev','revision','evidence')} for f in facts['facts'] if f['kind']=='申报']
        evidence=[dict(key=f['key'],revision=f['revision'],files=f['evidence']) for f in facts['facts'] if 'revision' in f]
        names={x['seq']:x['name'] for x in rows('select l.seq,p.name from line l join tranche t on t.id=l.series join product p on p.id=t.plan')}
        grouped={}
        for x in contributions:
            name=names.get(int(x['key'][1:]),'未归属')
            x['product']=name
            group=grouped.setdefault(name,dict(name=name,seq=[],amount=D(0)))
            group['seq'].append(x['key'][1:])
            group['amount']=group['amount']+x['amount'] if group['amount'] is not None and x['amount'] is not None else None
        return json.loads(json.dumps(dict(products=list(grouped.values()),version='内部核对 v2 · 人民币元',metrics=facts['metrics'],adopted=entries,collections=totals(by),
          contributions=contributions,evidence=evidence,
          basis=[dict(id=x['id'],file=x['file'],kind=x['kind'],amount=x['amount'],day=x['day'],ref=x['ref'],sha=x['sha256'],rev=x['rev'],state=x['state']) for x in by.values()]),default=str))
    @app.get('/api/board')
    def board():
        guard('admin','operator','lawyer')
        result=summary()
        quality=one("""select count(*) files,count(*) filter(where state<>'已解析') limited,
         (select count(*) from desk.pp_page p join zr.version v on v.id=p.file and v.sha256=p.sha where not exists(select from zr.version where prior=v.id)) pages,
         (select count(*) from desk.cross_link l join desk.current_amount a on a.id=l.source where version='terms-2' and not exists(select from zr.version where prior=a.file)) groups from desk.extraction e join zr.version v on v.id=e.file
         where e.sha=v.sha256 and not exists(select from zr.version where prior=v.id)""")
        return dict(body=result,digest=digest(result),quality=quality,
           snapshots=rows("select id,author,digest,to_char(created,'YYYY-MM-DD HH24:MI') at from desk.statement order by created desc"))
    def revalidate(body):
        for x in body['basis']:
            if x['state']=='需重核':abort(409,'依据变更，暂停归档')
        files={k for f in body['evidence'] for k in f['files']}
        files.update(x['file'] for x in body['basis'] if x['state'] in ('通过','接收','已签收'))
        for k in sorted(files):verify(k)
    @app.post('/api/board')
    def freeze_report():
        guard('lawyer');lock()
        body=summary()
        if digest(body)!=field('digest'):abort(409)
        revalidate(body)
        row=one("""insert into desk.statement(project_id,author,body,digest) values(%s,%s,%s,%s)
          on conflict do nothing returning id""",(g.p,g.name,Jsonb(body),digest(body)))
        if not row:abort(409,'相同版本已经保存')
        audit('冻结内部核对表',str(row['id']))
        return row
    @app.get('/api/board/<uuid:k>')
    def snapshot_report(k):
        guard('admin','operator','lawyer')
        lock()
        r=one('select body,digest from desk.statement where id=%s',(k,))
        if not r:abort(404)
        if digest(r['body'])!=r['digest']:abort(409)
        audit('查阅内部核对表',str(k))
        current=digest(summary())==r['digest']
        if request.args.get('export')=='1':
            if not current:abort(409,'当前依据已变化，请重新核对')
            revalidate(r['body'])
            audit('导出已冻结内部核对表',str(k))
            return send_file(io.BytesIO(json.dumps(r,ensure_ascii=False,indent=2).encode()),mimetype='application/json',as_attachment=True,download_name='review-'+str(k)+'.json')
        return dict(**r,current=current)
