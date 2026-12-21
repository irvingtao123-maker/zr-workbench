BEGIN;
SET ROLE zr_owner;
CREATE TABLE desk.fact_event(
 project_id uuid not null references zr.project, key text not null,rev integer not null check(rev>0),
 stamp text not null,actor text not null references desk.account,state text not null check(state in ('送审','通过','退回','排除','撤回')),
 choice text not null,reason text not null check(length(trim(reason)) between 1 and 1000),
 created timestamptz default now(),primary key(project_id,key,rev));
ALTER TABLE desk.fact_event ENABLE ROW LEVEL SECURITY;
GRANT SELECT,INSERT ON desk.fact_event TO zr_web;
CREATE POLICY view_fact ON desk.fact_event FOR SELECT TO zr_web USING (zr.allowed(project_id) AND
 (select level from desk.identity()) in ('admin','operator','lawyer'));
CREATE POLICY record_fact ON desk.fact_event FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id)
 AND actor=(select login from desk.identity() where case when state='送审' then level in ('admin','operator') else level='lawyer' end));
CREATE TRIGGER fixed BEFORE UPDATE OR DELETE ON desk.fact_event FOR EACH ROW EXECUTE FUNCTION zr.immutable();
CREATE FUNCTION desk.check_fact() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE prev desk.fact_event;
BEGIN
 SELECT * INTO prev FROM desk.fact_event WHERE project_id=new.project_id AND key=new.key ORDER BY rev DESC LIMIT 1;
 IF new.rev<>coalesce(prev.rev,0)+1 OR
 (new.state='送审' AND prev.stamp=new.stamp AND prev.state IN ('送审','通过','排除')) OR
 (new.state<>'送审' AND (prev.stamp IS DISTINCT FROM new.stamp OR prev.choice IS DISTINCT FROM new.choice)) OR
 (new.state='撤回' AND prev.state NOT IN ('通过','排除')) OR
 (new.state IN ('通过','退回','排除') AND (prev.state IS DISTINCT FROM '送审' OR prev.actor=new.actor))
 THEN RAISE EXCEPTION 'fact conflict'; END IF;
 RETURN new;
END $$;
CREATE TRIGGER check_fact BEFORE INSERT ON desk.fact_event FOR EACH ROW EXECUTE FUNCTION desk.check_fact();
CREATE VIEW desk.fact_source WITH (security_invoker=true) AS
 SELECT a.id,a.project_id,a.file,a.seq,a.kind,a.raw,a.unit,a.amount,a.checks,a.pos,a.offset_start,v.sha256,v.edition,d.title,
 e.fragments->a.pos->>0 locator, z.rev review_rev,z.state review_state,z.proposed,z.kind proposed_kind,
 encode(sha256(convert_to(jsonb_build_array(v.sha256,a.engine,a.pos,a.offset_start,a.raw,a.kind,a.unit,a.amount,a.seq)::text,'UTF8')),'hex') fingerprint
 FROM desk.amount_candidate a JOIN desk.extraction e USING(project_id,file,engine)
 JOIN zr.version v ON v.id=a.file and v.sha256=e.sha JOIN zr.document d ON d.id=v.doc
 LEFT JOIN LATERAL (SELECT * FROM desk.amount_review WHERE candidate=a.id ORDER BY rev DESC LIMIT 1) z ON true
 WHERE NOT EXISTS(SELECT FROM zr.version n WHERE n.prior=v.id);
GRANT SELECT ON desk.fact_source TO zr_web;
CREATE TABLE desk.pp_check(project_id uuid not null,file uuid primary key,sha text not null,boxes jsonb not null,
 foreign key(project_id,file) references zr.version(project_id,id));
ALTER TABLE desk.pp_check ENABLE ROW LEVEL SECURITY;
CREATE POLICY pp ON desk.pp_check FOR SELECT TO zr_web USING(zr.allowed(project_id) and
 (select level from desk.identity()) in ('admin','operator','lawyer'));
GRANT SELECT ON desk.pp_check TO zr_web;
CREATE TRIGGER fixed BEFORE UPDATE OR DELETE ON desk.pp_check FOR EACH ROW EXECUTE FUNCTION zr.immutable();
RESET ROLE;
COMMIT;
