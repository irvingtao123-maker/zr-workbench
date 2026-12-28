BEGIN;
SET LOCAL ROLE zr_owner;
-- Do not change identity(), hub.signin (service mandate), account roles or historical actors.
CREATE FUNCTION hub.project_member() RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog AS $$
 SELECT EXISTS (SELECT FROM desk.identity() u JOIN hub.principal p USING(project_id,login)
   JOIN LATERAL hub.cloud_account(p.subject::uuid) a USING(project_id,login,level)
   WHERE u.level IN ('operator','lawyer') AND current_database()='zr_workbench')
$$;
CREATE FUNCTION hub.handlers() RETURNS SETOF text LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog AS $$
 SELECT a.login FROM desk.identity() u JOIN desk.account a USING(project_id)
 WHERE a.enabled AND u.level IN ('admin','operator','lawyer','reader') AND
 (a.level IN ('admin','operator') OR (a.level='lawyer' AND EXISTS(
    SELECT FROM hub.team t JOIN LATERAL hub.cloud_account(t.subject) b USING(project_id,login,level)
    WHERE t.login=a.login AND t.project_id=a.project_id)))
$$;
REVOKE ALL ON FUNCTION hub.project_member(),hub.handlers() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.project_member(),hub.handlers() TO zr_web;

-- Existing grants remain unchanged for ordinary accounts. These scoped policies
-- add the missing half of a role only for a currently authenticated team member.
ALTER POLICY new_object ON zr.object WITH CHECK (
 kind IN ('task','document','version','location','anchor','citation','relation') AND
 ((SELECT level FROM desk.identity()) IN ('admin','operator') OR (SELECT hub.can_submit())));
ALTER POLICY task_rev ON zr.object USING (kind='task' AND
 ((SELECT level FROM desk.identity()) IN ('admin','operator') OR (SELECT hub.can_submit())));
ALTER POLICY new_task ON zr.task WITH CHECK ((SELECT level FROM desk.identity()) IN ('admin','operator') OR (SELECT hub.can_submit()));
ALTER POLICY edit_task ON zr.task USING ((SELECT level FROM desk.identity()) IN ('admin','operator') OR (SELECT hub.can_submit()));
DO $policies$
DECLARE tbl text;
BEGIN
 FOREACH tbl IN ARRAY ARRAY['anchor','citation','relation'] LOOP
  EXECUTE format('ALTER POLICY writer ON zr.%I WITH CHECK ((SELECT level FROM desk.identity()) IN (''admin'',''operator'') OR (SELECT hub.can_submit()))',tbl);
 END LOOP;
 FOREACH tbl IN ARRAY ARRAY['follow_log','project_progress','category'] LOOP
  EXECUTE format('CREATE POLICY team_write ON desk.%I FOR INSERT TO zr_web WITH CHECK
   (zr.allowed(project_id) AND %I=(SELECT login FROM desk.identity()) AND (SELECT hub.can_submit()))',
    tbl,CASE WHEN tbl='category' THEN 'author' ELSE 'actor' END);
 END LOOP;
 FOREACH tbl IN ARRAY ARRAY['case_action','trace_node','follow_link','statement'] LOOP
  EXECUTE format('CREATE POLICY team_write ON desk.%I FOR INSERT TO zr_web WITH CHECK
   (zr.allowed(project_id) AND author=(SELECT login FROM desk.identity()) AND (SELECT hub.project_member()))',tbl);
 END LOOP;
 FOREACH tbl IN ARRAY ARRAY['amount_review','box_event','claim_step','fact_event'] LOOP
  EXECUTE format('CREATE POLICY team_decision ON desk.%I FOR INSERT TO zr_web WITH CHECK
   (zr.allowed(project_id) AND actor=(SELECT login FROM desk.identity()) AND (SELECT hub.project_member()))',tbl);
 END LOOP;
END $policies$;
CREATE POLICY team_content ON desk.content FOR INSERT TO zr_web WITH CHECK (zr.allowed(project_id) AND (SELECT hub.can_submit()));
CREATE POLICY team_ocr ON desk.ocr_page FOR INSERT TO zr_web WITH CHECK (zr.allowed(project_id) AND (SELECT hub.can_submit()));
CREATE POLICY team_case ON desk.case_step FOR INSERT TO zr_web WITH CHECK (
 zr.allowed(project_id) AND actor=(SELECT login FROM desk.identity()) AND (SELECT hub.project_member())
 AND (decision NOT IN ('通过','退回') OR EXISTS(SELECT FROM desk.case_action a
 WHERE a.id=case_step.subject AND a.project_id=case_step.project_id AND a.author<>case_step.actor)));
CREATE POLICY team_trace ON desk.trace_review FOR INSERT TO zr_web WITH CHECK (
 zr.allowed(project_id) AND actor=(SELECT login FROM desk.identity()) AND (SELECT hub.project_member())
 AND EXISTS(SELECT FROM desk.trace_node n WHERE n.id=trace_review.node AND n.author<>trace_review.actor));
CREATE POLICY team_read ON desk.release_draft FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (SELECT hub.project_member()));
CREATE POLICY team_read ON desk.release_review FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (SELECT hub.project_member()));
CREATE POLICY team_release ON desk.release_review FOR INSERT TO zr_web WITH CHECK (
 zr.allowed(project_id) AND actor=(SELECT login FROM desk.identity()) AND (SELECT hub.project_member())
 AND EXISTS(SELECT FROM desk.release_draft d WHERE d.id=release_review.draft AND d.author<>release_review.actor));
