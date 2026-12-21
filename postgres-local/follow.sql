BEGIN;
SET ROLE zr_owner;
CREATE TABLE desk.follow_link(
 project_id uuid not null,task uuid not null,subject text not null,rev int not null,stamp text not null,
 kind text not null check(kind in ('金额','程序')),assignee text not null references desk.account,deadline date,reason text not null,
 author text not null references desk.account,created timestamptz not null default clock_timestamp(),
 primary key(project_id,task),foreign key(project_id,task) references zr.task(project_id,id));
CREATE TABLE desk.follow_log(
 project_id uuid not null,task uuid not null,rev int not null,status text not null,outcome text,minutes int,
 actor text not null references desk.account,created timestamptz not null default clock_timestamp(),
 primary key(project_id,task,rev),foreign key(project_id,task) references zr.task(project_id,id));
DO $$ DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['follow_link','follow_log'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT,INSERT ON desk.%I TO zr_web',t);
 EXECUTE format('CREATE POLICY scope ON desk.%I FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (select level from desk.identity()) IN (''admin'',''lawyer'',''operator''))',t);
 EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
 END LOOP;
END $$;
CREATE POLICY create_link ON desk.follow_link FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and author=(select login from desk.identity() where level in ('admin','operator')));
CREATE POLICY amend ON desk.follow_log FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator')));
RESET ROLE;
COMMIT;
