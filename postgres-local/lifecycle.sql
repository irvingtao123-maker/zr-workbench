BEGIN;
SET LOCAL ROLE zr_owner;
-- Only sources explicitly received by this desk are eligible. Baseline records stay protected.
CREATE TABLE desk.removal(
 project_id uuid NOT NULL, file uuid NOT NULL, path text NOT NULL, actor text NOT NULL,
 batch uuid NOT NULL, removed timestamptz NOT NULL DEFAULT clock_timestamp(),
 desired text NOT NULL CHECK(desired IN ('回收','恢复','封存')), remote boolean NOT NULL DEFAULT false,
 status text NOT NULL DEFAULT '排队中', due timestamptz DEFAULT now(), tries int NOT NULL DEFAULT 0,
 PRIMARY KEY(project_id,path),FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id));
CREATE INDEX removal_file ON desk.removal(file);
CREATE TABLE desk.unpack(
 project_id uuid NOT NULL, file uuid PRIMARY KEY, state text NOT NULL DEFAULT '排队中',
 total int NOT NULL DEFAULT 0, done int NOT NULL DEFAULT 0, issues jsonb NOT NULL DEFAULT '[]',
 FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id));
CREATE TABLE desk.member(
 project_id uuid NOT NULL,parent uuid NOT NULL, path text NOT NULL,file uuid NOT NULL,
 PRIMARY KEY(parent,path), FOREIGN KEY(project_id,parent) REFERENCES zr.version(project_id,id),
 FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id));
CREATE INDEX pack_member_file ON desk.member(file);
CREATE TABLE desk.page_run(
 project_id uuid NOT NULL,file uuid PRIMARY KEY,total int NOT NULL,done int NOT NULL,sections jsonb NOT NULL DEFAULT '[]',
 FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id));
