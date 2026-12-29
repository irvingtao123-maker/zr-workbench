"""Exercise the actual membership function in a private, synthetic PG16 cluster."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

import disaster_db
from cloud7.identity import team_sql


ROOT = Path(__file__).resolve().parent
PROJECT = UUID(int=100)
USERS = ('operator', 'lawyer', 'lawyer', 'lawyer', 'reader')


def source(name):
    return (ROOT / name).read_text(encoding='utf-8')


def setup(conn):
    """Keep the shipped hub tables, unique keys, grants and role checks."""
    with conn.transaction():
        conn.execute("""
            CREATE ROLE zr_owner NOLOGIN;
            CREATE ROLE zr_web LOGIN;
            CREATE ROLE zr_sync NOLOGIN;
            CREATE SCHEMA zr AUTHORIZATION zr_owner;
            CREATE SCHEMA desk AUTHORIZATION zr_owner;
            CREATE SCHEMA hub AUTHORIZATION zr_owner;
            SET LOCAL ROLE zr_owner;
            GRANT USAGE ON SCHEMA hub TO zr_web;
            CREATE TABLE zr.project(id uuid PRIMARY KEY);
            CREATE TABLE zr.version(project_id uuid,id uuid,sha256 text,PRIMARY KEY(project_id,id));
            CREATE TABLE desk.content(file uuid PRIMARY KEY);
        """)
        service = source('service.sql')
        conn.execute(service[service.index('CREATE TABLE desk.account('):service.index('CREATE TRIGGER append_only')])
        conn.execute(source('claims.sql').splitlines()[1])
        conn.execute(service[service.index('CREATE FUNCTION desk.identity()'):service.index('CREATE OR REPLACE FUNCTION zr.allowed(')])
        hub = source('hub.sql')
        conn.execute(hub[hub.index('CREATE TABLE hub.binding('):hub.index('CREATE TRIGGER append_only')])
        conn.execute(source('cloud_identity.sql'))
        conn.execute(source('team_access.sql'))
        conn.execute('SET LOCAL ROLE zr_owner')
        conn.execute('INSERT INTO zr.project VALUES (%s)', (PROJECT,))
        conn.execute("""
            INSERT INTO hub.binding(project_id,scope,members,checked,healthy)
            SELECT %s::uuid,jsonb_build_array('test','synthetic','root',%s::uuid),
                jsonb_object_agg(lpad(i::text,32,'0')::uuid::text,
                    CASE i WHEN 1 THEN '["admin","manager"]'::jsonb
                           WHEN 5 THEN '["case_reader","viewer"]'::jsonb
                           ELSE '["lawyer","editor"]'::jsonb END),now(),true
            FROM generate_series(1,5) i
        """, (PROJECT, UUID(int=99)))
        for i, level in enumerate(USERS, 1):
            name = 'sim' + str(i)
            uid = UUID(int=i)
            conn.execute("INSERT INTO desk.account(login,secret,project_id,level) VALUES (%s,'!',%s,%s)",
                         (name, PROJECT, level))
            conn.execute("INSERT INTO hub.principal VALUES (%s,%s,%s)", (PROJECT, name, str(uid)))
            if level == 'operator':
                conn.execute("INSERT INTO hub.signin VALUES (%s,%s,%s)", (name, PROJECT, uid))
            else:
                conn.execute("INSERT INTO hub.team(login,project_id,subject,level,recovery) VALUES (%s,%s,%s,%s,'!')",
                             (name, PROJECT, uid, level))
        conn.execute("""
            INSERT INTO zr.version SELECT %s::uuid,md5('v'||i)::uuid,lpad(i::text,64,'0')
            FROM generate_series(1,783) i
        """, (PROJECT,))
        conn.execute("""
            INSERT INTO hub.file
            SELECT project_id, 'fid'||sha256, 'sample','test',123,sha256,1,
                   ARRAY(SELECT subject FROM hub.principal ORDER BY subject),'internal','正常',id
            FROM zr.version;
            INSERT INTO hub.protected SELECT project_id,fid,sha,local_id FROM hub.file
            WHERE right(sha,3)::int <= 778;
            ANALYZE hub.file; ANALYZE hub.protected;
        """)


class TeamAccess(unittest.TestCase):
    def test_release_includes_same_function(self):
        self.assertEqual(team_sql(source).count(source('team_access.sql').strip()), 1)

    def test_membership(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as tmp, \
                patch.dict(os.environ, {'HOME': tmp, 'LC_ALL': 'C'}, clear=True):
            home = Path(tmp)
            with disaster_db.isolated(home), disaster_db.connection(home) as conn:
                setup(conn)
                for label, change, allowed in scenarios():
                    with self.subTest(case=label), conn.transaction(force_rollback=True):
                        conn.execute("SET LOCAL statement_timeout='8s'")
                        conn.execute("UPDATE hub.binding SET checked=now()")
                        if change:
                            conn.execute(change)
                        conn.execute("SET LOCAL ROLE zr_web")
                        expected = [('sim'+str(i), PROJECT, level) for i, level in enumerate(USERS, 1)
                                    if str(i) in allowed]
                        actual = conn.execute("""
                            SELECT login,project_id,level FROM generate_series(1,6) i
                            CROSS JOIN LATERAL hub.cloud_account(lpad(i::text,32,'0')::uuid)
                            ORDER BY login
                        """).fetchall()
                        self.assertEqual(actual, expected)
                        self.assertEqual(conn.execute("SELECT hub.ready()").fetchone(), (bool(allowed),))
                        self.assertEqual(conn.execute("SELECT * FROM hub.cloud_account(NULL)").fetchall(), [])


def scenarios():
    all_users = '12345'
    protected = " WHERE right(fid,3)='778'"
    file_change = "UPDATE hub.file SET "
    yield 'valid', '', all_users
    yield 'renamed', file_change + "path='other',rev=rev+1" + protected, all_users
    yield 'changed hash', file_change + "sha=repeat('a',64)" + protected, ''
    for state in ('待确认缺失', '已移出'):
        yield state, file_change + f"state='{state}'" + protected, ''
    # Simulate a broken restore. This FK is removed only in a rolled-back synthetic transaction.
    yield 'missing row', ("ALTER TABLE hub.protected DROP CONSTRAINT protected_project_id_fid_fkey;"
                          " DELETE FROM hub.file" + protected), ''
    yield 'empty baseline', 'DELETE FROM hub.protected', ''
    yield 'unlinked protected', file_change + "local_id=NULL" + protected, all_users
    yield 'revoked protected', file_change + "local_id=NULL,acl='{}'" + protected, ''
    yield 'null element', file_change + "local_id=NULL,acl=ARRAY[NULL::text]" + protected, ''
    yield 'extra null', file_change + "acl=acl||ARRAY[NULL::text]" + protected, all_users
    yield 'unprotected linked', file_change + "acl='{}' WHERE right(fid,3)='783'", ''
    yield 'unprotected remote', file_change + "acl='{}',local_id=NULL WHERE right(fid,3)='783'", all_users
    yield 'unprotected removed', file_change + "acl='{}',state='已移出' WHERE right(fid,3)='783'", all_users
    for i in (1, 2, 5):
        uid = str(UUID(int=i))
        allowed = all_users.replace(str(i), '')
        yield f'revoke {i}', file_change + f"acl=array_remove(acl,'{uid}')" + protected, allowed
        yield f'disable {i}', f"UPDATE desk.account SET enabled=false WHERE login='sim{i}'", allowed
        yield f'membership {i}', f"UPDATE hub.binding SET members=members-'{uid}'", allowed
        yield f'service identity {i}', f"""UPDATE hub.binding SET scope=jsonb_set(scope,'{{3}}','"{uid}"')""", allowed
    yield 'role mismatch', "UPDATE hub.team SET level='reader' WHERE login='sim2'", '1345'
    yield 'grant mismatch', "UPDATE hub.principal SET subject='other' WHERE login='sim4'", '1235'
    yield 'no grant', "DELETE FROM hub.principal WHERE login='sim5'", '1234'
    yield 'no registration', "DELETE FROM hub.team WHERE login='sim2'", '1345'
    yield 'no active account', "UPDATE desk.account SET enabled=false", ''
    yield 'unhealthy', "UPDATE hub.binding SET healthy=false", ''
    yield 'null time', "UPDATE hub.binding SET checked=NULL", ''
    for age in (149, 150, 151):
        yield f'age {age}', f"UPDATE hub.binding SET checked=now()-interval '{age} seconds'", all_users if age < 150 else ''
    yield 'other project same fid', """
        INSERT INTO zr.project VALUES (md5('other')::uuid);
        INSERT INTO hub.binding(project_id,scope,members) VALUES (md5('other')::uuid,'[]','{}');
        INSERT INTO hub.file SELECT md5('other')::uuid,fid,path,etag,bytes,sha,rev,'{}',visibility,state,NULL
        FROM hub.file WHERE right(fid,3)='778'
    """, all_users


if __name__ == '__main__':
    unittest.main()
