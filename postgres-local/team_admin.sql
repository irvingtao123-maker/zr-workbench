BEGIN;
SET LOCAL ROLE zr_owner;
ALTER TABLE hub.team ADD COLUMN pending boolean NOT NULL DEFAULT false;
CREATE TABLE hub.names(login text PRIMARY KEY REFERENCES desk.account, label text NOT NULL);
REVOKE ALL ON hub.names FROM PUBLIC,zr_web,zr_sync;
CREATE FUNCTION hub.roster() RETURNS TABLE(login text,label text,uid uuid,pending boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT a.login,coalesce(n.label,CASE WHEN a.level='operator' THEN '经办人' WHEN a.level='admin' THEN '系统管理员' END),
 CASE WHEN u.level='admin' THEN t.subject END, t.pending
 FROM desk.identity() u JOIN desk.account a USING(project_id)
 LEFT JOIN hub.names n ON n.login=a.login LEFT JOIN hub.team t ON t.login=a.login
 WHERE u.level IN ('admin','operator','reader','lawyer') AND (t.login IS NOT NULL OR a.level IN ('operator','admin'))
$$;
CREATE FUNCTION hub.nickname(title text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE who text;
BEGIN
 SELECT i.login INTO STRICT who FROM desk.identity() i WHERE i.level IN ('admin','operator','reader','lawyer');
 IF length(title) NOT BETWEEN 1 AND 20 THEN RAISE EXCEPTION 'bad name'; END IF;
 INSERT INTO hub.names VALUES(who,title) ON CONFLICT(login) DO UPDATE SET label=excluded.label;
END$$;
CREATE FUNCTION hub.manage_member(n text,uid uuid,lvl text,title text,hashcode text,op text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE p uuid;
BEGIN
 SELECT project_id INTO STRICT p FROM desk.identity() WHERE level='admin' AND current_database()='zr_workbench';
 IF n IN ('admin','system_auto') OR lvl NOT IN ('lawyer','reader') OR uid IS NULL
 OR EXISTS(SELECT FROM hub.signin WHERE subject=uid OR login=n)
 OR EXISTS(SELECT FROM hub.binding WHERE scope->>3=uid::text) THEN RAISE EXCEPTION 'invalid target'; END IF;
 IF op='create' THEN
   IF NOT EXISTS(SELECT FROM desk.account WHERE login=n AND project_id=p AND level=lvl AND NOT enabled)
   THEN RAISE EXCEPTION 'invalid reservation'; END IF;
   INSERT INTO hub.team(login,project_id,subject,level,recovery,pending) VALUES(n,p,uid,lvl,hashcode,true);
   INSERT INTO hub.names VALUES(n,title);
 ELSE
   PERFORM 1 FROM hub.team WHERE login=n AND project_id=p AND subject=uid FOR UPDATE;
   IF NOT FOUND THEN RAISE EXCEPTION 'not managed'; END IF;
   DELETE FROM desk.session WHERE login=n;
   IF op='reset' THEN
     UPDATE hub.team SET recovery=hashcode,changed=now() WHERE login=n;
     RETURN;
   END IF;
   IF op NOT IN ('role','enable','disable') THEN RAISE EXCEPTION 'bad action'; END IF;
   DELETE FROM hub.principal WHERE login=n AND project_id=p;
   UPDATE hub.team SET level=lvl,pending=(op<>'disable') WHERE login=n;
   UPDATE desk.account SET enabled=false,level=lvl WHERE login=n AND project_id=p;
 END IF;
END$$;
CREATE OR REPLACE FUNCTION hub.lock_account() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
BEGIN
 IF hub.is_cloud(OLD.login) AND (NEW.login<>OLD.login OR NEW.secret<>OLD.secret OR NEW.project_id<>OLD.project_id
 OR (NEW.level<>OLD.level AND NOT EXISTS(SELECT FROM hub.team WHERE login=OLD.login AND level=NEW.level AND NOT NEW.enabled)))
 THEN RAISE EXCEPTION 'external identity' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END$$;
CREATE FUNCTION hub.activate_pending() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE t hub.team;
BEGIN
 FOR t IN SELECT * FROM hub.team WHERE project_id=NEW.project_id AND pending
 AND hub.matches(level,NEW.members->subject::text) FOR UPDATE LOOP
   BEGIN
    UPDATE desk.account SET enabled=true WHERE login=t.login AND level=t.level;
    INSERT INTO hub.principal(project_id,login,subject) VALUES(t.project_id,t.login,t.subject::text);
    IF NOT EXISTS(SELECT FROM hub.cloud_account(t.subject)) THEN RAISE EXCEPTION 'acl pending'; END IF;
    UPDATE hub.team SET pending=false WHERE login=t.login;
    INSERT INTO desk.log(actor,action,target,project_id) VALUES('cloud-sync','成员权限已核对',t.login,t.project_id);
   EXCEPTION WHEN raise_exception OR insufficient_privilege OR unique_violation THEN
    RAISE WARNING 'membership awaiting reconciliation';
   END;
 END LOOP;
 RETURN NULL;
END$$;
CREATE TRIGGER zz_activate AFTER UPDATE OF members ON hub.binding FOR EACH ROW WHEN (NEW.healthy) EXECUTE FUNCTION hub.activate_pending();
REVOKE ALL ON FUNCTION hub.roster(),hub.nickname(text),hub.manage_member(text,uuid,text,text,text,text),hub.activate_pending() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.roster(),hub.nickname(text),hub.manage_member(text,uuid,text,text,text,text) TO zr_web;
COMMIT;
