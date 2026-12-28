-- This psql entry is for registered child databases only, never the project root.
-- The sealed child account is used for a short-lived shadow session. It does
-- not create a user on the main login service or grant a lawyer project access.
select set_config('desk.upgrade_root', :'root_project', true) as checked_root \gset
do $reviewer$
declare
  root_id uuid := current_setting('desk.upgrade_root')::uuid;
begin
  if current_database() !~ '^zr_project_[a-f0-9]{12}$'
     or (select count(*) from zr.project) <> 1
     or not exists(select from zr.project where id=root_id and project_id=root_id
                   and status='本地独立项目') then
    raise exception 'unexpected child project';
  end if;
  insert into desk.account(login,secret,project_id,level,enabled)
    values('reviewer','!',root_id,'lawyer',true)
    on conflict(login) do nothing;
  perform from desk.account where login='reviewer' and project_id=root_id
    and level='lawyer' and enabled is true for share;
  if not found then
    raise exception 'incompatible child reviewer; verify project, role and enabled state';
  end if;
end
$reviewer$;
