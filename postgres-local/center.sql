BEGIN;
SET ROLE zr_owner;
CREATE TABLE desk.extraction(
 project_id uuid not null,file uuid not null,engine text not null,sha text not null,
 state text not null,category jsonb not null,fragments jsonb not null,issues jsonb not null,
 created timestamptz not null default now(),primary key(project_id,file,engine),
 foreign key(project_id,file) references zr.version(project_id,id));
CREATE TABLE desk.amount_candidate(
 project_id uuid not null,id uuid default gen_random_uuid(),file uuid not null,engine text not null,
 pos int not null check(pos>=0), offset_start int not null,raw text not null,kind text not null,unit text not null,
 amount numeric(30,2),seq int,checks jsonb not null,primary key(project_id,id),
 unique(file,engine,pos,offset_start),foreign key(project_id,file,engine) references desk.extraction);
CREATE TABLE desk.amount_review(
 project_id uuid not null,candidate uuid not null,rev int not null check(rev>0),actor text not null references desk.account,
 state text not null check(state in ('送审','通过','退回','排除','撤回')),reason text not null check(length(trim(reason)) between 1 and 1000),
 proposed numeric(30,2),kind text not null,created timestamptz not null default now(),
 primary key(candidate,rev),foreign key(project_id,candidate) references desk.amount_candidate);
DO $$DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['extraction','amount_candidate','amount_review'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT ON desk.%I TO zr_web',t);
 EXECUTE format('CREATE POLICY center_read ON desk.%I FOR SELECT TO zr_web USING(zr.allowed(project_id) and (select level from desk.identity()) in (''admin'',''operator'',''lawyer''))',t);
 EXECUTE format('CREATE TRIGGER fixed BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
 END LOOP;
END $$;
GRANT INSERT ON desk.amount_review TO zr_web;
CREATE POLICY center_write ON desk.amount_review FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id)
 and actor=(select login from desk.identity() where case when state='送审' then level in ('admin','operator') else level='lawyer' end));
CREATE FUNCTION desk.check_review() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE prev desk.amount_review;
BEGIN
 SELECT * INTO prev FROM desk.amount_review WHERE candidate=new.candidate ORDER BY rev DESC LIMIT 1;
 IF new.rev<>coalesce(prev.rev,0)+1 OR
 (new.state='送审' AND coalesce(prev.state,'退回') NOT IN ('退回','撤回')) OR
 (new.state='撤回' AND coalesce(prev.state,'') NOT IN ('通过','排除')) OR
 (new.state IN ('通过','退回','排除') AND (prev.state IS DISTINCT FROM '送审' OR prev.actor=new.actor)) OR
 (new.state<>'送审' AND (new.proposed IS DISTINCT FROM prev.proposed OR new.kind IS DISTINCT FROM prev.kind)) OR
 (new.state='通过' AND new.proposed IS NULL) THEN RAISE EXCEPTION 'review conflict';END IF;
 RETURN new;
END $$;
CREATE TRIGGER valid_review BEFORE INSERT ON desk.amount_review FOR EACH ROW EXECUTE FUNCTION desk.check_review();
RESET ROLE;
COMMIT;
