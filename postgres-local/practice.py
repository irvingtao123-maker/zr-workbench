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

def principal():
    return g.get('principal_login') or g.name

def participants():
    if g.get('team_work') or g.get('directory_admin'):
        return g.c.execute('select login,level from desk.account where login in (select hub.handlers()) order by login').fetchall()
    if not g.get('shadow'):
        return g.c.execute("""select login,level from desk.account where enabled
            and level in ('admin','operator','lawyer') and project_id=%s order by login""",(g.p,)).fetchall()
    return g.primary.execute("""select a.login,a.level from desk.account a
        where a.project_id=%s and a.enabled and (a.level='admin'
          or (a.level in ('operator','lawyer') and a.login=%s)
          or (a.level='lawyer' and a.login<>%s and (select enabled from desk.project_reviewer r
            where r.project_id=a.project_id and r.db=%s and r.reviewer=a.login
            order by created desc limit 1))) order by a.login""",
        (g.primary_pid,g.project_owner,g.project_owner,g.project_name)).fetchall()

def local_owner(login):
    if not login:return None
    person=next((x for x in participants() if x['login']==login),None)
    if not person:abort(403,'接手人未授权或已停用')
    if not g.get('shadow'):return login
    if login==g.project_owner and person['level']=='lawyer':return 'handler'
    return {'admin':'admin','operator':'handler','lawyer':'reviewer'}[person['level']]

def can_receive(a):
    # Historical shared aliases are ambiguous, even if one principal happens
    # to have the same login. Require a new handover for those records.
    owner=a.get('principal_owner') if g.get('shadow') else a['owner']
    return a['kind']=='内部移交' and owner==principal() and a['state']=='通过'

def asset_links(rows):
    """Choices come exclusively from active records in this project. Keys are revalidated on POST."""
    sql="""with contracts as (
      select d.evidence file,d.facts->>'product' product,d.contract_number caption
        from desk.origin_claim_draft d join zr.version v on (v.id,v.project_id)=(d.evidence,d.project_id)
        where d.project_id=%s and not exists(select from zr.version n where n.prior=v.id)
        and (not exists(select from desk.delivery y where y.file=v.id) or
          exists(select from desk.delivery y where y.file=v.id and not exists(select from desk.removal z
           where (z.project_id,z.path)=(y.project_id,y.path) and z.desired<>'恢复')))
    ), lots as (
      select b.id lot,regexp_replace(regexp_replace(p.name,'^中融[-－—–]?',''),'集合资金信托计划$','') product,
        c.number caption
        from zr.lot b join zr.contract c on c.id=b.agreement join zr.tranche t on t.id=c.series
        join zr.product p on p.id=t.plan join zr.version v on v.id=c.file
        where b.project_id=%s and not exists(select from zr.version n where n.prior=v.id)
    ), products as (
      select product from contracts union select product from lots
      union select regexp_replace(regexp_replace(p.name,'^中融[-－—–]?',''),'集合资金信托计划$','')
       from zr.line l join zr.tranche t on t.id=l.series join zr.product p on p.id=t.plan
       where l.project_id=%s and l.origin is distinct from '原件复核'
    ), choices as (
      select 'file' kind,file::text id,product,'合同 · '||caption caption from contracts
      union all select 'lot',lot::text,product,'持有批次 · '||caption from lots
      union all select 'trace',n.id::text,l.product,n.kind||' · '||n.ref||' · '||n.label
       from desk.trace_node n join lots l on l.lot=n.lot where n.project_id=%s
        and (select state from desk.trace_review r where r.node=n.id order by rev desc limit 1)='认可'
        and not exists(select from zr.lot b join zr.contract c on c.id=b.agreement join zr.object o on o.id=c.id
          where b.id=n.lot and o.source_key like 'origin:%%' and
          (b.status<>'已确认' or not exists(select from desk.origin_review q where q.number=c.number
            and q.project_id=c.project_id and q.state='通过' and q.created<=n.created and
            q.rev=(select max(q2.rev) from desk.origin_review q2 where q2.project_id=c.project_id and q2.number=c.number))))
        and not exists(select from zr.version v where v.prior=n.file)
      union all select 'run',r.id::text,r.product,'调查 #'||r.id||' · '||to_char(started,'YYYY-MM-DD HH24:MI')
       from desk.research_run r join products p using(product)
       where r.result is not null and r.status not in ('调查中','排队中') and r.id in
        (select id from desk.research_run prev where prev.product=r.product and prev.result is not null order by id desc limit 6)
    )
    select kind||':'||id key,product,product||' · '||caption caption from choices where product is not null
     order by product,kind,caption"""
    options=rows(sql,(g.p,)*4)
    if any(v['key'].startswith('trace:') for v in options):
        from trace_data import current_trace_ids
        current=current_trace_ids(rows,g.p)
        return [v for v in options if not v['key'].startswith('trace:') or v['key'][6:] in current]
    return options

