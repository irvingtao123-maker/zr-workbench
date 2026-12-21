-- A confirmed project copy survives job retirement. No grants on source metadata.
BEGIN;
SET LOCAL ROLE zr_owner;
SET LOCAL lock_timeout='3s';

CREATE TABLE desk.cloud_archive (
 project_id uuid NOT NULL, fid text NOT NULL, rev integer NOT NULL CHECK (rev > 0),
 job uuid NOT NULL, path text NOT NULL, etag text NOT NULL,
 sha text NOT NULL CHECK (sha ~ '^[0-9a-f]{64}$'), bytes bigint NOT NULL CHECK (bytes BETWEEN 1 AND 52428800),
 scope jsonb NOT NULL, epoch bigint NOT NULL, acl text[] NOT NULL,
 actor text NOT NULL REFERENCES desk.account(login), subject uuid NOT NULL,
 file uuid NOT NULL, mode text NOT NULL CHECK (mode IN ('new','version','reuse')),
 prior uuid, created timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (project_id,fid,rev), UNIQUE (project_id,job),
 FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id),
 FOREIGN KEY(project_id,prior) REFERENCES zr.version(project_id,id),
 CHECK ((mode='new' AND prior IS NULL) OR (mode='version' AND prior IS NOT NULL AND prior<>file)
         OR (mode='reuse' AND prior IS NOT NULL AND prior=file))
);
ALTER TABLE desk.cloud_archive ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON desk.cloud_archive FROM PUBLIC,zr_web;
CREATE INDEX cloud_archive_version ON desk.cloud_archive(project_id,file);
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON desk.cloud_archive FOR EACH ROW EXECUTE FUNCTION zr.immutable();

-- Return a plan only to the bound manager. No listing of old paths, ACLs or actors.
-- 'internal' means visible to every internal project member in managed_space.
CREATE FUNCTION hub.archive_info(jid uuid)
 RETURNS TABLE(epoch bigint, eligible boolean, archived uuid, recorded_sha text,
               recorded_mode text, recorded_prior uuid, previous uuid, previous_rev integer, owned boolean)
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT b.epoch,
   f.visibility='internal' AND j.state='已完成' AND j.stage='结束'
   AND f.bytes BETWEEN 1 AND 52428800 AND j.extraction IS NOT NULL
   AND NOT EXISTS (SELECT FROM jsonb_each(b.members) m
     WHERE m.value->>0 IN ('admin','lawyer') AND m.key<>b.scope->>3
     AND (m.key=ANY(f.acl)) IS NOT TRUE)
   AND NOT EXISTS (SELECT FROM hub.excluded e WHERE (e.project_id,e.sha)=(j.project_id,j.sha))
   AND NOT EXISTS (SELECT FROM hub.event e WHERE e.project_id=j.project_id AND e.snapshot->>'sha'=j.sha
       AND e.snapshot->>'path' ~* '__PRIVATE_EXCLUSION__|试用|测试|演练|ZR[-_ ]?QA|SYNTHETIC|FIXTURE|SAMPLE')
   AND ((j.summary->>'policy' IN ('DeepSeek V4 Pro','无金额') AND j.summary->>'recognized'='true')
     OR EXISTS (SELECT FROM zr.version v WHERE (v.project_id,v.sha256)=(j.project_id,j.sha))),
   a.file,a.sha,a.mode,a.prior,last_copy.file,last_copy.rev,
   EXISTS (SELECT FROM desk.cloud_archive origin
     WHERE (origin.project_id,origin.fid,origin.file)=(j.project_id,j.fid,last_copy.file)
       AND origin.mode IN ('new','version'))
 FROM desk.identity() u
 JOIN hub.signin i USING(project_id,login)
 JOIN hub.binding b USING(project_id)
 JOIN hub.job j USING(project_id)
 JOIN hub.file f USING(project_id,fid)
 LEFT JOIN desk.cloud_archive a ON (a.project_id,a.fid,a.rev)=(j.project_id,j.fid,j.rev)
 LEFT JOIN LATERAL (SELECT r.file,r.rev FROM desk.cloud_archive r
    WHERE (r.project_id,r.fid)=(j.project_id,j.fid) ORDER BY r.rev DESC LIMIT 1) last_copy ON true
 WHERE j.id=jid AND u.level='operator' AND hub.can_read(j.project_id,j.fid)
 AND EXISTS (SELECT FROM hub.cloud_account(i.subject) c WHERE c.login=u.login AND c.project_id=u.project_id)
 AND b.checked>clock_timestamp()-interval '150 seconds'
 AND EXISTS (SELECT FROM desk.session s WHERE s.digest=current_setting('desk.session',true)
       AND s.login=u.login AND s.expires>clock_timestamp())
