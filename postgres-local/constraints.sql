-- Lock source records before accepting matching/allocating operations.
CREATE FUNCTION zr.amount_guard() RETURNS trigger LANGUAGE plpgsql SET search_path=zr,pg_catalog AS $$
DECLARE cap numeric; used numeric; unit text; low_unit text; link_id uuid;
BEGIN
 IF NEW.status NOT IN ('confirmed','已确认') THEN RETURN NEW; END IF;
 IF TG_TABLE_NAME='mapping' THEN
  SELECT principal INTO STRICT cap FROM line WHERE id=NEW.claim_line FOR UPDATE;
  SELECT coalesce(sum(portion),0) INTO used FROM mapping WHERE claim_line=NEW.claim_line AND id<>NEW.id AND status IN ('confirmed','已确认');
  IF NEW.portion IS NULL OR used+NEW.portion>cap THEN RAISE EXCEPTION 'principal exceeded'; END IF;
  RETURN NEW;
 ELSIF TG_TABLE_NAME='allocation' THEN
  PERFORM id FROM payment WHERE id IN (NEW.upstream,NEW.downstream) ORDER BY id FOR UPDATE;
  SELECT currency,amount INTO STRICT unit,cap FROM payment WHERE id=NEW.upstream;
  SELECT coalesce(sum(portion),0) INTO used FROM allocation WHERE upstream=NEW.upstream AND id<>NEW.id AND status IN ('confirmed','已确认');
  IF used+NEW.portion>cap THEN RAISE EXCEPTION 'upstream exceeded'; END IF;
  SELECT currency,amount INTO STRICT low_unit,cap FROM payment WHERE id=NEW.downstream;
  SELECT coalesce(sum(portion),0) INTO used FROM allocation WHERE downstream=NEW.downstream AND id<>NEW.id AND status IN ('confirmed','已确认');
  IF unit<>low_unit OR used+NEW.portion>cap THEN RAISE EXCEPTION 'downstream conflict'; END IF;
  IF EXISTS(WITH RECURSIVE path(x) AS (SELECT NEW.downstream UNION SELECT a.downstream FROM allocation a JOIN path ON a.upstream=path.x WHERE a.id<>NEW.id AND a.status IN ('confirmed','已确认')) SELECT FROM path WHERE x=NEW.upstream) THEN RAISE EXCEPTION 'cycle'; END IF;
  RETURN NEW;
 END IF;
 SELECT currency,amount INTO STRICT unit,cap FROM payment WHERE id=NEW.tx FOR UPDATE;
 SELECT coalesce(sum(portion),0) INTO used FROM
 (SELECT portion FROM receipt WHERE tx=NEW.tx AND id<>NEW.id AND status IN ('confirmed','已确认')
 UNION ALL SELECT portion FROM match_record WHERE tx=NEW.tx AND id<>NEW.id AND status IN ('confirmed','已确认')) a;
 IF used+NEW.portion>cap THEN RAISE EXCEPTION 'payment exceeded'; END IF;
 IF TG_TABLE_NAME='receipt' THEN
  SELECT expected,currency INTO STRICT cap,low_unit FROM distribution WHERE id=NEW.plan FOR UPDATE;
  SELECT coalesce(sum(portion),0) INTO used FROM receipt WHERE plan=NEW.plan AND id<>NEW.id AND status IN ('confirmed','已确认');
  IF unit<>low_unit OR cap IS NULL OR used+NEW.portion>cap THEN RAISE EXCEPTION 'distribution conflict'; END IF;
 ELSE
  SELECT t.currency INTO STRICT low_unit FROM lot l JOIN contract c ON c.id=l.agreement JOIN tranche t ON t.id=c.series WHERE l.id=NEW.lot_id;
  IF unit<>low_unit THEN RAISE EXCEPTION 'currency mismatch'; END IF;
 END IF;
 RETURN NEW;
END $$;
DO $$DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['mapping','receipt','allocation','match_record'] LOOP
 EXECUTE format('ALTER TABLE %I ADD CHECK(status in (''candidate'',''conflict'',''confirmed'',''rejected'',''reversed'',''已确认''))',t);
 EXECUTE format('CREATE TRIGGER limit_amount BEFORE INSERT OR UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION zr.amount_guard()',t);
 END LOOP;
END $$;
CREATE VIEW claim_check WITH (security_invoker=true) AS
SELECT l.project_id,l.sheet_id,l.seq,l.label,l.amount,l.principal,l.interest,l.fee,l.fee_raw,
 l.amount-l.principal-l.interest-coalesce(l.fee,0) AS line_delta,s.declared,
 s.declared-sum(l.amount) OVER(PARTITION BY l.sheet_id) AS header_delta
 FROM zr.line l JOIN zr.sheet s ON s.id=l.sheet_id;
GRANT SELECT ON claim_check TO zr_reader;
CREATE FUNCTION zr.immutable() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN RAISE EXCEPTION 'append only'; END$$;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON audit FOR EACH ROW EXECUTE FUNCTION zr.immutable();
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON vault.history FOR EACH ROW EXECUTE FUNCTION zr.immutable();
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON vault.source_row FOR EACH ROW EXECUTE FUNCTION zr.immutable();
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA zr FROM PUBLIC;
GRANT EXECUTE ON FUNCTION zr.allowed(uuid) TO zr_reader;
