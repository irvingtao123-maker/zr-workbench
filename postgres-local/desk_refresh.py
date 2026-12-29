"""Local database transaction signal and typed automatic register entries."""
import datetime,hashlib,json,re,uuid,unicodedata
from decimal import Decimal
from center_parse import ENGINE,clean_number
from flask import g,abort,request

def prepare(c):
    import meeting_flow,origin_register
    meeting_flow.prepare(c)
    c.execute("""create table if not exists desk.register_hold(project_id uuid not null,file uuid primary key,reason text not null,
      locator text not null,foreign key(project_id,file) references zr.version(project_id,id));
      alter table desk.register_hold enable row level security;
      grant select on desk.register_hold to zr_web;
      drop policy if exists register_status on desk.register_hold;
      create policy register_status on desk.register_hold for select to zr_web using(zr.allowed(project_id)
        and (select level from desk.identity()) in ('operator','admin','lawyer'));
      create table if not exists desk.progress_basis(project_id uuid,rev bigint,files uuid[] not null,primary key(project_id,rev),
        foreign key(project_id,rev) references desk.project_progress(project_id,rev));
      alter table desk.progress_basis enable row level security;
      grant select on desk.progress_basis to zr_web;
      drop policy if exists progress_source on desk.progress_basis;
      create policy progress_source on desk.progress_basis for select to zr_web using(zr.allowed(project_id)
        and (select level from desk.identity()) in ('operator','admin','lawyer'))""")
    c.execute("""create table if not exists desk.refresh_tick(n bigint primary key);
      insert into desk.refresh_tick select 0 where not exists(select from desk.refresh_tick);
      grant select on desk.refresh_tick to zr_web;
      create table if not exists desk.refresh_event(tx bigint primary key);
      grant select on desk.refresh_event to zr_web;
      create or replace function desk.signal_update() returns trigger language plpgsql security definer
      set search_path=pg_catalog as $$begin
        insert into desk.refresh_event(tx) values(txid_current()) on conflict do nothing;
        return null;
      end$$""")
    for table in ('zr.version','desk.delivery','desk.removal','desk.extraction','desk.origin_record','zr.line','zr.task','desk.case_action','desk.case_step','desk.project_progress','desk.task_plan','desk.follow_activity','desk.follow_log','desk.minutes_ai','desk.category','desk.note'):
        c.execute(f"""create or replace trigger signal_update after insert or update or delete on {table}
                      for each statement execute function desk.signal_update()""")

    if c.info.dbname=='zr_workbench' and c.execute("select to_regclass('hub.file')").fetchone()[0]:
        c.execute("""create or replace trigger signal_update after insert or update or delete on hub.file
                     for each statement execute function desk.signal_update()""")
    origin_register.prepare(c)
    import origin_lifecycle
    origin_lifecycle.prepare(c)
    c.execute('drop trigger if exists signal_review on desk.origin_review')
    for table in ('desk.minute_jobs','desk.register_hold','desk.origin_claim_draft','desk.origin_review','desk.trace_node','desk.trace_review','desk.unpack'):
        c.execute(f"""create or replace trigger signal_update after insert or update or delete on {table}
                      for each row execute function desk.signal_update()""")

# These append-only tables do not all fire signal_update. Use counts, not a
# highest id, since writers can commit out of order. Read them together in a
# single MVCC snapshot, under the caller's ordinary row policies.
# center_worker.process writes pp_page together with extraction (which fires
# signal_update). intake.stage commits cross_link together with intake_status.
# Watch those transactions instead of rechecking every page and link's RLS.
# Model results are only read on demand, never in a warmed view. Also expire
# warm data conservatively on recent analysis inserts; include row versions
# so an entry aging out cannot cancel out a new one in the 60s warm window.
_WARM_SQL = """
select (select count(*) from desk.refresh_event) n,
       array[
         (select count(*) from desk.fact_event where project_id=%(p)s),
         (select count(*) from desk.amount_review where project_id=%(p)s),
         (select count(*) from desk.amount_retired where project_id=%(p)s),
         (select count(*) from desk.statement where project_id=%(p)s),
         (select count(*) from desk.claim_step where project_id=%(p)s),
         (select count(*) from desk.task_node where project_id=%(p)s),
         (select count(*) from desk.trace_source where project_id=%(p)s),
         (select count(*) from desk.asset_binding where project_id=%(p)s)
       ] counts,
       array[
         (select string_agg(ctid::text || xmin::text, ',' order by ctid)
            from desk.intake_status where project_id=%(p)s and stage='关联'),
         (select string_agg(ctid::text || xmin::text, ',' order by ctid)
            from desk.model_review where project_id=%(p)s
              and created >= (select statement_timestamp() - interval '1 hour'))
       ] || case when %(research)s then array[
         (select string_agg(ctid::text || xmin::text, ',' order by ctid) from desk.research_run),
         (select string_agg(ctid::text || xmin::text, ',' order by ctid) from desk.research_archive),
         (select string_agg(ctid::text || xmin::text, ',' order by ctid) from desk.research_source),
         (select string_agg(ctid::text || xmin::text, ',' order by ctid) from desk.asset_path),
         (select string_agg(ctid::text || xmin::text, ',' order by ctid) from desk.asset_link)
       ] else array[]::text[] end versions
"""