DO $$DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['removal','unpack','member','page_run'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT ON desk.%I TO zr_web,zr_extract,zr_sync',t);
 EXECUTE format('CREATE POLICY lifecycle_read ON desk.%I FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (select level from desk.identity()) IN (''admin'',''operator'',''lawyer''))',t);
 EXECUTE format('CREATE POLICY worker ON desk.%I TO zr_extract,zr_sync USING(zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id))',t);
 END LOOP;
END$$;
GRANT UPDATE(remote,status,tries,due) ON desk.removal TO zr_sync;
GRANT SELECT(actor,scope,subject,etag) ON desk.delivery TO zr_sync;
GRANT INSERT,UPDATE ON desk.page_run TO zr_extract;
GRANT UPDATE(state,total,done,issues) ON desk.unpack TO zr_extract;

CREATE FUNCTION desk.bin_ids() RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 WITH gone AS (
  SELECT DISTINCT r.file FROM desk.removal r JOIN zr.version v ON v.id=r.file
  WHERE zr.allowed(r.project_id) AND r.desired<>'恢复' AND v.legacy_id IS NULL
   AND NOT EXISTS(SELECT FROM desk.delivery d WHERE d.file=r.file AND NOT EXISTS(
     SELECT FROM desk.removal x WHERE (x.project_id,x.path)=(d.project_id,d.path) AND x.desired<>'恢复'))
 ), candidates AS (
  SELECT file FROM gone UNION SELECT file FROM desk.member WHERE parent IN (SELECT file FROM gone)
 )
 SELECT c.file FROM candidates c JOIN zr.version v ON v.id=c.file WHERE v.legacy_id IS NULL
 AND NOT EXISTS(SELECT FROM desk.member m WHERE m.file=c.file AND m.parent NOT IN (SELECT file FROM gone))
 AND NOT EXISTS(SELECT FROM desk.cloud_archive a WHERE a.file=c.file)
 AND (c.file IN (SELECT file FROM gone) OR NOT EXISTS(SELECT FROM desk.delivery d WHERE d.file=c.file))
$$;
REVOKE ALL ON FUNCTION desk.bin_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.bin_ids() TO zr_web,zr_extract,zr_sync;
CREATE POLICY active_files ON zr.version AS RESTRICTIVE FOR SELECT TO zr_web,zr_extract USING(id NOT IN (SELECT desk.bin_ids()));
CREATE POLICY active_docs ON zr.document AS RESTRICTIVE FOR SELECT TO zr_web USING(EXISTS(SELECT FROM zr.version v WHERE v.doc=document.id));
CREATE POLICY active_amounts ON desk.amount_candidate AS RESTRICTIVE FOR SELECT TO zr_web,zr_extract USING(file NOT IN (SELECT desk.bin_ids()));
CREATE POLICY active_text ON desk.extraction AS RESTRICTIVE FOR SELECT TO zr_web,zr_extract USING(file NOT IN (SELECT desk.bin_ids()));
CREATE POLICY active_body ON desk.content AS RESTRICTIVE FOR SELECT TO zr_web,zr_extract USING(file NOT IN (SELECT desk.bin_ids()));

CREATE FUNCTION desk.bin_action(ids jsonb,op text,bid uuid) RETURNS int LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE u record;r record;n int:=0;
BEGIN
 SELECT * INTO u FROM desk.identity();
 IF u.level IS NULL OR u.level NOT IN ('operator','admin') OR op NOT IN ('回收','恢复','封存','重试') OR
 (op='封存' AND u.level<>'admin') OR jsonb_array_length(ids) NOT BETWEEN 1 AND 5000 THEN RETURN -1; END IF;
 IF u.level='operator' AND NOT EXISTS(SELECT FROM hub.signin i JOIN LATERAL hub.cloud_account(i.subject) a ON a.login=i.login
  WHERE i.login=u.login AND i.project_id=u.project_id) THEN RETURN -1; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('claims'||u.project_id::text,0));
 FOR r IN SELECT d.*,v.doc,v.legacy_id,v.edition,x.desired,x.remote,x.removed,x.status last_state
  FROM jsonb_to_recordset(ids) j(file uuid,path text) JOIN desk.delivery d USING(file,path)
  JOIN zr.version v ON v.id=d.file LEFT JOIN desk.removal x ON (x.project_id,x.path)=(d.project_id,d.path)
  WHERE d.project_id=u.project_id AND (d.actor=u.login OR u.level='admin') ORDER BY d.path FOR UPDATE OF d
 LOOP
  IF op='重试' AND r.last_state='需处理' THEN
   UPDATE desk.removal SET status='排队中',tries=0,due=now() WHERE project_id=u.project_id AND path=r.path;
  ELSIF op='回收' AND (r.desired IS NULL OR r.desired='恢复' AND NOT r.remote) THEN
   IF r.edition>1 OR EXISTS(SELECT FROM zr.version WHERE prior=r.file) OR EXISTS(SELECT FROM desk.unpack WHERE file=r.file AND state='解析中')
    OR EXISTS(WITH affected AS (SELECT r.file AS k UNION SELECT file FROM desk.member WHERE parent=r.file)
     SELECT FROM affected WHERE EXISTS(SELECT FROM zr.anchor WHERE file=k)
       OR EXISTS(SELECT FROM desk.task_plan WHERE file=k) OR EXISTS(SELECT FROM desk.case_material WHERE file=k)
       OR EXISTS(SELECT FROM desk.trace_node WHERE file=k) OR EXISTS(SELECT FROM desk.follow_source WHERE file=k)
       OR EXISTS(SELECT FROM desk.shared WHERE file=k) OR EXISTS(SELECT FROM desk.release_draft WHERE file=k)
       OR EXISTS(SELECT FROM desk.amount_candidate a JOIN desk.amount_review m ON m.candidate=a.id WHERE a.file=k)
       OR EXISTS(SELECT FROM desk.amount_candidate a JOIN desk.box_event m ON m.candidate=a.id WHERE a.file=k)
       OR EXISTS(SELECT FROM zr.version WHERE prior=k)) THEN RETURN -2;END IF;
   INSERT INTO desk.removal(project_id,file,path,actor,batch,desired,status)
    VALUES(u.project_id,r.file,r.path,u.login,bid,'回收',case when r.state='已同步' then '排队中' else '已回收' end)
    ON CONFLICT(project_id,path) DO UPDATE SET actor=u.login,batch=bid,removed=clock_timestamp(),desired='回收',status=excluded.status,due=now(),tries=0;
  ELSIF op='恢复' AND r.desired='回收' THEN
   UPDATE desk.removal SET desired='恢复',status=case when remote OR r.last_state IN ('需处理','重试中') then '排队中' else '已恢复' end,due=now(),tries=0
    WHERE project_id=u.project_id AND path=r.path;
  ELSIF op='封存' AND r.desired='回收' AND r.last_state='已回收' AND r.removed<now()-interval '30 days' THEN
   UPDATE desk.removal SET desired='封存',status='已封存' WHERE project_id=u.project_id AND path=r.path;
  ELSE RETURN -3; END IF;
  n:=n+1;
 END LOOP;
 IF n<>jsonb_array_length(ids) THEN RETURN -1;END IF;
 RETURN n;
