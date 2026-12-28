"""Per-project lawyer grants. Primary session is always checked before a child connection."""
from http.client import HTTPException
import re
from urllib.parse import quote

from flask import g,abort,request
import cloud_oidc


def personal_root(root):
    """A service grant never grants the browser direct access to the drive."""
    if (not isinstance(root,str) or not re.fullmatch(r'[A-Za-z0-9_$:.~-]+(?:![A-Za-z0-9_$:.~-]+)?',root)
            or len(root)>512 or any(x in ('.','..') for x in root.split('!'))):
        return None
    drive,_,folder=root.partition('!')
    oc=cloud_oidc
    with oc.LOCK:
        oc.prune()
        session=oc.ACTIVE.get(g.digest)
        if not session or session[-1]!=oc.browser_id() or session[-1] not in oc.BROWSERS:
            return None
    # Use the caller's current grant, never the synchronizer's identity. Only
    # accept the configured drive. Never follow webUrl or remote pagination.
    try:
        listing=oc.cloud('/graph/v1.0/me/drives',access=session[2])
        item,=[d for d in listing['value'] if d.get('id')==drive and d.get('driveType')=='project']
        if ('deleted' in item or 'deleted' in item.get('root',{})
                or item.get('root',{}).get('id',drive)!=drive):
            return None
        if folder:
            path='/graph/v1.0/drives/'+quote(drive,safe='')+'/items/'+quote(root,safe='')
            info=oc.cloud(path,access=session[2])
            if info.get('id')!=root or 'deleted' in info or not isinstance(info.get('folder'),dict):
                return None
    except (KeyError,TypeError,ValueError,AttributeError,OSError,HTTPException):
        return None
    with oc.LOCK:
        oc.prune()
        if oc.ACTIVE.get(g.digest)==session and session[-1] in oc.BROWSERS:
            return root
    return None