def _warm_revision():
    """Recheck a short-lived browser snapshot. A stamp never grants access."""
    if (g.get('shadow') or g.c.info.dbname!='zr_workbench' or
            g.user['level'] not in ('admin','operator','lawyer') or
            not g.get('p') or g.user.get('project_id')!=g.p or
            not g.get('name') or g.user.get('login')!=g.name or
            not re.fullmatch('[a-f0-9]{64}',g.get('digest') or '')):
        abort(403)
    # Identity, live cloud access and team flags come from the normal request
    # guard. Mutable research rows use only physical versions, never payloads.
    # Moving a tuple during maintenance can at most cause a cache miss.
    team=bool(g.get('team_work'))
    research=g.user['level'] in ('admin','operator') or team
    row=g.c.execute(_WARM_SQL,dict(p=g.p,research=research)).fetchone()
    basis=(g.digest,str(g.p),g.name,g.user['level'],bool(g.get('cloud')),team,
           bool(g.get('team_owner')),row['n'],row['counts'],row['versions'])
    return dict(rev=str(row['n']),stamp=hashlib.sha256(json.dumps(basis).encode()).hexdigest())

def tick():
    # home() also calls tick() internally, including with unrelated view args.
    if request and request.endpoint=='revision' and request.query_string:
        if request.method!='GET' or request.query_string!=b'view=warm':abort(400)
        return _warm_revision()
    if g.user['level'] not in ('admin','operator','lawyer') and not (
            g.user['level']=='reader' and g.get('cloud') and not g.get('shadow')
            and g.c.info.dbname=='zr_workbench'):abort(403)
    # The count is snapshot-visible even when two writers commit in reverse transaction order.
    return dict(rev=str(g.c.execute('select count(*) as n from desk.refresh_event').fetchone()['n']))

KINDS={'会议通知':'会议通知','授权委托书':'委托授权','调查记录':'调查记录',
       '资产评估报告':'评估','资产处置协议':'处置成交','律师意见书':'律师意见','法律意见书':'律师意见'}
TITLE=re.compile('|'.join(KINDS))
VALUE_LABELS={'评估':'评估金额|评估价值|评估总价|评估值|评估总额',
              '处置成交':'成交金额|处置金额|成交价款|成交价|成交总价'}
def amount_for(kind,text):
    """Only positive, explicit currency amounts; do not join neighbouring numeric cells."""
    parts=re.split('(?:'+VALUE_LABELS[kind]+')',text)
    values=set()
    for part in parts[1:]:
        m=re.match(r'\s*[:为]?\s*(?:人民币|[¥￥])?\s*([0-9,.]+)\s*(亿|万)?\s*元(?!\s*[/／])',part)
        if not m or len(m[1])>40:return
        try:raw=clean_number(m[1])
        except ValueError:return
        if sum(c.isdigit() for c in raw)>24:return
        value=Decimal(raw)*{None:1,'万':10000,'亿':100000000}[m[2]]
        if not 0<value<10**22 or value.quantize(Decimal('.01'))!=value:return
        values.add(value)
    if len(values)==1:return format(values.pop(),'.2f')

def read_register(text):
    text=unicodedata.normalize('NFKC',text)
    s=re.sub(r'\s+','',text)
    if re.search('草稿|作废|示例|撤销|模板',s):return None,None
    # A reminder in minutes to collect a notice is not itself a notice.
    if re.search(r'会议纪要|会议记录|沟通记录|律师反馈|电话记录',s[:32]) and not TITLE.match(s):
        return None,None
    m=TITLE.search(s[:240])
    if not m:return None,None
    kind=KINDS[m[0]]
    def day(label):
        dates={tuple(map(int,d)) for d in re.findall('(?:'+label+r'):?(20\d\d)[.年/-](\d{1,2})[.月/-](\d{1,2})(?!\d)',s)}
        if len(dates)==1:
            try:return datetime.date(*dates.pop())
            except ValueError:pass
    d=day('签署日期|出具日期|通知日期|调查日期|委托日期|评估日期|成交日期|报告日期|签订日期')
    if not d and kind=='评估':d=day('评估基准日')
    deadline=day('会议时间|会议日期|召开日期') if kind=='会议通知' else None
    if not d or d>datetime.date.today() or (kind=='会议通知' and (not deadline or deadline<d)):
        return None,kind+'日期缺失或冲突，请核对后登记'
    parents={ref.upper() for ref in re.findall(r'前序编号\s*:?\s*([A-Za-z0-9_-]{3,64})(?![A-Za-z0-9_-])',text)}
    if len(parents)>1:return None,kind+'关联多个前序编号，请核对标的'
    amount=None
    if kind in VALUE_LABELS:
        amount=amount_for(kind,text)
        if not amount:return None,kind+'金额或单位不明确，请核对后登记'
    return (kind,d,deadline,next(iter(parents),None),amount),None

