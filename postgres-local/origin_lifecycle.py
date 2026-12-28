"""Recycle unreviewed, reversible projections without touching the signed lifecycle migration."""
import uuid

def prepare_sources(c):
    """One source calculation for readers, job intake and the release check.

    Receipts and ZIP membership are append-only. A new parent edition retires
    its own edges, never a second delivery, another ZIP, or an archived copy.
    Source paths and the actor roster stay private to the definer.
    """
    team="""or (current_database()='zr_workbench' and a.level='lawyer' and hub.is_cloud(a.login)
             and exists(select from hub.principal p where (p.project_id,p.login)=(a.project_id,a.login)))""" if c.info.dbname=='zr_workbench' and c.execute("select to_regprocedure('hub.is_cloud(text)')").fetchone()[0] else ""
    c.execute("""create or replace function desk.intake_edges()
    returns table(project_id uuid,file uuid,actor text,channel text,created timestamptz)
    language sql stable security definer set search_path=pg_catalog as $$
      with live as materialized (
        select d.project_id,d.file,d.actor,d.created from desk.delivery d
         where not exists(select from desk.removal z where (z.project_id,z.path)=(d.project_id,d.path)
           and z.desired<>'恢复')
      )
      select d.project_id,d.file,d.actor,'direct',d.created from live d
      union all
      select m.project_id,m.file,d.actor,'packet',d.created from desk.member m
        join live d on (d.project_id,d.file)=(m.project_id,m.parent)
        where not exists(select from zr.version n where n.prior=m.parent)
      union all
      select a.project_id,a.file,a.actor,'cloud',a.created from desk.cloud_archive a
    $$;
    revoke all on function desk.intake_edges() from public;
    create or replace function desk.inactive_sources() returns setof uuid
    language sql stable security definer set search_path=pg_catalog as $$
      select v.id from zr.version v
       join (select file from desk.member union select file from desk.removal where desired<>'恢复') candidates
         on candidates.file=v.id
       where v.legacy_id is null
         and (session_user=current_user or session_user='zr_builder' or zr.allowed(v.project_id))
         and not exists(select from desk.intake_edges() e where e.file=v.id)
    $$;
    revoke all on function desk.inactive_sources() from public;
    grant execute on function desk.inactive_sources() to zr_web,zr_extract;
    create or replace function desk.eligible_minutes()
    returns table(project_id uuid,file uuid,actor text,channel text)
    language sql stable security definer set search_path=pg_catalog as $$
      select distinct on (e.file) e.project_id,e.file,e.actor,e.channel
      from desk.intake_edges() e
      join zr.version v on (v.id,v.project_id)=(e.file,e.project_id)
      join desk.account a on (a.login,a.project_id)=(e.actor,e.project_id)
       where v.legacy_id is null and a.enabled and (a.level in ('operator','admin')
"""+team+""")
         and not exists(select from zr.version n where n.prior=e.file)
       order by e.file,(e.channel='direct') desc,e.created,e.actor,e.channel
    $$;
    revoke all on function desk.eligible_minutes() from public;
    create or replace function desk.minute_sources()
    returns table(project_id uuid,file uuid,actor text,channel text)
    language sql stable security definer set search_path=pg_catalog as $$
      select e.project_id,e.file,case when session_user<>'zr_web' then e.actor end,e.channel
      from desk.eligible_minutes() e
       where session_user=current_user or session_user='zr_builder'
          or (zr.allowed(e.project_id) and (select level from desk.identity()) in ('operator','admin','lawyer'))
    $$;
    revoke all on function desk.minute_sources() from public;
    grant execute on function desk.minute_sources() to zr_web;
    do $grants$ begin
       if exists(select from pg_roles where rolname='zr_builder') then
          grant execute on function desk.inactive_sources(),desk.minute_sources() to zr_builder;
       end if;
    end $grants$""")

def prepare_visibility(c):
    # Complement the sealed recycle policies. Keep history available to the
    # builder for audit, and never expose orphaned member text or amounts.
    for table,key in (('zr.version','id'),('desk.amount_candidate','file'),
                      ('desk.extraction','file'),('desk.content','file')):
        c.execute(f"""drop policy if exists current_packet on {table};
            create policy current_packet on {table} as restrictive for select to zr_web,zr_extract
              using ({key} not in (select desk.inactive_sources()))""")
    # The overview reads the draft table directly. A commit of an upload or
    # removal must withdraw the obsolete row even before the next projection.
    # The dependency is one-way: version visibility only depends on sources.
    for table,key in (('desk.origin_record','file'),('desk.origin_claim_draft','evidence')):
        c.execute(f"""drop policy if exists current_evidence on {table};
            create policy current_evidence on {table} as restrictive for select to zr_web
              using ({key} in (select v.id from zr.version v
                        where not exists(select from zr.version n where n.prior=v.id)))""")

