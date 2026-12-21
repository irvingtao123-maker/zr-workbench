BEGIN;
SET LOCAL ROLE zr_owner;
CREATE TABLE desk.delivery (
 project_id uuid NOT NULL, file uuid NOT NULL, path text NOT NULL CHECK(octet_length(path) BETWEEN 1 AND 2048),
 actor text NOT NULL REFERENCES desk.account(login), scope jsonb NOT NULL, subject text,
 created timestamptz NOT NULL DEFAULT clock_timestamp(), state text NOT NULL DEFAULT '待同步'
 CHECK(state IN ('待同步','重试中','已同步','同名冲突','需处理')),
 tries integer NOT NULL DEFAULT 0,due timestamptz NOT NULL DEFAULT now(),
 fid text, etag text, PRIMARY KEY(project_id,path),
 FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id));
CREATE INDEX delivery_pending ON desk.delivery(project_id,due) WHERE state IN ('待同步','重试中');
CREATE INDEX delivery_file ON desk.delivery(file);
ALTER TABLE desk.delivery ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON desk.delivery FROM PUBLIC,zr_web,zr_extract,zr_sync;
GRANT SELECT(project_id,file,path,created,state) ON desk.delivery TO zr_web;
GRANT SELECT(project_id,file,path,created) ON desk.delivery TO zr_extract;
GRANT SELECT(project_id,file,path,state,fid) ON desk.delivery TO zr_sync;
GRANT USAGE ON SCHEMA desk TO zr_sync;
CREATE POLICY view_paths ON desk.delivery FOR SELECT TO zr_web USING(
 zr.allowed(project_id) AND (SELECT level FROM desk.identity()) IN ('operator','admin','lawyer'));
CREATE POLICY worker_paths ON desk.delivery FOR SELECT TO zr_extract,zr_sync USING(zr.allowed(project_id));
CREATE FUNCTION desk.queue_delivery(k uuid, dest text) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF dest IS NULL OR octet_length(dest)>2048 OR cardinality(string_to_array(dest,'/'))>64 OR
 EXISTS(SELECT FROM unnest(string_to_array(dest,'/')) s WHERE s='' OR s<>btrim(s) OR
 left(s,1)='.' OR octet_length(s)>255 OR s ~ '[:\\[:cntrl:]]|%[0-9a-fA-F]{2}') THEN RETURN false; END IF;
 INSERT INTO desk.delivery(project_id,file,path,actor,scope,subject)
 SELECT u.project_id,v.id,dest,u.login,b.scope,i.subject::text FROM desk.identity() u
 JOIN hub.binding b USING(project_id) JOIN zr.version v USING(project_id)
 LEFT JOIN hub.signin i USING(project_id,login)
 WHERE v.id=k AND NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=k)
 AND (u.level='admin' OR (u.level='operator' AND EXISTS(SELECT FROM hub.cloud_account(i.subject) a WHERE a.login=u.login)))
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END$$;
CREATE FUNCTION desk.delivery_work()
 RETURNS TABLE(project_id uuid,file uuid,path text,scope jsonb,subject text,sha text,body bytea,original text,size_bytes bigint)
 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT d.project_id,d.file,d.path,d.scope,d.subject,v.sha256,c.body,l.path,v.size_bytes
 FROM desk.delivery d JOIN hub.binding b USING(project_id) JOIN desk.account a ON
 (a.project_id,a.login)=(d.project_id,d.actor)
 JOIN zr.version v ON (v.project_id,v.id)=(d.project_id,d.file)
 JOIN zr.location l ON (l.project_id,l.file)=(d.project_id,d.file)
 LEFT JOIN desk.content c ON (c.project_id,c.file)=(d.project_id,d.file)
 WHERE zr.allowed(d.project_id) AND d.state IN ('待同步','重试中') AND d.due<=clock_timestamp()
 AND b.healthy AND b.checked>clock_timestamp()-interval '150 seconds' AND b.scope=d.scope
 AND a.enabled AND ((d.subject IS NULL AND a.level='admin') OR
 (a.level='operator' AND EXISTS(SELECT FROM hub.cloud_account(d.subject::uuid) a WHERE a.login=d.actor)))
 ORDER BY d.due,d.path LIMIT 1 FOR UPDATE OF d SKIP LOCKED
$$;
CREATE FUNCTION desk.delivery_result(k uuid,dest text,result text,remote_id text,remote_tag text)
 RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF result NOT IN ('已同步','同名冲突','重试中') OR (result='已同步' AND
  (coalesce(remote_id,'')='' OR coalesce(remote_tag,'')='')) THEN RETURN false; END IF;
 UPDATE desk.delivery d SET state=case when result='重试中' and tries>=4 then '需处理' else result end,
 tries=tries+1, due=clock_timestamp()+interval '15 seconds'*(1<<least(tries,4)),fid=remote_id,etag=remote_tag
 WHERE zr.allowed(d.project_id) AND d.file=k AND d.path=dest AND d.state IN ('待同步','重试中');
 RETURN FOUND;
END$$;
CREATE FUNCTION desk.retry_delivery(k uuid) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 UPDATE desk.delivery d SET state='待同步',tries=0,due=clock_timestamp() FROM desk.identity() u
 WHERE (u.project_id,d.file)=(d.project_id,k) AND (u.level='admin' OR (u.level='operator' AND d.actor=u.login))
 AND d.state IN ('重试中','需处理','同名冲突');
 RETURN FOUND;
END$$;
REVOKE ALL ON FUNCTION desk.queue_delivery(uuid,text),desk.retry_delivery(uuid),desk.delivery_work(),
 desk.delivery_result(uuid,text,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.queue_delivery(uuid,text),desk.retry_delivery(uuid) TO zr_web;
GRANT EXECUTE ON FUNCTION desk.delivery_work(),desk.delivery_result(uuid,text,text,text,text) TO zr_sync;
COMMIT;
