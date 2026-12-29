-- Managed primary, rollback. Standalone psql -X -qAt -v ON_ERROR_STOP=1.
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
    phase text := 'target';
    signatures constant text[] := ARRAY['desk.identity()','zr.allowed(uuid)'];
    ids constant oid[] := ARRAY[to_regprocedure(signatures[1])::oid,to_regprocedure(signatures[2])::oid];
    langs constant text[] := ARRAY['plpgsql','sql'];
    old_src constant text[] := ARRAY[$old$
BEGIN
 RETURN QUERY
 SELECT a.login,a.project_id,a.level FROM desk.account a JOIN desk.session s ON s.login=a.login
 WHERE s.digest=current_setting('desk.session',true) AND a.enabled AND s.expires>now()
 AND s.touched>now()-interval '30 minutes';
END
$old$,$old$
BEGIN
 RETURN CASE WHEN session_user='zr_web' THEN EXISTS(SELECT FROM desk.identity() i WHERE i.project_id=p AND i.level<>'guest')
 ELSE EXISTS(SELECT FROM vault.access_map m WHERE m.principal=session_user AND m.project_id=p) END;
END
$old$];
    replacement constant text := $ddl$CREATE OR REPLACE FUNCTION desk.identity() RETURNS TABLE(login text,project_id uuid,level text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT a.login,a.project_id,a.level FROM desk.account a JOIN desk.session s USING(login)
 WHERE s.digest=current_setting('desk.session',true) AND a.enabled AND s.expires>now()
 AND s.touched>now()-interval '30 minutes'
$$;
CREATE OR REPLACE FUNCTION zr.allowed(p uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT CASE WHEN session_user='zr_web' THEN EXISTS(SELECT FROM desk.identity() i WHERE i.project_id=p AND level<>'guest')
 ELSE EXISTS(SELECT FROM vault.access_map WHERE principal=session_user AND project_id=p) END
$$;
$ddl$;
    fn pg_proc%ROWTYPE;
    base jsonb[] := ARRAY[NULL::jsonb,NULL::jsonb];
    grants text[];
    expected_acl text[];
    probe jsonb;
    previous jsonb;
BEGIN
    IF current_database()<>'zr_workbench' OR current_user<>'zr_owner'
       OR current_setting('server_version_num')::int/10000<>16
       OR current_setting('session_replication_role')<>'origin'
       OR current_setting('transaction_isolation')<>'repeatable read'
       OR pg_is_in_recovery() OR ids[1] IS NULL OR ids[2] IS NULL
       OR nullif(current_setting('desk.session',true),'') IS NOT NULL
       OR EXISTS (SELECT FROM pg_roles WHERE rolname='zr_owner' AND
                 (rolcanlogin OR rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication))
       OR NOT pg_try_advisory_xact_lock(6781296031)
    THEN RAISE EXCEPTION 'target'; END IF;

    FOR pass IN 1..2 LOOP
        IF pass=2 THEN
            phase:='replace';
            EXECUTE replacement;
        END IF;
        FOR i IN 1..2 LOOP
            phase:=signatures[i]||' signature and body';
            SELECT * INTO STRICT fn FROM pg_proc WHERE oid=ids[i];
            IF to_regprocedure(signatures[i])::oid IS DISTINCT FROM ids[i]
               OR (SELECT count(*) FROM pg_proc WHERE pronamespace=fn.pronamespace
                   AND proname=fn.proname)<>1
               OR fn.proowner<>'zr_owner'::regrole OR fn.prokind<>'f'
               OR fn.prolang IS DISTINCT FROM (SELECT oid FROM pg_language WHERE lanname=langs[pass])
               OR fn.prosrc IS DISTINCT FROM (CASE WHEN pass=1 THEN old_src[i]
                                                  ELSE split_part(replacement,'$$',2*i) END)
               OR fn.prosqlbody IS NOT NULL OR fn.prosupport<>0
               OR pg_get_function_identity_arguments(ids[i])<>(CASE i WHEN 1 THEN '' ELSE 'p uuid' END)
               OR pg_get_function_result(ids[i])<>(CASE i WHEN 1 THEN 'TABLE(login text, project_id uuid, level text)' ELSE 'boolean' END)
               OR fn.proretset<>(i=1) OR NOT fn.prosecdef OR fn.proisstrict OR fn.proleakproof
               OR fn.provolatile<>'s' OR fn.proparallel<>'u' OR fn.pronargdefaults<>0
               OR fn.provariadic<>0 OR fn.procost<>100 OR fn.prorows<>(CASE i WHEN 1 THEN 1000 ELSE 0 END)
               OR fn.proconfig IS DISTINCT FROM ARRAY['search_path=pg_catalog']::text[]
            THEN RAISE EXCEPTION 'unexpected function'; END IF;

            phase:=signatures[i]||' grants';
            expected_acl:=CASE i WHEN 1 THEN ARRAY['zr_owner','zr_web']
                            ELSE ARRAY['zr_builder','zr_extract','zr_owner','zr_reader','zr_sync'] END;
            SELECT array_agg(CASE WHEN grantor=fn.proowner AND grantee<>0 AND privilege_type='EXECUTE'
                                  AND NOT is_grantable THEN pg_get_userbyid(grantee)::text ELSE '' END
                             ORDER BY pg_get_userbyid(grantee)::text COLLATE "C")
              INTO grants FROM aclexplode(fn.proacl);
            IF grants IS DISTINCT FROM expected_acl OR cardinality(fn.proacl) IS DISTINCT FROM cardinality(expected_acl)
            THEN RAISE EXCEPTION 'grant drift'; END IF;

            phase:=signatures[i]||' metadata';
            IF pass=1 THEN
                base[i]:=to_jsonb(fn)-'prosrc'-'prolang';
            ELSIF (to_jsonb(fn)-'prosrc'-'prolang') IS DISTINCT FROM base[i] THEN
                RAISE EXCEPTION 'metadata drift';
            END IF;
        END LOOP;

        -- This session has no web token. Check the empty identity and re-evaluate
        -- service authorization in the same snapshot, without reading any secret.
        phase:='anonymous and service probes';
        EXECUTE $probe$
            WITH projects AS (
                SELECT project_id FROM vault.access_map
                UNION SELECT '00000000-0000-0000-0000-000000000000'::uuid
                UNION SELECT NULL::uuid
            )
            SELECT jsonb_build_array(EXISTS (SELECT FROM desk.identity()),
                    zr.allowed(NULL::uuid),
                    jsonb_agg(jsonb_build_array(project_id,zr.allowed(project_id)) ORDER BY project_id))
            FROM projects
        $probe$ INTO probe;
        IF probe->0 IS DISTINCT FROM 'false'::jsonb OR probe->1 IS DISTINCT FROM 'false'::jsonb
           OR (pass=2 AND probe IS DISTINCT FROM previous)
        THEN RAISE EXCEPTION 'probe mismatch'; END IF;
        previous:=probe;
    END LOOP;
EXCEPTION WHEN OTHERS THEN
    RAISE EXCEPTION 'identity plans rollback failed at % [%]',phase,SQLSTATE USING ERRCODE='P9502';
END
$guard$;
COMMIT;
SELECT 'identity_plans_rollback_ok';
