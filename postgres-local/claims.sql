SET ROLE zr_owner;
ALTER TABLE desk.account DROP CONSTRAINT account_level_check, ADD CHECK(level IN ('admin','operator','reader','guest','lawyer'));
ALTER POLICY content_access ON desk.content USING(zr.allowed(project_id) AND (SELECT level FROM desk.identity()) in ('operator','admin','lawyer'))
 WITH CHECK(zr.allowed(project_id) AND (SELECT level FROM desk.identity()) in ('operator','admin'));
CREATE TABLE desk.ocr_page(
 project_id uuid not null,file uuid not null,page int not null check(page between 1 and 5000),
 text_content text not null check(length(text_content)>0),suggestion jsonb not null,
 engine text not null default 'Apple Vision',created timestamptz not null default now(),
 primary key(file,page), foreign key(project_id,file) references zr.version(project_id,id));
CREATE TABLE desk.claim_step(
 project_id uuid not null,subject uuid not null,rev int not null check(rev>0),
 state text not null check(state in ('送审','退回','通过','保留意见')),
 actor text not null references desk.account(login),reason text not null check(length(btrim(reason)) between 1 and 2000),
 facts text not null,details jsonb not null,created timestamptz default now(),
 primary key(subject,rev),foreign key(project_id,subject) references zr.object(project_id,id));
CREATE TABLE desk.package(
 id uuid primary key default gen_random_uuid(),project_id uuid not null references zr.project(id),
 actor text not null references desk.account(login),digest text not null,source_digest text not null,
 created timestamptz not null default now(),body bytea not null check(sha256(body)=decode(digest,'hex')));
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['claim_step','ocr_page','package'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT,INSERT ON desk.%I TO zr_web',t);
 EXECUTE format('CREATE TRIGGER fixed BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
 END LOOP;
END $$;
CREATE POLICY step_read ON desk.claim_step FOR SELECT USING(zr.allowed(project_id));
CREATE POLICY step_write ON desk.claim_step FOR INSERT WITH CHECK(zr.allowed(project_id) AND
 actor=(SELECT login FROM desk.identity() WHERE CASE WHEN state='送审' THEN level in ('admin','operator') ELSE level='lawyer' END));
CREATE POLICY ocr_read ON desk.ocr_page FOR SELECT USING(zr.allowed(project_id) AND (SELECT level FROM desk.identity()) IN ('admin','operator','lawyer'));
CREATE POLICY ocr_write ON desk.ocr_page FOR INSERT WITH CHECK(zr.allowed(project_id) AND (SELECT level FROM desk.identity()) IN ('admin','operator'));
CREATE POLICY package_access ON desk.package USING(zr.allowed(project_id) AND (SELECT level FROM desk.identity()) IN ('admin','operator','lawyer'))
 WITH CHECK(zr.allowed(project_id) AND actor=(SELECT login FROM desk.identity() WHERE level IN ('admin','operator','lawyer')));
CREATE FUNCTION desk.route_step() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE prev desk.claim_step;
BEGIN
 SELECT * INTO prev FROM desk.claim_step WHERE subject=NEW.subject ORDER BY rev DESC LIMIT 1;
 IF NEW.rev<>coalesce(prev.rev,0)+1 OR NOT EXISTS(SELECT 1 FROM zr.object WHERE id=NEW.subject AND kind IN ('line','exception'))
 OR (NEW.state<>'送审' AND (prev.state IS DISTINCT FROM '送审' OR NEW.facts<>prev.facts OR NEW.actor=prev.actor OR NEW.details<>prev.details))
 OR (NEW.state='送审' AND prev.state='送审' AND prev.facts=NEW.facts)
 THEN RAISE EXCEPTION 'invalid transition'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION desk.route_step() FROM PUBLIC;
CREATE TRIGGER route BEFORE INSERT ON desk.claim_step FOR EACH ROW EXECUTE FUNCTION desk.route_step();
RESET ROLE;
