BEGIN;
SET LOCAL ROLE zr_owner;

-- A local lawyer account alone never confers permission to upload.
CREATE FUNCTION hub.can_submit() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (
   SELECT FROM desk.identity() u JOIN hub.team t USING(project_id,login,level)
   CROSS JOIN LATERAL hub.cloud_account(t.subject) a
   WHERE u.level='lawyer' AND (a.login,a.project_id,a.level)=(u.login,u.project_id,u.level))
$$;
REVOKE ALL ON FUNCTION hub.can_submit() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.can_submit() TO zr_web;

ALTER POLICY new_object ON zr.object WITH CHECK (
 (kind IN ('task','document','version','location','anchor','citation','relation')
 AND (SELECT level FROM desk.identity()) IN ('operator','admin'))
 OR (kind IN ('document','version','location') AND (SELECT hub.can_submit())));
ALTER POLICY writer ON zr.document WITH CHECK (
 (SELECT level FROM desk.identity()) IN ('operator','admin')
 OR (batch='工作台上传' AND access='内部' AND (SELECT hub.can_submit())));
ALTER POLICY writer ON zr.version WITH CHECK (
 (SELECT level FROM desk.identity()) IN ('operator','admin')
 OR (legacy_id IS NULL AND signed='未核' AND readable='上传件' AND (SELECT hub.can_submit())));
ALTER POLICY writer ON zr.location WITH CHECK (
 (SELECT level FROM desk.identity()) IN ('operator','admin')
 OR (space='原件库' AND (SELECT hub.can_submit())));
CREATE POLICY team_append ON desk.note FOR INSERT TO zr_web WITH CHECK (
 zr.allowed(project_id) AND author=(SELECT login FROM desk.identity()) AND (SELECT hub.can_submit()));

CREATE OR REPLACE FUNCTION desk.queue_delivery(k uuid, dest text) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF dest IS NULL OR octet_length(dest)>2048 OR cardinality(string_to_array(dest,'/'))>64 OR
 EXISTS(SELECT FROM unnest(string_to_array(dest,'/')) s WHERE s='' OR s<>btrim(s) OR
 left(s,1)='.' OR octet_length(s)>255 OR s ~ '[:\\[:cntrl:]]|%[0-9a-fA-F]{2}') THEN RETURN false; END IF;
 INSERT INTO desk.delivery(project_id,file,path,actor,scope,subject)
 SELECT u.project_id,v.id,dest,u.login,b.scope,i.subject::text FROM desk.identity() u
 JOIN hub.binding b USING(project_id) JOIN zr.version v USING(project_id)
 LEFT JOIN (SELECT project_id,login,subject,'operator' AS level FROM hub.signin
            UNION ALL SELECT project_id,login,subject,level FROM hub.team WHERE level='lawyer') i
 USING(project_id,login,level)
 WHERE v.id=k AND NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=k)
 AND (u.level='admin' OR (u.level IN ('operator','lawyer') AND EXISTS(SELECT FROM hub.cloud_account(i.subject) a WHERE (a.login,a.project_id,a.level)=(u.login,u.project_id,u.level))))
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END$$;

CREATE OR REPLACE FUNCTION desk.delivery_work()
 RETURNS TABLE(project_id uuid,file uuid,path text,scope jsonb,subject text,sha text,body bytea,original text,size_bytes bigint)
 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT d.project_id,d.file,d.path,d.scope,d.subject,v.sha256,c.body,l.path,v.size_bytes
 FROM desk.delivery d JOIN hub.binding b USING(project_id) JOIN desk.account a ON
 (a.project_id,a.login)=(d.project_id,d.actor)
 JOIN zr.version v ON (v.project_id,v.id)=(d.project_id,d.file)
 JOIN zr.location l ON (l.project_id,l.file)=(d.project_id,d.file)
 LEFT JOIN desk.content c ON (c.project_id,c.file)=(d.project_id,d.file)
 WHERE zr.allowed(d.project_id) AND d.state IN ('待同步','重试中') AND d.due<=clock_timestamp()
 AND NOT EXISTS(SELECT FROM desk.removal x WHERE (x.project_id,x.path)=(d.project_id,d.path) AND x.desired<>'恢复')
 AND b.healthy AND b.checked>clock_timestamp()-interval '150 seconds' AND b.scope=d.scope
 AND a.enabled AND ((d.subject IS NULL AND a.level='admin') OR
 (a.level IN ('operator','lawyer') AND EXISTS(SELECT FROM hub.cloud_account(d.subject::uuid) s
   WHERE (s.login,s.project_id,s.level)=(d.actor,d.project_id,a.level))))
 ORDER BY d.due,d.path LIMIT 1 FOR UPDATE OF d SKIP LOCKED
$$;

CREATE OR REPLACE FUNCTION desk.open_pack(k uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 INSERT INTO desk.unpack(project_id,file)
 SELECT u.project_id,k FROM desk.identity() u JOIN zr.version v USING(project_id)
 JOIN zr.location l ON l.file=v.id WHERE v.id=k AND v.legacy_id IS NULL AND (u.level IN ('operator','admin') OR hub.can_submit())
 AND lower(l.filename) LIKE '%.zip' AND k NOT IN (SELECT desk.bin_ids())
 AND EXISTS(SELECT FROM desk.delivery d WHERE d.file=k AND (d.actor=u.login OR u.level='admin'))
 ON CONFLICT(file) DO UPDATE SET state='排队中' WHERE desk.unpack.state='需处理';
 RETURN FOUND;
END$$;

COMMIT;
