-- Follow-up notes and their sources are separate from formal filings and decisions.
BEGIN;
SET LOCAL lock_timeout='3s';
SET LOCAL ROLE zr_owner;
CREATE TABLE desk.follow_activity(
 project_id uuid not null references zr.project(id),id uuid not null default gen_random_uuid(),
 node text not null,step text,day date not null,kind text not null check(kind in ('沟通','办理','外部')),
 title text not null check(length(btrim(title)) between 1 and 180),
 source text check(length(btrim(source)) between 1 and 180),
 note text check(length(btrim(note)) between 1 and 2000),
 actor text not null references desk.account,created timestamptz not null default clock_timestamp(),
 primary key(project_id,id));
CREATE INDEX follow_day ON desk.follow_activity(project_id,node,day desc);
CREATE TABLE desk.follow_source(
 project_id uuid not null,activity uuid not null,file uuid not null,
 primary key(project_id,activity,file),
 foreign key(project_id,activity) references desk.follow_activity(project_id,id),
 foreign key(project_id,file) references zr.version(project_id,id));
CREATE INDEX follow_files ON desk.follow_source(project_id,file);
-- A manual task may be filed under a milestone once without changing the source task.
CREATE TABLE desk.task_node(
 project_id uuid not null,task uuid not null,node text not null,
 actor text not null references desk.account,created timestamptz not null default clock_timestamp(),
 primary key(project_id,task),foreign key(project_id,task) references zr.task(project_id,id));
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['follow_activity','follow_source','task_node'] LOOP
  EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('GRANT SELECT,INSERT ON desk.%I TO zr_web',t);
  EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
 END LOOP;
END $$;
CREATE POLICY activity_read ON desk.follow_activity FOR SELECT TO zr_web USING
 (zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'));
CREATE POLICY source_read ON desk.follow_source FOR SELECT TO zr_web USING
 (zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'));
CREATE POLICY task_node_read ON desk.task_node FOR SELECT TO zr_web USING
 (zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer','reader'));
CREATE POLICY activity_add ON desk.follow_activity FOR INSERT TO zr_web WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator'))
  and day<=(now() at time zone 'Asia/Shanghai')::date);
CREATE POLICY source_add ON desk.follow_source FOR INSERT TO zr_web WITH CHECK
 (zr.allowed(project_id) and exists(select from desk.follow_activity a where a.project_id=follow_source.project_id
   and a.id=follow_source.activity and a.actor=(select login from desk.identity() where level in ('admin','operator'))
   and a.xmin::text=pg_current_xact_id()::xid::text)
  and exists(select from zr.version v where v.project_id=follow_source.project_id and v.id=follow_source.file)
  and not exists(select from zr.version n where n.project_id=follow_source.project_id and n.prior=follow_source.file));
CREATE POLICY task_node_add ON desk.task_node FOR INSERT TO zr_web WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator'))
  and exists(select from zr.task t where t.id=task_node.task and t.project_id=task_node.project_id and t.step='手工登记'));
COMMIT;