def resolve_bindings(keys,choices):
    if not isinstance(keys,list) or len(keys)>64 or not all(isinstance(k,str) and 1<=len(k)<=80 for k in keys):abort(400)
    verified={r['key']:r for r in choices}
    if any(k not in verified for k in keys):abort(409,'所选调查依据已变化，请重新核对')
    return [verified[k] for k in dict.fromkeys(keys)]

def register(rows):
    actions=rows("""select a.*,a.day::text day_text,a.due::text due_text,d.title source,v.sha256,
       x.captions asset_link,x.sources asset_sources,
       case when a.author='system_auto' and a.owner is null then
          (select p.assignee from desk.task_plan p join zr.object o on o.id=p.task
             where p.project_id=a.project_id and o.source_key='case-owner:'||a.file::text
             order by p.rev desc limit 1) end assigned_owner,
       coalesce(x.stale,false) or exists(select from zr.version n where n.prior=a.file) newer
       from desk.case_action a join zr.version v on a.file=v.id join zr.document d on d.id=v.doc
       left join lateral(
          select string_agg(b.caption,'；' order by b.caption) captions,
              jsonb_agg(jsonb_build_object('product',b.product,'caption',b.caption,'file',b.file,
                  'run',b.run_id::text,'node',b.trace_node,'lot',coalesce(b.lot,t.lot)) order by b.caption) sources,
              bool_or(exists(select from zr.version vn where vn.prior in (b.file,t.file,c.file))
                   or (b.file is not null and not exists(select from desk.origin_claim_draft o where o.evidence=b.file))
                   or (coalesce(b.lot,t.lot) is not null and l.id is null)
                   or (t.id is not null and exists(select from zr.object o where o.id=c.id and o.source_key like 'origin:%%')
                       and (l.status<>'已确认' or not exists(select from desk.origin_review q where q.number=c.number
                            and q.project_id=c.project_id and q.state='通过' and q.created<=t.created and
                            q.rev=(select max(q2.rev) from desk.origin_review q2 where q2.project_id=c.project_id and q2.number=c.number))))
                   or (b.trace_node is not null and (select state from desk.trace_review tr where tr.node=b.trace_node
                      order by tr.rev desc limit 1) is distinct from '认可')) stale
          from desk.asset_binding b left join desk.trace_node t on t.id=b.trace_node
          left join zr.lot l on l.id=coalesce(b.lot,t.lot)
          left join zr.contract c on c.id=l.agreement where (b.project_id,b.subject)=(a.project_id,a.id)
       ) x on true order by a.created,a.id""")
    hist=rows("""select subject,rev,decision,coalesce(principal_login,actor) actor,reason,to_char(created,'YYYY-MM-DD HH24:MI') at from desk.case_step order by rev desc""")
    steps={}
    for z in hist:steps.setdefault(z['subject'],[]).append(z)
    by={}
    trace_ids=None
    for a in actions:
        bound={str(x['node']) for x in a.get('asset_sources') or [] if x.get('node')}
        if bound:
            from trace_data import current_trace_ids
            if trace_ids is None:trace_ids=current_trace_ids(rows,g.p)
            if not bound.issubset(trace_ids):a['newer']=True
        a['day']=a.pop('day_text');a['due']=a.pop('due_text')
        delegated=a.pop('assigned_owner',None)
        if delegated:a['owner']=delegated
        if a.get('principal_owner'):a['owner']=a['principal_owner']
        if a.get('principal_author'):a['author']=a['principal_author']
        a['unconfirmed_day']=a['kind']=='收件回执' and by.get(a['parent'],{}).get('kind')=='委托授权'
        a['history']=steps.get(a['id'],[])
        a['rev']=len(a['history'])
        a['state']=a['history'][0]['decision'] if a['rev'] else '待律师复核'
        a['missing_parties']=(a['kind'] in CREDITS and not (a.get('proof_payer') and a.get('proof_payee')))
        if a['missing_parties'] and a['state']=='通过':a['state']='需重核'
        if a['state'] not in ('撤回','退回') and (a['newer'] or (a['parent'] and by.get(a['parent'],{}).get('state') not in ('通过','已签收','接收'))):a['state']='需重核'
        if a['parent'] and a['kind'] in ASSET_KINDS:
            parent=by.get(a['parent'],{})
            for k in ('asset_link','asset_sources'):a[k]=parent.get(k)
        by[a['id']]=a
    return by

