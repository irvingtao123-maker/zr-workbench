create role zr_research login nosuperuser nocreatedb nocreaterole noinherit connection limit 3;
grant connect on database zr_workbench to zr_research;
grant usage on schema desk to zr_research;
create table desk.asset_query(term text primary key,checked timestamptz,hits integer,status text);
create view desk.research_scope as select distinct regexp_replace(regexp_replace(p.name,'^中融[-－]',''),'集合资金信托计划$','') product
from zr.line l join zr.tranche t on t.id=l.series and t.project_id=l.project_id
join zr.product p on p.id=t.plan and p.project_id=t.project_id where (select count(*) from zr.project)=1;
grant select on desk.research_scope,desk.research_archive to zr_research;
grant select,insert,update on desk.asset_query,desk.asset_fetch,desk.asset_path,desk.research_run to zr_research;
grant select,insert on desk.asset_link,desk.research_source to zr_research;
grant usage on sequence desk.research_run_id_seq to zr_research;
