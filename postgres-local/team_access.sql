-- Separate interactive project members from hub.signin (the automatic filing mandate).
SET LOCAL ROLE zr_owner;
CREATE TABLE IF NOT EXISTS hub.team (
 login text PRIMARY KEY REFERENCES desk.account, project_id uuid NOT NULL REFERENCES hub.binding,
 subject uuid NOT NULL UNIQUE, level text NOT NULL CHECK(level IN ('lawyer','reader')),
 recovery text NOT NULL, changed timestamptz, CHECK(login NOT IN ('admin','system_auto')));
ALTER TABLE hub.team ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON hub.team FROM public,zr_web,zr_sync;
CREATE OR REPLACE FUNCTION hub.is_cloud(n text) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS(SELECT FROM hub.signin WHERE login=n) OR EXISTS(SELECT FROM hub.team WHERE login=n)
$$;
CREATE OR REPLACE FUNCTION hub.matches(lvl text,member jsonb) RETURNS boolean
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
 SELECT coalesce(member=CASE lvl WHEN 'lawyer' THEN '["lawyer","editor"]'::jsonb
 WHEN 'reader' THEN '["case_reader","viewer"]'::jsonb WHEN 'operator' THEN '["admin","manager"]'::jsonb END,false)
$$;
-- Resolve the requested identity before checking its complete file access.
-- hub.file has a unique (project_id,fid). A missing row or NULL ACL match
-- must fail closed just like a wrong version or revoked grant.
CREATE OR REPLACE FUNCTION hub.cloud_account(uid uuid) RETURNS TABLE(login text,project_id uuid,level text)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 WITH candidate AS MATERIALIZED (
 SELECT a.login,a.project_id,a.level,p.subject
 FROM (SELECT login,project_id,subject,'operator' AS level FROM hub.signin WHERE subject=uid
       UNION ALL SELECT login,project_id,subject,level FROM hub.team WHERE subject=uid) i
 JOIN desk.account a USING(login,project_id,level)
 JOIN hub.binding b USING(project_id) JOIN hub.principal p USING(project_id,login)
 WHERE p.subject=i.subject::text AND a.enabled
 AND b.healthy AND b.checked>now()-interval '150 seconds'
 AND b.scope->>3 <> p.subject AND hub.matches(a.level,b.members->p.subject)
 )
 SELECT c.login,c.project_id,c.level FROM candidate c
 WHERE EXISTS (SELECT FROM hub.protected z WHERE z.project_id=c.project_id)
 AND NOT EXISTS (
  SELECT FROM hub.protected z LEFT JOIN hub.file f
  ON (z.project_id,z.fid)=(f.project_id,f.fid)
  WHERE z.project_id=c.project_id
    AND (f.state='正常' AND z.sha=f.sha AND c.subject=ANY(f.acl)) IS NOT TRUE)
 AND NOT EXISTS (SELECT FROM hub.file f WHERE f.project_id=c.project_id AND f.state='正常'
    AND f.local_id IS NOT NULL AND (c.subject=ANY(f.acl)) IS NOT TRUE)
$$;
CREATE OR REPLACE FUNCTION hub.ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (SELECT FROM (SELECT subject FROM hub.signin UNION ALL SELECT subject FROM hub.team) s
   CROSS JOIN LATERAL hub.cloud_account(s.subject) p)
$$;
CREATE OR REPLACE FUNCTION hub.lock_account() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF hub.is_cloud(OLD.login) AND
 (NEW.login<>OLD.login OR NEW.level<>OLD.level OR NEW.secret<>OLD.secret OR NEW.project_id<>OLD.project_id)
 THEN RAISE EXCEPTION 'external identity' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END$$;
CREATE OR REPLACE FUNCTION hub.expire_unbound() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF hub.is_cloud(OLD.login) THEN
  DELETE FROM desk.session WHERE login=OLD.login;
  INSERT INTO desk.log(actor,action,target,project_id) VALUES('cloud-sync','云盘身份解绑，撤销工作台会话',OLD.login,OLD.project_id);
 END IF;
 RETURN NULL;
END$$;
CREATE OR REPLACE FUNCTION hub.withdraw() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 DELETE FROM hub.principal p USING desk.account a WHERE p.project_id=NEW.project_id
 AND (a.project_id,a.login)=(p.project_id,p.login) AND hub.is_cloud(p.login)
 AND NOT hub.matches(a.level,NEW.members->p.subject);
 RETURN NULL;
END$$;
CREATE OR REPLACE FUNCTION hub.check_principal() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' OR NOT EXISTS (
   SELECT FROM desk.account a JOIN hub.binding b USING(project_id)
   WHERE (a.project_id,a.login)=(NEW.project_id,NEW.login) AND a.enabled
     AND b.healthy AND b.checked>clock_timestamp()-interval '150 seconds'
     AND NEW.subject<>b.scope->>3 AND (
       (a.level IN ('admin','operator','lawyer') AND b.members->NEW.subject->>0 IN ('admin','lawyer')
        AND b.members->NEW.subject->>1 IN ('manager','editor','viewer'))
       OR (a.level='reader' AND hub.is_cloud(NEW.login) AND hub.matches('reader',b.members->NEW.subject)))
     AND NOT EXISTS(SELECT FROM (
        SELECT login, project_id,subject,'operator' AS level FROM hub.signin
        UNION ALL SELECT login,project_id,subject,level FROM hub.team) z
        WHERE z.project_id=NEW.project_id AND (z.login=NEW.login OR z.subject::text=NEW.subject)
        AND (z.login<>NEW.login OR z.subject::text<>NEW.subject OR z.level<>a.level
             OR NOT hub.matches(z.level,b.members->NEW.subject))))
 THEN RAISE EXCEPTION 'ineligible cloud binding' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END$$;
CREATE OR REPLACE FUNCTION hub.team_member(n text) RETURNS TABLE(subject uuid,recovery text,changed timestamptz)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT t.subject,t.recovery,t.changed FROM hub.team t JOIN LATERAL hub.cloud_account(t.subject) u USING(login,project_id,level)
 WHERE t.login=n
$$;
CREATE OR REPLACE FUNCTION hub.rotate_code(n text,previous text,replacement text) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 UPDATE hub.team SET recovery=replacement,changed=clock_timestamp()
 WHERE login=n AND recovery=previous AND EXISTS (SELECT FROM hub.team_member(n));
 IF NOT FOUND THEN RETURN false; END IF;
 DELETE FROM desk.session WHERE login=n;
 RETURN true;
END$$;
REVOKE ALL ON FUNCTION hub.matches(text,jsonb),hub.team_member(text),hub.rotate_code(text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.team_member(text),hub.rotate_code(text,text,text) TO zr_web;
CREATE OR REPLACE FUNCTION hub.reader_file(k uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (SELECT FROM desk.identity() i JOIN hub.team t USING(login,project_id,level)
 JOIN hub.file f USING(project_id) JOIN zr.version v ON v.id=f.local_id AND v.project_id=f.project_id AND v.sha256=f.sha
 WHERE i.level='reader' AND f.local_id=k AND f.state='正常' AND t.subject::text=ANY(f.acl)
 AND EXISTS(SELECT FROM hub.cloud_account(t.subject)))
$$;
REVOKE ALL ON FUNCTION hub.reader_file(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.reader_file(uuid) TO zr_web;
DROP POLICY IF EXISTS team_file ON desk.content;
CREATE POLICY team_file ON desk.content FOR SELECT TO zr_web USING (hub.reader_file(file));
RESET ROLE;
