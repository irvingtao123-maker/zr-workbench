SET ROLE zr_owner;
ALTER TABLE desk.account DROP CONSTRAINT account_level_check,
 ADD CHECK(level IN ('admin','operator','reader','guest'));
CREATE OR REPLACE FUNCTION zr.allowed(p uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT CASE WHEN session_user='zr_web' THEN EXISTS(SELECT FROM desk.identity() i WHERE i.project_id=p AND level<>'guest')
 ELSE EXISTS(SELECT FROM vault.access_map WHERE principal=session_user AND project_id=p) END
$$;
ALTER POLICY new_object ON zr.object WITH CHECK(kind IN ('task','document','version','location','anchor','citation','relation') AND (SELECT level FROM desk.identity()) IN ('operator','admin'));
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['document','version','location','anchor','citation','relation'] LOOP
 EXECUTE format('GRANT INSERT ON zr.%I TO zr_web',t);
 EXECUTE format('CREATE POLICY writer ON zr.%I AS RESTRICTIVE FOR INSERT TO zr_web WITH CHECK((SELECT level FROM desk.identity()) IN (''operator'',''admin''))',t);
 END LOOP;
END $$;
CREATE UNIQUE INDEX version_one_successor ON zr.version(prior) WHERE prior IS NOT NULL;
CREATE INDEX version_hash ON zr.version(project_id,sha256);
CREATE TABLE desk.content(
 project_id uuid not null,file uuid primary key,body bytea not null CHECK(octet_length(body) between 1 and 52428800),
 foreign key(project_id,file) references zr.version(project_id,id));
CREATE TABLE desk.category(
 project_id uuid not null,file uuid not null,revision int not null check(revision>0),code text not null,
 author text not null references desk.account(login),at timestamptz not null default now(),
 primary key(file,revision),foreign key(project_id,file) references zr.version(project_id,id));
CREATE TABLE desk.shared(
 id uuid primary key default gen_random_uuid(),project_id uuid not null,file uuid not null,
 recipient text not null references desk.account(login),author text not null references desk.account(login),
 body text not null CHECK(length(btrim(body)) between 1 and 80000),digest text not null,
 created timestamptz not null default now(),expires timestamptz not null,revoked timestamptz,
 CHECK(expires>created and expires<=created+interval '30 days' and recipient<>author),
 foreign key(project_id,file) references zr.version(project_id,id));
CREATE INDEX ON desk.shared(recipient,expires);
ALTER TABLE desk.content ENABLE ROW LEVEL SECURITY;
ALTER TABLE desk.category ENABLE ROW LEVEL SECURITY;
ALTER TABLE desk.shared ENABLE ROW LEVEL SECURITY;
CREATE POLICY content_access ON desk.content USING(zr.allowed(project_id) AND (SELECT level FROM desk.identity()) in ('operator','admin'));
CREATE POLICY category_access ON desk.category USING(zr.allowed(project_id))
 WITH CHECK(zr.allowed(project_id) AND author=(SELECT login FROM desk.identity() WHERE level in ('operator','admin')));
CREATE POLICY manage ON desk.shared USING(zr.allowed(project_id) AND (SELECT level FROM desk.identity())='admin')
 WITH CHECK(zr.allowed(project_id) AND author=(SELECT login FROM desk.identity() WHERE level='admin'));
CREATE POLICY receive ON desk.shared FOR SELECT USING(revoked is null AND expires>now() AND
 (recipient,project_id) IN (SELECT login,i.project_id FROM desk.identity() i WHERE level='guest'));
GRANT INSERT,SELECT ON desk.content,desk.category,desk.shared TO zr_web;
GRANT UPDATE(revoked) ON desk.shared TO zr_web;
RESET ROLE;
