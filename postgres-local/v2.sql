SET ROLE zr_owner;
SET search_path=zr,pg_catalog;
ALTER TABLE search_run ADD COLUMN new_count integer check(new_count>=0), ALTER COLUMN fetched DROP NOT NULL;
UPDATE search_run SET new_count=fetched,fetched=NULL WHERE legacy_id IS NOT NULL AND new_count IS NULL;
COMMENT ON COLUMN search_run.new_count IS '新增线索数，原调查库未保存总取回条数';
ALTER TABLE mapping ADD CONSTRAINT mapping_positive CHECK (portion>0 OR portion IS NULL);
CREATE INDEX ON line(project_id,series);
ALTER TABLE object ADD CONSTRAINT known_kind CHECK(kind=ANY(ARRAY['party','project','member','mandate','document','version','location','anchor','citation','product','tranche','contract','clause','lot','position','claim','sheet','line','mapping','calculation','exception','filing','attachment','filed_line','decision','event','task','agenda','opinion','review','payment','match_record','disclosure','holding','asset','right_record','allocation','pricing','search_run','finding','distribution','receipt','release','delivery','handover','audit','relation','release_item']));
-- Prevent orphan registrations, including delegated task writes.
CREATE FUNCTION zr.require_child() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE ok boolean;
BEGIN
 EXECUTE format('SELECT EXISTS(SELECT FROM zr.%I WHERE id=$1 AND project_id=$2)',NEW.kind) INTO ok USING NEW.id,NEW.project_id;
 IF NOT ok THEN RAISE EXCEPTION 'missing typed record'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION zr.require_child() FROM public;
CREATE CONSTRAINT TRIGGER typed_row AFTER INSERT ON object DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION zr.require_child();
REVOKE UPDATE(rev) ON object FROM zr_operator;
GRANT UPDATE(rev) ON object TO zr_operator;
CREATE POLICY operator_insert ON object AS RESTRICTIVE FOR INSERT TO zr_operator WITH CHECK(kind IN ('task','event','exception') AND source_batch IS NULL AND created_by=session_user AND rev=1);
CREATE POLICY operator_revision ON object AS RESTRICTIVE FOR UPDATE TO zr_operator USING(kind='task') WITH CHECK(kind='task');
REVOKE INSERT ON object FROM zr_operator;
GRANT INSERT(id,project_id,kind) ON object TO zr_operator;
RESET ROLE;
