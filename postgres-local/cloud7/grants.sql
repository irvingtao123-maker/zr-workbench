grant usage on schema zr,desk to zr_builder;
grant select on zr.version,zr.document,zr.location,zr.project,zr.line,zr.task,zr.object,zr.sheet,zr.calculation,desk.delivery,desk.removal,desk.extraction,desk.case_step,desk.case_action,desk.task_plan,desk.task_node,desk.project_progress to zr_builder;
grant select(login,enabled,level,project_id) on desk.account to zr_builder;
grant insert on zr.object,zr.task,desk.case_action,desk.project_progress,desk.task_plan,desk.task_node to zr_builder;
insert into desk.account(login,secret,level,project_id,enabled) select 'system_auto','!','reader',id,false from zr.project on conflict do nothing;
do $$
declare t text;
begin
foreach t in array array['zr.version','zr.document','zr.location','zr.project','zr.line','zr.task','zr.object','zr.sheet','zr.calculation','desk.delivery','desk.removal','desk.extraction','desk.case_step','desk.case_action','desk.task_plan','desk.task_node','desk.project_progress','desk.account'] loop
 if (select relrowsecurity from pg_class where oid=t::regclass) then
 execute format('create policy builder_read on %s for select to zr_builder using (true)',t);
 end if;
end loop;
foreach t in array array['zr.object','zr.task','desk.case_action','desk.project_progress','desk.task_plan','desk.task_node'] loop
 execute format('create policy builder_append on %s for insert to zr_builder with check (true)',t);
end loop;
end$$;
create policy builder_origin on desk.origin_record to zr_builder using (true);
create policy builder_minutes on desk.minutes_ai to zr_builder using (true);
grant select,insert,update on desk.origin_record,desk.minute_jobs,desk.minutes_ai,desk.project_catalog,desk.project_pool to zr_builder;
grant select on desk.refresh_tick to zr_builder;
