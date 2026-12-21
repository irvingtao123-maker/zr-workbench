"""One private, local-only workbench instance per project. No external sync."""
import re,uuid,subprocess,secrets
from pathlib import Path
import psycopg
from psycopg import sql

from argon2 import PasswordHasher
from hub_sync import PROJECT
BASE=Path.home()/'Library/Application Support/ZRLocalPG/projects'
BIN=Path('/opt/homebrew/opt/postgresql@16/bin')
def check(name):
    if not re.fullmatch('zr_project_[a-f0-9]{12}',name):raise ValueError('本地项目编号无效')
def create(title):
    if not title.strip() or len(title)>100:raise ValueError('项目名称无效')
    name='zr_project_'+secrets.token_hex(6)
    directory=BASE/name
    directory.mkdir(mode=0o700,parents=True)
    with psycopg.connect(dbname='postgres',autocommit=True) as c:
        c.execute(sql.SQL('create database {} template template0').format(sql.Identifier(name)))
        c.execute(sql.SQL('revoke connect on database {} from public').format(sql.Identifier(name)))
        c.execute(sql.SQL('grant connect on database {} to zr_web,zr_extract').format(sql.Identifier(name)))
    schema=subprocess.check_output([BIN/'pg_dump','--schema-only','-Fc','zr_workbench'])
    subprocess.run([BIN/'pg_restore','--exit-on-error','--single-transaction','-d',name],input=schema,check=True)
    passwords={login:secrets.token_urlsafe(25) for login in ('admin','handler','reviewer','viewer')}
    with psycopg.connect(dbname=name) as c:
        c.execute('set constraints all deferred')
        people=[uuid.uuid4() for i in range(3)]
        for ident,label in zip(people,['委托方待核','相对方待核','本地项目负责人']):
            c.execute("insert into zr.object(id,project_id,kind) values(%s,%s,'party')",(ident,PROJECT))
            c.execute("insert into zr.party(id,project_id,name,kind,status) values(%s,%s,%s,'待核','待核')",(ident,PROJECT,label))
        c.execute("insert into zr.object(id,project_id,kind) values(%s,%s,'project')",(PROJECT,PROJECT))
        c.execute("insert into zr.project(id,project_id,name,client,debtor,lead,phase,stage,status) values(%s,%s,%s,%s,%s,%s,'s1','preparation','本地独立项目')",(PROJECT,PROJECT,title,*people))
        c.execute("insert into vault.access_map values('zr_extract',%s)",(PROJECT,))
        for login,role in [('admin','admin'),('handler','operator'),('reviewer','lawyer'),('viewer','reader')]:
            c.execute('insert into desk.account(login,secret,project_id,level) values(%s,%s,%s,%s)',(login,PasswordHasher().hash(passwords[login]),PROJECT,role))

        with psycopg.connect(dbname='zr_workbench') as source:
            source.read_only=True
            for row in source.execute('select * from desk.schema_release order by version'):
                c.execute('insert into desk.schema_release values(%s,%s,%s,%s,%s)',row)
        print('blank',c.execute('select (select count(*) from zr.document),(select count(*) from zr.line),(select count(*) from desk.extraction)').fetchone())
    prepare(name)
    print(name,flush=True)
    return name

def prepare(name):
    check(name)
    with psycopg.connect(dbname=name) as c:
        if c.execute('select status from zr.project').fetchall()!=[('本地独立项目',)]:raise ValueError('项目不匹配')
        # A local project has no external delivery worker. Preserve source paths locally.
        if not c.execute("select 1 from pg_constraint where conname='local_delivery_state' and conrelid='desk.delivery'::regclass").fetchone():
            c.execute("set local role zr_owner")
            c.execute("alter table desk.delivery drop constraint delivery_state_check, add constraint local_delivery_state check(state='本地保存') not valid")
            c.execute("update desk.delivery set state='本地保存' where state='待同步'")
            c.execute("alter table desk.delivery validate constraint local_delivery_state")
            c.execute("alter table desk.delivery alter column state set default '本地保存'")
            c.execute("""create or replace function desk.queue_delivery(k uuid,dest text) returns boolean
              language plpgsql security definer set search_path=pg_catalog as $$
              begin
              if dest is null or cardinality(string_to_array(dest,'/'))>64 or exists(
                select from unnest(string_to_array(dest,'/')) s where s='' or s<>btrim(s)
                or left(s,1)='.' or octet_length(s)>255 or s ~ '[:[:cntrl:]]|%[0-9a-fA-F]{2}' or strpos(s,chr(92))>0)
                then return false; end if;
              insert into desk.delivery(project_id,file,path,actor,scope)
              select u.project_id,v.id,dest,u.login,'[]'::jsonb from desk.identity() u join zr.version v using(project_id)
              where v.id=k and not exists(select from zr.version n where n.prior=k)
              and u.level in ('admin','operator') on conflict do nothing;
              return found; end$$""")

        # Local-only queue has no hub subject. Retain actor, evidence and version checks.
        c.execute("set local role zr_owner")
        definition=c.execute("select pg_get_functiondef('desk.bin_action(jsonb,text,uuid)'::regprocedure)").fetchone()[0]
        gate="IF u.level='operator' AND NOT EXISTS(SELECT FROM hub.signin"
        if gate in definition:
            c.execute(definition.replace(gate,"IF current_database() !~ '^zr_project_[a-f0-9]{12}$' AND u.level='operator' AND NOT EXISTS(SELECT FROM hub.signin"))

        # Only a complete, unreferenced local document can be recycled across editions.
        definition=c.execute("select pg_get_functiondef('desk.bin_action(jsonb,text,uuid)'::regprocedure)").fetchone()[0]
        old="r.edition>1 OR EXISTS(SELECT FROM zr.version WHERE prior=r.file)"
        if old in definition and 'WHERE z.doc=r.doc' not in definition:
            chain="""EXISTS(SELECT FROM zr.version z WHERE z.doc=r.doc AND (
                z.legacy_id is not null OR NOT EXISTS(SELECT FROM desk.delivery a WHERE a.file=z.id)
                OR EXISTS(SELECT FROM desk.delivery a WHERE a.file=z.id AND NOT EXISTS(
                   SELECT FROM jsonb_to_recordset(ids) b(file uuid,path text)
                   WHERE b.file=z.id AND b.path=a.path))))
                AND (r.edition>1 OR EXISTS(SELECT FROM zr.version WHERE prior=r.file))"""
            definition=definition.replace(old,chain).replace('FROM zr.version WHERE prior=k)', 'FROM zr.version WHERE prior=k AND k<>r.file)')
            c.execute(definition)
