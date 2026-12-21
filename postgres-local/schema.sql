REVOKE ALL ON SCHEMA public FROM public;
CREATE SCHEMA zr AUTHORIZATION zr_owner;
CREATE SCHEMA vault AUTHORIZATION zr_owner;
SET ROLE zr_owner;
SET search_path=zr,pg_catalog;
CREATE TABLE vault.access_map (principal name not null, project_id uuid not null,primary key(principal,project_id));
CREATE TABLE vault.snapshot (id uuid primary key, created_at timestamptz default now(), fingerprint text unique not null, counts jsonb not null);
CREATE TABLE vault.source_row (batch uuid references vault.snapshot,source text not null,key text not null,payload jsonb not null,primary key(batch,source,key));
CREATE TABLE vault.history (seq bigint generated always as identity primary key,actor name default session_user,at timestamptz default clock_timestamp(),operation text not null,entity text not null,project_id uuid not null,object_id uuid not null,before_digest text,after_digest text);
CREATE FUNCTION zr.allowed(p uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$ SELECT EXISTS (SELECT FROM vault.access_map WHERE principal=session_user AND project_id=p) $$;
CREATE FUNCTION zr.record_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 INSERT INTO vault.history(operation,entity,project_id,object_id,before_digest,after_digest)
 VALUES(TG_OP,TG_TABLE_NAME,NEW.project_id,NEW.id,encode(sha256(convert_to(to_jsonb(OLD)::text,'UTF8')),'hex'),encode(sha256(convert_to(to_jsonb(NEW)::text,'UTF8')),'hex'));
 RETURN NEW;
END $$;
CREATE TABLE object(id uuid primary key default gen_random_uuid(),project_id uuid not null,kind text not null,rev bigint not null default 1 check(rev>0),created_at timestamptz not null default now(),created_by name not null default session_user,archived_at timestamptz,source_key text,source_batch uuid references vault.snapshot,unique(project_id,id),unique(project_id,id,kind),unique(project_id,kind,source_key));
CREATE FUNCTION zr.guard_change() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF (NEW.id,NEW.project_id) IS DISTINCT FROM (OLD.id,OLD.project_id) THEN RAISE EXCEPTION 'immutable id'; END IF;
 IF TG_TABLE_NAME='object' THEN
  IF NEW.kind<>OLD.kind OR NEW.rev<>OLD.rev+1 THEN RAISE EXCEPTION 'revision conflict'; END IF;
 ELSE
  UPDATE zr.object SET rev=rev+1 WHERE id=NEW.id AND project_id=NEW.project_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'object missing'; END IF;
 END IF; RETURN NEW;
END $$;
CREATE TABLE "party" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('party'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "name" text not null check(length(btrim("name"))>0),
 "kind" text not null check(length(btrim("kind"))>0),
 "identity" text,
 "status" text not null check(length(btrim("status"))>0)
);
COMMENT ON TABLE "party" IS '主体';
CREATE TABLE "project" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('project'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "name" text not null check(length(btrim("name"))>0),
 "client" uuid not null,
 "debtor" uuid not null,
 "lead" uuid not null,
 "phase" text not null check(length(btrim("phase"))>0),
 "stage" text not null check(length(btrim("stage"))>0),
 "status" text not null check(length(btrim("status"))>0),
 check (id=project_id)
);
COMMENT ON TABLE "project" IS '项目';
CREATE TABLE "member" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('member'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "person" uuid not null,
 "role" text not null check(length(btrim("role"))>0),
 "start" date not null,
 "end" date,
 "scope" text not null check(length(btrim("scope"))>0),
 check ("end">=start),
 unique(project_id,person,role,start)
);
COMMENT ON TABLE "member" IS '项目成员';
CREATE TABLE "mandate" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('mandate'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "grantor" uuid not null,
 "agent" uuid not null,
 "scope" text not null check(length(btrim("scope"))>0),
 "start" date not null,
 "end" date,
 "status" text not null check(length(btrim("status"))>0),
 "revoked" timestamptz,
 check ("end">=start)
);
COMMENT ON TABLE "mandate" IS '委托授权';
CREATE TABLE "document" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('document'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "title" text not null check(length(btrim("title"))>0),
 "kind" text not null check(length(btrim("kind"))>0),
 "batch" text not null check(length(btrim("batch"))>0),
 "received" date,
 "access" text not null check(length(btrim("access"))>0)
);
COMMENT ON TABLE "document" IS '原件';
CREATE TABLE "version" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('version'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "doc" uuid not null,
 "edition" integer not null,
 "sha256" text not null check(length(btrim("sha256"))>0),
 "signed" text not null check(length(btrim("signed"))>0),
 "prior" uuid,
 "derived" uuid,
 "readable" text not null check(length(btrim("readable"))>0),
 check (sha256 ~ '^[0-9a-f]{64}$' and edition>0),
 unique(project_id,doc,edition),
 legacy_id text,
 size_bytes bigint check(size_bytes>=0),
 classification jsonb,
 unique(project_id,legacy_id,edition)
);
COMMENT ON TABLE "version" IS '文件版本';
CREATE TABLE "location" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('location'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "file" uuid not null,
 "space" text not null check(length(btrim("space"))>0),
 "path" text not null check(length(btrim("path"))>0),
 "filename" text not null check(length(btrim("filename"))>0),
 "verified" timestamptz,
 unique(project_id,space,path,file)
);
COMMENT ON TABLE "location" IS '文件位置';
CREATE TABLE "anchor" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('anchor'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "file" uuid not null,
 "kind" text not null check(length(btrim("kind"))>0),
 "locator" text not null check(length(btrim("locator"))>0),
 "quote" text,
 "digest" text,
 "note" text
);
COMMENT ON TABLE "anchor" IS '证据位置';
CREATE TABLE "citation" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('citation'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "anchor_id" uuid not null,
 "purpose" text not null check(length(btrim("purpose"))>0),
 "note" text,
 "status" text not null check(length(btrim("status"))>0)
);
COMMENT ON TABLE "citation" IS '引证';
CREATE TABLE "product" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('product'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "name" text not null check(length(btrim("name"))>0),
 "code" text,
 "trustee" uuid not null
);
COMMENT ON TABLE "product" IS '信托计划';
CREATE TABLE "tranche" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('tranche'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "plan" uuid not null,
 "period" text,
 "class_name" text,
 "raw_label" text not null check(length(btrim("raw_label"))>0),
 "currency" text not null check(currency ~ '^[A-Z]{3}$') check(length(btrim("currency"))>0)
);
COMMENT ON TABLE "tranche" IS '期类';
CREATE TABLE "contract" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('contract'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "series" uuid not null,
 "holder" uuid not null,
 "number" text not null check(length(btrim("number"))>0),
 "file" uuid not null,
 "signed" date,
 "account_hash" text,
 "status" text not null check(length(btrim("status"))>0),
 unique(project_id,series,holder,number,file)
);
COMMENT ON TABLE "contract" IS '合同';
CREATE TABLE "clause" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('clause'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "agreement" uuid not null,
 "section" text not null check(length(btrim("section"))>0),
 "kind" text not null check(length(btrim("kind"))>0),
 "text" text not null check(length(btrim("text"))>0),
 "limits" text,
 "start" date,
 "end" date
);
COMMENT ON TABLE "clause" IS '条款';
CREATE TABLE "lot" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('lot'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "agreement" uuid not null,
 "kind" text not null check(length(btrim("kind"))>0),
 "prior_holder" uuid,
 "acquired" date,
 "units" numeric(38,16) check("units" not in ('NaN','Infinity','-Infinity')),
 "price" numeric(24,2) check("price">=0) check("price" not in ('NaN','Infinity','-Infinity')),
 "status" text not null check(length(btrim("status"))>0)
);
COMMENT ON TABLE "lot" IS '取得批次';
CREATE TABLE "position" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('position'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "series" uuid not null,
 "holder" uuid not null,
 "lot_id" uuid,
 "scope" text not null check(length(btrim("scope"))>0),
 "day" date not null,
 "kind" text not null check(length(btrim("kind"))>0),
 "opening" numeric(38,16) check("opening" not in ('NaN','Infinity','-Infinity')),
 "change" numeric(38,16) not null check("change" not in ('NaN','Infinity','-Infinity')),
 "closing" numeric(38,16) check("closing" not in ('NaN','Infinity','-Infinity')),
 "status" text not null check(length(btrim("status"))>0),
 check (opening is null or closing is null or opening+"change"=closing)
);
COMMENT ON TABLE "position" IS '份额流水';
CREATE TABLE "claim" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('claim'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "owner" uuid not null,
 "against" uuid not null,
 "basis" text not null check(length(btrim("basis"))>0),
 "case_no" text,
 "currency" text not null check(currency ~ '^[A-Z]{3}$') check(length(btrim("currency"))>0)
);
COMMENT ON TABLE "claim" IS '本户请求';
CREATE TABLE "sheet" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('sheet'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "claim_id" uuid not null,
 "file" uuid not null,
 "declared" numeric(24,2) check("declared">=0) check("declared" not in ('NaN','Infinity','-Infinity')),
 "note" text,
 unique(project_id,file)
);
COMMENT ON TABLE "sheet" IS '说明书版本';
CREATE TABLE "line" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('line'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "sheet_id" uuid not null,
 "seq" integer not null,
 "label" text not null check(length(btrim("label"))>0),
 "row1" integer not null,
 "row2" integer not null,
 "amount" numeric(24,2) not null check("amount">=0) check("amount" not in ('NaN','Infinity','-Infinity')),
 "principal" numeric(24,2) not null check("principal">=0) check("principal" not in ('NaN','Infinity','-Infinity')),
 "interest" numeric(24,2) not null check("interest" not in ('NaN','Infinity','-Infinity')),
 "fee_raw" text not null check(length(btrim("fee_raw"))>0),
 "fee" numeric(24,2) check("fee">=0) check("fee" not in ('NaN','Infinity','-Infinity')),
 "origin" text not null check(length(btrim("origin"))>0),
 check (seq>0 and row1>0 and row2>0 and (fee_raw !~ '^[-—－]+$' or fee is null)),
 unique(project_id,sheet_id,seq),
 series uuid,
 foreign key(project_id,series) references tranche(project_id,id)
);
COMMENT ON TABLE "line" IS '申报行';
CREATE TABLE "mapping" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('mapping'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "claim_line" uuid not null,
 "lot_id" uuid not null,
 "portion" numeric(24,2) check("portion">=0) check("portion" not in ('NaN','Infinity','-Infinity')),
 "units" numeric(38,16) check("units" not in ('NaN','Infinity','-Infinity')),
 "reason" text not null check(length(btrim("reason"))>0),
 "status" text not null check(length(btrim("status"))>0),
 check (portion>0 or portion is null),
 unique(project_id,claim_line,lot_id)
);
COMMENT ON TABLE "mapping" IS '申报对应';
CREATE TABLE "calculation" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('calculation'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "claim_line" uuid not null,
 "file" uuid not null,
 "cell" text not null check(length(btrim("cell"))>0),
 "start" date not null,
 "maturity" date,
 "cutoff" date not null,
 "days" integer not null,
 "rate" numeric(38,16) not null check("rate" not in ('NaN','Infinity','-Infinity')),
 "base" integer not null,
 "formula" text not null check(length(btrim("formula"))>0),
 "rounding" text not null check(length(btrim("rounding"))>0),
 "raw" numeric(38,16) not null check("raw" not in ('NaN','Infinity','-Infinity')),
 "rounded" numeric(24,2) not null check("rounded">=0) check("rounded" not in ('NaN','Infinity','-Infinity')),
 check (base>0 and days>=0 and cutoff>=start and days=cutoff-start),
 unique(project_id,claim_line,file,cell),
 source_seq integer,
 match_state text not null
);
COMMENT ON TABLE "calculation" IS '计算记录';
CREATE TABLE "exception" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('exception'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "kind" text not null check(length(btrim("kind"))>0),
 "observed" text not null check(length(btrim("observed"))>0),
 "expected" text not null check(length(btrim("expected"))>0),
 "delta" numeric(24,2) check("delta" not in ('NaN','Infinity','-Infinity')),
 "impact" text not null check(length(btrim("impact"))>0),
 "owner" uuid not null,
 "status" text not null check(length(btrim("status"))>0),
 "decision" text,
 "reviewer" uuid
);
COMMENT ON TABLE "exception" IS '差异';
CREATE TABLE "filing" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('filing'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "claim_id" uuid not null,
 "prior" uuid,
 "source_sheet" uuid,
 "batch" text not null check(length(btrim("batch"))>0),
 "kind" text not null check(length(btrim("kind"))>0),
 "sender" uuid not null,
 "recipient" uuid not null,
 "channel" text,
 "status" text not null check(length(btrim("status"))>0),
 "amount" numeric(24,2) check("amount">=0) check("amount" not in ('NaN','Infinity','-Infinity')),
 "sent" timestamptz,
 "received" timestamptz,
 "receipt" text,
 "digest" text,
 check ((status not in ('已递交','已收件') or sent is not null or received is not null) and (status<>'已收件' or received is not null) and received>=sent),
 unique(project_id,batch)
);
COMMENT ON TABLE "filing" IS '递交批次';
CREATE TABLE "attachment" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('attachment'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "submission" uuid not null,
 "file" uuid not null,
 "purpose" text not null check(length(btrim("purpose"))>0),
 "seq" integer not null,
 unique(project_id,submission,seq)
);
COMMENT ON TABLE "attachment" IS '批次附件';
CREATE TABLE "filed_line" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('filed_line'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "submission" uuid not null,
 "source_line" uuid,
 "seq" integer not null,
 "label" text not null check(length(btrim("label"))>0),
 "amount" numeric(24,2) not null check("amount">=0) check("amount" not in ('NaN','Infinity','-Infinity')),
 unique(project_id,submission,seq),
 unique(project_id,submission,id)
);
COMMENT ON TABLE "filed_line" IS '实交明细';
CREATE TABLE "decision" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('decision'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "submission" uuid not null,
 "detail" uuid,
 "kind" text not null check(length(btrim("kind"))>0),
 "issuer" uuid not null,
 "day" date not null,
 "scope" text not null check(length(btrim("scope"))>0),
 "amount" numeric(24,2) check("amount">=0) check("amount" not in ('NaN','Infinity','-Infinity')),
 "reason" text,
 "prior" uuid,
 foreign key(project_id,submission,detail) references filed_line(project_id,submission,id)
);
COMMENT ON TABLE "decision" IS '审查与确认';
CREATE TABLE "event" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('event'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "kind" text not null check(length(btrim("kind"))>0),
 "title" text not null check(length(btrim("title"))>0),
 "source" text not null check(length(btrim("source"))>0),
 "day" date,
 "reported" date,
 "received" date,
 "scheduled" date,
 "node" text not null check(length(btrim("node"))>0),
 "step" text,
 "note" text,
 "owner" uuid not null
);
COMMENT ON TABLE "event" IS '程序事件';
CREATE TABLE "task" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('task'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "origin" uuid,
 "step" text not null check(length(btrim("step"))>0),
 "title" text not null check(length(btrim("title"))>0),
 "owner" uuid not null,
 "reviewer" uuid,
 "due" date,
 "due_basis" uuid,
 "status" text not null check(length(btrim("status"))>0),
 "outcome" text,
 "minutes" integer,
 check ((minutes is null or minutes>=0) and (due is null or due_basis is not null))
);
COMMENT ON TABLE "task" IS '任务';
CREATE TABLE "agenda" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('agenda'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "meeting" uuid not null,
 "title" text not null check(length(btrim("title"))>0),
 "instruction" text,
 "power" uuid,
 "vote" text,
 "followup" uuid
);
COMMENT ON TABLE "agenda" IS '议题';
CREATE TABLE "opinion" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('opinion'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "title" text not null check(length(btrim("title"))>0),
 "issue" text not null check(length(btrim("issue"))>0),
 "analysis" text not null check(length(btrim("analysis"))>0),
 "conclusion" text not null check(length(btrim("conclusion"))>0),
 "edition" integer not null,
 "prior" uuid,
 "author" uuid not null
);
COMMENT ON TABLE "opinion" IS '法律意见';
CREATE TABLE "review" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('review'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "digest" text not null check(length(btrim("digest"))>0),
 "sender" uuid not null,
 "reviewer" uuid not null,
 "status" text not null check(length(btrim("status"))>0),
 "note" text,
 "decided" timestamptz,
 check (sender<>reviewer)
);
COMMENT ON TABLE "review" IS '复核';
CREATE TABLE "payment" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('payment'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "occurred" timestamptz not null,
 "payer" uuid not null,
 "payee" uuid not null,
 "from_hash" text,
 "to_hash" text,
 "serial" text,
 "memo" text,
 "currency" text not null check(currency ~ '^[A-Z]{3}$') check(length(btrim("currency"))>0),
 "amount" numeric(24,2) not null check("amount">=0) check("amount" not in ('NaN','Infinity','-Infinity')),
 "stage" text not null check(length(btrim("stage"))>0),
 "dedup" text not null check(length(btrim("dedup"))>0),
 check (amount>0)
);
COMMENT ON TABLE "payment" IS '银行交易';
CREATE TABLE "match_record" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('match_record'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "tx" uuid not null,
 "lot_id" uuid not null,
 "kind" text not null check(length(btrim("kind"))>0),
 "portion" numeric(24,2) not null check("portion">=0) check("portion" not in ('NaN','Infinity','-Infinity')),
 "status" text not null check(length(btrim("status"))>0),
 "reason" text not null check(length(btrim("reason"))>0),
 check (portion>0),
 unique(project_id,tx,lot_id,kind)
);
COMMENT ON TABLE "match_record" IS '款项匹配';
CREATE TABLE "disclosure" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('disclosure'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "plan" uuid not null,
 "file" uuid not null,
 "start" date not null,
 "end" date not null,
 "as_of" date,
 "total" numeric(24,2) not null check("total">=0) check("total" not in ('NaN','Infinity','-Infinity')),
 "currency" text not null check(currency ~ '^[A-Z]{3}$') check(length(btrim("currency"))>0),
 "status" text not null check(length(btrim("status"))>0),
 check ("end">=start),
 unique(project_id,plan,file)
);
COMMENT ON TABLE "disclosure" IS '定期披露';
CREATE TABLE "holding" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('holding'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "report" uuid not null,
 "category" text not null check(length(btrim("category"))>0),
 "amount" numeric(24,2) not null check("amount">=0) check("amount" not in ('NaN','Infinity','-Infinity')),
 "ratio" numeric(38,16) not null check("ratio" not in ('NaN','Infinity','-Infinity')),
 "target" uuid,
 check (ratio between 0 and 1)
);
COMMENT ON TABLE "holding" IS '组合披露';
CREATE TABLE "asset" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('asset'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "name" text not null check(length(btrim("name"))>0),
 "kind" text not null check(length(btrim("kind"))>0),
 "code" text,
 "region" text,
 "status" text not null check(length(btrim("status"))>0)
);
COMMENT ON TABLE "asset" IS '标的';
CREATE TABLE "right_record" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('right_record'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "target" uuid not null,
 "owner" uuid,
 "plan" uuid,
 "kind" text not null check(length(btrim("kind"))>0),
 "right_type" text not null check(length(btrim("right_type"))>0),
 "ratio" numeric(38,16) check("ratio" not in ('NaN','Infinity','-Infinity')),
 "burden" text,
 "start" date,
 "end" date,
 "status" text not null check(length(btrim("status"))>0),
 check ((ratio between 0 and 1) and ("end" is null or "end">=start))
);
COMMENT ON TABLE "right_record" IS '权属';
CREATE TABLE "allocation" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('allocation'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "lot_id" uuid not null,
 "upstream" uuid not null,
 "downstream" uuid not null,
 "target" uuid,
 "portion" numeric(24,2) not null check("portion">=0) check("portion" not in ('NaN','Infinity','-Infinity')),
 "method" text not null check(length(btrim("method"))>0),
 "status" text not null check(length(btrim("status"))>0),
 check (upstream<>downstream and portion>0),
 unique(project_id,lot_id,upstream,downstream)
);
COMMENT ON TABLE "allocation" IS '下游归因';
CREATE TABLE "pricing" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('pricing'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "target" uuid not null,
 "kind" text not null check(length(btrim("kind"))>0),
 "round_no" integer,
 "day" date not null,
 "currency" text not null check(currency ~ '^[A-Z]{3}$') check(length(btrim("currency"))>0),
 "amount" numeric(24,2) check("amount">=0) check("amount" not in ('NaN','Infinity','-Infinity')),
 "conditions" text,
 "receipt" uuid,
 "status" text not null check(length(btrim("status"))>0)
);
COMMENT ON TABLE "pricing" IS '价格与处置';
CREATE TABLE "search_run" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('search_run'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "plan" uuid,
 "provider" text not null check(length(btrim("provider"))>0),
 "grant_ref" text not null check(length(btrim("grant_ref"))>0),
 "terms" text not null check(length(btrim("terms"))>0),
 "at" timestamptz not null,
 "total" integer,
 "fetched" integer not null,
 "pages" text,
 "status" text not null check(length(btrim("status"))>0),
 "failure" text,
 check (fetched>=0 and (total is null or total>=fetched)),
 legacy_watch text,
 legacy_id bigint,
 unique(project_id,legacy_id)
);
COMMENT ON TABLE "search_run" IS '调查记录';
CREATE TABLE "finding" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('finding'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "run" uuid not null,
 "external_key" text not null check(length(btrim("external_key"))>0),
 "edition" integer not null,
 "role" text not null check(length(btrim("role"))>0),
 "summary" text not null check(length(btrim("summary"))>0),
 "priority" text not null check(length(btrim("priority"))>0),
 "status" text not null check(length(btrim("status"))>0),
 "reason" text,
 unique(project_id,run,external_key,edition)
);
COMMENT ON TABLE "finding" IS '线索';
CREATE TABLE "distribution" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('distribution'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "claim_id" uuid not null,
 "basis" uuid,
 "batch" text not null check(length(btrim("batch"))>0),
 "day" date,
 "expected" numeric(24,2) check("expected">=0) check("expected" not in ('NaN','Infinity','-Infinity')),
 "currency" text not null check(currency ~ '^[A-Z]{3}$') check(length(btrim("currency"))>0),
 "status" text not null check(length(btrim("status"))>0),
 unique(project_id,claim_id,batch)
);
COMMENT ON TABLE "distribution" IS '分配批次';
CREATE TABLE "receipt" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('receipt'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "plan" uuid not null,
 "tx" uuid not null,
 "portion" numeric(24,2) not null check("portion">=0) check("portion" not in ('NaN','Infinity','-Infinity')),
 "status" text not null check(length(btrim("status"))>0),
 check (portion>0),
 unique(project_id,plan,tx)
);
COMMENT ON TABLE "receipt" IS '实收核销';
CREATE TABLE "release" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('release'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "kind" text not null check(length(btrim("kind"))>0),
 "title" text not null check(length(btrim("title"))>0),
 "cutoff" date not null,
 "summary" text not null check(length(btrim("summary"))>0),
 "next_step" text,
 "prior" uuid,
 "digest" text not null check(length(btrim("digest"))>0),
 "approval" uuid,
 "status" text not null check(length(btrim("status"))>0)
);
COMMENT ON TABLE "release" IS '成果版本';
CREATE TABLE "delivery" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('delivery'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "report" uuid not null,
 "recipient" uuid not null,
 "power" uuid not null,
 "channel" text not null check(length(btrim("channel"))>0),
 "sent" timestamptz,
 "received" timestamptz,
 "revoked" timestamptz,
 "status" text not null check(length(btrim("status"))>0),
 check (received>=sent and (received is null or sent is not null))
);
COMMENT ON TABLE "delivery" IS '送达';
CREATE TABLE "handover" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('handover'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "sender" uuid not null,
 "recipient" uuid not null,
 "digest" text not null check(length(btrim("digest"))>0),
 "pending" integer not null,
 "day" date not null,
 "accepted" timestamptz,
 "status" text not null check(length(btrim("status"))>0)
);
COMMENT ON TABLE "handover" IS '移交';
CREATE TABLE "audit" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('audit'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "actor" uuid not null,
 "action" text not null check(length(btrim("action"))>0),
 "request_key" text not null check(length(btrim("request_key"))>0),
 "at" timestamptz not null,
 "before_hash" text,
 "after_hash" text not null check(length(btrim("after_hash"))>0),
 "reason" text,
 unique(project_id,request_key)
);
COMMENT ON TABLE "audit" IS '审计';
CREATE TABLE "relation" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('relation'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "src" uuid not null,
 "dst" uuid not null,
 "kind" text not null check(length(btrim("kind"))>0),
 "target_rev" integer not null,
 "note" text,
 "status" text not null check(length(btrim("status"))>0),
 check (src<>dst and target_rev>0),
 unique(project_id,src,dst,kind,target_rev)
);
COMMENT ON TABLE "relation" IS '业务关联';
CREATE TABLE "release_item" (
 id uuid primary key,
 project_id uuid not null,
 object_kind text generated always as ('release_item'::text) stored,
 unique(project_id,id),
 foreign key(project_id,id,object_kind) references object(project_id,id,kind),
 "report" uuid not null,
 "seq" integer not null,
 "text" text not null check(length(btrim("text"))>0),
 "file" uuid,
 "source" uuid not null,
 "revision" integer not null,
 unique(project_id,report,seq)
);
COMMENT ON TABLE "release_item" IS '披露项';
COMMENT ON COLUMN "party"."name" IS '名称';
COMMENT ON COLUMN "party"."kind" IS '主体类型';
COMMENT ON COLUMN "party"."identity" IS '识别码摘要';
COMMENT ON COLUMN "party"."status" IS '核验状态';
COMMENT ON COLUMN "project"."name" IS '项目名称';
ALTER TABLE "project" ADD FOREIGN KEY(project_id,"client") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "project"(project_id,"client");
COMMENT ON COLUMN "project"."client" IS '委托方';
ALTER TABLE "project" ADD FOREIGN KEY(project_id,"debtor") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "project"(project_id,"debtor");
COMMENT ON COLUMN "project"."debtor" IS '相对方';
ALTER TABLE "project" ADD FOREIGN KEY(project_id,"lead") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "project"(project_id,"lead");
COMMENT ON COLUMN "project"."lead" IS '负责人';
COMMENT ON COLUMN "project"."phase" IS '项目阶段';
COMMENT ON COLUMN "project"."stage" IS '申报环节';
COMMENT ON COLUMN "project"."status" IS '状态';
ALTER TABLE "member" ADD FOREIGN KEY(project_id,"person") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "member"(project_id,"person");
COMMENT ON COLUMN "member"."person" IS '人员';
COMMENT ON COLUMN "member"."role" IS '角色';
COMMENT ON COLUMN "member"."start" IS '授权起始';
COMMENT ON COLUMN "member"."end" IS '授权终止';
COMMENT ON COLUMN "member"."scope" IS '可见范围';
ALTER TABLE "mandate" ADD FOREIGN KEY(project_id,"grantor") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "mandate"(project_id,"grantor");
COMMENT ON COLUMN "mandate"."grantor" IS '授权人';
ALTER TABLE "mandate" ADD FOREIGN KEY(project_id,"agent") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "mandate"(project_id,"agent");
COMMENT ON COLUMN "mandate"."agent" IS '代理人';
COMMENT ON COLUMN "mandate"."scope" IS '事项';
COMMENT ON COLUMN "mandate"."start" IS '生效日';
COMMENT ON COLUMN "mandate"."end" IS '届满日';
COMMENT ON COLUMN "mandate"."status" IS '签署状态';
COMMENT ON COLUMN "mandate"."revoked" IS '撤回时间';
COMMENT ON COLUMN "document"."title" IS '题名';
COMMENT ON COLUMN "document"."kind" IS '类别';
COMMENT ON COLUMN "document"."batch" IS '收件批次';
COMMENT ON COLUMN "document"."received" IS '收件日';
COMMENT ON COLUMN "document"."access" IS '密级';
ALTER TABLE "version" ADD FOREIGN KEY(project_id,"doc") REFERENCES "document"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "version"(project_id,"doc");
COMMENT ON COLUMN "version"."doc" IS '原件';
COMMENT ON COLUMN "version"."edition" IS '版次';
COMMENT ON COLUMN "version"."sha256" IS '内容指纹';
COMMENT ON COLUMN "version"."signed" IS '签署状态';
ALTER TABLE "version" ADD FOREIGN KEY(project_id,"prior") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "version"(project_id,"prior");
COMMENT ON COLUMN "version"."prior" IS '前版';
ALTER TABLE "version" ADD FOREIGN KEY(project_id,"derived") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "version"(project_id,"derived");
COMMENT ON COLUMN "version"."derived" IS '脱敏来源';
COMMENT ON COLUMN "version"."readable" IS '可读状态';
ALTER TABLE "location" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "location"(project_id,"file");
COMMENT ON COLUMN "location"."file" IS '版本';
COMMENT ON COLUMN "location"."space" IS '存储区';
COMMENT ON COLUMN "location"."path" IS '相对位置';
COMMENT ON COLUMN "location"."filename" IS '原文件名';
COMMENT ON COLUMN "location"."verified" IS '最近校验';
ALTER TABLE "anchor" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "anchor"(project_id,"file");
COMMENT ON COLUMN "anchor"."file" IS '版本';
COMMENT ON COLUMN "anchor"."kind" IS '定位方式';
COMMENT ON COLUMN "anchor"."locator" IS '页码或表行';
COMMENT ON COLUMN "anchor"."quote" IS '摘录';
COMMENT ON COLUMN "anchor"."digest" IS '原文指纹';
COMMENT ON COLUMN "anchor"."note" IS '批注';
ALTER TABLE "citation" ADD FOREIGN KEY(project_id,"anchor_id") REFERENCES "anchor"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "citation"(project_id,"anchor_id");
COMMENT ON COLUMN "citation"."anchor_id" IS '依据';
COMMENT ON COLUMN "citation"."purpose" IS '用途';
COMMENT ON COLUMN "citation"."note" IS '摘要';
COMMENT ON COLUMN "citation"."status" IS '核验状态';
COMMENT ON COLUMN "product"."name" IS '全称';
COMMENT ON COLUMN "product"."code" IS '登记编码';
ALTER TABLE "product" ADD FOREIGN KEY(project_id,"trustee") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "product"(project_id,"trustee");
COMMENT ON COLUMN "product"."trustee" IS '受托人';
ALTER TABLE "tranche" ADD FOREIGN KEY(project_id,"plan") REFERENCES "product"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "tranche"(project_id,"plan");
COMMENT ON COLUMN "tranche"."plan" IS '计划';
COMMENT ON COLUMN "tranche"."period" IS '期次';
COMMENT ON COLUMN "tranche"."class_name" IS '类别';
COMMENT ON COLUMN "tranche"."raw_label" IS '期类原名';
COMMENT ON COLUMN "tranche"."currency" IS '币种';
ALTER TABLE "contract" ADD FOREIGN KEY(project_id,"series") REFERENCES "tranche"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "contract"(project_id,"series");
COMMENT ON COLUMN "contract"."series" IS '期类';
ALTER TABLE "contract" ADD FOREIGN KEY(project_id,"holder") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "contract"(project_id,"holder");
COMMENT ON COLUMN "contract"."holder" IS '持有人';
COMMENT ON COLUMN "contract"."number" IS '合同号';
ALTER TABLE "contract" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "contract"(project_id,"file");
COMMENT ON COLUMN "contract"."file" IS '合同原件';
COMMENT ON COLUMN "contract"."signed" IS '签订日';
COMMENT ON COLUMN "contract"."account_hash" IS '专户标识';
COMMENT ON COLUMN "contract"."status" IS '核验状态';
ALTER TABLE "clause" ADD FOREIGN KEY(project_id,"agreement") REFERENCES "contract"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "clause"(project_id,"agreement");
COMMENT ON COLUMN "clause"."agreement" IS '合同';
COMMENT ON COLUMN "clause"."section" IS '章节';
COMMENT ON COLUMN "clause"."kind" IS '条款类别';
COMMENT ON COLUMN "clause"."text" IS '条款原文';
COMMENT ON COLUMN "clause"."limits" IS '限制条件';
COMMENT ON COLUMN "clause"."start" IS '生效日';
COMMENT ON COLUMN "clause"."end" IS '失效日';
ALTER TABLE "lot" ADD FOREIGN KEY(project_id,"agreement") REFERENCES "contract"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "lot"(project_id,"agreement");
COMMENT ON COLUMN "lot"."agreement" IS '合同';
COMMENT ON COLUMN "lot"."kind" IS '取得方式';
ALTER TABLE "lot" ADD FOREIGN KEY(project_id,"prior_holder") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "lot"(project_id,"prior_holder");
COMMENT ON COLUMN "lot"."prior_holder" IS '原持有人';
COMMENT ON COLUMN "lot"."acquired" IS '取得日';
COMMENT ON COLUMN "lot"."units" IS '取得份额';
COMMENT ON COLUMN "lot"."price" IS '取得对价';
COMMENT ON COLUMN "lot"."status" IS '过户状态';
ALTER TABLE "position" ADD FOREIGN KEY(project_id,"series") REFERENCES "tranche"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "position"(project_id,"series");
COMMENT ON COLUMN "position"."series" IS '期类';
ALTER TABLE "position" ADD FOREIGN KEY(project_id,"holder") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "position"(project_id,"holder");
COMMENT ON COLUMN "position"."holder" IS '持有人';
ALTER TABLE "position" ADD FOREIGN KEY(project_id,"lot_id") REFERENCES "lot"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "position"(project_id,"lot_id");
COMMENT ON COLUMN "position"."lot_id" IS '取得批次';
COMMENT ON COLUMN "position"."scope" IS '持仓范围';
COMMENT ON COLUMN "position"."day" IS '变动日';
COMMENT ON COLUMN "position"."kind" IS '变动类型';
COMMENT ON COLUMN "position"."opening" IS '期初';
COMMENT ON COLUMN "position"."change" IS '增减';
COMMENT ON COLUMN "position"."closing" IS '期末';
COMMENT ON COLUMN "position"."status" IS '确认状态';
ALTER TABLE "claim" ADD FOREIGN KEY(project_id,"owner") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "claim"(project_id,"owner");
COMMENT ON COLUMN "claim"."owner" IS '权利人';
ALTER TABLE "claim" ADD FOREIGN KEY(project_id,"against") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "claim"(project_id,"against");
COMMENT ON COLUMN "claim"."against" IS '相对方';
COMMENT ON COLUMN "claim"."basis" IS '请求基础';
COMMENT ON COLUMN "claim"."case_no" IS '案号';
COMMENT ON COLUMN "claim"."currency" IS '币种';
ALTER TABLE "sheet" ADD FOREIGN KEY(project_id,"claim_id") REFERENCES "claim"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "sheet"(project_id,"claim_id");
COMMENT ON COLUMN "sheet"."claim_id" IS '请求';
ALTER TABLE "sheet" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "sheet"(project_id,"file");
COMMENT ON COLUMN "sheet"."file" IS '说明书';
COMMENT ON COLUMN "sheet"."declared" IS '正文总额';
COMMENT ON COLUMN "sheet"."note" IS '备注';
ALTER TABLE "line" ADD FOREIGN KEY(project_id,"sheet_id") REFERENCES "sheet"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "line"(project_id,"sheet_id");
COMMENT ON COLUMN "line"."sheet_id" IS '说明书';
COMMENT ON COLUMN "line"."seq" IS '原序号';
COMMENT ON COLUMN "line"."label" IS '产品原名';
COMMENT ON COLUMN "line"."row1" IS '表一行';
COMMENT ON COLUMN "line"."row2" IS '表二行';
COMMENT ON COLUMN "line"."amount" IS '表一金额';
COMMENT ON COLUMN "line"."principal" IS '本金';
COMMENT ON COLUMN "line"."interest" IS '利息';
COMMENT ON COLUMN "line"."fee_raw" IS '费用原文';
COMMENT ON COLUMN "line"."fee" IS '费用数额';
COMMENT ON COLUMN "line"."origin" IS '取得提示';
ALTER TABLE "mapping" ADD FOREIGN KEY(project_id,"claim_line") REFERENCES "line"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "mapping"(project_id,"claim_line");
COMMENT ON COLUMN "mapping"."claim_line" IS '申报行';
ALTER TABLE "mapping" ADD FOREIGN KEY(project_id,"lot_id") REFERENCES "lot"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "mapping"(project_id,"lot_id");
COMMENT ON COLUMN "mapping"."lot_id" IS '批次';
COMMENT ON COLUMN "mapping"."portion" IS '对应本金';
COMMENT ON COLUMN "mapping"."units" IS '对应份额';
COMMENT ON COLUMN "mapping"."reason" IS '匹配依据';
COMMENT ON COLUMN "mapping"."status" IS '状态';
ALTER TABLE "calculation" ADD FOREIGN KEY(project_id,"claim_line") REFERENCES "line"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "calculation"(project_id,"claim_line");
COMMENT ON COLUMN "calculation"."claim_line" IS '申报行';
ALTER TABLE "calculation" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "calculation"(project_id,"file");
COMMENT ON COLUMN "calculation"."file" IS '参考表';
COMMENT ON COLUMN "calculation"."cell" IS '表格位置';
COMMENT ON COLUMN "calculation"."start" IS '起息日';
COMMENT ON COLUMN "calculation"."maturity" IS '到期日';
COMMENT ON COLUMN "calculation"."cutoff" IS '截止日';
COMMENT ON COLUMN "calculation"."days" IS '天数';
COMMENT ON COLUMN "calculation"."rate" IS '年率';
COMMENT ON COLUMN "calculation"."base" IS '年基数';
COMMENT ON COLUMN "calculation"."formula" IS '公式';
COMMENT ON COLUMN "calculation"."rounding" IS '取整规则';
COMMENT ON COLUMN "calculation"."raw" IS '未取整利息';
COMMENT ON COLUMN "calculation"."rounded" IS '取分利息';
COMMENT ON COLUMN "exception"."kind" IS '问题类别';
COMMENT ON COLUMN "exception"."observed" IS '原值';
COMMENT ON COLUMN "exception"."expected" IS '对照值';
COMMENT ON COLUMN "exception"."delta" IS '金额差';
COMMENT ON COLUMN "exception"."impact" IS '影响范围';
ALTER TABLE "exception" ADD FOREIGN KEY(project_id,"owner") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "exception"(project_id,"owner");
COMMENT ON COLUMN "exception"."owner" IS '经办人';
COMMENT ON COLUMN "exception"."status" IS '状态';
COMMENT ON COLUMN "exception"."decision" IS '处理决定';
ALTER TABLE "exception" ADD FOREIGN KEY(project_id,"reviewer") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "exception"(project_id,"reviewer");
COMMENT ON COLUMN "exception"."reviewer" IS '复核人';
ALTER TABLE "filing" ADD FOREIGN KEY(project_id,"claim_id") REFERENCES "claim"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "filing"(project_id,"claim_id");
COMMENT ON COLUMN "filing"."claim_id" IS '请求';
ALTER TABLE "filing" ADD FOREIGN KEY(project_id,"prior") REFERENCES "filing"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "filing"(project_id,"prior");
COMMENT ON COLUMN "filing"."prior" IS '前次';
ALTER TABLE "filing" ADD FOREIGN KEY(project_id,"source_sheet") REFERENCES "sheet"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "filing"(project_id,"source_sheet");
COMMENT ON COLUMN "filing"."source_sheet" IS '说明书';
COMMENT ON COLUMN "filing"."batch" IS '批次号';
COMMENT ON COLUMN "filing"."kind" IS '类型';
ALTER TABLE "filing" ADD FOREIGN KEY(project_id,"sender") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "filing"(project_id,"sender");
COMMENT ON COLUMN "filing"."sender" IS '提交方';
ALTER TABLE "filing" ADD FOREIGN KEY(project_id,"recipient") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "filing"(project_id,"recipient");
COMMENT ON COLUMN "filing"."recipient" IS '接收方';
COMMENT ON COLUMN "filing"."channel" IS '渠道';
COMMENT ON COLUMN "filing"."status" IS '状态';
COMMENT ON COLUMN "filing"."amount" IS '提交金额';
COMMENT ON COLUMN "filing"."sent" IS '实交时间';
COMMENT ON COLUMN "filing"."received" IS '收件时间';
COMMENT ON COLUMN "filing"."receipt" IS '回执号';
COMMENT ON COLUMN "filing"."digest" IS '定稿指纹';
ALTER TABLE "attachment" ADD FOREIGN KEY(project_id,"submission") REFERENCES "filing"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "attachment"(project_id,"submission");
COMMENT ON COLUMN "attachment"."submission" IS '批次';
ALTER TABLE "attachment" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "attachment"(project_id,"file");
COMMENT ON COLUMN "attachment"."file" IS '文件';
COMMENT ON COLUMN "attachment"."purpose" IS '文件用途';
COMMENT ON COLUMN "attachment"."seq" IS '排序';
ALTER TABLE "filed_line" ADD FOREIGN KEY(project_id,"submission") REFERENCES "filing"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "filed_line"(project_id,"submission");
COMMENT ON COLUMN "filed_line"."submission" IS '批次';
ALTER TABLE "filed_line" ADD FOREIGN KEY(project_id,"source_line") REFERENCES "line"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "filed_line"(project_id,"source_line");
COMMENT ON COLUMN "filed_line"."source_line" IS '来源行';
COMMENT ON COLUMN "filed_line"."seq" IS '实交序号';
COMMENT ON COLUMN "filed_line"."label" IS '实交名称';
COMMENT ON COLUMN "filed_line"."amount" IS '实交金额';
ALTER TABLE "decision" ADD FOREIGN KEY(project_id,"submission") REFERENCES "filing"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "decision"(project_id,"submission");
COMMENT ON COLUMN "decision"."submission" IS '批次';
ALTER TABLE "decision" ADD FOREIGN KEY(project_id,"detail") REFERENCES "filed_line"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "decision"(project_id,"detail");
COMMENT ON COLUMN "decision"."detail" IS '实交行';
COMMENT ON COLUMN "decision"."kind" IS '决定类型';
ALTER TABLE "decision" ADD FOREIGN KEY(project_id,"issuer") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "decision"(project_id,"issuer");
COMMENT ON COLUMN "decision"."issuer" IS '出具方';
COMMENT ON COLUMN "decision"."day" IS '日期';
COMMENT ON COLUMN "decision"."scope" IS '口径';
COMMENT ON COLUMN "decision"."amount" IS '认定额';
COMMENT ON COLUMN "decision"."reason" IS '理由';
ALTER TABLE "decision" ADD FOREIGN KEY(project_id,"prior") REFERENCES "decision"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "decision"(project_id,"prior");
COMMENT ON COLUMN "decision"."prior" IS '前版';
COMMENT ON COLUMN "event"."kind" IS '类别';
COMMENT ON COLUMN "event"."title" IS '事项';
COMMENT ON COLUMN "event"."source" IS '来源';
COMMENT ON COLUMN "event"."day" IS '发生日';
COMMENT ON COLUMN "event"."reported" IS '沟通日';
COMMENT ON COLUMN "event"."received" IS '收到日';
COMMENT ON COLUMN "event"."scheduled" IS '安排日';
COMMENT ON COLUMN "event"."node" IS '节点';
COMMENT ON COLUMN "event"."step" IS '步骤';
COMMENT ON COLUMN "event"."note" IS '说明';
ALTER TABLE "event" ADD FOREIGN KEY(project_id,"owner") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "event"(project_id,"owner");
COMMENT ON COLUMN "event"."owner" IS '经办';
ALTER TABLE "task" ADD FOREIGN KEY(project_id,"origin") REFERENCES "event"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "task"(project_id,"origin");
COMMENT ON COLUMN "task"."origin" IS '来源事件';
COMMENT ON COLUMN "task"."step" IS '办理步骤';
COMMENT ON COLUMN "task"."title" IS '事项';
ALTER TABLE "task" ADD FOREIGN KEY(project_id,"owner") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "task"(project_id,"owner");
COMMENT ON COLUMN "task"."owner" IS '负责人';
ALTER TABLE "task" ADD FOREIGN KEY(project_id,"reviewer") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "task"(project_id,"reviewer");
COMMENT ON COLUMN "task"."reviewer" IS '复核人';
COMMENT ON COLUMN "task"."due" IS '到期日';
ALTER TABLE "task" ADD FOREIGN KEY(project_id,"due_basis") REFERENCES "anchor"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "task"(project_id,"due_basis");
COMMENT ON COLUMN "task"."due_basis" IS '期限依据';
COMMENT ON COLUMN "task"."status" IS '状态';
COMMENT ON COLUMN "task"."outcome" IS '结果';
COMMENT ON COLUMN "task"."minutes" IS '工时分钟';
ALTER TABLE "agenda" ADD FOREIGN KEY(project_id,"meeting") REFERENCES "event"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "agenda"(project_id,"meeting");
COMMENT ON COLUMN "agenda"."meeting" IS '会议';
COMMENT ON COLUMN "agenda"."title" IS '题目';
COMMENT ON COLUMN "agenda"."instruction" IS '指令';
ALTER TABLE "agenda" ADD FOREIGN KEY(project_id,"power") REFERENCES "mandate"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "agenda"(project_id,"power");
COMMENT ON COLUMN "agenda"."power" IS '授权';
COMMENT ON COLUMN "agenda"."vote" IS '表决结果';
ALTER TABLE "agenda" ADD FOREIGN KEY(project_id,"followup") REFERENCES "task"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "agenda"(project_id,"followup");
COMMENT ON COLUMN "agenda"."followup" IS '行动';
COMMENT ON COLUMN "opinion"."title" IS '主题';
COMMENT ON COLUMN "opinion"."issue" IS '问题';
COMMENT ON COLUMN "opinion"."analysis" IS '分析';
COMMENT ON COLUMN "opinion"."conclusion" IS '结论';
COMMENT ON COLUMN "opinion"."edition" IS '版本';
ALTER TABLE "opinion" ADD FOREIGN KEY(project_id,"prior") REFERENCES "opinion"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "opinion"(project_id,"prior");
COMMENT ON COLUMN "opinion"."prior" IS '前版';
ALTER TABLE "opinion" ADD FOREIGN KEY(project_id,"author") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "opinion"(project_id,"author");
COMMENT ON COLUMN "opinion"."author" IS '作者';
COMMENT ON COLUMN "review"."digest" IS '送审版本摘要';
ALTER TABLE "review" ADD FOREIGN KEY(project_id,"sender") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "review"(project_id,"sender");
COMMENT ON COLUMN "review"."sender" IS '送审人';
ALTER TABLE "review" ADD FOREIGN KEY(project_id,"reviewer") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "review"(project_id,"reviewer");
COMMENT ON COLUMN "review"."reviewer" IS '复核人';
COMMENT ON COLUMN "review"."status" IS '决定';
COMMENT ON COLUMN "review"."note" IS '意见';
COMMENT ON COLUMN "review"."decided" IS '决定时间';
COMMENT ON COLUMN "payment"."occurred" IS '交易时间';
ALTER TABLE "payment" ADD FOREIGN KEY(project_id,"payer") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "payment"(project_id,"payer");
COMMENT ON COLUMN "payment"."payer" IS '付款方';
ALTER TABLE "payment" ADD FOREIGN KEY(project_id,"payee") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "payment"(project_id,"payee");
COMMENT ON COLUMN "payment"."payee" IS '收款方';
COMMENT ON COLUMN "payment"."from_hash" IS '付方账号摘要';
COMMENT ON COLUMN "payment"."to_hash" IS '收方账号摘要';
COMMENT ON COLUMN "payment"."serial" IS '流水号摘要';
COMMENT ON COLUMN "payment"."memo" IS '用途原文';
COMMENT ON COLUMN "payment"."currency" IS '币种';
COMMENT ON COLUMN "payment"."amount" IS '金额';
COMMENT ON COLUMN "payment"."stage" IS '凭证阶段';
COMMENT ON COLUMN "payment"."dedup" IS '查重状态';
ALTER TABLE "match_record" ADD FOREIGN KEY(project_id,"tx") REFERENCES "payment"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "match_record"(project_id,"tx");
COMMENT ON COLUMN "match_record"."tx" IS '交易';
ALTER TABLE "match_record" ADD FOREIGN KEY(project_id,"lot_id") REFERENCES "lot"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "match_record"(project_id,"lot_id");
COMMENT ON COLUMN "match_record"."lot_id" IS '批次';
COMMENT ON COLUMN "match_record"."kind" IS '匹配性质';
COMMENT ON COLUMN "match_record"."portion" IS '分配额';
COMMENT ON COLUMN "match_record"."status" IS '状态';
COMMENT ON COLUMN "match_record"."reason" IS '理由';
ALTER TABLE "disclosure" ADD FOREIGN KEY(project_id,"plan") REFERENCES "product"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "disclosure"(project_id,"plan");
COMMENT ON COLUMN "disclosure"."plan" IS '计划';
ALTER TABLE "disclosure" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "disclosure"(project_id,"file");
COMMENT ON COLUMN "disclosure"."file" IS '文件';
COMMENT ON COLUMN "disclosure"."start" IS '期初';
COMMENT ON COLUMN "disclosure"."end" IS '期末';
COMMENT ON COLUMN "disclosure"."as_of" IS '文内时点';
COMMENT ON COLUMN "disclosure"."total" IS '合计';
COMMENT ON COLUMN "disclosure"."currency" IS '币种';
COMMENT ON COLUMN "disclosure"."status" IS '时点状态';
ALTER TABLE "holding" ADD FOREIGN KEY(project_id,"report") REFERENCES "disclosure"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "holding"(project_id,"report");
COMMENT ON COLUMN "holding"."report" IS '报告';
COMMENT ON COLUMN "holding"."category" IS '资产类别';
COMMENT ON COLUMN "holding"."amount" IS '金额';
COMMENT ON COLUMN "holding"."ratio" IS '比例';
ALTER TABLE "holding" ADD FOREIGN KEY(project_id,"target") REFERENCES "asset"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "holding"(project_id,"target");
COMMENT ON COLUMN "holding"."target" IS '标的';
COMMENT ON COLUMN "asset"."name" IS '名称';
COMMENT ON COLUMN "asset"."kind" IS '类型';
COMMENT ON COLUMN "asset"."code" IS '唯一标记';
COMMENT ON COLUMN "asset"."region" IS '所在地';
COMMENT ON COLUMN "asset"."status" IS '状态';
ALTER TABLE "right_record" ADD FOREIGN KEY(project_id,"target") REFERENCES "asset"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "right_record"(project_id,"target");
COMMENT ON COLUMN "right_record"."target" IS '标的';
ALTER TABLE "right_record" ADD FOREIGN KEY(project_id,"owner") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "right_record"(project_id,"owner");
COMMENT ON COLUMN "right_record"."owner" IS '权利人';
ALTER TABLE "right_record" ADD FOREIGN KEY(project_id,"plan") REFERENCES "product"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "right_record"(project_id,"plan");
COMMENT ON COLUMN "right_record"."plan" IS '关联计划';
COMMENT ON COLUMN "right_record"."kind" IS '归属类别';
COMMENT ON COLUMN "right_record"."right_type" IS '权利类型';
COMMENT ON COLUMN "right_record"."ratio" IS '份额';
COMMENT ON COLUMN "right_record"."burden" IS '权利负担';
COMMENT ON COLUMN "right_record"."start" IS '生效日';
COMMENT ON COLUMN "right_record"."end" IS '截止日';
COMMENT ON COLUMN "right_record"."status" IS '核验状态';
ALTER TABLE "allocation" ADD FOREIGN KEY(project_id,"lot_id") REFERENCES "lot"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "allocation"(project_id,"lot_id");
COMMENT ON COLUMN "allocation"."lot_id" IS '取得批次';
ALTER TABLE "allocation" ADD FOREIGN KEY(project_id,"upstream") REFERENCES "payment"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "allocation"(project_id,"upstream");
COMMENT ON COLUMN "allocation"."upstream" IS '上游交易';
ALTER TABLE "allocation" ADD FOREIGN KEY(project_id,"downstream") REFERENCES "payment"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "allocation"(project_id,"downstream");
COMMENT ON COLUMN "allocation"."downstream" IS '下游交易';
ALTER TABLE "allocation" ADD FOREIGN KEY(project_id,"target") REFERENCES "asset"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "allocation"(project_id,"target");
COMMENT ON COLUMN "allocation"."target" IS '标的';
COMMENT ON COLUMN "allocation"."portion" IS '归因金额';
COMMENT ON COLUMN "allocation"."method" IS '方法';
COMMENT ON COLUMN "allocation"."status" IS '状态';
ALTER TABLE "pricing" ADD FOREIGN KEY(project_id,"target") REFERENCES "asset"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "pricing"(project_id,"target");
COMMENT ON COLUMN "pricing"."target" IS '标的';
COMMENT ON COLUMN "pricing"."kind" IS '事项';
COMMENT ON COLUMN "pricing"."round_no" IS '轮次';
COMMENT ON COLUMN "pricing"."day" IS '基准日';
COMMENT ON COLUMN "pricing"."currency" IS '币种';
COMMENT ON COLUMN "pricing"."amount" IS '金额';
COMMENT ON COLUMN "pricing"."conditions" IS '可比条件';
ALTER TABLE "pricing" ADD FOREIGN KEY(project_id,"receipt") REFERENCES "payment"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "pricing"(project_id,"receipt");
COMMENT ON COLUMN "pricing"."receipt" IS '收款';
COMMENT ON COLUMN "pricing"."status" IS '状态';
ALTER TABLE "search_run" ADD FOREIGN KEY(project_id,"plan") REFERENCES "product"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "search_run"(project_id,"plan");
COMMENT ON COLUMN "search_run"."plan" IS '计划';
COMMENT ON COLUMN "search_run"."provider" IS '渠道';
COMMENT ON COLUMN "search_run"."grant_ref" IS '授权引用';
COMMENT ON COLUMN "search_run"."terms" IS '查询词';
COMMENT ON COLUMN "search_run"."at" IS '查询时间';
COMMENT ON COLUMN "search_run"."total" IS '返回总数';
COMMENT ON COLUMN "search_run"."fetched" IS '获取数';
COMMENT ON COLUMN "search_run"."pages" IS '已取页码';
COMMENT ON COLUMN "search_run"."status" IS '状态';
COMMENT ON COLUMN "search_run"."failure" IS '错误';
ALTER TABLE "finding" ADD FOREIGN KEY(project_id,"run") REFERENCES "search_run"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "finding"(project_id,"run");
COMMENT ON COLUMN "finding"."run" IS '调查';
COMMENT ON COLUMN "finding"."external_key" IS '外部编号';
COMMENT ON COLUMN "finding"."edition" IS '版本';
COMMENT ON COLUMN "finding"."role" IS '主体角色';
COMMENT ON COLUMN "finding"."summary" IS '发现内容';
COMMENT ON COLUMN "finding"."priority" IS '优先级';
COMMENT ON COLUMN "finding"."status" IS '复核状态';
COMMENT ON COLUMN "finding"."reason" IS '关联理由';
ALTER TABLE "distribution" ADD FOREIGN KEY(project_id,"claim_id") REFERENCES "claim"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "distribution"(project_id,"claim_id");
COMMENT ON COLUMN "distribution"."claim_id" IS '请求';
ALTER TABLE "distribution" ADD FOREIGN KEY(project_id,"basis") REFERENCES "decision"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "distribution"(project_id,"basis");
COMMENT ON COLUMN "distribution"."basis" IS '依据决定';
COMMENT ON COLUMN "distribution"."batch" IS '批次';
COMMENT ON COLUMN "distribution"."day" IS '分配日';
COMMENT ON COLUMN "distribution"."expected" IS '应分金额';
COMMENT ON COLUMN "distribution"."currency" IS '币种';
COMMENT ON COLUMN "distribution"."status" IS '状态';
ALTER TABLE "receipt" ADD FOREIGN KEY(project_id,"plan") REFERENCES "distribution"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "receipt"(project_id,"plan");
COMMENT ON COLUMN "receipt"."plan" IS '分配';
ALTER TABLE "receipt" ADD FOREIGN KEY(project_id,"tx") REFERENCES "payment"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "receipt"(project_id,"tx");
COMMENT ON COLUMN "receipt"."tx" IS '交易';
COMMENT ON COLUMN "receipt"."portion" IS '本次核销';
COMMENT ON COLUMN "receipt"."status" IS '状态';
COMMENT ON COLUMN "release"."kind" IS '类型';
COMMENT ON COLUMN "release"."title" IS '标题';
COMMENT ON COLUMN "release"."cutoff" IS '截止日';
COMMENT ON COLUMN "release"."summary" IS '摘要';
COMMENT ON COLUMN "release"."next_step" IS '待办';
ALTER TABLE "release" ADD FOREIGN KEY(project_id,"prior") REFERENCES "release"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "release"(project_id,"prior");
COMMENT ON COLUMN "release"."prior" IS '前版';
COMMENT ON COLUMN "release"."digest" IS '定稿指纹';
ALTER TABLE "release" ADD FOREIGN KEY(project_id,"approval") REFERENCES "review"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "release"(project_id,"approval");
COMMENT ON COLUMN "release"."approval" IS '复核';
COMMENT ON COLUMN "release"."status" IS '状态';
ALTER TABLE "delivery" ADD FOREIGN KEY(project_id,"report") REFERENCES "release"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "delivery"(project_id,"report");
COMMENT ON COLUMN "delivery"."report" IS '成果';
ALTER TABLE "delivery" ADD FOREIGN KEY(project_id,"recipient") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "delivery"(project_id,"recipient");
COMMENT ON COLUMN "delivery"."recipient" IS '接收人';
ALTER TABLE "delivery" ADD FOREIGN KEY(project_id,"power") REFERENCES "mandate"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "delivery"(project_id,"power");
COMMENT ON COLUMN "delivery"."power" IS '授权';
COMMENT ON COLUMN "delivery"."channel" IS '渠道';
COMMENT ON COLUMN "delivery"."sent" IS '发送时间';
COMMENT ON COLUMN "delivery"."received" IS '签收时间';
COMMENT ON COLUMN "delivery"."revoked" IS '撤回时间';
COMMENT ON COLUMN "delivery"."status" IS '状态';
ALTER TABLE "handover" ADD FOREIGN KEY(project_id,"sender") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "handover"(project_id,"sender");
COMMENT ON COLUMN "handover"."sender" IS '交出人';
ALTER TABLE "handover" ADD FOREIGN KEY(project_id,"recipient") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "handover"(project_id,"recipient");
COMMENT ON COLUMN "handover"."recipient" IS '接手人';
COMMENT ON COLUMN "handover"."digest" IS '清单摘要';
COMMENT ON COLUMN "handover"."pending" IS '未结数';
COMMENT ON COLUMN "handover"."day" IS '移交日';
COMMENT ON COLUMN "handover"."accepted" IS '接收时间';
COMMENT ON COLUMN "handover"."status" IS '状态';
ALTER TABLE "audit" ADD FOREIGN KEY(project_id,"actor") REFERENCES "party"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "audit"(project_id,"actor");
COMMENT ON COLUMN "audit"."actor" IS '操作者';
COMMENT ON COLUMN "audit"."action" IS '操作';
COMMENT ON COLUMN "audit"."request_key" IS '请求编号';
COMMENT ON COLUMN "audit"."at" IS '发生时间';
COMMENT ON COLUMN "audit"."before_hash" IS '前摘要';
COMMENT ON COLUMN "audit"."after_hash" IS '后摘要';
COMMENT ON COLUMN "audit"."reason" IS '原因';
ALTER TABLE "relation" ADD FOREIGN KEY(project_id,"src") REFERENCES "object"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "relation"(project_id,"src");
COMMENT ON COLUMN "relation"."src" IS '起点';
ALTER TABLE "relation" ADD FOREIGN KEY(project_id,"dst") REFERENCES "object"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "relation"(project_id,"dst");
COMMENT ON COLUMN "relation"."dst" IS '终点';
COMMENT ON COLUMN "relation"."kind" IS '用途';
COMMENT ON COLUMN "relation"."target_rev" IS '关联时版本';
COMMENT ON COLUMN "relation"."note" IS '理由';
COMMENT ON COLUMN "relation"."status" IS '状态';
ALTER TABLE "release_item" ADD FOREIGN KEY(project_id,"report") REFERENCES "release"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "release_item"(project_id,"report");
COMMENT ON COLUMN "release_item"."report" IS '成果';
COMMENT ON COLUMN "release_item"."seq" IS '序号';
COMMENT ON COLUMN "release_item"."text" IS '获准文本';
ALTER TABLE "release_item" ADD FOREIGN KEY(project_id,"file") REFERENCES "version"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "release_item"(project_id,"file");
COMMENT ON COLUMN "release_item"."file" IS '脱敏附件';
ALTER TABLE "release_item" ADD FOREIGN KEY(project_id,"source") REFERENCES "object"(project_id,id) DEFERRABLE INITIALLY IMMEDIATE;
CREATE INDEX ON "release_item"(project_id,"source");
COMMENT ON COLUMN "release_item"."source" IS '来源';
COMMENT ON COLUMN "release_item"."revision" IS '来源版本';
ALTER TABLE object ADD FOREIGN KEY(project_id) REFERENCES project(id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE vault.access_map ADD FOREIGN KEY(project_id) REFERENCES project(id);
CREATE INDEX ON version(project_id,sha256);
CREATE INDEX ON task(project_id,status,due);
CREATE INDEX ON payment(project_id,occurred,amount);
CREATE UNIQUE INDEX bank_serial ON payment(project_id,from_hash,serial) WHERE serial IS NOT NULL AND from_hash IS NOT NULL;
CREATE INDEX ON event(project_id,day);
CREATE INDEX ON object(project_id,kind) WHERE archived_at IS NULL;
CREATE INDEX ON vault.history(project_id,object_id,seq);
GRANT USAGE ON SCHEMA zr TO zr_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA zr TO zr_reader;
GRANT INSERT ON object,task,event,exception TO zr_operator;
GRANT UPDATE(title,status,outcome,minutes) ON task TO zr_operator;
GRANT UPDATE(rev) ON object TO zr_operator;
ALTER TABLE "object" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "object" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "object" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "object" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "party" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "party" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "party" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "party" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "project" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "project" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "project" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "project" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "member" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "member" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "member" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "member" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "mandate" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "mandate" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "mandate" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "mandate" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "document" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "document" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "document" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "document" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "version" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "version" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "version" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "version" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "location" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "location" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "location" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "location" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "anchor" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "anchor" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "anchor" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "anchor" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "citation" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "citation" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "citation" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "citation" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "product" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "product" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "product" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "product" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "tranche" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "tranche" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "tranche" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "tranche" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "contract" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "contract" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "contract" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "contract" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "clause" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "clause" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "clause" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "clause" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "lot" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "lot" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "lot" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "lot" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "position" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "position" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "position" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "position" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "claim" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "claim" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "claim" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "claim" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "sheet" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "sheet" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "sheet" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "sheet" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "line" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "line" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "line" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "line" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "mapping" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "mapping" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "mapping" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "mapping" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "calculation" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "calculation" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "calculation" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "calculation" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "exception" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "exception" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "exception" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "exception" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "filing" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "filing" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "filing" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "filing" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "attachment" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "attachment" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "attachment" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "attachment" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "filed_line" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "filed_line" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "filed_line" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "filed_line" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "decision" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "decision" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "decision" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "decision" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "event" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "event" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "event" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "event" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "task" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "task" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "task" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "task" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "agenda" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "agenda" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "agenda" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "agenda" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "opinion" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "opinion" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "opinion" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "opinion" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "review" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "review" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "review" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "review" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "payment" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "payment" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "payment" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "payment" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "match_record" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "match_record" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "match_record" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "match_record" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "disclosure" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "disclosure" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "disclosure" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "disclosure" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "holding" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "holding" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "holding" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "holding" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "asset" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "asset" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "asset" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "asset" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "right_record" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "right_record" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "right_record" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "right_record" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "allocation" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "allocation" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "allocation" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "allocation" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "pricing" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "pricing" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "pricing" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "pricing" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "search_run" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "search_run" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "search_run" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "search_run" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "finding" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "finding" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "finding" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "finding" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "distribution" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "distribution" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "distribution" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "distribution" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "receipt" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "receipt" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "receipt" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "receipt" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "release" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "release" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "release" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "release" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "delivery" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "delivery" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "delivery" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "delivery" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "handover" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "handover" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "handover" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "handover" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "audit" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "audit" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "audit" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "audit" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "relation" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "relation" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "relation" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "relation" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
ALTER TABLE "release_item" ENABLE ROW LEVEL SECURITY;
CREATE POLICY by_project ON "release_item" USING (zr.allowed(project_id)) WITH CHECK(zr.allowed(project_id));
CREATE TRIGGER history AFTER INSERT OR UPDATE ON "release_item" FOR EACH ROW EXECUTE FUNCTION zr.record_change();
CREATE TRIGGER protect BEFORE UPDATE ON "release_item" FOR EACH ROW EXECUTE FUNCTION zr.guard_change();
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

RESET ROLE;