def totals(by):
    active=[r for r in by.values() if r['state']=='通过']
    def amount(k):
        vals=[x['amount'] for x in active if x['kind']==k]
        return sum(vals) if vals else None
    paid=amount('到账核销')
    if any(x['kind']=='冲正' and x['state']=='需重核' for x in by.values()):paid=None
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

CREDITS={'到账核销','处置回款','冲正'}

def correction(a,by,source,rev):
    """Append a new revision only after a terminal lawyer decision."""
    if not source:return None
    old=by.get(identify(source))
    if (not old or a['kind'] not in CREDITS or (a['kind'],a['ref'])!=(old['kind'],old['ref'])
            or old['state'] not in ('撤回','退回') or type(rev) is not int or rev!=old['rev']
            or any(x.get('supersedes')==old['id'] for x in by.values())):
        abort(409,'仅可对已退回或撤回的最新同笔流水补证，请刷新后核对')
    return old['id']

MARKS={
    '委托授权':'授权委托|委托书','沟通':'会议纪要|沟通|通话','实际递交':'已递交|已提交|递交凭证|提交回单',
    '收件回执':'收件|受理回执','审查反馈':'审查意见|审核结果','补正通知':'通知补正|补正要求',
    '补件办理':'补交|补充材料','确认总额':'确认债权|债权确认|确认金额','确认明细':'确认明细|债权明细',
    '会议通知':'召开.*通知|通知.*召开','改期通知':'延期|改期','会议结果':'表决|会议纪要|决议',
    '分配方案':'分配计划|分配金额','调查记录':'调查报告|查询结果','权属登记':'不动产权|产权证|权属证明',
    '权利负担':'抵押|质押|查封','评估':'估值','处置成交':'成交确认|成交金额|资产处置协议',
    '律师意见':'法律意见','通报定稿':'正式通报','送达登记':'送达回证','内部移交':'移交单|交接单'}

def locate(parts,locator):
    """Return only the requested page/line, never the whole file on a miss."""
    def key(value):return re.sub(r'[\s·]','',value).split('框')[0]
    loc=key(locator)
    loc=re.sub(r'^(第\d+页)?第?(\d+)行$',r'\1行\2',loc)
    if re.fullmatch(r'行\d+',loc):
        results=[text for where,text,*_ in parts if key(where).endswith(loc)]
        if len(results)!=1:abort(409,'行号不唯一或不存在，请填写完整定位')
    elif re.fullmatch(r'第\d+页',loc):
        results=[text for where,text,*_ in parts if key(where).startswith(loc+'行') or key(where)==loc]
    else:
        results=[text for where,text,*_ in parts if loc and key(where)==loc]
    if not results or not ''.join(results).strip():abort(409,'凭证定位不存在，请按原文填写第几页、行号或段落')
    return '\n'.join(results)

def proof_dates(text):
    return {f'{y}-{int(m):02}-{int(d):02}' for y,m,d in
            re.findall(r'(?<!\d)(20\d\d)[./年-](\d{1,2})[./月-](\d{1,2})(?!\d)',text)}

