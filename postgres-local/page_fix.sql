-- Atomic local page transcriptions. Original extraction and OCR remain immutable.
SET LOCAL ROLE zr_owner;
CREATE TABLE desk.page_reading(
 project_id uuid NOT NULL,file uuid NOT NULL,page int NOT NULL,issue text NOT NULL,reading text NOT NULL,
 raw text NOT NULL,unit text NOT NULL CHECK(unit IN ('元','份','待核')),kind text NOT NULL,note text NOT NULL,
 state text NOT NULL CHECK(state IN ('已纠正','待核')),box jsonb NOT NULL,size jsonb NOT NULL,
 candidate uuid, digest text NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(project_id,file,page,issue,reading),UNIQUE(project_id,candidate),
 FOREIGN KEY(project_id,file,page,issue,reading) REFERENCES desk.amount_alert,
 FOREIGN KEY(project_id,candidate) REFERENCES desk.amount_candidate,
 CHECK ((unit='元')=(candidate IS NOT NULL) AND (unit='待核')=(state='待核')),
 CHECK (jsonb_array_length(box)=4 AND jsonb_array_length(size)=2));
CREATE TABLE desk.page_text(
 project_id uuid NOT NULL,file uuid NOT NULL,engine text NOT NULL,fragments jsonb NOT NULL,
 PRIMARY KEY(project_id,file,engine),FOREIGN KEY(project_id,file,engine) REFERENCES desk.extraction,
 CHECK (jsonb_array_length(fragments)>0));
DO $$DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['page_reading','page_text'] LOOP
  EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE TRIGGER fixed BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
  EXECUTE format('GRANT SELECT ON desk.%I TO zr_web,zr_extract',t);
  EXECUTE format('CREATE POLICY center_read ON desk.%I FOR SELECT TO zr_web USING(project_id=(SELECT i.project_id FROM desk.identity() i WHERE i.level IN (''admin'',''operator'',''lawyer'') AND zr.allowed(i.project_id)))',t);
  EXECUTE format('CREATE POLICY worker ON desk.%I FOR SELECT TO zr_extract USING(zr.allowed(project_id))',t);
 END LOOP;
END $$;
CREATE OR REPLACE VIEW desk.current_extraction WITH (security_invoker=true) AS
 SELECT e.project_id,e.file,e.engine,e.sha,e.state,e.category,
 CASE WHEN r.file IS NULL THEN e.fragments ELSE e.fragments||r.fragments END fragments,e.issues,e.created
 FROM desk.extraction e LEFT JOIN desk.page_text r USING(project_id,file,engine);
GRANT SELECT ON desk.current_extraction TO zr_web,zr_extract;
CREATE OR REPLACE VIEW desk.fact_source WITH (security_invoker=true) AS
 SELECT a.id,a.project_id,a.file,a.seq,a.kind,a.raw,a.unit,a.amount,a.checks,a.pos,a.offset_start,v.sha256,v.edition,d.title,
 e.fragments->a.pos->>0 locator, z.rev review_rev,z.state review_state,z.proposed,z.kind proposed_kind,
 encode(sha256(convert_to(jsonb_build_array(v.sha256,a.engine,a.pos,a.offset_start,a.raw,a.kind,a.unit,a.amount,a.seq)::text,'UTF8')),'hex') fingerprint
 FROM desk.current_amount a JOIN desk.current_extraction e USING(project_id,file,engine)
 JOIN zr.version v ON v.id=a.file and v.sha256=e.sha JOIN zr.document d ON d.id=v.doc
 LEFT JOIN LATERAL (SELECT * FROM desk.amount_review WHERE candidate=a.id ORDER BY rev DESC LIMIT 1) z ON true
 WHERE NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=v.id);
RESET ROLE;
