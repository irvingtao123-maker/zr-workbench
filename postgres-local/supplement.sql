BEGIN;
SET ROLE zr_owner;
CREATE TABLE desk.recovery (
 project_id uuid NOT NULL, file uuid NOT NULL, sha text NOT NULL, label text NOT NULL,
 items jsonb NOT NULL CHECK(jsonb_typeof(items)='array'), created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(project_id,file), FOREIGN KEY(project_id,file) REFERENCES zr.version(project_id,id));
ALTER TABLE desk.recovery ENABLE ROW LEVEL SECURITY;
GRANT SELECT ON desk.recovery TO zr_web;
CREATE POLICY view_scope ON desk.recovery FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (select level from desk.identity()) IN ('admin','lawyer','operator'));
GRANT SELECT,INSERT ON desk.recovery TO zr_extract;
CREATE POLICY pipeline ON desk.recovery TO zr_extract USING(zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.recovery FOR EACH ROW EXECUTE FUNCTION zr.immutable();
CREATE INDEX IF NOT EXISTS cross_source ON desk.cross_link(project_id,source);
CREATE INDEX IF NOT EXISTS model_source ON desk.model_review(project_id,source,created DESC);
RESET ROLE;
COMMIT;