def proof_amounts(text):
    pattern=r'(?<![\d.,+-])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s*(亿|万)?元(?![/／])'
    return [D(y.replace(',','')+'.'+(f or '0'))*{'亿':10**8,'万':10000,'':1}[u]
            for y,f,u in re.findall(pattern,text) if len(y)<30]

def credit_amount(text):
    """Parse the credit field alone. A balance/fee can never be the fallback."""
    label=r'(?:本次交易金额|交易金额|转账金额|入账金额|到账金额|收款金额|收入金额|贷方发生额|发生额|冲正金额|(?<![\w])金额)'
    labels=list(re.finditer(label,text))
    if not labels:
        if re.search(r'余额|结余|费用|手续费|利息|限额|累计|合计|总额|金额',text):return None
        values=proof_amounts(text)
        return values[0] if len(values)==1 else None
    if len(labels)!=1:return None
    value=re.match(r'\s*(\(元\))?\s*[:为]?\s*(人民币|[¥]|CNY)?\s*[¥]?\s*'
                   r'((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)(?!\d|[.,]\d)'
                   r'\s*(万元|亿元|元)?(?!\s*[/万元亿])',text[labels[0].end():],re.I)
    if not value or not (value[1] or value[2] or value[4]) or len(value[3])>30:return None
    if value[1] and value[4] in ('万元','亿元'):return None
    return D(value[3].replace(',',''))*{'万元':10000,'亿元':10**8}.get(value[4],1)

def require_credit(a,text,parent):
    from trace_data import transfer_key
    def match(label,want):
        matches=re.findall(r'(?:'+label+r')\s*:?\s*([^\s,;。]+)',text)
        return (len(matches)==1 and want and not re.search(r'[*×？?]',want)
                and transfer_key(matches[0])==transfer_key(want))
    if re.search(r'失败|未成功|尚未|未入账|未到账|待入账|待到账|拒绝|撤销|作废|草稿|受理单|仅受理|处理中|'
                 r'预计|预期|预约|预入账|拟入账|待处理|不代表|不表明|未确认|冲正中|未冲正|'
                 r'美元|欧元|港元|日元|港币|美金|外币|\b(?:USD|EUR|HKD|JPY)\b',text,re.I):
        abort(409,'交易状态或币种不符')
    if a['kind']=='冲正':
        if not parent or '冲正' not in text or not match('原流水号|原交易(?:编号|流水号)',parent['ref']):
            abort(409,'冲正须注明对应的原流水号')
        if any(not a.get(k) or transfer_key(a[k])!=transfer_key(parent.get(k) or '') for k in ('proof_payer','proof_payee')):
            abort(409,'冲正对手方与原收款不符')
    elif (re.search('去账|支出|转出|汇出|借方|扣款|冲正|退款|付款成功|出账',text)
          or not re.search('入账|来账|收入|收款成功|已到账|贷方|转入',text)):
        abort(409,'请提供实际收款入账凭证，去账回单不能核销')
    if not match(r'(?<!原)(?:交易流水号|(?<!交易)流水号|交易编号|回单编号)',a['ref']):
        abort(409,'流水号不一致或定位包含多笔交易，请逐行核对')
    if not match('付款人(?:名称)?|付款户名|汇款人',a.get('proof_payer')) or not match('收款人(?:名称)?|收款户名',a.get('proof_payee')):
        abort(409,'付款人或收款人与凭证不符，请按原文核对双方名称')
    if proof_dates(text)!={a['day']} or credit_amount(text)!=D(a['amount']):
        abort(409,'入账日期或金额不符，请定位到单笔人民币流水')

