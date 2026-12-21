-- The local administrator is deliberately outside this binding. Run from cloud_setup.py.
SET LOCAL ROLE zr_owner;
CREATE TABLE hub.signin(
 login text primary key references desk.account, project_id uuid not null references hub.binding,
 subject uuid not null, unique(project_id,subject),
 check(login <> 'admin'));
CREATE TABLE hub.protected(
 project_id uuid, fid text, sha text not null, local_id uuid not null,
 primary key(project_id,fid), foreign key(project_id,fid) references hub.file,
 foreign key(project_id,local_id) references zr.version(project_id,id));
ALTER TABLE hub.signin ENABLE ROW LEVEL SECURITY;
ALTER TABLE hub.protected ENABLE ROW LEVEL SECURITY;

-- A user with access to a complete local case could see the original ledger and all of its
-- attachments. If the managed baseline is split or withdrawn, lock the whole federated view.
CREATE FUNCTION hub.cloud_account(uid uuid) RETURNS TABLE(login text,project_id uuid,level text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT a.login, a.project_id, a.level
 FROM hub.signin i JOIN desk.account a USING(login,project_id)
 JOIN hub.binding b USING(project_id) JOIN hub.principal p USING(project_id,login)
 WHERE i.subject=uid AND p.subject=i.subject::text AND a.enabled AND a.level='operator'
 AND b.healthy AND b.checked>now()-interval '150 seconds'
 AND b.scope->>3 <> p.subject AND b.members->p.subject='["admin","manager"]'::jsonb
 AND EXISTS (SELECT FROM hub.protected z WHERE z.project_id=b.project_id)
 AND NOT EXISTS (
  SELECT FROM hub.protected z LEFT JOIN hub.file f
  ON (z.project_id,z.fid,z.sha)=(f.project_id,f.fid,f.sha)
  AND f.state='正常' AND p.subject=ANY(f.acl)
  WHERE z.project_id=b.project_id AND f.fid IS NULL)
$$;
CREATE FUNCTION hub.is_cloud(n text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS(SELECT FROM hub.signin WHERE login=n)
$$;
CREATE FUNCTION hub.lock_account() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF EXISTS(SELECT FROM hub.signin WHERE login=OLD.login) AND
 (NEW.login<>OLD.login OR NEW.level<>'operator' OR NEW.secret<>OLD.secret OR NEW.project_id<>OLD.project_id) THEN
   RAISE EXCEPTION 'external identity' USING ERRCODE='42501';
 END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER protect_cloud BEFORE UPDATE ON desk.account FOR EACH ROW EXECUTE FUNCTION hub.lock_account();
CREATE FUNCTION hub.expire_unbound() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF EXISTS (SELECT FROM hub.signin WHERE login=OLD.login) THEN
  DELETE FROM desk.session WHERE login=OLD.login;
  INSERT INTO desk.log(actor,action,target,project_id) VALUES('cloud-sync','云盘身份解绑，撤销工作台会话',OLD.login,OLD.project_id);
 END IF;
 RETURN NULL;
END$$;
CREATE TRIGGER cloud_unbound AFTER DELETE ON hub.principal FOR EACH ROW EXECUTE FUNCTION hub.expire_unbound();
CREATE FUNCTION hub.withdraw() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 DELETE FROM hub.principal p USING hub.signin i WHERE p.project_id=NEW.project_id AND
 (p.project_id,p.login)=(i.project_id,i.login)
 AND (i.subject::text<>p.subject OR (NEW.members->p.subject) IS DISTINCT FROM '["admin","manager"]'::jsonb);
 RETURN NULL;
END$$;
CREATE TRIGGER cloud_members AFTER UPDATE OF members ON hub.binding FOR EACH ROW
 WHEN (OLD.members IS DISTINCT FROM NEW.members) EXECUTE FUNCTION hub.withdraw();
REVOKE ALL ON FUNCTION hub.cloud_account(uuid),hub.is_cloud(text),hub.lock_account(),hub.expire_unbound(),hub.withdraw() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.cloud_account(uuid),hub.is_cloud(text) TO zr_web;

CREATE OR REPLACE FUNCTION hub.ready() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (SELECT FROM hub.signin i CROSS JOIN LATERAL hub.cloud_account(i.subject) p)
$$;
REVOKE ALL ON FUNCTION hub.ready() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.ready() TO zr_web;
