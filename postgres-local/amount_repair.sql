-- Run only inside the audited amount_repair.py transaction.
SET LOCAL ROLE zr_owner;
ALTER TABLE desk.amount_candidate
 ADD COLUMN generation smallint NOT NULL DEFAULT 1 CHECK (generation in (1,2)),
 DROP CONSTRAINT amount_candidate_file_engine_pos_offset_start_key,
 ADD UNIQUE(file,engine,pos,offset_start,generation);
REVOKE INSERT ON desk.amount_candidate FROM zr_extract;
GRANT INSERT(project_id,file,engine,pos,offset_start,raw,kind,unit,amount,seq,checks)
 ON desk.amount_candidate TO zr_extract;
CREATE TABLE desk.amount_retired(
 project_id uuid NOT NULL,candidate uuid NOT NULL,replacement uuid NOT NULL,
 reason text NOT NULL,created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(project_id,candidate), CHECK (candidate<>replacement),
 FOREIGN KEY(project_id,candidate) REFERENCES desk.amount_candidate,
 FOREIGN KEY(project_id,replacement) REFERENCES desk.amount_candidate);
CREATE TABLE desk.amount_alert(
 project_id uuid NOT NULL,file uuid NOT NULL,page int NOT NULL CHECK(page>0),
 issue text NOT NULL,reading text NOT NULL,unit text NOT NULL,note text NOT NULL,
 PRIMARY KEY(project_id,file,page,issue,reading),
 FOREIGN KEY(project_id,file,page) REFERENCES desk.pp_page);
CREATE TABLE desk.prior_projection(
 project_id uuid NOT NULL, fingerprint text NOT NULL, source uuid NOT NULL,
 input_hash text NOT NULL, vector jsonb NOT NULL, PRIMARY KEY(project_id,fingerprint,input_hash),
 FOREIGN KEY(project_id,source) REFERENCES desk.amount_candidate);
DO $$DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['amount_retired','amount_alert','prior_projection'] LOOP
  EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE TRIGGER fixed BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
  IF t<>'prior_projection' THEN
   EXECUTE format('GRANT SELECT ON desk.%I TO zr_web',t);
   EXECUTE format('CREATE POLICY center_read ON desk.%I FOR SELECT TO zr_web USING(project_id=(SELECT i.project_id FROM desk.identity() i WHERE i.level IN (''admin'',''operator'',''lawyer'') AND zr.allowed(i.project_id)))',t);
  END IF;
 END LOOP;
END $$;
GRANT SELECT ON desk.amount_retired TO zr_extract;
CREATE POLICY worker ON desk.amount_retired FOR SELECT TO zr_extract USING(zr.allowed(project_id));
CREATE VIEW desk.current_amount WITH (security_invoker=true) AS
 SELECT a.project_id,a.id,a.file,a.engine,a.pos,a.offset_start,a.raw,a.kind,a.unit,a.amount,a.seq,a.checks
 FROM desk.amount_candidate a WHERE NOT EXISTS
 (SELECT FROM desk.amount_retired t WHERE (t.project_id,t.candidate)=(a.project_id,a.id));
GRANT SELECT ON desk.current_amount TO zr_web,zr_extract;
CREATE FUNCTION desk.prevent_retired_review() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF NOT EXISTS (SELECT FROM desk.current_amount a WHERE (a.project_id,a.id)=(new.project_id,new.candidate))
 THEN RAISE EXCEPTION 'inactive candidate'; END IF;
 RETURN new;
END $$;
CREATE TRIGGER active_review BEFORE INSERT ON desk.amount_review FOR EACH ROW EXECUTE FUNCTION desk.prevent_retired_review();
CREATE OR REPLACE VIEW desk.fact_source WITH (security_invoker=true) AS
 SELECT a.id,a.project_id,a.file,a.seq,a.kind,a.raw,a.unit,a.amount,a.checks,a.pos,a.offset_start,v.sha256,v.edition,d.title,
 e.fragments->a.pos->>0 locator, z.rev review_rev,z.state review_state,z.proposed,z.kind proposed_kind,
 encode(sha256(convert_to(jsonb_build_array(v.sha256,a.engine,a.pos,a.offset_start,a.raw,a.kind,a.unit,a.amount,a.seq)::text,'UTF8')),'hex') fingerprint
 FROM desk.current_amount a JOIN desk.extraction e USING(project_id,file,engine)
 JOIN zr.version v ON v.id=a.file and v.sha256=e.sha JOIN zr.document d ON d.id=v.doc
 LEFT JOIN LATERAL (SELECT * FROM desk.amount_review WHERE candidate=a.id ORDER BY rev DESC LIMIT 1) z ON true
 WHERE NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=v.id);
RESET ROLE;
