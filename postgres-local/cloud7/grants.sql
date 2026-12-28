grant usage on schema zr,desk to zr_builder;
grant execute on function zr.allowed(uuid) to zr_builder;
-- The amount guard must include existing receipt allocations on confirmation.
grant select(tx,id,portion,status) on zr.receipt to zr_builder;
drop policy if exists builder_receipt_totals on zr.receipt;
create policy builder_receipt_totals on zr.receipt for select to zr_builder using (status in ('confirmed','已确认'));
grant select on zr.version,zr.document,zr.location,zr.project,zr.task,zr.calculation,
    desk.delivery,desk.removal,desk.extraction,desk.case_step,desk.case_action,desk.task_plan,
    desk.task_node,desk.project_progress,desk.progress_basis,desk.origin_review,desk.refresh_tick,desk.refresh_event to zr_builder;
grant select(login,enabled,level,project_id) on desk.account to zr_builder;
grant insert on zr.task,desk.case_action,desk.project_progress,desk.progress_basis,desk.task_plan,desk.task_node to zr_builder;
grant select,insert,update on desk.origin_record,desk.minute_jobs,desk.minutes_ai,desk.project_catalog,desk.project_pool to zr_builder;
grant select,insert,update,delete on desk.register_hold,desk.origin_claim_draft to zr_builder;
grant select,insert,update on zr.object,zr.party,zr.product,zr.tranche,zr.contract,zr.lot,zr.position,zr.payment,
    zr.match_record,zr.claim,zr.sheet,zr.line,zr.calculation,zr.mapping,zr.anchor,zr.citation,zr.relation to zr_builder;
insert into desk.account(login,secret,level,project_id,enabled)
    select 'system_auto','!','reader',id,false from zr.project on conflict do nothing;
do $$
declare t text;
begin
foreach t in array array['zr.version','zr.document','zr.location','zr.project','zr.line','zr.task','zr.object',
    'zr.sheet','zr.calculation','desk.delivery','desk.removal','desk.extraction','desk.case_step','desk.case_action',
    'desk.task_plan','desk.task_node','desk.project_progress','desk.progress_basis','desk.account','desk.origin_review'] loop
 if (select relrowsecurity from pg_class where oid=t::regclass) then
   execute format('drop policy if exists builder_read on %s',t);
   execute format('create policy builder_read on %s for select to zr_builder using (true)',t);
 end if;
end loop;
foreach t in array array['zr.object','zr.task','desk.case_action','desk.project_progress','desk.progress_basis','desk.task_plan','desk.task_node'] loop
 execute format('drop policy if exists builder_append on %s',t);
 execute format('create policy builder_append on %s for insert to zr_builder with check (true)',t);
end loop;
foreach t in array array['desk.origin_record','desk.minutes_ai','desk.minute_jobs','desk.register_hold','desk.origin_claim_draft'] loop
 execute format('drop policy if exists builder_projection on %s',t);
 execute format('create policy builder_projection on %s to zr_builder using (true) with check (true)',t);
end loop;
-- An update of an existing contract or other source is restricted to this worker's projections.
foreach t in array array['party','product','tranche','contract','lot','position','payment','match_record','claim',
                         'sheet','line','calculation','mapping','anchor','citation','relation'] loop
 execute format('drop policy if exists builder_source on zr.%I',t);
 execute format('create policy builder_source on zr.%I for select to zr_builder using(true)',t);
 execute format('drop policy if exists builder_origin_insert on zr.%I',t);
 execute format('create policy builder_origin_insert on zr.%I for insert to zr_builder with check
   (exists(select from zr.object ob where ob.id=%I.id and (ob.source_key like ''origin:%%'' or ob.source_key like ''p7:%%'')))',t,t);
 execute format('drop policy if exists builder_origin_update on zr.%I',t);
 execute format('create policy builder_origin_update on zr.%I for update to zr_builder using
   (exists(select from zr.object ob where ob.id=%I.id and ob.source_key like ''origin:%%''))',t,t);
end loop;
end$$;
drop policy if exists builder_object_update on zr.object;
create policy builder_object_update on zr.object for update to zr_builder using(source_key like 'origin:%');

-- The child template is cloned from this schema. Keep the scope check inside
-- both policies so they are inert in the parent and in parity databases.
-- guard_change() updates only the revision, before the new title is stored.
drop policy if exists builder_child_title on zr.task;
create policy builder_child_title on zr.task for update to zr_builder
 using (current_database() ~ '^zr_project_[a-f0-9]{12}$'
    and step='filing-reconcile' and status='待办理'
    and exists(select from zr.object ob where (ob.project_id,ob.id)=(task.project_id,task.id)
               and ob.kind='task' and ob.source_key like 'p7:%' and ob.rev=1 and ob.archived_at is null))
 with check (current_database() ~ '^zr_project_[a-f0-9]{12}$'
    and step='filing-reconcile' and status='待办理');
drop policy if exists builder_child_task_rev on zr.object;
create policy builder_child_task_rev on zr.object for update to zr_builder
 using (current_database() ~ '^zr_project_[a-f0-9]{12}$' and pg_trigger_depth()=1
    and kind='task' and source_key like 'p7:%' and rev=1 and archived_at is null
    and exists(select from zr.task t where (t.project_id,t.id)=(object.project_id,object.id)
               and t.step='filing-reconcile' and t.status='待办理'))
 with check (current_database() ~ '^zr_project_[a-f0-9]{12}$' and pg_trigger_depth()=1
    and kind='task' and source_key like 'p7:%' and rev=2 and archived_at is null);
do $$begin
 if current_database() ~ '^zr_project_[a-f0-9]{12}$'
    and (select count(*) from zr.project)=1
    and exists(select from zr.project where status='本地独立项目') then
   grant update(title) on zr.task to zr_builder;
   grant update(rev) on zr.object to zr_builder;
 end if;
end$$;

-- The archive is public, the project-derived runs and attachments remain database-local.
grant select on desk.research_archive to zr_builder;
grant select,update(status,result) on desk.research_run to zr_builder;
grant select,insert,update on desk.asset_path to zr_builder;
grant select,insert on desk.asset_link,desk.research_source to zr_builder;