def references(row):
    """Freeze the source versions present at submission, including duplicated or disputed inputs."""
    files={row.get(k) for k in ('file','proof','rateFile','principalFile','accepted','payment','conflict','assignedFile')}
    if row.get('feeAward'):files.add(row['feeAward']['file'])
    for k in ('proofChoices','alternatives','copies'):
        files.update(row.get(k) or ())
    for k in ('conflictSources','paymentCandidates','ownerSources','priceSources','applicationSources','feeSources','rateHints','unconfirmedDebits'):
        files.update(x.get('file') for x in row.get(k) or ())
    for entry in row.get('feeSources') or ():
        files.update([entry['bridgeFile'],entry['ticketFile']])
    return sorted({str(uuid.UUID(str(f))) for f in files if f})

def prepare(c):
    prepare_visibility(c)
    # Reuse the installed, project-specific version and actor checks. Only relax the two
    # references created by the reversible projector. Unknown lifecycle revisions fail closed.
    c.execute("""do $setup$
    declare
      body text:=pg_get_functiondef('desk.bin_action(jsonb,text,uuid)'::regprocedure);
      anchors text:='EXISTS(SELECT FROM zr.anchor WHERE file=k)';
      plans text:='EXISTS(SELECT FROM desk.task_plan WHERE file=k)';
    begin
      if position('FUNCTION desk.bin_action(' in body)=0 or position(anchors in body)=0
         or position(plans in body)=0 or position('desk.identity()' in body)=0 or position('pg_advisory_xact_lock' in body)=0 then
         raise exception '未知的回收权限规则，无法安装自动建档兼容逻辑';
      end if;
      body:=replace(body,'FUNCTION desk.bin_action(','FUNCTION desk.origin_bin_action(');
      body:=replace(body,'IF u.level=''operator'' AND NOT EXISTS(SELECT FROM hub.signin',
         'IF current_database() !~ ''^zr_project_[a-f0-9]{12}$'' AND u.level=''operator'' AND NOT EXISTS(SELECT FROM hub.signin');
      body:=replace(body,anchors,$protected$
        exists(select from zr.version v where v.id=k and v.legacy_id is not null)
        or exists(select from zr.anchor a join zr.object o on o.id=a.id
            where a.file=k and (coalesce(o.source_key,'') not like 'origin:%'
               or exists(select from zr.citation c join zr.object b on b.id=c.id
                 left join zr.relation l on l.src=c.id left join zr.object p on p.id=l.id
                 where c.anchor_id=a.id and (coalesce(b.source_key,'') not like 'origin:%'
                    or (l.id is not null and coalesce(p.source_key,'') not like 'origin:%')))))
        or exists(select from desk.origin_review q where q.project_id=u.project_id
             and (q.fields->'versions' ? k::text
               or (not (q.fields ? 'versions') and exists(select from zr.anchor a where a.file=k))))
        or exists(select from desk.asset_binding b left join zr.lot l on l.id=b.lot
            left join zr.contract h on h.id=l.agreement where b.file=k or h.file=k)
        or exists(select from zr.anchor a join zr.citation c on c.anchor_id=a.id
            join zr.relation t on t.src=c.id join zr.relation x on x.dst=t.dst
            join zr.object o on o.id=x.id
            where a.file=k and coalesce(o.source_key,'') not like 'origin:%')
        or exists(select from desk.case_action a where a.file=k and
            (a.author<>'system_auto' or exists(select from desk.case_step s where s.subject=a.id)))
      $protected$);
      body:=replace(body,plans,$protected$
        exists(select from desk.task_plan t join zr.object o on o.id=t.task where t.file=k
          and not (t.actor='system_auto' and t.rev=1 and o.rev=1
             and coalesce(o.source_key,'')='case-owner:'||k::text))
      $protected$);
      execute body;
    end $setup$;
    revoke all on function desk.origin_bin_action(jsonb,text,uuid) from public;
    grant execute on function desk.origin_bin_action(jsonb,text,uuid) to zr_web""")
