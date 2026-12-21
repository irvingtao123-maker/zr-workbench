BEGIN;
SET LOCAL ROLE zr_owner;
CREATE TABLE desk.auto_filing(
 project_id uuid NOT NULL,file uuid PRIMARY KEY,sha text NOT NULL CHECK(sha ~ '^[0-9a-f]{64}$'),
 decision jsonb NOT NULL,created timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id),
 CHECK((decision->>'status' IN ('classified','unclassified','provisional') AND
  (decision->>'status'='unclassified' OR decision->>'code' ~ '^0([1235]0[123]|40[1234])$')) IS TRUE));
ALTER TABLE desk.auto_filing ENABLE ROW LEVEL SECURITY;
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON desk.auto_filing FOR EACH ROW EXECUTE FUNCTION zr.immutable();
REVOKE ALL ON desk.auto_filing FROM PUBLIC,zr_web,zr_extract;
GRANT SELECT ON desk.auto_filing TO zr_web,zr_extract;
GRANT INSERT ON desk.auto_filing TO zr_extract;
CREATE POLICY visible ON desk.auto_filing FOR SELECT TO zr_web,zr_extract USING(zr.allowed(project_id));
CREATE POLICY intake ON desk.auto_filing FOR INSERT TO zr_extract WITH CHECK(zr.allowed(project_id)
 AND EXISTS(SELECT FROM zr.version v WHERE (v.id,v.project_id,v.sha256)=(file,auto_filing.project_id,sha)
 AND v.legacy_id IS NULL AND NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=v.id)));

-- No impersonated browser session. The binding is the authority, the job is the actor.
CREATE FUNCTION hub.auto_candidate()
 RETURNS TABLE(id uuid,project_id uuid,fid text,path text,rev integer,etag text,bytes bigint,
 sha text,scope jsonb,epoch bigint,subject text,login text,acl text[],decision jsonb,
 previous uuid,doc uuid,edition integer)
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT j.id,j.project_id,j.fid,j.path,j.rev,j.etag,j.bytes,j.sha,b.scope,b.epoch,
 i.subject::text,i.login,f.acl,j.summary->'filing',last_copy.file,v.doc,coalesce(v.edition,0)+1
 FROM hub.job j JOIN hub.file f USING(project_id,fid) JOIN hub.binding b USING(project_id)
 JOIN hub.signin i USING(project_id)
 LEFT JOIN LATERAL (SELECT r.file,r.rev,r.mode FROM desk.cloud_archive r WHERE
 (r.project_id,r.fid)=(j.project_id,j.fid) ORDER BY r.rev DESC LIMIT 1) last_copy ON true
 LEFT JOIN zr.version v ON (v.project_id,v.id)=(j.project_id,last_copy.file)
 WHERE zr.allowed(j.project_id) AND b.healthy AND b.checked>clock_timestamp()-interval '150 seconds'
 AND f.visibility='internal' AND f.state='正常' AND f.local_id IS NULL AND i.subject::text=ANY(f.acl)
 AND (f.rev,f.path,f.etag,f.bytes,f.sha)=(j.rev,j.path,j.etag,j.bytes,j.sha)
 AND EXISTS(SELECT FROM hub.cloud_account(i.subject) a WHERE (a.login,a.project_id)=(i.login,j.project_id))
 AND NOT EXISTS(SELECT FROM jsonb_each(b.members) m WHERE m.value->>0 IN ('admin','lawyer')
     AND m.key<>b.scope->>3 AND (m.key=ANY(f.acl)) IS NOT TRUE)
 AND j.state='已完成' AND j.stage='结束' AND j.extraction IS NOT NULL AND j.bytes BETWEEN 1 AND 52428800
 AND j.summary->>'recognized'='true' AND j.summary->>'policy' IN ('无金额','DeepSeek V4 Pro')
 AND j.summary#>>'{filing,status}'='classified' AND j.summary#>>'{filing,code}' ~ '^0([1235]0[123]|40[1234])$'
 AND j.path ~* '[.](pdf|jpg|jpeg|png|doc|docx|xls|xlsx|pptx|txt)$'
 AND NOT EXISTS(SELECT FROM hub.excluded e WHERE (e.project_id,e.sha)=(j.project_id,j.sha))
 AND NOT EXISTS(SELECT FROM hub.event e WHERE e.project_id=j.project_id AND e.snapshot->>'sha'=j.sha
 AND e.snapshot->>'path' ~* '__PRIVATE_EXCLUSION__|试用|测试|演练|ZR[-_ ]?QA|SYNTHETIC|FIXTURE|SAMPLE')
 AND NOT EXISTS(SELECT FROM zr.version d WHERE (d.project_id,d.sha256)=(j.project_id,j.sha))
 AND (last_copy.file IS NULL OR (last_copy.rev<j.rev AND last_copy.mode IN ('new','version')
     AND v.id IS NOT NULL AND NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=v.id)))
