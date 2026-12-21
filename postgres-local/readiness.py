"""Local, read-only release check. Never logs in, modifies accounts or sends data externally."""
from pathlib import Path
import json,urllib.request,urllib.error,hashlib,psycopg
from pp_batch import BASE
def verify():
    request=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    pages={}
    for key in ['','admin','local','signed-out','practice.js','desk.js','desk.css','cloud.js','flow.js','api/trace','api/trace/scope','api/cloud','api/cloud/pending','api/tasks/options','api/list/tasks','api/cloud/input','api/cloud/claim/23','api/home','api/project-progress','api/intake','api/procedure','api/board','api/releases','api/pp/empty','api/govern','api/center','api/govern?view=review','api/center?view=review']:
        try:
            with request.open('http://127.0.0.1:19312/'+key,timeout=5) as r:
                assert not key.startswith('api/') and r.read()==Path('desk.html' if key in ('','admin','local','signed-out') else key).read_bytes()
                pages[key or '/']=r.status
        except urllib.error.HTTPError as e:
            assert e.code==401 and key.startswith('api/')
            pages[key]=e.code
    with request.open('http://127.0.0.1:19312/api/healthz',timeout=5) as r:
        assert json.load(r)=={'ready':True} and len(r.headers['X-Request-ID'])==24
        pages['api/healthz']=r.status
    with request.open('http://127.0.0.1:19312/api/opencloud/ready',timeout=5) as r:
        ready=json.load(r)
        assert list(ready)==['ready'] and isinstance(ready['ready'],bool)
        pages['api/opencloud/ready']=r.status
    with psycopg.connect() as c:
        c.execute('set transaction isolation level repeatable read read only')
        assert c.execute("select relrowsecurity from pg_class where oid='desk.task_plan'::regclass").fetchone()==(True,)
        assert c.execute("select relrowsecurity from pg_class where oid='desk.project_progress'::regclass").fetchone()==(True,)
        for table in ('desk.follow_activity','desk.follow_source','desk.task_node','desk.case_material'):
            assert c.execute('select relrowsecurity from pg_class where oid=%s::regclass',(table,)).fetchone()==(True,)
        t=c.execute("""select (select count(*) from desk.account where enabled),
           (select count(*) from hub.principal),(select count(*) from desk.case_action),
           (select count(*) from desk.fact_event),(select count(*) from desk.shared),
           (select count(*) from desk.statement),(select count(*) from desk.follow_link),
           (select count(*) from desk.box_event),(select count(*) from desk.pp_page),
           (select count(*) from desk.cross_link l join desk.fact_source a on a.id=l.source and a.fingerprint=l.fingerprint where version='terms-2'),
           (select count(*) from desk.anchor_check where candidate in (select id from desk.fact_source)),
           (select count(*) from hub.file where state='正常' and local_id is null),
           (select count(*) from hub.binding where healthy and checked>now()-interval '150 seconds')""").fetchone()
        counts=dict(zip('enabled_users mapped_users cases fact_reviews shares statements assignments box_events page_copies cross_groups anchors unregistered healthy_recent_sources'.split(),t))
        if c.execute("select to_regclass('desk.model_review')").fetchone()[0]:
            from semantic_worker import enabled,active_model_count
            import subprocess
            counts['model_rows']=active_model_count(c)
            counts['new_versions']=c.execute('select count(*) from zr.version where legacy_id is null').fetchone()[0]
            counts['increment_enabled']=enabled('increment')
            pid=(BASE/'center.pid').read_text().strip()
            counts['processor_running']=pid in subprocess.run(['lsof','-t',str(BASE/'center.lock')],capture_output=True,text=True).stdout.split()
            counts['processor_running'] &= 'center_worker.py watch' in subprocess.run(['ps','-p',pid,'-o','command='],capture_output=True,text=True).stdout
        counts['cloud_signin_ready']=ready['ready']
        counts['admin_enabled']=c.execute("select enabled from desk.account where login='admin'").fetchone()[0]
        counts['active_cloud_sessions']=c.execute("select count(*) from desk.session s join hub.signin i using(login) where s.expires>now()").fetchone()[0]
        counts['protected']=c.execute('select count(*) from hub.protected').fetchone()[0]
        counts['active_catalog']=c.execute("select count(*) from hub.file where state='正常'").fetchone()[0]
        counts['cloud_job_states']=dict(c.execute('select state,count(*) from hub.job group by state').fetchall())
        counts['opinion_history']=c.execute('select count(*) from hub.opinion_history').fetchone()[0]
        counts['orphan_cloud_jobs']=c.execute("""select count(*) from hub.job j left join hub.file f
         using(project_id,fid,rev,sha,path,bytes,etag) where f.fid is null or f.state<>'正常' or f.local_id is not null
         or cardinality(f.acl)=0""").fetchone()[0]
        for name,entry in [('cloud','hub_sync.py'),('cloud-input','cloud_worker.py')]:
            pid=(BASE/(name+'.pid')).read_text().strip()
            locked=pid in subprocess.run(['lsof','-t',str(BASE/(name+'.lock'))],capture_output=True,text=True).stdout.split()
            counts[name+'_running']=locked and entry+' watch' in subprocess.run(['ps','-p',pid,'-o','command='],capture_output=True,text=True).stdout
        from schema_release import ensure_schema
        ensure_schema(c,check=True)
        counts['lawyers']=c.execute("select count(*) from desk.account where level='lawyer' and enabled").fetchone()[0]
        counts['cloud_archives']=c.execute("select count(*) from desk.cloud_archive").fetchone()[0]
        counts['schema']=c.execute("select max(version) from desk.schema_release").fetchone()[0]
        checked=c.execute("select now()::text").fetchone()[0]
    from release_manifest import ensure_release, inventory
    ensure_release()
    hashes=inventory()['files']
    print(checked,counts)
    Path('local-readiness.json').write_text(json.dumps(dict(time=checked,urls=pages,counts=counts,hashes=hashes),indent=2))
if __name__=='__main__':verify()
