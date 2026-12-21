-- Extension to the existing task register. Append a new plan only when the assignment changes.
BEGIN;
SET LOCAL lock_timeout='3s';
SET LOCAL ROLE zr_owner;
CREATE TABLE desk.task_plan(
 project_id uuid not null, task uuid not null, rev bigint not null check(rev>0),
 assignee text references desk.account, deadline date, reason text,
 file uuid, claim_line uuid, actor text not null references desk.account,
 created timestamptz not null default clock_timestamp(),
 primary key(project_id,task,rev),
 foreign key(project_id,task) references zr.task(project_id,id),
 foreign key(project_id,file) references zr.version(project_id,id),
 foreign key(project_id,claim_line) references zr.line(project_id,id),
 check(reason is null or length(btrim(reason)) between 1 and 500),
 check(deadline is null or (assignee is not null and reason is not null)));
ALTER TABLE desk.task_plan ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON desk.task_plan TO zr_web;
CREATE POLICY task_plan_read ON desk.task_plan FOR SELECT TO zr_web USING
 (zr.allowed(project_id) and (select level from desk.identity()) in ('admin','operator','lawyer'));
CREATE POLICY task_plan_write ON desk.task_plan FOR INSERT TO zr_web WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator'))
  and (assignee is null or exists(select 1 from desk.account a where a.login=assignee and a.project_id=task_plan.project_id
    and a.enabled and a.level in ('admin','operator')))
  and exists(select 1 from zr.object o where o.id=task_plan.task and o.project_id=task_plan.project_id and o.rev=task_plan.rev));
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.task_plan FOR EACH ROW EXECUTE FUNCTION zr.immutable();
COMMIT;
