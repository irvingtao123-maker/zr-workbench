BEGIN;
SET ROLE zr_owner;
CREATE FUNCTION desk.retry_intake(k uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE p uuid;
BEGIN
 SELECT project_id INTO p FROM desk.identity() WHERE level IN ('admin','operator');
 IF p IS NULL THEN RETURN false; END IF;
 UPDATE desk.intake_status s SET state='待重试',attempts=0,due=now(),touched=now(),reason=''
 WHERE s.file=k AND s.project_id=p AND s.state IN ('待重试','需处理')
 AND EXISTS(SELECT FROM zr.version v WHERE v.id=k AND v.project_id=p AND v.legacy_id is null
   AND NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=k));
 RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION desk.retry_intake(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk.retry_intake(uuid) TO zr_web;
RESET ROLE;
COMMIT;