def require_proof(a,parts,parent=None):
    import unicodedata
    kind=a['kind']
    auto=a.get('author')=='system_auto'
    locators=a['locator'].split('、') if auto else [a['locator']]
    text=unicodedata.normalize('NFKC','\n'.join(locate(parts,loc) for loc in locators))
    if kind in CREDITS:
        return require_credit(a,text,parent)
    if auto:
        from desk_refresh import read_register
        result,_=read_register('\n'.join(part[1] for part in parts[:160]))
        if (not result or result[0]!=kind or result[1].isoformat()!=a['day']
                or (result[4] is not None and D(result[4])!=D(a['amount']))):
            abort(409,'原件与自动登记内容不再一致，请重新登记')
        return
    if re.search('去账|支出|转出|汇出|借方|扣款|银行回单|付款回单|电子回单|交易流水号|作废|草稿',text):
        abort(409,'该定位是银行交易或失效文书，不能代替本事项依据')
    days=proof_dates(text)
    if days and a['day'] not in days:abort(409,'登记日期与原文不一致')
    if a.get('amount') is not None and D(a['amount']) not in proof_amounts(text):
        abort(409,'登记金额与原文人民币金额不符')
    if kind not in text and not re.search(MARKS[kind],text):
        if len(re.sub(r'\s+','',a.get('proof_exception') or ''))<10:
            abort(409,'未找到对应事项，请核实定位或填写非标准依据的复核理由')

