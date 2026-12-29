-- Managed primary only, rollback. Run as a standalone script via psql -X -q -v ON_ERROR_STOP=1.
BEGIN ISOLATION LEVEL REPEATABLE READ;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='12s';
SET LOCAL idle_in_transaction_session_timeout='15s';
SET LOCAL search_path=pg_catalog;
SET LOCAL check_function_bodies=on;
SET LOCAL jit=off;
SET LOCAL ROLE zr_owner;
DO $guard$
DECLARE
    src text := $expected$
 WITH candidate AS MATERIALIZED (
 SELECT a.login,a.project_id,a.level,p.subject
 FROM (SELECT login,project_id,subject,'operator' AS level FROM hub.signin WHERE subject=uid
       UNION ALL SELECT login,project_id,subject,level FROM hub.team WHERE subject=uid) i
 JOIN desk.account a USING(login,project_id,level)
 JOIN hub.binding b USING(project_id) JOIN hub.principal p USING(project_id,login)
 WHERE p.subject=i.subject::text AND a.enabled
 AND b.healthy AND b.checked>now()-interval '150 seconds'
 AND b.scope->>3 <> p.subject AND hub.matches(a.level,b.members->p.subject)
 )
 SELECT c.login,c.project_id,c.level FROM candidate c
 WHERE EXISTS (SELECT FROM hub.protected z WHERE z.project_id=c.project_id)
 AND NOT EXISTS (
  SELECT FROM hub.protected z LEFT JOIN hub.file f
  ON (z.project_id,z.fid)=(f.project_id,f.fid)
  WHERE z.project_id=c.project_id
    AND (f.state='正常' AND z.sha=f.sha AND c.subject=ANY(f.acl)) IS NOT TRUE)
 AND NOT EXISTS (SELECT FROM hub.file f WHERE f.project_id=c.project_id AND f.state='正常'
    AND f.local_id IS NOT NULL AND (c.subject=ANY(f.acl)) IS NOT TRUE)
$expected$;
    replacement constant text := $ddl$CREATE OR REPLACE FUNCTION hub.cloud_account(uid uuid) RETURNS TABLE(login text,project_id uuid,level text)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT a.login,a.project_id,a.level
 FROM (SELECT login,project_id,subject,'operator' AS level FROM hub.signin
       UNION ALL SELECT login,project_id,subject,level FROM hub.team) i
 JOIN desk.account a USING(login,project_id,level)
 JOIN hub.binding b USING(project_id) JOIN hub.principal p USING(project_id,login)
 WHERE i.subject=uid AND p.subject=i.subject::text AND a.enabled
 AND b.healthy AND b.checked>now()-interval '150 seconds'
 AND b.scope->>3 <> p.subject AND hub.matches(a.level,b.members->p.subject)
 AND EXISTS (SELECT FROM hub.protected z WHERE z.project_id=b.project_id)
 AND NOT EXISTS (
  SELECT FROM hub.protected z LEFT JOIN hub.file f
  ON (z.project_id,z.fid,z.sha)=(f.project_id,f.fid,f.sha)
  AND f.state='正常' AND p.subject=ANY(f.acl)
  WHERE z.project_id=b.project_id AND f.fid IS NULL)
 AND NOT EXISTS (SELECT FROM hub.file f WHERE f.project_id=b.project_id AND f.state='正常'
    AND f.local_id IS NOT NULL AND (p.subject=ANY(f.acl)) IS NOT TRUE)
$$;$ddl$;
    ident oid := to_regprocedure('hub.cloud_account(uuid)');
    fn pg_proc%ROWTYPE;
    baseline jsonb;
    previous jsonb;
    snapshot jsonb;
    allowed boolean;
    ready boolean;
    phase text := 'target';
