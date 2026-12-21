-- Apply atomically from cloud_setup.py. Job contents follow the live object.
-- Preserve only decisions for audit. Authorizations are checked again on read.
SET LOCAL ROLE zr_owner;
CREATE TABLE hub.opinion_history(
 project_id uuid NOT NULL, fid text NOT NULL, job uuid NOT NULL, rev int NOT NULL,
 sha text NOT NULL, acl text[] NOT NULL, idx int NOT NULL, anchor text NOT NULL CHECK(anchor ~ '^[0-9a-f]{64}$'),
 revision int NOT NULL, actor text NOT NULL, decision text NOT NULL, seq int, reason text NOT NULL,
 created timestamptz NOT NULL, PRIMARY KEY(project_id,job,idx,revision),
 FOREIGN KEY(project_id,fid) REFERENCES hub.file);
CREATE INDEX opinion_file ON hub.opinion_history(project_id,fid,rev,sha,idx);
ALTER TABLE hub.opinion_history ENABLE ROW LEVEL SECURITY;
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON hub.opinion_history FOR EACH ROW EXECUTE FUNCTION zr.immutable();
CREATE FUNCTION hub.keep_opinion() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
BEGIN
 INSERT INTO hub.opinion_history
 SELECT j.project_id,j.fid,j.id,j.rev,j.sha,f.acl,NEW.idx,j.extraction->'amounts'->NEW.idx->>'fp',
        NEW.revision,NEW.actor,NEW.decision,NEW.seq,NEW.reason,NEW.created
 FROM hub.job j JOIN hub.file f USING(project_id,fid)
 WHERE j.id=NEW.job AND j.project_id=NEW.project_id AND f.state='正常'
 AND (j.rev,j.sha,j.etag,j.path,j.bytes)=(f.rev,f.sha,f.etag,f.path,f.bytes);
 IF NOT FOUND THEN RAISE EXCEPTION 'stale object' USING ERRCODE='40001'; END IF;
 RETURN NULL;
END$$;
CREATE TRIGGER keep_opinion AFTER INSERT ON hub.feedback FOR EACH ROW EXECUTE FUNCTION hub.keep_opinion();

CREATE FUNCTION hub.prior_opinions(jid uuid,first_idx int)
 RETURNS TABLE(idx int,revision int,actor text,decision text,seq int,reason text,at_time timestamptz)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT h.idx,h.revision,h.actor,h.decision,h.seq,h.reason,h.created
 FROM desk.identity() u JOIN hub.principal p USING(project_id,login)
 JOIN hub.job j USING(project_id) JOIN hub.opinion_history h USING(project_id,fid,sha,rev)
 WHERE j.id=jid AND hub.can_read(j.project_id,j.fid)
 AND p.subject=ANY(h.acl) AND h.job<>j.id AND h.idx BETWEEN first_idx AND first_idx+39
 AND h.anchor=j.extraction->'amounts'->h.idx->>'fp'
 ORDER BY h.created DESC,h.revision DESC
$$;
-- Viewer and service identities cannot write decisions, even with a local professional role.
CREATE FUNCTION hub.can_process(jid uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS(SELECT FROM desk.identity() u JOIN hub.principal p USING(project_id,login)
 JOIN hub.binding b USING(project_id) JOIN hub.job j USING(project_id)
 WHERE j.id=jid AND hub.can_read(j.project_id,j.fid)
 AND (b.members->p.subject->>1) IN ('editor','manager')
 AND (NOT hub.is_cloud(p.login) OR EXISTS(SELECT FROM hub.cloud_account(p.subject::uuid) x WHERE x.login=p.login)))
$$;
CREATE POLICY editor_only ON hub.feedback AS RESTRICTIVE FOR INSERT TO zr_web WITH CHECK(hub.can_process(job));
CREATE OR REPLACE FUNCTION hub.retry(jid uuid) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 UPDATE hub.job j SET state='排队中',due=now(),attempts=0,touched=now(),detail=''
 WHERE j.id=jid AND j.state IN ('需处理','待重试') AND hub.can_process(jid)
 AND EXISTS(SELECT FROM desk.identity() WHERE level IN ('admin','operator'));
 RETURN FOUND;
END$$;
CREATE FUNCTION hub.check_principal() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' OR NOT EXISTS (
   SELECT FROM desk.account a JOIN hub.binding b USING(project_id)
   WHERE (a.project_id,a.login)=(NEW.project_id,NEW.login)
     AND a.enabled AND a.level IN ('admin','operator','lawyer')
     AND b.healthy AND b.checked>clock_timestamp()-interval '150 seconds'
     AND NEW.subject<>b.scope->>3 AND b.members->NEW.subject->>0 IN ('admin','lawyer')
     AND b.members->NEW.subject->>1 IN ('manager','editor','viewer')
     AND NOT EXISTS(SELECT FROM hub.signin z WHERE z.project_id=NEW.project_id
         AND (z.login=NEW.login OR z.subject::text=NEW.subject)
         AND (z.login<>NEW.login OR z.subject::text<>NEW.subject OR a.level<>'operator'
           OR b.members->NEW.subject<>'["admin","manager"]'::jsonb)))
 THEN RAISE EXCEPTION 'ineligible cloud binding' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER principal_rule BEFORE INSERT OR UPDATE ON hub.principal FOR EACH ROW EXECUTE FUNCTION hub.check_principal();