def read(text):
    return read_register(text)[0]

def handler(operators,actor):
    if actor in operators:return actor
    if len(operators)==1:return next(iter(operators))
    return None

def queue_assignment(c,pid,f,kind,title):
    """Use the existing assignment workflow for an ambiguous owner."""
    key=uuid.uuid5(pid,'case-owner:'+str(f))
    if not c.execute("""insert into zr.object(id,project_id,kind,source_key)
          values(%s,%s,'task',%s) on conflict do nothing returning id""",(key,pid,'case-owner:'+str(f))).fetchone():return
    c.execute("""insert into zr.task(id,project_id,title,owner,step,status)
       select %s,id,%s,lead,'手工登记','待办理' from zr.project where id=%s""",
       (key,kind+'待分派 · '+title[:90],pid))
    c.execute("""insert into desk.task_plan(project_id,task,rev,reason,file,actor)
       values(%s,%s,1,'登记未确定经办人，请分派核实',%s,'system_auto')""",(pid,key,f))

def sync(c,pid,visible):
    from practice import KINDS as parents
    operators={x[0] for x in c.execute("select login from desk.account where enabled and level='operator' and project_id=%s",(pid,))}
    if c.info.dbname=='zr_workbench' and c.execute("select to_regprocedure('desk.active_lawyers(uuid)')").fetchone()[0]:
        operators.update(x[0] for x in c.execute('select desk.active_lawyers(%s)',(pid,)))
    elif c.info.dbname=='zr_workbench' and c.execute("select to_regprocedure('hub.project_member()')").fetchone()[0]:
        operators.update(x[0] for x in c.execute('''select a.login from hub.team t
            join lateral hub.cloud_account(t.subject) a using(project_id,login,level)
            where t.project_id=%s and a.level='lawyer' ''',(pid,)))
    holds=set()
    for f,name,parts,actor in c.execute("""select v.id,
        coalesce((select filename from zr.location where file=v.id order by path limit 1),d.title),
        (select jsonb_agg(x order by n) from jsonb_array_elements(e.fragments) with ordinality t(x,n) where n<=160),
        (select y.actor from desk.delivery y where y.file=v.id order by y.created limit 1)
        from zr.version v join zr.document d on d.id=v.doc join desk.extraction e on e.file=v.id and e.sha=v.sha256
        where v.id=any(%s) and e.engine=%s and v.legacy_id is null
        and not exists(select from desk.case_action a where a.file=v.id)""",(list(visible),ENGINE)):
        if not parts:continue
        text='\n'.join(t[1] for t in parts)
        result,reason=read_register(text)
        if not result and not reason:continue
        money_pages=list(dict.fromkeys(t[0] for t in parts if re.search('|'.join(VALUE_LABELS.values()),t[1])))
        locator='、'.join(money_pages[:3]) or next((t[0] for t in parts if '前序编号' in t[1]),parts[0][0])
        parent=None
        if result:
            kind,d,due,ref,amount=result
            if parents[kind]:
                options=c.execute("""select a.id from desk.case_action a where project_id=%s and upper(a.ref)=%s and kind=any(%s)
                   and file=any(%s) and day<=%s and (select decision from desk.case_step where subject=a.id order by rev desc limit 1)='通过'""",
                   (pid,ref,parents[kind],list(visible),d)).fetchall() if ref else []
                if len(options)!=1:
                    reason=kind+('缺少前序编号，请核对标的' if not ref else '前序编号未唯一匹配已通过的记录，复核后自动重试')
                else:parent=options[0][0]
        if reason:
            holds.add(f)
            c.execute("""insert into desk.register_hold as h(project_id,file,reason,locator)
                values(%s,%s,%s,%s) on conflict(file) do update set reason=excluded.reason,locator=excluded.locator
                where (h.reason,h.locator) is distinct from (excluded.reason,excluded.locator)""",(pid,f,reason,locator))
            continue
        owner=handler(operators,actor)
        added=c.execute("""insert into desk.case_action(project_id,id,author,kind,file,title,ref,note,locator,parent,amount,owner,day,due)
            values(%s,%s,'system_auto',%s,%s,%s,%s,'按原件自动登记，待复核',%s,%s,%s,%s,%s,%s)
            on conflict do nothing returning id""",(pid,uuid.uuid5(pid,'auto:'+str(f)),kind,f,name[:90],'AUTO-'+f.hex.upper(),locator,parent,amount,owner,d,due)).fetchone()
        if added and not owner:queue_assignment(c,pid,f,kind,name)
    c.execute("delete from desk.register_hold where project_id=%s and not(file=any(%s::uuid[]))",(pid,list(holds)))
