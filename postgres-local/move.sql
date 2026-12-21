BEGIN;
SET LOCAL ROLE zr_owner;
CREATE FUNCTION desk.move_work() RETURNS TABLE(project_id uuid,path text,trash boolean,scope jsonb,subject text,fid text,sha text,bytes bigint)
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT x.project_id,x.path,x.desired='回收',d.scope,i.subject::text,d.fid,v.sha256,v.size_bytes
 FROM desk.removal x JOIN desk.delivery d USING(project_id,file,path) JOIN hub.binding b USING(project_id)
 JOIN zr.version v ON v.id=d.file JOIN desk.account a ON (a.project_id,a.login)=(x.project_id,x.actor)
 LEFT JOIN hub.signin i ON (i.project_id,i.login)=(x.project_id,x.actor)
 WHERE zr.allowed(x.project_id) AND x.status IN ('排队中','重试中') AND x.due<=now() AND b.scope=d.scope AND b.healthy
 AND b.checked>now()-interval '150 seconds' AND d.state='已同步' AND a.enabled
 AND (a.level='admin' OR (a.level='operator' AND EXISTS(SELECT FROM hub.cloud_account(i.subject) ca WHERE ca.login=a.login)))
 ORDER BY x.due LIMIT 1 FOR UPDATE OF x SKIP LOCKED
$$;
REVOKE ALL ON FUNCTION desk.move_work() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.move_work() TO zr_sync;
COMMIT;