$$;
CREATE FUNCTION hub.auto_register(jid uuid,expected_epoch bigint,expected_subject text,expected_path text,
 expected_etag text,contents bytea) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE r record; proj uuid; k uuid:=gen_random_uuid(); loc uuid:=gen_random_uuid(); name text;
BEGIN
 SELECT j.project_id INTO proj FROM hub.job j WHERE j.id=jid AND zr.allowed(j.project_id);
 IF NOT FOUND THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('claims'||proj::text,0));
 PERFORM 1 FROM hub.binding b JOIN hub.signin i USING(project_id)
 JOIN hub.principal p USING(project_id,login) JOIN desk.account a USING(project_id,login)
 JOIN hub.job j USING(project_id) JOIN hub.file f USING(project_id,fid)
 WHERE j.id=jid FOR SHARE OF b,i,p,a,j,f NOWAIT;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO r FROM hub.auto_candidate() q WHERE q.id=jid AND q.epoch=expected_epoch
  AND q.subject=expected_subject AND q.path=expected_path AND q.etag=expected_etag;
 IF NOT FOUND OR contents IS NULL OR octet_length(contents)<>r.bytes OR encode(sha256(contents),'hex')<>r.sha
 THEN RETURN NULL; END IF;
 name:=regexp_replace(r.path,'^.*/','');
 IF r.previous IS NULL THEN
   r.doc:=gen_random_uuid();
   INSERT INTO zr.object(id,project_id,kind) VALUES(r.doc,proj,'document');
   INSERT INTO zr.document(id,project_id,title,kind,batch,access)
   VALUES(r.doc,proj,name,upper(substring(name from '[.]([^.]+)$')),'云盘归档','内部');
 END IF;
 INSERT INTO zr.object(id,project_id,kind) VALUES(k,proj,'version'),(loc,proj,'location');
 INSERT INTO zr.version(id,project_id,doc,edition,sha256,signed,prior,readable,size_bytes,classification)
 VALUES(k,proj,r.doc,r.edition,r.sha,'未核',r.previous,'上传件',r.bytes,r.decision);
 INSERT INTO zr.location(id,project_id,file,space,path,filename) VALUES(loc,proj,k,'上传库',k::text,name);
 INSERT INTO desk.content(project_id,file,body) VALUES(proj,k,contents);
 INSERT INTO desk.cloud_archive(project_id,fid,rev,job,path,etag,sha,bytes,scope,epoch,acl,
 actor,subject,file,mode,prior) VALUES(proj,r.fid,r.rev,jid,r.path,r.etag,r.sha,r.bytes,r.scope,r.epoch,r.acl,
 r.login,r.subject::uuid,k,CASE WHEN r.previous IS NULL THEN 'new' ELSE 'version' END,r.previous);
 INSERT INTO desk.log(actor,action,target,project_id) VALUES('cloud-sync','云盘自动归档',k::text,proj);
 RETURN k;
END$$;
REVOKE ALL ON FUNCTION hub.auto_candidate(),hub.auto_register(uuid,bigint,text,text,text,bytea) FROM PUBLIC,zr_web;
GRANT EXECUTE ON FUNCTION hub.auto_candidate(),hub.auto_register(uuid,bigint,text,text,text,bytea) TO zr_sync;
COMMIT;