REVOKE ALL ON FUNCTION hub.keep_opinion(),hub.prior_opinions(uuid,int),hub.can_process(uuid),hub.check_principal() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.prior_opinions(uuid,int),hub.can_process(uuid) TO zr_web;

-- Carry only closed classification receipts, never original text, across same-object renames.
-- The worker also checks the anchor, model, policy/prompt and feature digest before reusing.
ALTER TABLE hub.job ADD COLUMN receipt_cache jsonb NOT NULL DEFAULT '{}';
CREATE OR REPLACE FUNCTION hub.queue_file() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
DECLARE receipts jsonb:='{}'::jsonb;
BEGIN
 IF NEW.state<>'正常' OR cardinality(NEW.acl)=0 OR NEW.local_id IS NOT NULL THEN
    DELETE FROM hub.job WHERE (project_id,fid)=(NEW.project_id,NEW.fid);
    RETURN NULL;
 END IF;
 IF TG_OP='UPDATE' AND OLD.acl=NEW.acl AND OLD.state='正常' AND OLD.local_id IS NULL
    AND (OLD.rev,OLD.sha,OLD.bytes)=(NEW.rev,NEW.sha,NEW.bytes)
    AND OLD.path IS DISTINCT FROM NEW.path THEN
    SELECT coalesce(j.receipt_cache,'{}'::jsonb) || coalesce(
      (SELECT jsonb_object_agg(a->>'fp',a->'review') FROM jsonb_array_elements(j.extraction->'amounts') a
        WHERE a ? 'review' AND a ? 'fp'),'{}'::jsonb) INTO receipts
     FROM hub.job j WHERE (j.project_id,j.fid,j.rev,j.sha)=(NEW.project_id,NEW.fid,NEW.rev,NEW.sha);
 END IF;
 -- Re-issue identifiers also on ACL changes. An editor newly admitted to a file
 -- must not see comments made when they did not have access.
 DELETE FROM hub.job WHERE (project_id,fid)=(NEW.project_id,NEW.fid)
    AND ((rev,sha,etag,path,bytes) IS DISTINCT FROM (NEW.rev,NEW.sha,NEW.etag,NEW.path,NEW.bytes)
         OR (TG_OP='UPDATE' AND OLD.acl IS DISTINCT FROM NEW.acl));
 INSERT INTO hub.job(project_id,fid,rev,etag,sha,path,bytes,receipt_cache)
 VALUES(NEW.project_id,NEW.fid,NEW.rev,NEW.etag,NEW.sha,NEW.path,NEW.bytes,coalesce(receipts,'{}'::jsonb))
 ON CONFLICT(project_id,fid) DO NOTHING;
 RETURN NULL;
END$$;
CREATE FUNCTION hub.forget_receipts() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
BEGIN
 NEW.receipt_cache:='{}'::jsonb;
 RETURN NEW;
END$$;
CREATE TRIGGER forget_receipts BEFORE UPDATE OF extraction ON hub.job FOR EACH ROW EXECUTE FUNCTION hub.forget_receipts();
REVOKE ALL ON FUNCTION hub.forget_receipts() FROM PUBLIC;
RESET ROLE;
