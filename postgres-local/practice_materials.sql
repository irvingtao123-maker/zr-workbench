-- Supporting references never change the underlying reviewed action or its amount.
BEGIN;
SET LOCAL lock_timeout='3s';
SET LOCAL ROLE zr_owner;
CREATE TABLE desk.case_material(
 project_id uuid not null,subject uuid not null,rev int not null check(rev>0),
 file uuid not null,purpose text not null check(length(btrim(purpose)) between 1 and 32),
 locator text not null check(length(btrim(locator)) between 1 and 150),
 removed int, reason text,
 actor text not null references desk.account,created timestamptz not null default clock_timestamp(),
 primary key(project_id,subject,rev),
 foreign key(project_id,subject) references desk.case_action(project_id,id),
 foreign key(project_id,file) references zr.version(project_id,id),
 foreign key(project_id,subject,removed) references desk.case_material(project_id,subject,rev),
 unique(project_id,subject,removed),
 check((removed is null and reason is null) or (removed is not null and removed<rev and reason is not null and length(btrim(reason)) between 1 and 300)));
ALTER TABLE desk.case_material ENABLE ROW LEVEL SECURITY;
GRANT SELECT,INSERT ON desk.case_material TO zr_web;
CREATE POLICY case_material_read ON desk.case_material FOR SELECT TO zr_web USING
 (zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'));
CREATE POLICY case_material_add ON desk.case_material FOR INSERT TO zr_web WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator'))
  and exists(select from desk.case_action a where a.project_id=case_material.project_id and a.id=case_material.subject)
  and exists(select from zr.version v where v.project_id=case_material.project_id and v.id=case_material.file)
  and (removed is not null or not exists(select from zr.version n where n.project_id=case_material.project_id and n.prior=case_material.file)));
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.case_material FOR EACH ROW EXECUTE FUNCTION zr.immutable();
COMMIT;
