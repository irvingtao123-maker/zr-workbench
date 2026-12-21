SET ROLE zr_owner;
CREATE TABLE desk.trace_source(
 project_id uuid not null references zr.project(id), digest text not null, report bytea not null,
 source_date date not null, entries jsonb not null, primary key(project_id,digest),
 check(sha256(report)=decode(digest,'hex')));
CREATE TABLE desk.trace_node(
 id uuid primary key default gen_random_uuid(), project_id uuid not null,
 plan uuid not null, lot uuid, parent uuid, lead text, source_digest text,
 kind text not null check(kind in ('专户入账','下游划付','底层标的','权属负担','财产线索','处置回款')),
 label text not null, day date not null, amount numeric(24,2), ref text not null,
 file uuid not null, locator text not null, reason text not null,
 author text not null references desk.account(login), created timestamptz not null default now(),
 unique(project_id,id),foreign key(project_id,plan) references zr.product(project_id,id),
 foreign key(project_id,lot) references zr.lot(project_id,id),
 foreign key(project_id,parent) references desk.trace_node(project_id,id),
 foreign key(project_id,file) references zr.version(project_id,id),
 foreign key(project_id,source_digest) references desk.trace_source(project_id,digest),
 check((lead is null)=(source_digest is null)),
 check((kind in ('专户入账','下游划付','处置回款') and amount>0 and amount is not null and lot is not null) or
 (kind in ('底层标的','权属负担','财产线索') and amount is null)),
 check(parent is null or parent<>id));
CREATE TABLE desk.trace_review(
 project_id uuid not null,node uuid not null,rev integer not null check(rev in (1,2)),
 actor text not null references desk.account(login),state text not null check(state in ('认可','退回','撤销')),
 reason text not null,created timestamptz not null default now(),primary key(node,rev),
 foreign key(project_id,node) references desk.trace_node(project_id,id));
CREATE INDEX ON desk.trace_node(project_id,plan,lot);
CREATE INDEX ON desk.trace_node(project_id,parent);
CREATE INDEX ON desk.trace_node(project_id,ref);
DO $$DECLARE t text;BEGIN
 FOREACH t IN ARRAY ARRAY['trace_source','trace_node','trace_review'] LOOP
 EXECUTE format('ALTER TABLE desk.%I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('GRANT SELECT ON desk.%I TO zr_web',t);
 EXECUTE format('CREATE POLICY read ON desk.%I FOR SELECT USING(zr.allowed(project_id))',t);
 EXECUTE format('CREATE TRIGGER fixed BEFORE UPDATE OR DELETE ON desk.%I FOR EACH ROW EXECUTE FUNCTION zr.immutable()',t);
 END LOOP;
END $$;
GRANT INSERT ON desk.trace_node,desk.trace_review TO zr_web;
CREATE POLICY submit ON desk.trace_node FOR INSERT WITH CHECK(zr.allowed(project_id) AND author=(SELECT login FROM desk.identity() WHERE level in ('admin','operator')));
CREATE POLICY decide ON desk.trace_review FOR INSERT WITH CHECK(zr.allowed(project_id) AND actor=(SELECT login FROM desk.identity() WHERE level='lawyer')
 AND EXISTS(SELECT 1 FROM desk.trace_node n WHERE n.id=node AND n.author<>actor));
RESET ROLE;
