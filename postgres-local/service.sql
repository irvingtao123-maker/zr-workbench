-- v3, once per database
GRANT zr_reader TO zr_web;
GRANT CONNECT ON DATABASE zr_workbench TO zr_web;
CREATE SCHEMA desk AUTHORIZATION zr_owner;
SET ROLE zr_owner;
REVOKE ALL ON SCHEMA desk FROM public;
GRANT USAGE ON SCHEMA desk TO zr_web;
CREATE TABLE desk.account(
 login text primary key check(login ~ '^[a-z][a-z0-9_]{2,31}$'),
 secret text not null, project_id uuid not null references zr.project(id),
 level text not null check(level in ('admin','operator','reader')),
 enabled boolean not null default true, failures int not null default 0,
 blocked_until timestamptz, created timestamptz not null default now());
CREATE TABLE desk.session(
 digest text primary key, login text not null references desk.account,
 expires timestamptz not null, touched timestamptz not null default now());
CREATE INDEX ON desk.session(login);
CREATE TABLE desk.log(
 id bigint generated always as identity primary key, at timestamptz default now(),
 actor text not null, action text not null, target text, project_id uuid not null references zr.project(id));
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON desk.log FOR EACH ROW EXECUTE FUNCTION zr.immutable();
GRANT SELECT,INSERT ON desk.account TO zr_web;
GRANT UPDATE(secret,enabled,level,failures,blocked_until) ON desk.account TO zr_web;
GRANT SELECT, INSERT, DELETE, UPDATE(touched) ON desk.session TO zr_web;
GRANT SELECT, INSERT ON desk.log TO zr_web;
CREATE FUNCTION desk.identity() RETURNS TABLE(login text,project_id uuid,level text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT a.login,a.project_id,a.level FROM desk.account a JOIN desk.session s USING(login)
 WHERE s.digest=current_setting('desk.session',true) AND a.enabled AND s.expires>now()
 AND s.touched>now()-interval '30 minutes'
$$;
REVOKE ALL ON FUNCTION desk.identity() FROM public;
GRANT EXECUTE ON FUNCTION desk.identity() TO zr_web;
CREATE OR REPLACE FUNCTION zr.allowed(p uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT CASE WHEN session_user='zr_web' THEN EXISTS(SELECT FROM desk.identity() i WHERE i.project_id=p)
 ELSE EXISTS(SELECT FROM vault.access_map WHERE principal=session_user AND project_id=p) END
$$;
GRANT INSERT(id,project_id,kind) ON zr.object TO zr_web;
GRANT UPDATE(rev) ON zr.object TO zr_web;
GRANT INSERT(id,project_id,title,owner,step,status), UPDATE(status,outcome,minutes) ON zr.task TO zr_web;
CREATE POLICY new_object ON zr.object AS RESTRICTIVE FOR INSERT TO zr_web
 WITH CHECK(kind='task' AND (SELECT level FROM desk.identity()) IN ('operator','admin'));
CREATE POLICY task_rev ON zr.object AS RESTRICTIVE FOR UPDATE TO zr_web
 USING(kind='task' AND (SELECT level FROM desk.identity()) IN ('operator','admin'));
CREATE POLICY new_task ON zr.task AS RESTRICTIVE FOR INSERT TO zr_web
 WITH CHECK((SELECT level FROM desk.identity()) IN ('operator','admin'));
CREATE POLICY edit_task ON zr.task AS RESTRICTIVE FOR UPDATE TO zr_web
 USING((SELECT level FROM desk.identity()) IN ('operator','admin'));
CREATE TABLE desk.note(
 id uuid primary key default gen_random_uuid(),project_id uuid not null,
 file uuid not null,author text not null references desk.account(login),at timestamptz default now(),
 body text not null check(length(btrim(body)) between 1 and 2000),
 foreign key(project_id,file) references zr.version(project_id,id));
ALTER TABLE desk.note ENABLE ROW LEVEL SECURITY;
CREATE POLICY notes ON desk.note USING (zr.allowed(project_id))
 WITH CHECK(zr.allowed(project_id) AND author=(SELECT login FROM desk.identity() WHERE level IN ('operator','admin')));
GRANT SELECT,INSERT ON desk.note TO zr_web;
RESET ROLE;
