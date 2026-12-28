BEGIN;
SET LOCAL ROLE zr_owner;
CREATE FUNCTION hub.seed_labels(labels jsonb) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 INSERT INTO hub.names(login,label) SELECT t.login,l.value FROM hub.team t
 JOIN jsonb_each_text(labels) l ON l.key=t.subject::text WHERE length(l.value) BETWEEN 1 AND 20
 ON CONFLICT(login) DO NOTHING
$$;
REVOKE ALL ON FUNCTION hub.seed_labels(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hub.seed_labels(jsonb) TO zr_sync;
COMMIT;
