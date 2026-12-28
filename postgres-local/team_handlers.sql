BEGIN;
SET LOCAL ROLE zr_owner;
CREATE OR REPLACE FUNCTION hub.handlers() RETURNS SETOF text LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog AS $$
 SELECT a.login FROM desk.identity() u JOIN desk.account a USING(project_id)
 WHERE a.enabled AND u.level IN ('admin','operator','lawyer','reader') AND
 (a.level='operator' OR (a.level='lawyer' AND EXISTS(
    SELECT FROM hub.team t JOIN LATERAL hub.cloud_account(t.subject) b USING(project_id,login,level)
    WHERE t.login=a.login AND t.project_id=a.project_id)))
$$;
COMMIT;
