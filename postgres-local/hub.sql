BEGIN;
CREATE SCHEMA hub AUTHORIZATION zr_owner;
SET ROLE zr_owner;
REVOKE ALL ON SCHEMA hub FROM PUBLIC;
GRANT USAGE ON SCHEMA hub TO zr_web;
CREATE TABLE hub.binding(
 project_id uuid primary key references zr.project(id), scope jsonb not null unique,
 members jsonb not null, epoch bigint not null default 1, checked timestamptz, healthy boolean not null default false);
CREATE TABLE hub.scan(
 id bigint generated always as identity primary key, project_id uuid references hub.binding not null,
 at timestamptz not null default clock_timestamp(), outcome text not null, stats jsonb not null,
 unique(project_id,id));
CREATE TABLE hub.principal(
 project_id uuid references hub.binding, login text references desk.account, subject text not null,
 primary key(project_id,login), unique(project_id,subject));
CREATE TABLE hub.file(
 project_id uuid references hub.binding, fid text, path text not null, etag text not null,
 bytes bigint not null check(bytes>=0), sha text not null check(sha ~ '^[0-9a-f]{64}$'),
 rev int not null check(rev>0), acl text[] not null, visibility text not null,
 state text not null check(state in ('正常','待确认缺失','已移出')), local_id uuid,
 primary key(project_id,fid), foreign key(project_id,local_id) references zr.version(project_id,id));
CREATE TABLE hub.event(
 project_id uuid, fid text, scan bigint, reason text not null, snapshot jsonb not null,
 primary key(project_id,fid,scan),foreign key(project_id,fid) references hub.file,
 foreign key(project_id,scan) references hub.scan(project_id,id));
CREATE INDEX ON hub.file(project_id,local_id);
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON hub.event FOR EACH ROW EXECUTE FUNCTION zr.immutable();
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON hub.scan FOR EACH ROW EXECUTE FUNCTION zr.immutable();
ALTER TABLE hub.scan ENABLE ROW LEVEL SECURITY;
CREATE POLICY monitor ON hub.scan FOR SELECT TO zr_web USING
 (project_id=(select project_id from desk.identity() where level='admin'));
GRANT SELECT ON hub.scan TO zr_web;
CREATE FUNCTION hub.catalog() returns table(fid text,path text,rev int,sha text,linked boolean,history jsonb)
language sql stable security definer set search_path=pg_catalog as $$
 select f.fid,f.path,f.rev,f.sha,f.local_id is not null,
 (select jsonb_agg(jsonb_build_object('time',to_char(s.at,'YYYY-MM-DD HH24:MI'),'reason',e.reason,'rev',e.snapshot->'rev',
 'sha',left(e.snapshot->>'sha',12)) order by e.scan desc)
 from hub.event e join hub.scan s on s.id=e.scan
 where e.project_id=f.project_id and e.fid=f.fid and (e.snapshot->'acl') ? p.subject)
 from desk.identity() u join hub.principal p using(project_id,login)
 join hub.binding b using(project_id) join hub.file f using(project_id)
 where u.level in ('admin','operator','lawyer') and b.healthy and b.checked>now()-interval '150 seconds'
 and (b.members->p.subject->>0) in ('admin','lawyer') and p.subject=any(f.acl) and f.state='正常'
$$;
REVOKE ALL ON FUNCTION hub.catalog() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.catalog() TO zr_web;
RESET ROLE;
COMMIT;
