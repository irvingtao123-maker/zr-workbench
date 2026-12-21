BEGIN;
SET ROLE zr_owner;
CREATE TABLE desk.anchor_check(
 project_id uuid not null, candidate uuid not null,hits integer not null check(hits>=0),algorithm text not null,
 primary key(project_id,candidate,algorithm),foreign key(project_id,candidate) references desk.amount_candidate(project_id,id));
CREATE TABLE desk.box_event(
 project_id uuid not null,candidate uuid not null,rev int check(rev>0),actor text not null references desk.account,
 state text not null check(state in ('送审','通过','退回','撤回')), reason text not null,box jsonb not null,created timestamptz not null default clock_timestamp(),
 primary key(project_id,candidate,rev),foreign key(project_id,candidate) references desk.amount_candidate(project_id,id));
CREATE TABLE desk.release_draft(
 project_id uuid not null,id uuid default gen_random_uuid(),author text not null references desk.account,
 file uuid not null, recipient text not null references desk.account,body text not null,digest text not null,days int not null check(days in(1,7,30)),
 created timestamptz default clock_timestamp(),primary key(project_id,id),foreign key(project_id,file) references zr.version(project_id,id));
CREATE TABLE desk.release_review(
 project_id uuid not null,draft uuid not null,actor text not null references desk.account,decision text not null check(decision in ('通过','退回')),
 reason text not null,created timestamptz default clock_timestamp(),primary key(project_id,draft),foreign key(project_id,draft) references desk.release_draft);
ALTER TABLE desk.shared ADD COLUMN draft uuid,ADD FOREIGN KEY(project_id,draft) REFERENCES desk.release_review,ADD UNIQUE(project_id,draft);
DO $$ DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['anchor_check','box_event','release_draft','release_review'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT ON desk.%I TO zr_web',t);
 EXECUTE format('CREATE POLICY scope ON desk.%I FOR SELECT TO zr_web USING(zr.allowed(project_id) AND (select level from desk.identity()) IN (''admin'',''lawyer''%s))',t,case when t in ('box_event','anchor_check') then ',''operator''' else '' end);
 EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
 END LOOP;
END $$;
GRANT INSERT ON desk.box_event,desk.release_draft,desk.release_review TO zr_web;
CREATE POLICY annotate ON desk.box_event FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and actor=(select login from desk.identity() where case when state='送审' then level in ('admin','operator') else level='lawyer' end));
CREATE POLICY draft ON desk.release_draft FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and author=(select login from desk.identity() where level='admin'));
CREATE POLICY judge ON desk.release_review FOR INSERT TO zr_web WITH CHECK(zr.allowed(project_id) and actor=(select login from desk.identity() where level='lawyer') and exists(select 1 from desk.release_draft d where d.id=draft and d.author<>actor));
CREATE POLICY approved ON desk.shared AS RESTRICTIVE FOR INSERT TO zr_web WITH CHECK(exists(
 select from desk.release_draft d join desk.release_review r on r.draft=d.id where d.id=shared.draft and r.decision='通过'
 and d.file=shared.file and d.author=shared.author and d.recipient=shared.recipient and d.body=shared.body and d.digest=shared.digest
 and shared.expires<=now()+make_interval(days=>d.days) and not exists(select from zr.version where prior=d.file)));
CREATE FUNCTION desk.withdraw_previous() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF NEW.prior IS NOT NULL THEN
 UPDATE desk.shared SET revoked=now() WHERE project_id=NEW.project_id and file=NEW.prior and revoked is null;
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION desk.withdraw_previous() FROM public;
CREATE TRIGGER previous_shares AFTER INSERT ON zr.version FOR EACH ROW EXECUTE FUNCTION desk.withdraw_previous();
RESET ROLE;
COMMIT;