CREATE POLICY team_feedback ON hub.feedback FOR INSERT TO zr_web WITH CHECK (
 zr.allowed(project_id) AND actor=(SELECT login FROM desk.identity()) AND (SELECT hub.project_member())
 AND EXISTS(SELECT FROM hub.job j WHERE j.id=feedback.job AND feedback.idx<jsonb_array_length(j.extraction->'amounts'))
 AND (seq IS NULL OR EXISTS(SELECT FROM zr.line l WHERE l.project_id=feedback.project_id AND l.seq=feedback.seq)));
ALTER POLICY activity_add ON desk.follow_activity WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator') or (select hub.can_submit()))
  and day<=(now() at time zone 'Asia/Shanghai')::date);
ALTER POLICY source_add ON desk.follow_source WITH CHECK
 (zr.allowed(project_id) and exists(select from desk.follow_activity a where a.project_id=follow_source.project_id
   and a.id=follow_source.activity and a.actor=(select login from desk.identity() where level in ('admin','operator') or (select hub.can_submit()))
   and a.xmin::text=pg_current_xact_id()::xid::text)
  and exists(select from zr.version v where v.project_id=follow_source.project_id and v.id=follow_source.file)
  and not exists(select from zr.version n where n.project_id=follow_source.project_id and n.prior=follow_source.file));
ALTER POLICY task_node_add ON desk.task_node WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator') or (select hub.can_submit()))
  and exists(select from zr.task t where t.id=task_node.task and t.project_id=task_node.project_id and t.step='手工登记'));
ALTER POLICY case_material_add ON desk.case_material WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator') or (select hub.can_submit()))
  and exists(select from desk.case_action a where a.project_id=case_material.project_id and a.id=case_material.subject)
  and exists(select from zr.version v where v.project_id=case_material.project_id and v.id=case_material.file)
  and (removed is not null or not exists(select from zr.version n where n.project_id=case_material.project_id and n.prior=case_material.file)));
ALTER POLICY task_plan_write ON desk.task_plan WITH CHECK
 (zr.allowed(project_id) and actor=(select login from desk.identity() where level in ('admin','operator') or (select hub.can_submit()))
  and (assignee is null or exists(select 1 from desk.account a where a.login=assignee and a.project_id=task_plan.project_id
    and a.enabled and a.login in (select hub.handlers())))
  and exists(select 1 from zr.object o where o.id=task_plan.task and o.project_id=task_plan.project_id and o.rev=task_plan.rev));

-- Independent checks on the persisted author, including requests outside the UI.
CREATE FUNCTION desk.check_team_review() RETURNS trigger
 LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
DECLARE submitter text;
BEGIN
 IF TG_TABLE_NAME='case_step' THEN
   IF NEW.decision NOT IN ('通过','退回') THEN RETURN NEW; END IF;
   SELECT coalesce(principal_author,author) INTO submitter FROM desk.case_action
     WHERE id=NEW.subject AND project_id=NEW.project_id;
   IF submitter IS NOT NULL AND submitter<>coalesce(NEW.principal_login,NEW.actor) THEN RETURN NEW; END IF;
 ELSIF TG_TABLE_NAME='origin_review' THEN
   IF NEW.state='待律师复核' THEN RETURN NEW; END IF;
   SELECT principal_login INTO submitter FROM desk.origin_review WHERE project_id=NEW.project_id
    AND number=NEW.number AND rev=NEW.rev-1 AND state='待律师复核';
   IF submitter IS NOT NULL AND submitter<>NEW.principal_login THEN RETURN NEW; END IF;
 ELSE
   IF NEW.state IN ('送审','撤回') THEN RETURN NEW; END IF;
   IF TG_TABLE_NAME='fact_event' THEN
     SELECT actor INTO submitter FROM desk.fact_event WHERE project_id=NEW.project_id
       AND key=NEW.key AND rev=NEW.rev-1 AND state='送审';
   ELSE
     EXECUTE format('select actor from desk.%I where project_id=$1 and %I=$2 and rev=$3 and state=''送审''',
       TG_TABLE_NAME,TG_ARGV[0]) INTO submitter USING NEW.project_id,
       (to_jsonb(NEW)->>TG_ARGV[0])::uuid, NEW.rev-1;
   END IF;
   IF submitter IS NOT NULL AND submitter<>NEW.actor THEN RETURN NEW; END IF;
 END IF;
 RAISE EXCEPTION 'missing independent submission' USING ERRCODE='42501';
