"""Local database transaction signal and typed automatic register entries."""
import datetime,re,uuid
from flask import g,abort

def prepare(c):
    import meeting_flow
    meeting_flow.prepare(c)
    c.execute("""create table if not exists desk.refresh_tick(n bigint primary key);
      insert into desk.refresh_tick select 0 where not exists(select from desk.refresh_tick);
      grant select on desk.refresh_tick to zr_web;
      create or replace function desk.signal_update() returns trigger language plpgsql security definer
      set search_path=pg_catalog as $$begin update desk.refresh_tick set n=n+1;return null;end$$""")
    for table in ('zr.version','desk.delivery','desk.removal','desk.extraction','desk.origin_record','zr.line','zr.task','desk.case_action','desk.case_step','desk.project_progress','desk.task_plan','desk.follow_activity','desk.follow_log','desk.minutes_ai'):
        c.execute(f"""create or replace trigger signal_update after insert or update or delete on {table}
                      for each statement execute function desk.signal_update()""")

def tick():
    if not hasattr(g,'shadow'):abort(403)
    return dict(rev=str(g.c.execute('select n from desk.refresh_tick').fetchone()['n']))

def read(text):
    s=re.sub(r'\s+','',text)
    if re.search('草稿|作废|示例|撤销|模板',s):return
    m=re.search(r'(会议通知|授权委托书|调查记录|资产评估报告|资产处置协议|律师意见书|法律意见书)',s[:90])
    if not m:return
    kind={'授权委托书':'委托授权','资产评估报告':'评估','资产处置协议':'处置成交','律师意见书':'律师意见','法律意见书':'律师意见'}.get(m[1],m[1])
    def day(label):
        dates=set(re.findall('(?:'+label+r')[:：]?(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})',s))
        if len(dates)==1:
            try:return datetime.date(*map(int,dates.pop()))
            except ValueError:pass
    d=day('签署日期|出具日期|通知日期|调查日期|委托日期|评估日期|成交日期')
    deadline=day('会议时间|会议日期|召开日期') if kind=='会议通知' else None
    if not d or d>datetime.date.today() or (kind=='会议通知' and (not deadline or deadline<d)):return
    parent=re.search(r'前序编号[:：]([A-Za-z0-9_-]{3,64})',s)
    amount=None
    if kind in ('评估','处置成交'):
        vals=set(re.findall(r'(?:评估金额|成交金额|处置金额)[:：]([0-9]{1,16}(?:\.\d{1,2})?)元',s))
        if len(vals)!=1 or float(next(iter(vals)))<=0:return
        amount=vals.pop()
    return kind,d,deadline,parent[1] if parent else None,amount

def sync(c,pid,visible):
    from practice import KINDS
    who=c.execute("select login from desk.account where enabled and level='operator' and project_id=%s order by login limit 2",(pid,)).fetchall()
    if len(who)!=1:return
    for f,name,text in c.execute("""select v.id,d.title,
        (select string_agg(x->>1,chr(10) order by n) from jsonb_array_elements(e.fragments) with ordinality t(x,n) where n<=160)
        from zr.version v join zr.document d on d.id=v.doc join desk.extraction e on e.file=v.id and e.sha=v.sha256
        where v.id=any(%s) and not exists(select from desk.case_action a where a.file=v.id)""",(list(visible),)):
        result=read(text or '')
        if not result:continue
        kind,d,due,ref,amount=result
        parent=None
        if KINDS[kind]:
            if not ref:continue
            options=c.execute("""select a.id from desk.case_action a where project_id=%s and ref=%s and kind=any(%s)
               and file=any(%s) and day<=%s and (select decision from desk.case_step where subject=a.id order by rev desc limit 1)='通过'""",
               (pid,ref,KINDS[kind],list(visible),d)).fetchall()
            if len(options)!=1:continue
            parent=options[0][0]
        c.execute("""insert into desk.case_action(project_id,id,author,kind,file,title,ref,note,locator,parent,amount,owner,day,due)
            values(%s,%s,'system_auto',%s,%s,%s,%s,'按原件自动登记，待复核','正文',%s,%s,%s,%s,%s)
            on conflict do nothing""",(pid,uuid.uuid5(pid,'auto:'+str(f)),kind,f,name[:90],'AUTO-'+f.hex,parent,amount,who[0][0],d,due))

