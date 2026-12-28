"""Dispatch review work only for uploads after activation. Keep originals and human work intact."""
import uuid
import psycopg
from psycopg.rows import dict_row
from live_evidence import identify
from center_parse import ENGINE

def sync(name,since):
    with psycopg.connect(dbname=name,row_factory=dict_row) as c:
        pid=c.execute('select id,lead from zr.project').fetchone()
        project=pid['id']
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(project),))
        ids=[r['id'] for r in c.execute("""select v.id from zr.version v join zr.object o on o.id=v.id
             where v.legacy_id is null and o.created_at>=%s and not exists(select from zr.version n where n.prior=v.id)
             and not exists(select from zr.object t where t.source_key='intake:'||v.id::text)""",(since,))]
        if not ids:return
        c.execute('set local session authorization zr_extract')
        files=c.execute("""select v.id,d.filename title,(select string_agg(x->>1,chr(10) order by n)
            from jsonb_array_elements(e.fragments) with ordinality p(x,n) where n<=120) excerpt
            from zr.version v join desk.extraction e on e.file=v.id and e.engine=%s and e.sha=v.sha256
            join zr.location d on d.file=v.id where v.id=any(%s)""",(ENGINE,ids)).fetchall()
        c.execute('reset session authorization')
        team=name=='zr_workbench' and c.execute("select to_regprocedure('hub.project_member()') member").fetchone()['member']
        for f in files:
            info=identify(f['excerpt'] or '')
            kind=info[0] if info else '资料'
            node={'补正':'claim-feedback','估值':'property-evidence','处置':'property-evidence','意见':'M41','程序':'claim-meeting'}.get(kind,'claim-filing')
            actor=None
            if team:
                actor=c.execute('''select d.actor as login from desk.delivery d
                  join lateral hub.cloud_account(d.subject::uuid) a on a.login=d.actor and a.project_id=d.project_id
                  where d.file=%s and d.project_id=%s and a.level in ('operator','lawyer')
                  order by d.created limit 1''',(f['id'],project)).fetchone()
            actor=actor or c.execute("""select login from desk.account where project_id=%s and enabled and level in ('operator','admin')
               order by login in (select actor from desk.delivery where file=%s) desc,level='operator' desc,login limit 1""",(project,f['id'])).fetchone()
            if not actor:continue
            key='intake:'+str(f['id'])
            task=uuid.uuid5(project,key)
            if not c.execute("insert into zr.object(id,project_id,kind,source_key) values(%s,%s,'task',%s) on conflict do nothing returning id",(task,project,key)).fetchone():continue
            title='核对'+kind+' · '+f['title'][:90]
            c.execute("insert into zr.task(id,project_id,title,step,owner,status) values(%s,%s,%s,'intake-review',%s,'待办理')",(task,project,title,pid['lead']))
            c.execute("""insert into desk.account(login,secret,level,project_id,enabled)
               values('system_auto','!','reader',%s,false) on conflict do nothing""",(project,))
            c.execute("insert into desk.task_node(project_id,task,node,actor) values(%s,%s,%s,'system_auto')",(project,task,node))
            c.execute("""insert into desk.task_plan(project_id,task,rev,assignee,reason,actor)
               values(%s,%s,1,%s,'上传后自动分派，待核对原件','system_auto')""",(project,task,actor['login']))

