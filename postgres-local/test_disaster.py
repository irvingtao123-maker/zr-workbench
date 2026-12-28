"""No live connections or project data. Temporary synthetic PostgreSQL clusters only."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import disaster as d
import disaster_db as db


class Safety(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir='/private/tmp')))
        self.base = self.temp/'home'
        self.base.mkdir(mode=0o700)
        self.work = self.temp/'workspace'
        self.repo = d.Repository(self.base, self.work)
        self.stack.enter_context(patch.object(d,'ORIGINALS',('synthetic',)))
        self.stack.enter_context(patch.object(d,'archive_root',return_value=self.work))
        self.orig = d.ORIGINALS[0] + '/合成文件'
        self.work.mkdir()
        (self.work/d.ORIGINALS[0]).mkdir()
        (self.work/self.orig).write_bytes(b'PRIVATE_SYNTHETIC')
        self.item = dict(sha=hashlib.sha256(b'PRIVATE_SYNTHETIC').hexdigest(), size=17)
        self.stack.enter_context(patch.object(d, 'dependencies', return_value={'external': {}}))

    def test_no_traversal_or_symlinks(self):
        for invalid in ('/tmp/file', 'etc/../a', '.', '..'):
            with self.assertRaises(d.Failure), d.source(self.work, invalid):
                self.fail('must never open')
        (self.work/'bad').symlink_to(self.work/self.orig)
        (self.work/'evil').symlink_to(self.work/d.ORIGINALS[0])
        for invalid in ('bad', 'evil/合成文件'):
            with self.assertRaises(OSError), d.source(self.work, invalid):
                self.fail('must never open')

    def test_key_lost_and_symlink(self):
        with self.repo.opened(True) as r:
            with d.source(self.work, self.orig) as f:
                self.assertTrue(r.store(self.item, f))
                self.assertFalse(r.store(self.item, f))
            with self.assertRaises(BlockingIOError), d.Repository(self.base, self.work).opened(True):
                self.fail()
        self.repo.secret.rename(self.base/'other')
        with self.assertRaisesRegex(d.Failure, 'key_missing'), self.repo.opened(True):
            self.fail()
        self.repo.secret.symlink_to(self.base/'other')
        with self.assertRaisesRegex(d.Failure, 'unsafe_file'), self.repo.opened(True):
            self.fail()

    def test_stage_integrity_and_space(self):
        with self.repo.opened(True) as r:
            with self.assertRaisesRegex(d.Failure, 'bad_id'):
                r.read('../a')
            with self.assertRaisesRegex(d.Failure, 'space_reserve'), patch.object(d, 'RESERVE', 2**62):
                r.backup()
            with d.source(self.work, self.orig) as f:
                r.store(self.item, f)
            path = r.object(self.item)
            data = path.read_bytes()
            self.assertNotIn(b'PRIVATE_SYNTHETIC', data)
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.assertRaises(d.InvalidTag):
                d.decrypt(r.key, path.name, path)

    def test_same_second_uses_manifest_time_not_random_suffix(self):
        stamp='20261227T140000Z-'
        with self.repo.opened(True) as r:
            def snapshot(suffix,seconds):
                name=stamp+suffix*12
                data=dict(format=1,id=name,database=self.item,originals=[],programs=[],
                          dependencies=dict(external={}),created=seconds,tables={},uploads=0,cloud_unlinked=0)
                with d.publish(r.index/(name+'.enc')) as dest:
                    d.encrypt(r.key,name,d.io.BytesIO(json.dumps(data).encode()),dest)
                return name
            with d.source(self.work,self.orig) as f:r.store(self.item,f)
            snapshot('f',1798380000.01)
            newest=snapshot('0',1798380000.89)
            with patch.object(d.time,'time',return_value=1798380010):
                self.assertEqual(r.latest(24)['id'],newest)
                snapshot('1',1798380000.89)
                with self.assertRaisesRegex(d.Failure,'ambiguous_snapshot_time'):r.latest(24)

    def test_legacy_can_verify_but_not_restore(self):
        name = '20260101T000000Z-123456789abc'
        with self.repo.opened(True) as r:
            with d.source(self.work,self.orig) as f:
                r.store(self.item,f)
            old = dict(format=1, id=name, database=self.item, originals=[], programs=[],
                       dependencies=dict(external={}),created=time.time(),tables={},uploads=0,cloud_unlinked=0)
            with d.publish(r.index/(name+'.enc')) as dest:
                d.encrypt(r.key,name,d.io.BytesIO(json.dumps(old).encode()),dest)
            data,digest = r.read(name)
            r.check(data)
            self.assertTrue(r.latest(24)['legacy'])
            self.assertEqual(r.latest(24)['state'],'stale')
            with self.assertRaisesRegex(d.Failure,'legacy_controls_verify_only'):
                r.restore(name,digest)

    def test_permissions(self):
        self.base.chmod(0o750)
        with self.assertRaisesRegex(d.Failure, 'unsafe_directory'), self.repo.opened(True):
            self.fail()

    def test_legacy_runtime(self):
        folder = self.work/'postgres-local'
        folder.mkdir()
        for name in ('db','service.py','desk.html','desk.js','desk.css','disaster.py',
                     'disaster_db.py','milestones.json','local_roots.py','origin_register.py'):
            (folder/name).write_bytes(b'dummy')
        with patch.object(d,'LEGACY',True):
            names = list(d.runtime(self.work))
            self.assertIn('postgres-local/local_roots.py', names)
            self.assertIn('postgres-local/origin_register.py', names)
            self.assertTrue(all(f'{d.LEGACY_SUPPORT}/{n}' in names for n in d.LEGACY_FILES))
            # These are transitive imports of scan_local, center_parse and claims.
            # The previous four-file snapshot passed integrity but could not boot.
            for filename in ('redacted_copy.py','case_reading.py','local_case.py','case_evidence.py','scan_text.swift'):
                self.assertIn(f'{d.LEGACY_SUPPORT}/{filename}', names)
            self.assertNotIn(f'{d.LEGACY_SUPPORT}/pages.json', names)

    def test_older_manifest_without_dependency_verifies_but_requires_new_backup(self):
        # A valid format-4 archive made before local helper imports were included.
        folder=self.work/'postgres-local'
        folder.mkdir()
        for name in ('db','service.py','desk.html','desk.js','desk.css','disaster.py','disaster_db.py','milestones.json'):
            (folder/name).write_bytes(b'dummy')
        name='20261226T000000Z-123456789abc'
        with patch.object(d,'LEGACY',True), self.repo.opened(True) as r:
            with d.source(self.work,self.orig) as f:r.store(self.item,f)
            known=[dict(path=k,**self.item) for k in d.runtime(self.work)
                   if k!=d.LEGACY_SUPPORT+'/local_case.py']
            old=dict(format=d.FORMAT,id=name,database=self.item,originals=[],programs=known,
                     dependencies=dict(external={}),created=time.time(),tables={},uploads=0,
                     cloud_unlinked=0,projects={},registry=[])
            with d.publish(r.index/(name+'.enc')) as out:
                d.encrypt(r.key,name,d.io.BytesIO(json.dumps(old).encode()),out)
            data,_=r.read(name)
            r.check(data)
            self.assertEqual(r.latest(24)['state'],'stale')

    def test_policy_equivalence_preserves_actor_project_and_kind(self):
        predicate='(a.project_id = asset_binding.project_id) AND (a.id = asset_binding.subject)'
        suffix=" AND (a.kind = '调查记录'::text) AND (a.author = actor)"
        key=('desk','asset_binding','binding_add','PERMISSIVE',['zr_web'],'INSERT',None)
        flat=(*key,predicate+suffix)
        grouped=(*key,'('+predicate+')'+suffix)
        self.assertEqual(db.binding_policy(flat),grouped)
        self.assertEqual(db.binding_policy(grouped),grouped)
        for before,after in [('AND','OR'),('project_id','id'),('调查记录','其他'),('actor','another')]:
            self.assertNotEqual(db.binding_policy((*key,flat[-1].replace(before,after))),grouped)
        unrelated=('other',*flat[1:])
        self.assertEqual(db.binding_policy(unrelated),unrelated)

    def test_unowned_historical_trial_is_not_reactivated(self):
        name = 'zr_project_0123456789ab'
        path = self.base/'projects'/name
        path.mkdir(parents=True)
        (path/'登录.json').write_text('excluded')
        (path/'trial').touch()
        self.assertEqual(d.registry(self.base,[name]), {f'projects/{name}/trial':b''})
        (path/'work-project').touch()
        with self.assertRaisesRegex(d.Failure,'missing_owner'):
            d.registry(self.base,[name])

    def test_registry_allowlist_and_scope(self):
        name = 'zr_project_0123456789ab'
        path = self.base/'projects'/name
        path.mkdir(parents=True)
        (path/'登录.json').write_text('excluded')
        (path/'owner.json').write_text('{"login":"handler","cloud":true}')
        (path/'trial').touch()
        (path.parent/'active-project').write_text(name)
        self.assertEqual(len(d.registry(self.base, [name])), 3)
        with self.assertRaisesRegex(d.Failure, 'missing_project_database'):
            d.registry(self.base, [])
        with self.assertRaisesRegex(d.Failure, 'unexpected_project'):
            d.registry_paths(['../unsafe'])
        (path/'owner.json').write_text('{"login":"handler","cloud":true,"secret":"excluded"}')
        with self.assertRaisesRegex(d.Failure, 'invalid_owner'):
            d.registry(self.base, [name])

    def test_isolated_projects(self):
        p = self.work/'postgres-local'
        p.mkdir()
        for name in ('db','service.py','desk.html','desk.js','desk.css','disaster.py','disaster_db.py',
                     'milestones.json','origin_inputs.py','origin_register.py'):
            (p/name).write_bytes(b'dummy')
        name = 'zr_project_0123456789ab'
        with db.isolated(self.base), db.connection(self.base, 'postgres') as admin:
            with db.connection(self.base) as main:
                main.execute("""
                    create role zr_owner nologin; create role zr_reader nologin; create role zr_operator nologin;
                    create role zr_web login; create role zr_extract login; create role zr_sync login;
                    create schema zr; create schema desk; create schema hub;
                    create table desk.session(digest text); insert into desk.session values ('expires');
                    create table desk.account(login text,enabled boolean);
                    insert into desk.account values ('synthetic',true);
                    create table desk.project_reviewer(reviewer text,enabled boolean);
                    insert into desk.project_reviewer values ('synthetic',true);
                    create table zr.version(id int primary key,project_id int,sha256 text,size_bytes int);
                    create table zr.location(file int,project_id int,space text,path text);
                    create table desk.content(project_id int,file int,body bytea);
                    create table hub.file(state text,local_id int);
                """)
            with self.repo.opened(True) as r:
                before = r.backup()
                self.assertEqual(before['databases'], 1)
                admin.execute('create database zr_project_0123456789ab template zr_workbench')
                admin.execute('revoke connect on database zr_project_0123456789ab from public')
                admin.execute('grant connect on database zr_project_0123456789ab to zr_web,zr_extract')
                project = self.base/'projects'/name
                project.mkdir(parents=True)
                (project/'owner.json').write_text('{"login":"operator","cloud":false}')
                (project/'work-project').touch()
                (project/'登录.json').write_text('excluded')
                (project.parent/'active-project').write_text(name)
                (project.parent/(name+'.since')).write_text('2026-01-01T08:00:00+08:00')
                self.assertEqual(r.latest(24)['state'], 'stale')
                blob = self.base/'case-files'/name/self.item['sha']
                blob.parent.mkdir(parents=True)
                blob.write_bytes(b'PRIVATE_SYNTHETIC')
                with db.connection(self.base, name) as child:
                    child.execute('insert into zr.version values(1,1,%s,17)', (self.item['sha'],))
                    child.execute("insert into zr.location values(1,1,'原件库',%s)", (self.item['sha'],))
                # ZR-12. Interleave a primary revocation and a later child
                # addition between snapshots. The mixed set cannot be published.
                visits = []
                original_snapshot = r.snapshot
                def interleave(database):
                    visits.append(database)
                    if database == name and visits.count(name) == 1:
                        with db.connection(self.base) as main:
                            main.execute("insert into desk.project_reviewer values ('synthetic',false)")
                        with db.connection(self.base, name) as child:
                            child.execute("insert into hub.file values ('test',null)")
                    return original_snapshot(database)
                with patch.object(r, 'snapshot', side_effect=interleave):
                    after = r.backup(24)
                self.assertEqual(visits, [db.DB, name, db.DB, name])
                self.assertEqual(r.latest(24)['state'], 'ok')
                self.assertEqual(after['state'], 'created')
                self.assertEqual(after['databases'], 2)
                self.assertEqual(after['originals'], 1)
                self.assertEqual(after['registry_files'], 4)
                self.assertEqual(after['programs'], 10)
                self.assertNotIn(name, json.dumps(after))
                result = r.restore(after['id'], after['sha256'], retain=True)
                self.assertEqual(result['authorization'],'matched')
                stage = self.base/result['staging']
                self.assertEqual((stage/'state'/blob.relative_to(self.base)).read_bytes(), blob.read_bytes())
                self.assertEqual(d.registry(stage/'state',[name]), d.registry(self.base,[name]))
                self.assertFalse((stage/'state'/'projects'/name/'登录.json').exists())
                self.assertFalse(list(stage.glob('*.dump')))
                self.assertFalse((stage/'pg/data/postmaster.pid').exists())
                with db.connection(self.base) as main:
                    main.execute("update desk.account set enabled=false where login='synthetic'")
                self.assertEqual(r.latest(24)['state'], 'stale')
                stale = r.restore(after['id'], after['sha256'], retain=True)
                self.assertEqual(stale['authorization'],'hold')
                frozen = self.base/stale['staging']
                self.assertTrue((frozen/'state/authorization-hold').is_file())
                self.assertTrue((frozen/'pg/data/pg_hba.conf').read_text().startswith('local all zr_web reject'))
                self.assertFalse((frozen/'pg/data/postmaster.pid').exists())
                (project/'owner.json').write_text('{"login":"another","cloud":true}')
                self.assertEqual(r.latest(24)['state'], 'stale')
                blob.write_bytes(b'wrong')
                with self.assertRaisesRegex(d.Failure, 'original_changed'):
                    r.backup()
                self.assertEqual(len(r.ids()), 2)

    def test_synthetic_pg(self):
        p = self.work/'postgres-local'
        p.mkdir()
        for name in ('db','service.py','desk.html','desk.js','desk.css','disaster.py','disaster_db.py','milestones.json'):
            (p/name).write_bytes(b'dummy')
        (p/'secret.env').write_text('must not include')
        legacy = p/'support'
        legacy.mkdir()
        for name in ('archive_classification.py','research_sources.py','privacy_names.py', 'archive-taxonomy.json'):
            (legacy/name).write_bytes(b'dummy')
        (self.work/(self.orig+'2')).write_bytes((self.work/self.orig).read_bytes())
        with db.isolated(self.base), db.connection(self.base) as conn:
            conn.execute("""
               create role zr_owner nologin; create role zr_reader nologin; create role zr_operator nologin;
               create role zr_web login; create role zr_extract login; create role zr_sync login;
               grant zr_reader to zr_web,zr_operator;
               grant connect on database zr_workbench to zr_reader,zr_web,zr_extract,zr_sync;
               create schema zr authorization zr_owner;
               create schema desk authorization zr_owner;
               create schema hub authorization zr_owner;
               create table desk.session(digest text); insert into desk.session values ('no recovery');
               revoke all on desk.session from public,zr_web;
               create function desk.noop() returns int language sql as 'select 1';
               revoke all on function desk.noop() from public;
               grant execute on function desk.noop() to zr_web;
               create table public.schema_release(
                    version text check(length(version) between 1 and 20 and version ~ '[^[:space:]]')); insert into public.schema_release values ('v6');
               create table zr.version(id int primary key,project_id int,sha256 text,size_bytes int);
               create table zr.location(file int,project_id int,space text,path text);
               create table desk.content(project_id int,file int,body bytea);
               create table hub.file(state text,local_id int);
               insert into hub.file values ('正常',null);
               alter table zr.location enable row level security;
               create policy control on zr.location for select to zr_reader using(project_id=1);
               grant select on zr.location to zr_reader;
               insert into desk.content values(1,3,'X');
               insert into zr.version values(3,1,encode(sha256('X'),'hex'),1);
               insert into zr.location values(3,1,'上传库','3');
               """)
            for i in (1,2):
                conn.execute('insert into zr.version values(%s,1,%s,17)',(i,self.item['sha']))
                conn.execute("insert into zr.location values(%s,1,'本地案卷',%s)",(i,self.orig+('2' if i==2 else '')))
            with self.repo.opened(True) as r:
                first = r.backup()
                self.assertEqual(first['state'], 'created')
                self.assertEqual(first['format'], 4)
                self.assertFalse(first['legacy'])
                self.assertEqual(first['unique_originals'], 1)
                self.assertEqual(first['originals'], 2)
                self.assertEqual(first['uploads'], 1)
                self.assertEqual(first['tables'], 6)
                self.assertEqual(first['programs'], 12)
                self.assertEqual(first['cloud_unlinked'], 1)
                self.assertEqual(r.backup(24)['state'], 'recent')
                self.assertEqual(r.latest(26)['state'], 'ok')
                self.assertEqual(r.latest(0)['state'], 'stale')
                with self.assertRaisesRegex(d.Failure,'snapshot_limit'), patch.object(d,'LIMIT',1):
                    r.backup()
                with self.assertRaisesRegex(d.Failure,'wrong_digest'):
                    r.read(first['id'], '0'*64)
                self.assertNotIn('合成文件',json.dumps(first,ensure_ascii=False))
                self.assertNotIn(b'PRIVATE_SYNTHETIC', (r.index/(first['id']+'.enc')).read_bytes())
                conn.execute("insert into public.schema_release values ('later version')")
                args = first['id'], first['sha256']
                data,_ = r.read(*args)
                r.check(data)
                self.assertEqual(data['tables']['public.schema_release'][0],1)
                self.assertEqual(data['tables']['desk.session'][0],0)
                self.assertEqual(r.restore(*args)['state'], 'drilled')
                self.assertFalse(list(self.base.glob('dr-*')))
                result = r.restore(*args, retain=True)
                stage = self.base/result['staging']
                self.assertEqual((stage/'originals'/self.orig).read_bytes(), b'PRIVATE_SYNTHETIC')
                self.assertFalse((stage/'workspace'/self.orig).exists())
                self.assertFalse((stage/'workspace/postgres-local/secret.env').exists())
                self.assertFalse((stage/'pg/data/postmaster.pid').exists())
                self.assertFalse((stage/'database.dump').exists())
                conn.execute("update desk.content set body='bad'")
                with self.assertRaisesRegex(d.Failure, 'upload_mismatch'):
                    r.backup()
                conn.execute("update desk.content set body='X'")
                (self.work/self.orig).write_bytes(b'damaged')
                with self.assertRaisesRegex(d.Failure, 'original_changed'):
                    r.backup()
                self.assertEqual(len(r.ids()),1)
                self.assertEqual(conn.execute('select count(*) from desk.session').fetchone()[0],1)


if __name__ == '__main__':
    unittest.main()
