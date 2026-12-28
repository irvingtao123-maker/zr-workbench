BEGIN;
SET LOCAL ROLE zr_owner;
-- cloud_account checks the complete protected set. Check once per session
-- and statement, then check every returned version against that member.
CREATE OR REPLACE FUNCTION hub.reader_files() RETURNS SETOF uuid
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 WITH member AS MATERIALIZED (
   SELECT t.project_id,t.subject::text AS uid
   FROM desk.identity() i JOIN hub.team t USING(login,project_id,level)
   WHERE i.level='reader' AND EXISTS(SELECT FROM hub.cloud_account(t.subject))
 )
 SELECT DISTINCT f.local_id FROM member m JOIN hub.file f USING(project_id)
 JOIN zr.version v ON v.id=f.local_id AND v.project_id=f.project_id AND v.sha256=f.sha
 WHERE f.state='正常' AND m.uid=ANY(f.acl)
$$;
COMMIT;
