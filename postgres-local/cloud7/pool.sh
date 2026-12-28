source ops.sh
name=zr_project_$(openssl rand -hex 6)
[[ $name =~ ^zr_project_[a-f0-9]{12}$ ]]
docker exec -u postgres zr-phase6-pg createdb -U admin -T template0 "$name"
pg -q -c "revoke connect on database $name from public;grant connect on database $name to zr_web,zr_extract,zr_builder"
docker exec -u postgres zr-phase6-pg pg_dump -U admin -Fc --schema-only "$db" | docker exec -i -u postgres zr-phase6-pg pg_restore -U admin --exit-on-error -d "$name"
seed=$(pg -Atc 'select id from zr.project')
child(){ docker exec -i -u postgres zr-phase6-pg psql -X -v ON_ERROR_STOP=1 -U admin -d "$name" "$@"; }
pg -c 'copy desk.schema_release to stdout' | child -q -c 'copy desk.schema_release from stdin'
child -1 -q -v pid="$seed" -f - <<'SQL'
set constraints all deferred;
select gen_random_uuid() a,gen_random_uuid() b,gen_random_uuid() c \gset
insert into zr.object(id,project_id,kind) values(:'a',:'pid','party'),(:'b',:'pid','party'),(:'c',:'pid','party'),(:'pid',:'pid','project');
insert into zr.party(id,project_id,name,kind,status) values(:'a',:'pid','委托方待核','待核','待核'),(:'b',:'pid','相对方待核','待核','待核'),(:'c',:'pid','项目负责人','待核','待核');
insert into zr.project(id,project_id,name,client,debtor,lead,phase,stage,status) values(:'pid',:'pid','未启用项目',:'a',:'b',:'c','s1','preparation','本地独立项目');
insert into vault.access_map values('zr_extract',:'pid');
insert into desk.account(login,secret,project_id,level,enabled) values('handler','!',:'pid','operator',true),('reviewer','!',:'pid','lawyer',true),('admin','!',:'pid','admin',true),('system_auto','!',:'pid','reader',false);
insert into desk.refresh_tick values(0);
grant update(rev) on zr.object to zr_builder; create policy builder_rev on zr.object for update to zr_builder using(kind='project'); grant execute on function zr.allowed(uuid) to zr_builder;
-- Only a newly seeded isolated project may append declaration records.
do $$
declare t text;
begin
 if current_database() !~ '^zr_project_[a-f0-9]{12}$' or exists(select from zr.version) then raise exception 'not empty';end if;
 foreach t in array array['anchor','citation','relation','claim','sheet','exception','product','tranche','line','calculation'] loop
   execute format('grant select,insert on zr.%I to zr_builder',t);
   execute format('create policy builder_seed on zr.%I for insert to zr_builder with check(true)',t);
   if t not in ('line','sheet','calculation') then
     execute format('create policy builder_child_read on zr.%I for select to zr_builder using(true)',t);
   end if;
 end loop;
end$$;
-- The child inherits both guarded title/revision policies from grants.sql.
-- Refuse to activate a slot cloned from an outdated primary schema.
do $$begin
 if not exists(select from pg_policy where polrelid='zr.task'::regclass and polname='builder_child_title')
    or not exists(select from pg_policy where polrelid='zr.object'::regclass and polname='builder_child_task_rev') then
   raise exception 'missing child task policies';
 end if;
end$$;
grant update(title) on zr.task to zr_builder;
grant update(name) on zr.project to zr_builder;
create policy builder_title on zr.project for update to zr_builder using(true);
SQL
child -1 -q -f - <patch/blank.sql
docker exec -u postgres zr-phase6-pg sh -c 'cd "$PGDATA";sed -i "/^local all all reject/i local $1 zr_builder scram-sha-256\nlocal $1 zr_web,zr_extract peer map=zrdesk" pg_hba.conf' sh "$name"
pg -q -c "insert into desk.project_pool(id) values('$name');select pg_reload_conf()"
echo "$name"