END$$;
REVOKE ALL ON FUNCTION desk.bin_action(jsonb,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.bin_action(jsonb,text,uuid) TO zr_web;

CREATE FUNCTION desk.open_pack(k uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 INSERT INTO desk.unpack(project_id,file)
 SELECT u.project_id,k FROM desk.identity() u JOIN zr.version v USING(project_id)
 JOIN zr.location l ON l.file=v.id WHERE v.id=k AND v.legacy_id IS NULL AND u.level IN ('operator','admin')
 AND lower(l.filename) LIKE '%.zip' AND k NOT IN (SELECT desk.bin_ids())
 AND EXISTS(SELECT FROM desk.delivery d WHERE d.file=k AND (d.actor=u.login OR u.level='admin'))
 ON CONFLICT(file) DO UPDATE SET state='排队中' WHERE desk.unpack.state='需处理';
 RETURN FOUND;
END$$;
REVOKE ALL ON FUNCTION desk.open_pack(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.open_pack(uuid) TO zr_web;
CREATE FUNCTION desk.add_member(k uuid,rel text,h text,bytes bigint) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE p uuid; v uuid; docid uuid:=gen_random_uuid();loc uuid:=gen_random_uuid(); name text:=regexp_replace(rel,'^.*/','');
BEGIN
 SELECT project_id INTO p FROM desk.unpack WHERE file=k AND state='解析中' AND zr.allowed(project_id);
 IF p IS NULL OR k IN (SELECT desk.bin_ids()) OR h !~ '^[a-f0-9]{64}$' OR bytes NOT BETWEEN 1 AND 10737418240 OR rel LIKE '/%' OR rel LIKE '%../%' OR octet_length(rel)>2048 THEN RETURN NULL;END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('claims'||p::text,0));
 SELECT id INTO v FROM zr.version WHERE project_id=p AND sha256=h AND id NOT IN(SELECT desk.bin_ids()) AND NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=zr.version.id) ORDER BY id LIMIT 1;
 IF v IS NULL THEN
  v:=gen_random_uuid();
  INSERT INTO zr.object(id,project_id,kind) VALUES(docid,p,'document'),(v,p,'version'),(loc,p,'location');
  INSERT INTO zr.document(id,project_id,title,kind,batch,access) VALUES(docid,p,name,upper(substring(name from '[.]([^.]+)$')),'压缩包内文件','内部');
  INSERT INTO zr.version(id,project_id,doc,edition,sha256,signed,readable,size_bytes,classification)
    VALUES(v,p,docid,1,h,'未核','上传件',bytes,'{"status":"unclassified","reason":"等待解析"}');
  INSERT INTO zr.location(id,project_id,file,space,path,filename) VALUES(loc,p,v,'原件库',h,name);
 END IF;
 INSERT INTO desk.member VALUES(p,k,rel,v) ON CONFLICT DO NOTHING;
 RETURN v;
END$$;
REVOKE ALL ON FUNCTION desk.add_member(uuid,text,text,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.add_member(uuid,text,text,bigint) TO zr_extract;
-- Completed moves retain their immutable source receipt.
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
 (a.level='operator' AND EXISTS(SELECT FROM hub.cloud_account(d.subject::uuid) a WHERE a.login=d.actor)))
 ORDER BY d.due,d.path LIMIT 1 FOR UPDATE OF d SKIP LOCKED
$$;

COMMIT;
