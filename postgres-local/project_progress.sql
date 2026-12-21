-- Explicit project progress is independent of filing, review and delivery events.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL ROLE zr_owner;

CREATE TABLE desk.project_progress (
    project_id uuid NOT NULL REFERENCES zr.project(id),
    rev bigint NOT NULL CHECK (rev > 0),
    previous_rev bigint GENERATED ALWAYS AS (nullif(rev - 1, 0)) STORED,
    phase text NOT NULL CHECK (phase IN ('s1','s2','s3','s4')),
    stage text NOT NULL CHECK (stage IN ('preparation','filing','followup','distribution')),
    note text NOT NULL CHECK (length(note) BETWEEN 1 AND 500 AND note ~ '[^[:space:]]'),
    actor text NOT NULL REFERENCES desk.account(login),
    created timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id,rev),
    FOREIGN KEY (project_id,previous_rev) REFERENCES desk.project_progress(project_id,rev)
);
ALTER TABLE desk.project_progress ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT (project_id,rev,phase,stage,note,actor) ON desk.project_progress TO zr_web;
CREATE POLICY progress_read ON desk.project_progress FOR SELECT TO zr_web USING (
    zr.allowed(project_id)
    AND (SELECT level FROM desk.identity()) IN ('admin','operator','lawyer')
);
CREATE POLICY progress_write ON desk.project_progress FOR INSERT TO zr_web WITH CHECK (
    zr.allowed(project_id)
    AND actor = (SELECT login FROM desk.identity() WHERE level IN ('admin','operator'))
);
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.project_progress
    FOR EACH ROW EXECUTE FUNCTION zr.immutable();

-- A reader may see two current labels only, never history, the author or the note.
CREATE FUNCTION desk.reader_progress() RETURNS TABLE(phase text, stage text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT p.phase,p.stage
    FROM desk.project_progress p JOIN desk.identity() i ON i.project_id=p.project_id
    WHERE i.level='reader'
    ORDER BY p.rev DESC LIMIT 1
$$;
REVOKE ALL ON FUNCTION desk.reader_progress() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.reader_progress() TO zr_web;
COMMIT;
