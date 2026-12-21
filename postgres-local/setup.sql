DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='zr_owner') THEN CREATE ROLE zr_owner NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='zr_reader') THEN CREATE ROLE zr_reader NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='zr_operator') THEN CREATE ROLE zr_operator NOLOGIN; END IF;
END $$;
GRANT zr_reader TO zr_operator;
REVOKE ALL ON DATABASE zr_workbench FROM PUBLIC;
GRANT CONNECT ON DATABASE zr_workbench TO zr_reader;
\ir schema.sql
\ir v2.sql
