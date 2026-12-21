"""Integration cases for test_cloud_bridge.py. No live cloud, external model, or persistent writes."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import cloud_oidc as oc
from threading import Barrier
from io import BytesIO
from unittest.mock import patch

import psycopg

import cloud_source
import cloud_worker
import service
from hub_sync import PROJECT


def exercise(c, sc, api, uid, manager, parallel, ephemeral, admin, operator, lawyer, reader, guest):
    assert c.info.dbname.startswith('zr_desk_test_') and c.info.dbname == sc.info.dbname
    c.execute('update hub.binding set checked=clock_timestamp(),healthy=true')
    members = c.execute('select members from hub.binding').fetchone()['members']
    acl = sorted(k for k, role in members.items() if role[0] in ('admin', 'lawyer'))
    original = '中融信托 示意甲1号 信托合同附页 第二条'.encode()
    revised = '中融信托 示意甲1号 信托合同附页 第三条'.encode()
    paths = {}

    def one(query, args=()):
        return c.execute(query, args).fetchone()

    def baseline():
        return (c.execute('select * from zr.line order by seq').fetchall(),
                one('select count(*) n from desk.fact_event'),
                one('select count(*) n from desk.current_amount'))

    def inventory():
        return one("""select (select count(*) from zr.version) versions,
          (select count(*) from zr.document) docs, (select count(*) from desk.content) bodies,
          (select count(*) from desk.cloud_archive) receipts,
          (select count(*) from desk.log where action='云盘确认归档') audits""")

    def path(fid):
        key = one('select id from hub.job where fid=%s', (fid,))['id']
        return 'cloud/input/' + str(key) + '/archive'

    def add(fid, body, allowed=acl):
        paths[fid] = body
        c.execute("""insert into hub.file values(%s,%s,%s,'v1',%s,%s,1,%s,'internal','正常',null)""",
                  (PROJECT, fid, '内部目录/' + fid + '.txt', len(body), sha256(body).hexdigest(), allowed))
        return path(fid)

    def replace(fid, body):
        paths[fid] = body
        c.execute("""update hub.file set rev=rev+1,etag='v'||(rev+1),sha=%s,bytes=%s
                     where fid=%s""", (sha256(body).hexdigest(), len(body), fid))
        return path(fid)

    def upload(body, previous):
        base = 'http://' + service.host
        res = service.app.test_client().post('/api/upload', base_url=base,
                headers={'Origin':base, 'Authorization':'Bearer ' + operator},
                data={'prior':previous, 'file':(BytesIO(body), '单独补传.txt')})
        assert res.status_code == 200
        return res.json['file']

    def read(r, subject=None, probe=False, write=False, *, archive=False):
        if subject:
            assert archive and subject == uid and write
        if not probe:
            return paths[r['fid']]

    bills = one('select seq,label,amount,principal,interest,fee from zr.line where seq=23')

    def complete():
        def offline(*args, **kwargs):
            raise AssertionError('attempted inference')
        assert cloud_worker.run_one(sc, read, lambda _: [bills], offline)

    def payload(view):
        return dict(rev=view['rev'], sha=view['sha'], prior=view['prior'], confirm=True)

    assert not one("""select has_table_privilege('zr_web','desk.cloud_archive','select,insert,update,delete')
                    or has_table_privilege('zr_reader','desk.cloud_archive','select') unsafe""")['unsafe']
    import auto_copy
    from test_filing import cases
    cases()
    first='中融信托 民事起诉状 原告 被告 诉讼请求 甲'.encode()
    second='中融信托 民事起诉状 原告 被告 诉讼请求 乙'.encode()
    auto=add('自动归档',first)
    complete()
    row=sc.execute('select * from hub.auto_candidate()').fetchone()
    assert row and row['decision']['code']=='0402'
    c.execute("update hub.binding set healthy=false")
    assert not auto_copy.process(sc,read)
    c.execute("update hub.binding set healthy=true,checked=clock_timestamp()")
    assert not auto_copy.process(sc,lambda *a,**kw:b'wrong')
    auto_copy.retry.clear()
    def revoked(*a,**kw):
        if kw.get('probe'):c.execute("update hub.binding set epoch=epoch+1")
        return read(*a,**kw)
    assert not auto_copy.process(sc,revoked)
    auto_copy.retry.clear()
    assert auto_copy.process(sc,read) and not auto_copy.process(sc,read)
    with patch('cloud_source.read',side_effect=read):first_id=api(auto,manager)['file']
    assert api('files/'+first_id,manager)==first
    auto=replace('自动归档',second)
    complete()
    assert auto_copy.process(sc,read)
    with patch('cloud_source.read',side_effect=read):next_id=api(auto,manager)['file']
    assert next_id!=first_id and api('files/'+next_id,manager)==second
    assert api('files/'+next_id+'/history',manager)['versions'][0]['prior']==first_id
    add('重复归档',second)
    complete()
    assert not auto_copy.process(sc,read)
    c.execute("update hub.file set acl='{}',state='已移出' where fid in ('自动归档','重复归档')")
    print('PASS automatic filing, stale permission, changed data, repeat, version chain and duplicate')
    before = baseline()
    counts = inventory()
    p = add('项目附页', original)
    with patch('cloud_source.read', side_effect=read) as stub:
        assert not api(p, manager)['allowed']
        complete()
        assert set(api(p, lawyer)) == {'allowed', 'reason'}
        api(p, admin, code=404)
        assert not api(p, operator)['allowed']
        for who in [reader, guest]:
            api(p, who, code=403)
        for who in [admin, operator, lawyer, reader, guest]:
            api(p, who, {}, 403)
        assert not stub.called
        view = api(p, manager)
        assert view['allowed'] and view['mode'] == 'new' and not view['prior'] and not view['file']
        assert '内部目录' not in str(view) and uid not in str(view)
        body = payload(view)
        for bad in ({}, dict(body, confirm=False), dict(body, confirm=1), dict(body, rev=True),
                    dict(body, extra='x'), dict(body, prior='bad')):
            api(p, manager, bad, 400)
        api(p, manager, dict(body, rev=2), 409)
        api(p, manager, dict(body, sha='0' * 64), 409)
        api(p, manager, dict(body, prior='00000000-0000-0000-0000-000000000001'), 409)
        with patch('cloud_source.read', return_value=b'corrupt'):
            api(p, manager, body, 409)
        with patch('cloud_source.read', side_effect=cloud_source.Unavailable()):
            api(p, manager, code=409)
            api(p, manager, body, 409)
        with patch('cloud_source.read', side_effect=[original, cloud_source.Unavailable()]):
            api(p, manager, body, 409)
        assert inventory() == counts
        with patch('cloud_oidc.graph', side_effect=[uid, 'revoked-at-source']):
            api(p, ephemeral, body, 401)
        api(p, ephemeral, code=401)
        api('logout', ephemeral, {})
        assert inventory() == counts

        def on_final_probe(*args, **kwargs):
            if kwargs['probe']:
                c.execute("update hub.binding set checked=clock_timestamp()-interval '160 seconds'")
            return read(*args, **kwargs)

        with patch('cloud_source.read', side_effect=on_final_probe):
            api(p, manager, body, 409)
        c.execute('update hub.binding set checked=clock_timestamp()')
        assert inventory() == counts
        c.execute("update hub.file set visibility='submission' where fid='项目附页'")
        assert not api(p, manager)['allowed']
        api(p, manager, body, 409)
        c.execute("update hub.file set visibility='internal' where fid='项目附页'")
        locked = add('限阅件', '中融信托 限阅件'.encode(), [uid])
        complete()
        deny = api(locked, manager)
        assert not deny['allowed'] and set(deny) == {'allowed', 'reason'}
        api(locked, manager, dict(body, sha=sha256(paths['限阅件']).hexdigest()), 409)
        trial = add('项目附件', '中融信托 试用'.encode())
        complete()
        assert set(api(trial, manager)) == {'allowed', 'reason'}
        assert inventory() == counts
        print('PASS manager only, fresh source, trial/limited scopes, explicit consent, wrong hash and rollback')

        revoked = add('不同文件', '中融信托 项目说明所附材料'.encode())
        complete()
        consent = payload(api(revoked, manager))

        def revoke_after_copy(*args, **kwargs):
            if kwargs['probe']:
                c.execute("update hub.file set acl='{}' where fid='不同文件'")
            return read(*args, **kwargs)

        with patch('cloud_source.read', side_effect=revoke_after_copy):
            api(revoked, manager, consent, 409)
        api(revoked, manager, code=404)
        assert inventory() == counts

        # Both distinct sessions have loaded the same job before either gets the write lock.
        barrier = Barrier(2, timeout=8)

        def wait_for_peer(*args, **kwargs):
            if not kwargs['probe']:
                barrier.wait()
            return read(*args, **kwargs)

        def submit(token):
            origin = oc.ORIGIN
            client = service.app.test_client()
            # A legitimate browser request carries both the bearer and its browser cookie.
            browser = oc.ACTIVE[sha256(token.encode()).hexdigest()][-1]
            client.set_cookie(oc.SSO_BROWSER, browser, domain='localhost')
            response = client.post('/api/' + p, base_url=origin + oc.PREFIX, json=body,
                headers={'Origin':origin, 'Authorization':'Bearer ' + token})
            assert response.status_code == 200, response.status_code
            return response.json

        with patch('cloud_source.read', side_effect=wait_for_peer), ThreadPoolExecutor(2) as pool:
            first, replay = sorted(pool.map(submit, [manager, parallel]), key=lambda r: r['reused'])
        assert not first['reused'] and replay == dict(first, reused=True)
        assert inventory() == {k: v + 1 for k, v in counts.items()}
        print('PASS in-flight ACL withdrawal rollback and simultaneous independent confirmations, one copy / one receipt')
        file = first['file']
        assert first == dict(file=file, edition=1, mode='new', reused=False, superseded=False)
        got = api(p, manager)
        assert got['file'] == file and not got['allowed'] and not got['superseded']
        assert api(p, manager, body) == dict(first, reused=True)
        assert inventory() == {k: v + 1 for k, v in counts.items()}
        assert one("""select 1 from desk.cloud_archive where file=%s and path='内部目录/项目附页.txt'
                      and subject=%s and mode='new' and rev=1 and sha=%s""", (file, uid, body['sha']))
        for who in [manager, lawyer, operator, admin]:
            assert api('files/' + file, who) == original
        for who in [reader, guest]:
            api('files/' + file, who, code=403)
        assert any(x['id'] == file for x in api('tasks/options', manager)['files'])
        assert not api('files/' + file + '/history', manager)['links']
        assert baseline() == before
        # Explicit registration is a second, separate action. It creates an unreviewed citation only.
        target = one("""select l.id::text,o.rev from zr.line l join zr.object o on o.id=l.id where l.seq=23""")
        link = dict(target=target['id'], rev=target['rev'], locator='第二条', purpose='核对条款')
        api('files/' + file + '/link', manager, link)
        assert one("select status from zr.citation c join zr.anchor a on a.id=c.anchor_id where a.file=%s",
                   (file,))['status'] == '待核读'
        count = inventory()
        c.execute("update hub.file set path='目录/另名.txt' where fid='项目附页'")
        complete()
        api(p, manager, body, 404)
        assert api(path('项目附页'), manager)['file'] == file
        assert inventory() == count

        copy = add('另存件', original)
        complete()
        same = api(copy, manager)
        assert same['allowed'] and same['mode'] == 'reuse' and same['prior'] == file
        assert api(copy, manager, payload(same)) == dict(first, mode='reuse', reused=True)
        assert inventory()['versions'] == count['versions']
        other = replace('另存件', '中融信托 不同附页'.encode())
        complete()
        assert not api(other, manager)['allowed']

        latest = replace('项目附页', revised)
        complete()
        next_view = api(latest, manager)
        assert next_view['allowed'] and next_view['mode'] == 'version' and next_view['prior'] == file
        api(latest, manager, body, 409)
        api(latest, manager, dict(payload(next_view), prior=None), 409)
        second = api(latest, manager, payload(next_view))
        new = second['file']
        assert new != file and second['edition'] == 2
        assert api(latest, manager, payload(next_view)) == dict(second, reused=True)
        assert api('files/' + new, lawyer) == revised and api('files/' + file, lawyer) == original
        history = api('files/' + new + '/history', manager)
        assert [(v['file'], v['citations']) for v in history['versions']] == [(new, 0), (file, 1)]
        api('files/' + file + '/link', manager, link, 409)
        selectable = {x['id'] for x in api('tasks/options', manager)['files']}
        assert new in selectable and file not in selectable
        upload('本机补交第三版'.encode(), new)
        assert api(latest, manager)['superseded']
        api(latest, manager, payload(next_view), 409)
        newer = replace('项目附页', '中融信托 来源再有更改'.encode())
        complete()
        assert not api(newer, manager)['allowed']
        c.execute("update hub.file set acl='{}',state='已移出' where fid='项目附页'")
        api(newer, manager, code=404)
        assert api('files/' + new, operator) == revised
        assert baseline() == before and len(before[0]) == 30
        try:
            c.execute("delete from desk.cloud_archive where file=%s", (file,))
        except psycopg.errors.RaiseException:
            pass
        else:
            raise AssertionError('mutable archive record')
        print('PASS atomic confirmation, repeat, rename, deduplication, evidence, new edition, local conflict, '
              'retention and 30 claims unchanged')


def check_reader_policy():
    """Run the exact generated reader offline with an in-memory source, never Docker."""
    import hashlib
    from contextlib import redirect_stdout
    from types import SimpleNamespace
    from io import TextIOWrapper

    raw = b'internal copy'
    row = dict(scope=['project', 'space', 'root', 'service'], fid='1', path="proof's copy.txt",
               etag='original', bytes=len(raw), sha=sha256(raw).hexdigest())
    members = [dict(id='principal', role='admin'), dict(id='peer', role='lawyer'),
               dict(id='service', role='admin')]
    policy = dict(visibility='internal')
    access = dict(principal='manager', peer='editor', service='manager')
    member_check = lambda _db, user, _pid: [dict(access=access[user['id']], archived=False)]
    managed = SimpleNamespace(valid_name=lambda name: bool(name), _policy=lambda *_: policy,
                              _visible=lambda *_: True, business=SimpleNamespace(_projects=member_check))
    item = dict(id='1', name=row['path'], etag='original', size=len(raw))
    space = SimpleNamespace(_entries=lambda _: [], _children=lambda *_: ([], [item]),
                            _open=lambda *_: BytesIO(raw))
    db = SimpleNamespace(execute=lambda _: members)

    def local_reader(args, *, input, **kwargs):
        # The prelude is replaced by the mock below, no real source credentials are loaded.
        env = dict(m=managed, db=db, space=space, scope=row['scope'], binding=lambda: row['scope'],
                   pid='project', hashlib=hashlib)

        def require(ok):
            if not ok:
                raise ValueError('denied')

        env['require'] = require
        sink = TextIOWrapper(BytesIO())
        try:
            with redirect_stdout(sink):
                exec(compile(input, '<offline source policy>', 'exec'), env)
            return SimpleNamespace(returncode=0, stdout=sink.buffer.getvalue())
        except ValueError:
            return SimpleNamespace(returncode=1, stdout=b'')

    def blocked(subject='principal'):
        try:
            cloud_source.read(row, subject, write=True, archive=True)
        except cloud_source.Unavailable:
            return
        raise AssertionError('unexpected permission')

    with patch('cloud_source.ROOT') as root, patch('cloud_source.subprocess.run', side_effect=local_reader):
        (root / 'cloud_reader.py').read_text.return_value = ''
        assert cloud_source.read(row, 'principal', write=True, archive=True) == raw
        cloud_source.read(row, 'principal', probe=True, write=True, archive=True)
        assert cloud_source.read(row, 'peer', write=True) == raw
        for subject in [None, 'service', 'peer', 'stranger']:
            blocked(subject)
        access['principal'] = 'editor'
        blocked()
        access['principal'] = 'manager'
        policy['visibility'] = 'submission'
        blocked()
        policy['visibility'] = 'internal'
        managed._visible = lambda user, _: user['id'] != 'peer'
        blocked()
        managed._visible = lambda *_: True
        item['etag'] = 'changed'
        blocked()
        item['etag'] = 'original'

        def drop_permission(*_):
            access['principal'] = 'viewer'
            return BytesIO(raw)

        space._open = drop_permission
        blocked()
    print('PASS managed source policy before and after reads, live role downgrade, internal visibility, stale ETag')


if __name__ == '__main__':
    check_reader_policy()
