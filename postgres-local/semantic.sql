BEGIN;
SET ROLE zr_owner;
CREATE TABLE desk.model_review(
 project_id uuid NOT NULL,fingerprint text NOT NULL, source uuid NOT NULL,policy text NOT NULL,
 model text NOT NULL CHECK(model='deepseek-v4-pro'), input_hash text NOT NULL CHECK(length(input_hash)=64),
 batch_hash text NOT NULL CHECK(length(batch_hash)=64), response_hash text NOT NULL CHECK(length(response_hash)=64),
 slot int NOT NULL CHECK(slot BETWEEN 1 AND 48), result jsonb NOT NULL CHECK(jsonb_typeof(result)='array' and jsonb_array_length(result)=4),
 created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(project_id,fingerprint,policy,input_hash),
 FOREIGN KEY(project_id,source) REFERENCES desk.amount_candidate(project_id,id));
CREATE TABLE desk.intake_status(
 project_id uuid NOT NULL,file uuid NOT NULL,stage text NOT NULL CHECK(stage in ('解析','关联','判读')),
 attempts int NOT NULL DEFAULT 0 CHECK(attempts>=0), due timestamptz NOT NULL DEFAULT now(),
 state text NOT NULL CHECK(state IN ('待重试','需处理','完成')), reason text NOT NULL DEFAULT '',touched timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(project_id,file,stage), FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id));
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['model_review','intake_status'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT ON desk.%I TO zr_web',t);
 EXECUTE format('CREATE POLICY view_scope ON desk.%I FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (select level from desk.identity()) IN (''admin'',''lawyer'',''operator''))',t);
 END LOOP;
 FOREACH t IN ARRAY ARRAY['model_review','intake_status','cross_link','anchor_check'] LOOP
 EXECUTE format('GRANT SELECT,INSERT ON desk.%I TO zr_extract',t);
 EXECUTE format('CREATE POLICY pipeline ON desk.%I TO zr_extract USING(zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id))',t);
 END LOOP;
END $$;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.model_review FOR EACH ROW EXECUTE FUNCTION zr.immutable();
GRANT UPDATE ON desk.intake_status TO zr_extract;
GRANT SELECT ON zr.line,zr.calculation TO zr_extract;
RESET ROLE;
COMMIT;
