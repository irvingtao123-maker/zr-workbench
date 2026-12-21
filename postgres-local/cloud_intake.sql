-- V1. The cloud source owns visibility and version. Never append an original to zr.version
-- just because it appeared in WebDAV. Removal of the live job also retires its derived data.
SET LOCAL ROLE zr_owner;
CREATE TABLE hub.job (
 project_id uuid NOT NULL, fid text NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(),
 rev int NOT NULL, etag text NOT NULL, sha text NOT NULL, path text NOT NULL, bytes bigint NOT NULL,
 state text NOT NULL DEFAULT '排队中' CHECK(state IN ('排队中','处理中','已完成','待重试','需处理')),
 stage text NOT NULL DEFAULT '识别' CHECK(stage IN ('识别','判读','结束')),
 attempts int NOT NULL DEFAULT 0 CHECK(attempts>=0), due timestamptz NOT NULL DEFAULT now(),
 touched timestamptz NOT NULL DEFAULT now(), lease uuid, detail text NOT NULL DEFAULT '',
 summary jsonb NOT NULL DEFAULT '{}', extraction jsonb,
 PRIMARY KEY(project_id,fid), UNIQUE(project_id,id), UNIQUE(id),
 FOREIGN KEY(project_id,fid) REFERENCES hub.file,
 CHECK((state='处理中')=(lease IS NOT NULL)), CHECK(state<>'已完成' OR stage='结束'));
CREATE INDEX job_pending ON hub.job(project_id,due) WHERE state IN ('排队中','处理中','待重试');
CREATE TABLE hub.feedback(
 project_id uuid NOT NULL, job uuid NOT NULL, idx int NOT NULL CHECK(idx>=0),
 revision int NOT NULL CHECK(revision>0), actor text NOT NULL REFERENCES desk.account,
 decision text NOT NULL CHECK(decision IN ('建议关联','待补证','建议排除','复核通过','复核退回')),
 seq int, reason text NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 500), created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(project_id,job,idx,revision), FOREIGN KEY(project_id,job) REFERENCES hub.job(project_id,id) ON DELETE CASCADE);
CREATE TABLE hub.excluded(
 project_id uuid REFERENCES hub.binding, sha text CHECK(sha ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(project_id,sha));
-- A previously removed trial copy remains local-only even when renamed.
INSERT INTO hub.excluded SELECT DISTINCT project_id,sha FROM hub.file WHERE path LIKE '首批案卷___PRIVATE_EXCLUSION__资产核查/%' AND state='已移出';
CREATE FUNCTION hub.queue_file() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
BEGIN
 IF NEW.state<>'正常' OR cardinality(NEW.acl)=0 OR NEW.local_id IS NOT NULL THEN
    DELETE FROM hub.job WHERE (project_id,fid)=(NEW.project_id,NEW.fid);
    RETURN NULL;
 END IF;
 DELETE FROM hub.job WHERE (project_id,fid)=(NEW.project_id,NEW.fid)
    AND (rev,sha,etag,path,bytes) IS DISTINCT FROM (NEW.rev,NEW.sha,NEW.etag,NEW.path,NEW.bytes);
 INSERT INTO hub.job(project_id,fid,rev,etag,sha,path,bytes)
 VALUES(NEW.project_id,NEW.fid,NEW.rev,NEW.etag,NEW.sha,NEW.path,NEW.bytes)
 ON CONFLICT(project_id,fid) DO NOTHING;
 RETURN NULL;
END$$;
REVOKE ALL ON FUNCTION hub.queue_file() FROM PUBLIC;
CREATE TRIGGER enqueue_change AFTER INSERT OR UPDATE ON hub.file FOR EACH ROW EXECUTE FUNCTION hub.queue_file();
INSERT INTO hub.job(project_id,fid,rev,etag,sha,path,bytes)
 SELECT project_id,fid,rev,etag,sha,path,bytes FROM hub.file WHERE state='正常' AND local_id IS NULL AND cardinality(acl)>0;

CREATE FUNCTION hub.can_read(p_id uuid,file_id text) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
 SET search_path=pg_catalog AS $$
 SELECT EXISTS(SELECT FROM desk.identity() u JOIN hub.principal p USING(project_id,login)
 JOIN hub.binding b USING(project_id) JOIN hub.file f USING(project_id) JOIN hub.job j USING(project_id,fid)
 WHERE u.level IN ('admin','operator','lawyer') AND b.project_id=p_id AND f.fid=file_id
 AND b.healthy AND b.checked>now()-interval '150 seconds' AND f.state='正常' AND f.local_id IS NULL
 AND (j.rev,j.sha,j.etag,j.path,j.bytes)=(f.rev,f.sha,f.etag,f.path,f.bytes)
 AND p.subject=ANY(f.acl) AND p.subject<>b.scope->>3
 AND (b.members->p.subject->>0) IN ('admin','lawyer')
 AND (b.members->p.subject->>1) IN ('manager','editor','viewer'))
$$;
CREATE FUNCTION hub.source(jid uuid) RETURNS TABLE(scope jsonb, subject text)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT b.scope,p.subject FROM desk.identity() u JOIN hub.principal p USING(project_id,login)
 JOIN hub.binding b USING(project_id) JOIN hub.job j USING(project_id) WHERE j.id=jid AND hub.can_read(j.project_id,j.fid)
$$;
CREATE FUNCTION hub.retry(jid uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 UPDATE hub.job j SET state='排队中',due=now(),attempts=0,touched=now(),detail=''
 WHERE j.id=jid AND j.state IN ('需处理','待重试') AND hub.can_read(j.project_id,j.fid)
 AND EXISTS(SELECT FROM desk.identity() WHERE level in ('admin','operator'));
 RETURN FOUND;
END$$;
REVOKE ALL ON FUNCTION hub.source(uuid),hub.can_read(uuid,text),hub.retry(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.source(uuid),hub.can_read(uuid,text),hub.retry(uuid) TO zr_web;
ALTER TABLE hub.job ENABLE ROW LEVEL SECURITY;
ALTER TABLE hub.excluded ENABLE ROW LEVEL SECURITY;
ALTER TABLE hub.feedback ENABLE ROW LEVEL SECURITY;
CREATE POLICY worker ON hub.job TO zr_sync USING(zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE POLICY exclusions ON hub.excluded FOR SELECT TO zr_sync USING(zr.allowed(project_id));
GRANT SELECT ON hub.excluded,hub.job TO zr_sync;
GRANT UPDATE(state,stage,attempts,due,touched,lease,detail,summary,extraction) ON hub.job TO zr_sync;
GRANT SELECT ON hub.job,hub.feedback TO zr_web;
GRANT INSERT(project_id,job,idx,revision,actor,decision,seq,reason) ON hub.feedback TO zr_web;
CREATE POLICY see_job ON hub.job FOR SELECT TO zr_web USING(hub.can_read(project_id,fid));
CREATE POLICY see_feedback ON hub.feedback FOR SELECT TO zr_web USING(EXISTS(SELECT FROM hub.job j WHERE j.id=job));
CREATE POLICY add_feedback ON hub.feedback FOR INSERT TO zr_web WITH CHECK(
 EXISTS(SELECT FROM hub.job j WHERE j.id=job AND idx<jsonb_array_length(j.extraction->'amounts'))
 AND (seq IS NULL OR EXISTS(SELECT FROM zr.line l WHERE l.project_id=feedback.project_id AND l.seq=feedback.seq))
 AND actor=(SELECT login FROM desk.identity() WHERE
  CASE WHEN decision IN ('复核通过','复核退回') THEN level='lawyer' ELSE level IN ('operator','admin') END)
);
RESET ROLE;
