BEGIN;
CREATE ROLE zr_sync LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT CONNECT ON DATABASE zr_workbench TO zr_sync;
GRANT USAGE ON SCHEMA zr,hub TO zr_sync;
GRANT SELECT(id,project_id,legacy_id,sha256) ON zr.version TO zr_sync;
GRANT SELECT(path,file) ON zr.location TO zr_sync;
GRANT SELECT ON ALL TABLES IN SCHEMA hub TO zr_sync;
GRANT UPDATE(healthy,checked,epoch,members) ON hub.binding TO zr_sync;
GRANT DELETE ON hub.principal TO zr_sync;
GRANT INSERT,UPDATE ON hub.file TO zr_sync;
GRANT INSERT ON hub.event,hub.scan TO zr_sync;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA hub TO zr_sync;
INSERT INTO vault.access_map VALUES ('zr_sync',current_setting('zr.project_id')::uuid);
CREATE POLICY worker ON hub.scan TO zr_sync USING(zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
DO $$DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['binding','principal','file','event'] LOOP
 EXECUTE format('ALTER TABLE hub.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY worker ON hub.%I TO zr_sync USING(zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id))',t);
 END LOOP;
END $$;
COMMIT;
GRANT EXECUTE ON FUNCTION zr.allowed(uuid) TO zr_sync;
