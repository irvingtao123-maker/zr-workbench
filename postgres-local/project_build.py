"""Derive local project records only from visible, current evidence."""
import psycopg
from local_project import check

def dispatch(c,pid):
    c.execute("""insert into desk.task_plan(project_id,task,rev,assignee,reason,file,claim_line,actor)
        select t.project_id,t.id,o.rev,a.login,'自动分派，请核对凭证和计算依据',s.file,l.id,'system_auto'
        from zr.task t join zr.object o on o.id=t.id
        cross join lateral (select login from desk.account where project_id=t.project_id
            and enabled and level='operator' order by login limit 1) a
        left join zr.line l on o.source_key='p7:'||l.sheet_id::text||':'||l.seq::text
        left join zr.sheet s on s.id=l.sheet_id
        where t.project_id=%s and o.source_key like 'p7:%%' and t.status='待办理'
        and not exists(select from desk.task_plan p where p.task=t.id) on conflict do nothing""",(pid,))

def progress(c,pid,phase,note):
    prev=c.execute('select rev,phase,actor from desk.project_progress where project_id=%s order by rev desc limit 1',(pid,)).fetchone()
    if prev and (prev[2]!='system_auto' or prev[1]>=phase):return
    c.execute("""insert into desk.project_progress(project_id,rev,phase,stage,note,actor)
        values(%s,%s,%s,'preparation',%s,'system_auto')""",(pid,prev[0]+1 if prev else 1,phase,note))

def advance(name,previous):
    check(name)
    import phase7
    with psycopg.connect(dbname=name) as c:
        pid,status=c.execute('select id,status from zr.project').fetchone()
        if status!='本地独立项目':raise ValueError('项目不匹配')
        if not c.execute("select pg_try_advisory_xact_lock(hashtext('project_builder'))").fetchone()[0]:return previous
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(pid),))
        c.execute('set local session authorization zr_extract')
        visible=frozenset(r[0] for r in c.execute('select v.id from zr.version v where not exists(select from zr.version n where n.prior=v.id)'))
        c.execute('reset session authorization')
        if not visible:
            return None
        fingerprint=(visible,c.execute("select count(*) from desk.case_step").fetchone(),c.execute('select count(*),max(created) from desk.extraction').fetchone(),tuple(c.execute("select login from desk.account where enabled and level='operator' order by login")))
        if fingerprint==previous:return previous
        c.execute("""insert into desk.account(login,secret,level,project_id,enabled)
            values('system_auto','!','reader',%s,false) on conflict do nothing""",(pid,))
        progress(c,pid,'s2','已收到案卷，自动开始资料建档。')
        import origins
        import desk_refresh
        desk_refresh.sync(c,pid,visible)
        book=origins.sync(c,pid,visible)
        if any(x.get('shares') for x in book['rows']):
            progress(c,pid,'s3','原件已关联，进入逐笔核对。未确认申报。')
        result=phase7.run(c,visible)
        if result.get('waiting'):return previous
        dispatch(c,pid)
        if result.get('rows') and not c.execute("""select from zr.line l where not exists
          (select from zr.calculation k where k.claim_line=l.id and k.file=any(%s) group by k.claim_line having count(distinct k.file)=2) limit 1""",(list(visible),)).fetchone():
            progress(c,pid,'s3',f"已按说明书建立{result['rows']}笔明细并重算利息，请核对证据与差异。尚未确认递交。")
        print('自动建档',result,flush=True)
        return fingerprint
