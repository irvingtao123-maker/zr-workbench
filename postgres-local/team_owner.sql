BEGIN;
SET LOCAL ROLE zr_owner;
-- Pin the already verified primary identity. A role, nickname or later binding alone cannot inherit control.
CREATE TABLE hub.team_owner (
 project_id uuid PRIMARY KEY REFERENCES hub.binding, login text UNIQUE NOT NULL REFERENCES desk.account,
 subject uuid UNIQUE NOT NULL);
REVOKE ALL ON hub.team_owner FROM PUBLIC,zr_web,zr_sync;
INSERT INTO hub.team_owner
 SELECT login_scope.project_id, login_scope.login, login_scope.subject
 FROM hub.signin login_scope JOIN desk.account a USING(project_id,login)
 JOIN hub.principal p USING(project_id,login)
 JOIN hub.binding b USING(project_id)
 WHERE current_database()='zr_workbench' AND a.enabled AND a.level='operator'
 AND login_scope.subject::text=p.subject AND hub.matches(a.level,b.members->p.subject)
 AND b.healthy AND EXISTS(SELECT FROM hub.protected WHERE project_id=b.project_id);
DO $$
BEGIN
 IF (SELECT count(*) FROM hub.team_owner)<>1 OR (SELECT count(*) FROM hub.signin)<>1
 THEN RAISE EXCEPTION 'one verified owner required'; END IF;
END$$;
CREATE FUNCTION hub.is_team_owner() RETURNS boolean LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
 SELECT EXISTS(SELECT FROM desk.identity() i JOIN hub.team_owner o USING(project_id,login)
 JOIN hub.signin s USING(project_id,login,subject)
 JOIN LATERAL hub.cloud_account(s.subject) a USING(project_id,login)
 WHERE i.level='operator' AND a.level='operator' AND current_database()='zr_workbench')
$$;
REVOKE ALL ON FUNCTION hub.is_team_owner() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.is_team_owner() TO zr_web;
CREATE POLICY owner_draft ON desk.release_draft FOR INSERT TO zr_web WITH CHECK(
 zr.allowed(project_id) AND author=(SELECT login FROM desk.identity()) AND (SELECT hub.is_team_owner()));
CREATE POLICY owner_read ON desk.shared FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (SELECT hub.is_team_owner()));
CREATE POLICY owner_send ON desk.shared FOR INSERT TO zr_web WITH CHECK(
 zr.allowed(project_id) AND author=(SELECT login FROM desk.identity()) AND (SELECT hub.is_team_owner()));
CREATE POLICY owner_revoke ON desk.shared FOR UPDATE TO zr_web USING(zr.allowed(project_id) AND (SELECT hub.is_team_owner()))
 WITH CHECK(zr.allowed(project_id) AND (SELECT hub.is_team_owner()) AND revoked IS NOT NULL);
CREATE OR REPLACE FUNCTION hub.roster() RETURNS TABLE(login text,label text,uid uuid,pending boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT a.login,coalesce(n.label,CASE WHEN a.level='operator' THEN '经办人' WHEN a.level='admin' THEN '系统管理员' END),
 CASE WHEN hub.is_team_owner() THEN t.subject END, t.pending
 FROM desk.identity() u JOIN desk.account a USING(project_id)
 LEFT JOIN hub.names n ON n.login=a.login LEFT JOIN hub.team t ON t.login=a.login
 WHERE u.level IN ('admin','operator','reader','lawyer') AND (t.login IS NOT NULL OR a.level IN ('operator','admin'))
$$;
CREATE OR REPLACE FUNCTION hub.manage_member(n text,uid uuid,lvl text,title text,hashcode text,op text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE p uuid;
BEGIN
 SELECT project_id INTO STRICT p FROM desk.identity() WHERE hub.is_team_owner();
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
DELETE FROM desk.session WHERE login IN (SELECT login FROM hub.team_owner UNION SELECT login FROM desk.account WHERE level='admin');
UPDATE desk.account SET enabled=false,secret='retired' WHERE level='admin' AND project_id IN (SELECT project_id FROM hub.team_owner);
INSERT INTO desk.log(project_id,actor,action,target) SELECT project_id,'local-dba','合并经办与团队管理，停用独立管理登录',login FROM hub.team_owner;
COMMIT;