$$;

-- All network I/O must have completed before taking these short locks.
-- NOWAIT breaks a possible cycle with a sync withdrawing an active session.
CREATE FUNCTION hub.archive_record(jid uuid, expected_epoch bigint, target uuid, action text, base uuid)
 RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE plan record;
BEGIN
 PERFORM 1 FROM desk.identity() u JOIN hub.binding b USING(project_id)
 JOIN hub.signin i USING(project_id,login) JOIN hub.principal p USING(project_id,login)
 JOIN hub.job j USING(project_id) JOIN hub.file f USING(project_id,fid)
 WHERE j.id=jid AND u.level='operator' AND hub.can_read(j.project_id,j.fid)
 FOR SHARE OF b,i,p,f,j NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;

 SELECT * INTO plan FROM hub.archive_info(jid);
 IF NOT FOUND OR plan.eligible IS NOT TRUE OR plan.epoch IS DISTINCT FROM expected_epoch THEN
    RETURN false;
 END IF;
 IF plan.archived IS NOT NULL THEN
    RETURN plan.archived=target AND plan.recorded_mode=action AND plan.recorded_prior IS NOT DISTINCT FROM base;
 END IF;

 INSERT INTO desk.cloud_archive(project_id,fid,rev,job,path,etag,sha,bytes,scope,epoch,acl,
                               actor,subject,file,mode,prior)
 SELECT j.project_id,j.fid,j.rev,j.id,j.path,j.etag,j.sha,j.bytes,b.scope,b.epoch,f.acl,
        u.login,i.subject,v.id,action,base
 FROM desk.identity() u JOIN hub.signin i USING(project_id,login)
 JOIN hub.binding b USING(project_id) JOIN hub.job j USING(project_id)
 JOIN hub.file f USING(project_id,fid)
 JOIN zr.version v ON (v.project_id,v.id,v.sha256,v.size_bytes)=(j.project_id,target,j.sha,j.bytes)
 WHERE j.id=jid AND (plan.previous_rev IS NULL OR plan.previous_rev<j.rev)
   AND NOT EXISTS (SELECT FROM zr.version n WHERE n.prior=target)
   AND (v.legacy_id IS NOT NULL OR EXISTS (SELECT FROM desk.content c
        WHERE (c.project_id,c.file)=(v.project_id,v.id) AND octet_length(c.body)=j.bytes
        AND encode(sha256(c.body),'hex')=j.sha))
   AND ((action='new' AND plan.previous IS NULL AND base IS NULL AND v.prior IS NULL AND v.legacy_id IS NULL)
     OR (action='version' AND plan.owned AND base=plan.previous AND v.prior=base AND v.legacy_id IS NULL)
     OR (action='reuse' AND base=target AND (plan.previous IS NULL OR plan.previous=target)));
 RETURN FOUND;
END$$;
REVOKE ALL ON FUNCTION hub.archive_info(uuid),hub.archive_record(uuid,bigint,uuid,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.archive_info(uuid),hub.archive_record(uuid,bigint,uuid,text,uuid) TO zr_web;
COMMIT;