BEGIN
    IF current_database()<>'zr_workbench' OR current_user<>'zr_owner'
       OR current_setting('server_version_num')::int/10000<>16
       OR current_setting('session_replication_role')<>'origin'
       OR current_setting('transaction_isolation')<>'repeatable read'
       OR pg_is_in_recovery() OR ident IS NULL
       OR NOT pg_try_advisory_xact_lock(6781296031)
    THEN RAISE EXCEPTION 'target'; END IF;

    phase:='schema';
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='zr_owner' AND
        (rolcanlogin OR rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication))
       OR (SELECT count(*) FROM pg_proc WHERE pronamespace='hub'::regnamespace AND proname='cloud_account')<>1
       OR (SELECT count(*) FROM hub.signin)<>1 OR (SELECT count(*) FROM hub.binding)<>1
       OR NOT EXISTS (SELECT FROM hub.protected)
       OR NOT EXISTS (
          SELECT FROM pg_constraint c JOIN pg_index i ON i.indexrelid=c.conindid
          WHERE c.conrelid='hub.file'::regclass AND c.contype='p' AND c.convalidated
            AND i.indisvalid AND i.indisready AND i.indimmediate
            AND pg_get_constraintdef(c.oid)='PRIMARY KEY (project_id, fid)')
       OR EXISTS (SELECT FROM pg_inherits WHERE inhparent='hub.file'::regclass)
    THEN RAISE EXCEPTION 'schema'; END IF;

    FOR pass IN 0..1 LOOP
        IF pass=1 THEN
            phase:='replace';
            EXECUTE replacement;
            src:=split_part(replacement,'$$',2);
        END IF;
        phase:='signature and body';
        SELECT * INTO STRICT fn FROM pg_proc WHERE oid=ident;
        IF to_regprocedure('hub.cloud_account(uuid)') IS DISTINCT FROM ident
           OR fn.prosrc IS DISTINCT FROM src OR fn.prosqlbody IS NOT NULL
           OR fn.proowner<>'zr_owner'::regrole OR fn.prokind<>'f'
           OR fn.prolang<>(SELECT oid FROM pg_language WHERE lanname='sql')
           OR pg_get_function_identity_arguments(ident)<>'uid uuid'
           OR pg_get_function_result(ident)<>'TABLE(login text, project_id uuid, level text)'
           OR NOT fn.proretset OR NOT fn.prosecdef OR fn.proisstrict OR fn.proleakproof
           OR fn.provolatile<>'s' OR fn.proparallel<>'u' OR fn.pronargdefaults<>0
           OR fn.provariadic<>0 OR fn.prosupport<>0 OR fn.procost<>100 OR fn.prorows<>1000
           OR fn.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog']::text[]
        THEN RAISE EXCEPTION 'signature and body'; END IF;

        phase:='grants';
        IF (SELECT array_agg(CASE WHEN grantor='zr_owner'::regrole
                  AND privilege_type='EXECUTE' AND NOT is_grantable THEN grantee ELSE 0::oid END
                  ORDER BY grantee) FROM aclexplode(fn.proacl))
           IS DISTINCT FROM ARRAY(SELECT oid FROM pg_roles
                WHERE rolname IN ('zr_owner','zr_builder','zr_web') ORDER BY oid)
           OR cardinality(fn.proacl) IS DISTINCT FROM 3
        THEN RAISE EXCEPTION 'grant drift'; END IF;
        IF pass=0 THEN
            baseline:=to_jsonb(fn)-'prosrc';
        ELSIF (to_jsonb(fn)-'prosrc') IS DISTINCT FROM baseline THEN
            RAISE EXCEPTION 'metadata changed';
        END IF;

        -- A single snapshot and transaction timestamp cover both evaluations.
        -- Re-plan each call after replacement. Compare complete ordered multisets,
        -- including denied, disabled, service and unregistered identities.
        phase:='member results';
        EXECUTE $probe$
            WITH ids AS (
                SELECT subject uid FROM hub.signin UNION SELECT subject FROM hub.team
                UNION SELECT subject::uuid FROM hub.principal
                UNION SELECT (scope->>3)::uuid FROM hub.binding
                UNION SELECT jsonb_object_keys(members)::uuid FROM hub.binding
                UNION SELECT '00000000-0000-0000-0000-000000000000'::uuid
                UNION SELECT NULL::uuid
            )
            SELECT jsonb_agg(jsonb_build_array(ids.uid,a.login,a.project_id,a.level)
                             ORDER BY ids.uid,a.login COLLATE "C",a.project_id,a.level COLLATE "C"),
                   bool_or(a.login IS NOT NULL),hub.ready()
            FROM ids LEFT JOIN LATERAL hub.cloud_account(ids.uid) a ON true
        $probe$ INTO snapshot,allowed,ready;
        IF snapshot IS NULL OR ready IS DISTINCT FROM allowed
           OR ('rollback'='apply' AND allowed IS NOT TRUE)
        THEN RAISE EXCEPTION 'no verified baseline'; END IF;
        IF pass=0 THEN
            previous:=snapshot;
        ELSIF snapshot IS DISTINCT FROM previous THEN
            RAISE EXCEPTION 'membership mismatch';
        END IF;
    END LOOP;
EXCEPTION WHEN OTHERS THEN
    RAISE EXCEPTION 'cloud account rollback failed at % [%]',phase,SQLSTATE USING ERRCODE='P9501';
END
$guard$;
COMMIT;
SELECT 'cloud_account_rollback_ok';
