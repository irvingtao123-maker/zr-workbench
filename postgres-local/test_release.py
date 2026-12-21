import time
from concurrent.futures import ThreadPoolExecutor
import psycopg
import schema_release as release

def migrate_test(c):
    assert c.info.dbname.startswith('zr_desk_test_')
    before=c.execute("select to_regclass('desk.cloud_archive')").fetchone()[0]
    count=c.execute("select count(*) from desk.schema_release").fetchone()[0] if before else 0
    class Rollback(Exception):pass
    try:
        with c.transaction():
            release.ensure_schema(c)
            assert c.execute("select to_regclass('desk.cloud_archive')").fetchone()[0]
            raise Rollback
    except Rollback:pass
    assert before==c.execute("select to_regclass('desk.cloud_archive')").fetchone()[0]
    assert release.ensure_schema(c)==len(release.MIGRATIONS)-count
    assert release.ensure_schema(c,check=True)==release.ensure_schema(c)==0
    for change in ["update desk.schema_release set digest=repeat('0',64)",'drop index desk.cloud_archive_version']:
        try:
            with c.transaction():
                c.execute(change)
                release.ensure_schema(c)
        except RuntimeError as e:
            assert '不一致' in str(e)
        else:raise AssertionError('未发现版本或结构漂移')
    assert release.ensure_schema(c,check=True)==0
    print('PASS migrations rollback, replay, checksum, index drift, grants')

def check(app,origin,tokens):
    import desk_http
    from unittest.mock import patch
    client=app.test_client()
    assert client.get('/api/healthz',base_url='http://localhost').status_code==403
    with patch.object(desk_http,'expected',return_value=[]):
        r=client.get('/api/healthz',base_url=origin)
        assert r.status_code==503 and r.json=={'ready':False}
    r=client.get('/api/healthz',base_url=origin)
    assert r.status_code==200 and r.json=={'ready':True}
    def fetch(idx):
        c=app.test_client()
        t=time.perf_counter()
        r=c.get('/api/home',base_url=origin,headers={'Authorization':'Bearer '+tokens[idx%len(tokens)]})
        elapsed=(time.perf_counter()-t)*1000
        assert r.status_code==200 and r.headers['Cache-Control']=='no-store'
        assert r.headers['X-Request-ID'] and len(r.headers['X-Request-ID'])==24
        return elapsed,r.headers['X-Request-ID']
    with ThreadPoolExecutor(4) as pool:results=list(pool.map(fetch,range(60)))
    ms=sorted(t for t,i in results)
    assert len(set(i for t,i in results))==60
    print('PASS health, request IDs, home n=60 concurrency=4 p50=%dms p95=%dms max=%dms'%(ms[29],ms[56],ms[-1]))
