BEGIN;
SET LOCAL ROLE zr_owner;
-- Single snapshot for the entire cabinet. The download endpoint rechecks
-- the current session, grant, version hash and document ACL independently.
CREATE FUNCTION hub.reader_files() RETURNS SETOF uuid
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT DISTINCT f.local_id FROM desk.identity() i
 JOIN hub.team t USING(login,project_id,level)
 JOIN hub.file f USING(project_id)
 JOIN zr.version v ON v.id=f.local_id AND v.project_id=f.project_id AND v.sha256=f.sha
 WHERE i.level='reader' AND f.state='正常' AND t.subject::text=ANY(f.acl)
 AND EXISTS(SELECT FROM hub.cloud_account(t.subject))
$$;
REVOKE ALL ON FUNCTION hub.reader_files() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.reader_files() TO zr_web;
COMMIT;