END$$;
REVOKE ALL ON FUNCTION desk.check_team_review() FROM PUBLIC;
CREATE TRIGGER independent_vote BEFORE INSERT ON desk.claim_step FOR EACH ROW EXECUTE FUNCTION desk.check_team_review('subject');
CREATE TRIGGER independent_vote BEFORE INSERT ON desk.amount_review FOR EACH ROW EXECUTE FUNCTION desk.check_team_review('candidate');
CREATE TRIGGER independent_vote BEFORE INSERT ON desk.box_event FOR EACH ROW EXECUTE FUNCTION desk.check_team_review('candidate');
CREATE TRIGGER independent_vote BEFORE INSERT ON desk.fact_event FOR EACH ROW EXECUTE FUNCTION desk.check_team_review('key');
CREATE TRIGGER independent_vote BEFORE INSERT ON desk.case_step FOR EACH ROW EXECUTE FUNCTION desk.check_team_review();


-- Reuse the installed archive exclusion list. Fail closed if an expected
-- expression changed. Do not duplicate any customer-specific path patterns.
DO $upgrade$
DECLARE fn regprocedure; body text; prior_fn regprocedure; before text; after text;
BEGIN
 FOR fn,before,after IN VALUES
 ('desk.bin_action(jsonb,text,uuid)'::regprocedure,'u.level NOT IN (''operator'',''admin'')','(u.level NOT IN (''operator'',''admin'') AND NOT hub.can_submit())'),
 ('desk.retry_delivery(uuid)','u.level=''operator'' AND d.actor=u.login','(u.level=''operator'' OR hub.can_submit()) AND d.actor=u.login'),
 ('desk.retry_intake(uuid)','WHERE level IN (''admin'',''operator'')','WHERE level IN (''admin'',''operator'') OR hub.can_submit()'),
 ('hub.retry(uuid)','WHERE level IN (''admin'',''operator'')','WHERE level IN (''admin'',''operator'') OR hub.can_submit()'),
 ('hub.archive_info(uuid)','JOIN hub.signin i USING(project_id,login)','JOIN hub.principal i USING(project_id,login)'),
 ('hub.archive_info(uuid)','hub.cloud_account(i.subject)','hub.cloud_account(i.subject::uuid)'),
 ('hub.archive_info(uuid)','u.level=''operator''','hub.project_member()'),
 ('hub.archive_record(uuid,bigint,uuid,text,uuid)','JOIN hub.signin i USING(project_id,login) JOIN hub.principal p USING(project_id,login)','JOIN hub.principal p USING(project_id,login)'),
 ('hub.archive_record(uuid,bigint,uuid,text,uuid)','FOR SHARE OF b,i,p,f,j','FOR SHARE OF b,p,f,j'),
 ('hub.archive_record(uuid,bigint,uuid,text,uuid)','u.level=''operator''','hub.project_member()'),
 ('hub.archive_record(uuid,bigint,uuid,text,uuid)','JOIN hub.signin i USING(project_id,login)','JOIN hub.principal i USING(project_id,login)'),
 ('hub.archive_record(uuid,bigint,uuid,text,uuid)','u.login,i.subject,v.id','u.login,i.subject::uuid,v.id')
 LOOP
   IF prior_fn IS DISTINCT FROM fn THEN
     IF prior_fn IS NOT NULL THEN EXECUTE body; END IF;
     body:=pg_get_functiondef(fn); prior_fn:=fn;
   END IF;
   IF position(before IN body)=0 THEN RAISE EXCEPTION 'unexpected definition %',fn; END IF;
   body:=replace(body,before,after);
 END LOOP;
 EXECUTE body;
END $upgrade$;
CREATE OR REPLACE FUNCTION desk.move_work() RETURNS TABLE(project_id uuid,path text,trash boolean,scope jsonb,subject text,fid text,sha text,bytes bigint)
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT x.project_id,x.path,x.desired='回收',d.scope,i.subject::text,d.fid,v.sha256,v.size_bytes
 FROM desk.removal x JOIN desk.delivery d USING(project_id,file,path) JOIN hub.binding b USING(project_id)
 JOIN zr.version v ON v.id=d.file JOIN desk.account a ON (a.project_id,a.login)=(x.project_id,x.actor)
 LEFT JOIN hub.principal i ON (i.project_id,i.login)=(x.project_id,x.actor)
 WHERE zr.allowed(x.project_id) AND x.status IN ('排队中','重试中') AND x.due<=now() AND b.scope=d.scope AND b.healthy
 AND b.checked>now()-interval '150 seconds' AND d.state='已同步' AND a.enabled
 AND (a.level='admin' OR (a.level IN ('operator','lawyer') AND EXISTS(SELECT FROM hub.cloud_account(i.subject::uuid) ca WHERE (ca.login,ca.level,ca.project_id)=(a.login,a.level,a.project_id))))
 ORDER BY x.due LIMIT 1 FOR UPDATE OF x SKIP LOCKED
$$;
COMMIT;