def install(app,one,rows,guard,field,audit,content):
    def lock():
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(g.p),))
    def verify(k):
        if one('select id from zr.version where prior=%s',(k,)):abort(409,'依据已换版')
        _,f=content(k);f.close()
    def proof(a,parent):
        from center_parse import ENGINE
        source=one("""select e.fragments from desk.current_extraction e join zr.version v
             on (e.project_id,e.file,e.sha)=(v.project_id,v.id,v.sha256)
             where e.project_id=%s and e.file=%s and e.engine=%s and e.state='已解析'""",(g.p,a['file'],ENGINE))
        if not source or not source['fragments']:abort(409,'凭证尚未完整解析，请在原文可核对后登记')
        require_proof(a,source['fragments'],parent)
    def target(kind,subject):
        if kind=='金额':
            return target_revision(rows,subject)
        if kind!='程序':abort(400)
        a=register(rows).get(identify(subject))
        if not a:abort(404)
        return a['rev'],digest([a['id'],a['sha256'],a['rev'],a['state']])
    def eligible_handlers():
        return "login in (select hub.handlers())" if g.get('team_work') or g.get('directory_admin') else "level in ('operator','admin')"
    @app.get('/api/follow/<kind>/<subject>')
    def follow_detail(kind,subject):
        guard('admin','operator','lawyer')
        rev,stamp=target(kind,subject)
        return dict(rev=rev,stamp=stamp,people=rows("select login from desk.account where project_id=%s and enabled and "+eligible_handlers(),(g.p,)),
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
        if not one("select login from desk.account where project_id=%s and enabled and login=%s and "+eligible_handlers()+" for share",(g.p,person)):abort(403)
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
        return dict(items=list(by.values())[::-1],assetLinks=asset_links(rows),totals=totals(by),kinds=KINDS,amounts=sorted(MONEY),
          people=participants(),principal=principal(),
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
        if kind=='内部移交' and (not a['owner'] or a['owner']==principal()):abort(400,'需指定另一位接手人')
        a.update(principal_author=principal(),principal_owner=a['owner'],owner=local_owner(a['owner']))
        if kind in MONEY and (kind!='实际递交' or g.body.get('amount')):
            s=field('amount')
            if not re.fullmatch(r'\d{1,20}(?:\.\d{1,2})?',s) or (D(s)==0 and kind not in ('确认明细','确认总额')):abort(400)
            a['amount']=D(s)
        elif g.body.get('amount'):abort(400)
        if kind=='确认明细' or (kind=='律师意见' and g.body.get('seq')):
            if not field('seq').isascii() or not field('seq').isdigit() or len(field('seq'))>5:abort(400)
            a['seq']=int(field('seq'))
            if len(rows('select id from zr.line where project_id=%s and seq=%s',(g.p,a['seq'])))!=1:abort(400,'请选择有效且唯一的申报笔次')
        a.update(proof_payer=None,proof_payee=None,proof_exception=None)
        if kind in CREDITS:
            a.update(proof_payer=field('payer',120).strip(),proof_payee=field('payee',120).strip())
        else:
            reason=field('proof_exception',500,True).strip()
            if reason and len(reason)<10:abort(400,'请填写至少十字的例外复核理由')
            a['proof_exception']=reason or None
        by=register(rows)
        a['supersedes']=correction(a,by,g.body.get('supersedes'),g.body.get('priorRev'))
        validate(a,by);verify(a['file']);proof(a,by.get(a['parent']))
        bindings=[]
        keys=g.body.get('asset_links') or ([g.body['asset_link']] if g.body.get('asset_link') else [])
        if keys:
            if kind!='调查记录':abort(400)
            bindings=resolve_bindings(keys,asset_links(rows))
        if kind in CREDITS:
            from trace_data import ensure_new_transfer
            ensure_new_transfer(rows,g.p,a,'case')
        a.update(project=g.p,author=g.name)
        saved=one("""insert into desk.case_action(project_id,author,kind,file,title,ref,note,locator,parent,amount,owner,seq,day,due,
             principal_author,principal_owner,proof_payer,proof_payee,proof_exception,supersedes)
         values(%(project)s,%(author)s,%(kind)s,%(file)s,%(title)s,%(ref)s,%(note)s,%(locator)s,%(parent)s,%(amount)s,%(owner)s,%(seq)s,%(day)s,%(due)s,
             %(principal_author)s,%(principal_owner)s,%(proof_payer)s,%(proof_payee)s,%(proof_exception)s,%(supersedes)s)
         on conflict do nothing returning id""",a)
        if not saved:abort(409,'流水已有记录，请在已撤回或退回的最新记录中补证重报' if kind in CREDITS else '同类编号已登记')
        for binding in bindings:
            tag,ident=binding['key'].split(':')
            g.c.execute("""insert into desk.asset_binding(project_id,subject,product,caption,file,lot,trace_node,run_id)
                       values(%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,saved['id'],binding['product'],binding['caption'],
                       ident if tag=='file' else None,ident if tag=='lot' else None,
                       ident if tag=='trace' else None,int(ident) if tag=='run' else None))
        audit(('补证重报' if a['supersedes'] else '登记')+kind,str(saved['id']))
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
            if not can_receive(a):abort(403)
        elif decision=='已签收':
            if a['kind']!='送达登记' or a['state']!='通过':abort(409)
        elif decision=='撤回':
            if a['state'] not in ('通过','已签收','接收','需重核'):abort(409)
            if any(x['parent']==k and x['state'] in ('通过','已签收','接收','待律师复核') for x in by.values()):abort(409,'请先处理下游事项')
        elif decision in ('通过','退回'):
            if a['author']==principal():abort(403)
            if a['state']!='待律师复核':abort(409)
            if decision=='通过' and a.get('proof_exception') and len(re.sub(r'\s+','',field('reason',1000)))<10:
                abort(400,'例外依据请说明具体核验过程和结论，至少十字')
        else:abort(400)
        if decision in ('通过','已签收','接收'):
            validate(a,by)
            if a['kind'] in CREDITS:
                from trace_data import ensure_new_transfer
                ensure_new_transfer(rows,g.p,a,'case')
            cur=a
            while cur:
                verify(cur['file']);proof(cur,by.get(cur['parent']));cur=by.get(cur['parent'])
        if decision=='撤回' and a['kind']=='冲正':
            receipt=by.get(a['parent'])
            if receipt and receipt['state']=='通过':
                replacement=dict(by)
                del replacement[k]
                validate(receipt,replacement)
        g.c.execute('insert into desk.case_step(project_id,subject,rev,actor,decision,reason,principal_login) values(%s,%s,%s,%s,%s,%s,%s)',
          (g.p,k,a['rev']+1,g.name,decision,field('reason',1000),principal()))
        audit('事项'+decision,str(k));return dict(ok=True)
    def summary(*,core=False):
        by=register(rows)
        # Projected GETs skip unadopted candidate analysis. All contributors
        # to the frozen statement remain in its digest, including evidence.
        facts=build(rows,core=True) if core else build(rows)
        originals=facts['approvedOrigins']
        entries=[dict(key=f['key'],label=f['label'],value=f['chosen'],rev=f['rev'],choice=f['choice']) for f in facts['facts']+originals if f['state']=='通过']
        contributions=[{k:f[k] for k in ('key','label','source','amount','state','chosen','rev','revision','evidence')} for f in facts['facts'] if f['kind']=='申报']
        contributions.extend(originals)
        evidence=[dict(key=f['key'],revision=f['revision'],files=f['evidence']) for f in facts['facts']+originals if 'revision' in f]
        names={x['seq']:x['name'] for x in rows("""select l.seq,p.name from line l join tranche t on t.id=l.series
            join product p on p.id=t.plan where l.origin is distinct from '原件复核'""")}
        grouped={}
        for x in contributions:
            original=x['key'].startswith('O')
            name=x['product'] if original else names.get(int(x['key'][1:]),'未归属')
            x['product']=name
            group=grouped.setdefault((name,original),dict(name=name+(' · 原件复核' if original else ''),seq=[],amount=D(0)))
            group['seq'].append(str(x['seq']) if original else x['key'][1:])
            group['amount']=group['amount']+x['amount'] if group['amount'] is not None and x['amount'] is not None else None
        return json.loads(json.dumps(dict(products=list(grouped.values()),version='内部核对 v2 · 人民币元',metrics=facts['metrics'],adopted=entries,collections=totals(by),
          contributions=contributions,evidence=evidence,
          basis=[dict(sha=x['sha256'],**{k:x.get(k) for k in ('id','file','kind','amount','day','ref','rev','state',
             'locator','parent','author','owner','proof_payer','proof_payee','proof_exception','history',
             'supersedes','note')}) for x in by.values()]),default=str))
    @app.get('/api/board')
    def board():
        guard('admin','operator','lawyer')
        view=request.args.get('view')
        result=summary(core=view in ('summary','lines','products','details'))
        stamp=digest(result)
        if view in ('lines','details'):
            fields=('key','label','source','amount','state','chosen','rev')
            body=dict(contributions=[{k:x[k] for k in fields} for x in result['contributions']])
            if view=='details':body['products']=result['products']
            return dict(digest=stamp,body=body)
        if view=='products':
            return dict(digest=stamp,body=dict(products=result['products']))
        if view=='summary':
            result={k:result[k] for k in ('metrics','collections','version')}
            # Scan versions under the caller's RLS once. Page and extraction
            # counts use the same live file/hash pairs. Count every terms-2
            # link, even when multiple links refer to the same current amount.
            quality=one("""with visible as materialized (
                 select project_id,id,sha256,prior from zr.version),
              live as materialized (
                 select v.project_id,v.id,v.sha256 from visible v where not exists(
                    select 1 from visible n where n.prior=v.id))
              select count(*) files,count(*) filter(where e.state<>'已解析') limited,
                (select count(*) from desk.pp_page p join live v
                   on (v.project_id,v.id,v.sha256)=(p.project_id,p.file,p.sha)) pages,
                (select count(*) from desk.cross_link l join desk.current_amount a
                   on (a.project_id,a.id)=(l.project_id,l.source)
                 where l.version='terms-2' and not exists(
                   select 1 from visible n where n.prior=a.file)) groups
              from desk.extraction e join live v
                on (v.project_id,v.id,v.sha256)=(e.project_id,e.file,e.sha)""")
        else:
            quality=one("""select count(*) files,count(*) filter(where state<>'已解析') limited,
             (select count(*) from desk.pp_page p join zr.version v on v.id=p.file and v.sha256=p.sha where not exists(select from zr.version where prior=v.id)) pages,
             (select count(*) from desk.cross_link l join desk.current_amount a on a.id=l.source where version='terms-2' and not exists(select from zr.version where prior=a.file)) groups from desk.extraction e join zr.version v on v.id=e.file
             where e.sha=v.sha256 and not exists(select from zr.version where prior=v.id)""")
        return dict(body=result,digest=stamp,quality=quality,
           snapshots=rows("select id,author,digest,to_char(created,'YYYY-MM-DD HH24:MI') at from desk.statement order by created desc"))
    def revalidate(body):
        by={x['id']:x for x in body['basis']}
        for x in body['basis']:
            if x['state']=='需重核':abort(409,'依据变更或收付双方待核，请先撤回失效事项，再从原记录补证重报')
            if x['state'] in ('通过','接收','已签收'):proof(x,by.get(x['parent']))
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
