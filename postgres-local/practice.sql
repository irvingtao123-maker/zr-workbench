BEGIN;
SET ROLE zr_owner;
CREATE TABLE desk.cross_link(
 project_id uuid references zr.project, fingerprint text not null, source uuid not null, version text not null, data jsonb not null,
 primary key(project_id,fingerprint,version),foreign key(project_id,source) references desk.amount_candidate(project_id,id));
CREATE TABLE desk.pp_page(
 project_id uuid references zr.project, file uuid not null, sha text not null,page int check(page>0),
 width int check(width>0),height int check(height>0), boxes jsonb not null,created timestamptz default now(),
 primary key(project_id,file,page),foreign key(project_id,file) references zr.version(project_id,id));
CREATE TABLE desk.case_action(
 project_id uuid references zr.project, id uuid not null default gen_random_uuid(), parent uuid, kind text not null,
 seq int, title text not null, day date not null, due date, amount numeric(24,2), ref text not null,
 file uuid not null, locator text not null, note text not null, owner text references desk.account, author text not null references desk.account,
 created timestamptz default now(), primary key(project_id,id),unique(project_id,kind,ref),
 foreign key(project_id,file) references zr.version(project_id,id),foreign key(project_id,parent) references desk.case_action);
CREATE TABLE desk.case_step(
 project_id uuid not null,subject uuid not null,rev int check(rev>0),decision text check(decision in ('通过','退回','撤回','接收','已签收')),
 actor text not null references desk.account,reason text not null,created timestamptz default now(),
 primary key(project_id,subject,rev),foreign key(project_id,subject) references desk.case_action);
CREATE TABLE desk.statement(
 project_id uuid references zr.project,id uuid default gen_random_uuid(),author text references desk.account,
 body jsonb not null, digest text not null, created timestamptz default now(),primary key(project_id,id),unique(project_id,digest));
DO $$ DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['case_action','case_step','cross_link','pp_page','statement'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT ON desk.%I TO zr_web',t);
 EXECUTE format('CREATE POLICY scope ON desk.%I FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (select level from desk.identity()) IN (''admin'',''lawyer'',''operator''))',t);
 EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
 END LOOP;
END $$;
GRANT INSERT ON desk.case_action,desk.case_step,desk.statement TO zr_web;
CREATE POLICY add_case ON desk.case_action FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and author=(select login from desk.identity() where level in ('admin','operator')));
CREATE POLICY sign ON desk.case_step FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and actor=(select login from desk.identity() where level='lawyer' or (decision='接收' and level in ('admin','operator'))));
CREATE POLICY issue ON desk.statement FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and author=(select login from desk.identity() where level='lawyer'));
GRANT SELECT,INSERT ON desk.pp_page TO zr_extract;
CREATE POLICY worker ON desk.pp_page TO zr_extract USING(zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
RESET ROLE;
COMMIT;