def prepare(c):
    c.execute("""alter table desk.case_action
        add column if not exists principal_owner text,
        add column if not exists principal_author text,
        add column if not exists proof_payer text,
        add column if not exists proof_payee text,
        add column if not exists proof_exception text,
        add column if not exists supersedes uuid;
      -- Keep every old event. A reference has one initial record, and a
      -- closed record can have only one replacement, even on concurrent POST.
      create unique index if not exists case_first_reference
        on desk.case_action(project_id,kind,ref) where supersedes is null;
      create unique index if not exists case_one_successor
        on desk.case_action(project_id,supersedes) where supersedes is not null;
      do $migration$ begin
        if not exists(select from pg_constraint where conrelid='desk.case_action'::regclass
                        and conname='case_prior_event') then
          alter table desk.case_action add constraint case_prior_event
            foreign key(project_id,supersedes) references desk.case_action(project_id,id);
        end if;
      end $migration$;
      create or replace function desk.check_case_correction() returns trigger
        language plpgsql set search_path=pg_catalog as $$
        begin
          if new.supersedes is not null and
             (new.kind not in ('到账核销','处置回款','冲正') or not exists(
              select from desk.case_action a where (a.project_id,a.id)=(new.project_id,new.supersedes)
              and (a.kind,a.ref)=(new.kind,new.ref)
              and (select decision from desk.case_step s where (s.project_id,s.subject)=(a.project_id,a.id)
                   order by rev desc limit 1) in ('撤回','退回'))) then
             raise exception '无效的资金补证版本' using errcode='23514';
          end if;
          return new;
        end$$;
      create or replace trigger case_correction before insert on desk.case_action
        for each row when (new.supersedes is not null) execute function desk.check_case_correction();
      alter table desk.case_action drop constraint if exists case_action_project_id_kind_ref_key;
      alter table desk.case_step add column if not exists principal_login text;
      alter table desk.log add column if not exists principal_login text""")
    c.execute("""create or replace function desk.project_root() returns text language sql stable security definer
      set search_path=pg_catalog as $$
      select b.scope->>2 from desk.identity() i join hub.binding b using(project_id)
      join hub.principal p using(project_id,login)
      where i.level in ('admin','operator','lawyer') and b.healthy and b.checked>now()-interval '150 seconds'
        and (b.members->p.subject->>0) in ('admin','lawyer') and hub.is_cloud(i.login)
      $$;
      revoke all on function desk.project_root() from public;
      grant execute on function desk.project_root() to zr_web;
      create table if not exists desk.project_reviewer(
      project_id uuid not null references zr.project(id),db text not null check(db~'^zr_project_[a-f0-9]{12}$'),
      reviewer text not null references desk.account(login),actor text not null references desk.account(login),
      enabled boolean not null,created timestamptz not null default clock_timestamp(),primary key(db,reviewer,created));
      alter table desk.project_reviewer enable row level security;
      grant select,insert on desk.project_reviewer to zr_web;
      drop policy if exists grant_access on desk.project_reviewer;
      create policy grant_access on desk.project_reviewer for select to zr_web using(zr.allowed(project_id)
       and ((select level from desk.identity()) in ('admin','operator') or reviewer=(select login from desk.identity())));
      drop policy if exists grant_vote on desk.project_reviewer;
      create policy grant_vote on desk.project_reviewer for insert to zr_web with check(zr.allowed(project_id)
       and actor=(select login from desk.identity() where level in ('admin','operator'))
       and exists(select from desk.account a where a.login=reviewer and a.level='lawyer' and a.project_id=project_reviewer.project_id))""")

    if c.info.dbname=='zr_workbench' and c.execute("select to_regprocedure('hub.project_member()')").fetchone()[0]:
        c.execute("""alter policy grant_access on desk.project_reviewer using (zr.allowed(project_id) and
           ((select level from desk.identity()) in ('admin','operator') or reviewer=(select login from desk.identity()) or (select hub.can_submit())));
        alter policy grant_vote on desk.project_reviewer with check (zr.allowed(project_id)
           and actor=(select login from desk.identity() where level in ('admin','operator') or (select hub.can_submit()))
           and actor<>reviewer and exists(select from desk.account a where a.login=reviewer
           and a.level='lawyer' and a.project_id=project_reviewer.project_id))""")

def lock_grants(name,exclusive=False):
    # Separate statement: a reader queued behind revocation must see the new grant.
    fn='pg_advisory_xact_lock' if exclusive else 'pg_advisory_xact_lock_shared'
    g.c.execute(f"select {fn}(hashtextextended(%s,0))",('reviewers:'+name,))

def granted(name,item=None):
    if g.user['level']!='lawyer' or (item and item['owner']==g.name):return False
    lock_grants(name)
    row=g.c.execute("""select enabled from desk.project_reviewer where db=%s and project_id=%s and reviewer=%s
       order by created desc limit 1""",(name,g.p,g.name)).fetchone()
    return bool(row and row['enabled'])

def install(app,catalog,authorized):
    @app.route('/api/project-reviewers',methods=['GET','POST'])
    def project_reviewers():
        name=request.headers.get('X-Desk-Project')
        item=catalog().get(name)
        if not item or not authorized(item):abort(403)
        if request.method=='POST':lock_grants(name,exclusive=True)
        rows=g.c.execute("""select a.login, coalesce((select enabled from desk.project_reviewer
             where reviewer=a.login and db=%s order by created desc limit 1),false) granted
             from desk.account a where a.project_id=%s and a.enabled and a.level='lawyer' and a.login<>%s order by a.login""",(name,g.p,item['owner'])).fetchall()
        if request.method=='GET':return dict(items=rows)
        who,enabled=g.body.get('login'),g.body.get('enabled')
        if not isinstance(enabled,bool) or not any(r['login']==who for r in rows):abort(400)
        g.c.execute("insert into desk.project_reviewer(project_id,db,reviewer,actor,enabled) values(%s,%s,%s,%s,%s)",
                    (g.p,name,who,g.name,enabled))
        return dict(ok=True)
