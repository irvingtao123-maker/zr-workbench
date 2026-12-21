"""Apply only the local managed-project bridge. The OpenCloud administrator is an operator here."""
from pathlib import Path
from uuid import UUID
import secrets,sys
import psycopg
from argon2 import PasswordHasher
from hub_sync import PROJECT,ROOT
from deployment import SETTINGS, migration
LOGIN=SETTINGS.get('operator_login')
def owner():
    text=(__import__('deployment').CLOUD_HOME/'bootstrap.env').read_text()
    uid,=[s.partition('=')[2] for s in text.splitlines() if s.startswith('WORKBENCH_BOOTSTRAP_ID=')]
    return str(UUID(uid))
def verify(ok):
    if not ok:raise RuntimeError('本机授权或项目基线不符，已中止')
def apply(c):
    verify(LOGIN and LOGIN!='admin')
    uid=owner()
    def admin():
        return c.execute("select * from desk.account where login='admin' for share").fetchone()
    before=admin()
    verify(before and not c.execute('select count(*) from desk.session where expires>now()').fetchone()[0])
    b=c.execute("select scope,members,healthy and checked>now()-interval '150 seconds' from hub.binding where project_id=%s for update",(PROJECT,)).fetchone()
    verify(b and b[2] and uid!=b[0][3] and b[1].get(uid)==['admin','manager'])
    if not c.execute("select to_regclass('hub.signin')").fetchone()[0]:
        verify(not c.execute("select 1 from desk.account where login=%s",(LOGIN,)).fetchone())
        verify(not c.execute('select 1 from hub.principal where project_id=%s and subject=%s',(PROJECT,uid)).fetchone())
        c.execute((ROOT/'cloud_identity.sql').read_text())
        c.execute("insert into desk.account(login,project_id,secret,level) values(%s,%s,%s,'operator')",
            (LOGIN,PROJECT,PasswordHasher().hash(secrets.token_urlsafe(64))))
        c.execute("insert into hub.signin values(%s,%s,%s)",(LOGIN,PROJECT,uid))
        c.execute("insert into hub.principal values(%s,%s,%s)",(PROJECT,LOGIN,uid))
        n=c.execute("""insert into hub.protected select f.project_id,f.fid,f.sha,f.local_id from hub.file f
         join zr.version v on (v.project_id,v.id,v.sha256)=(f.project_id,f.local_id,f.sha)
         where f.state='正常' and f.project_id=%s and %s=any(f.acl) and v.legacy_id is not null""",(PROJECT,uid)).rowcount
        verify(n==int(SETTINGS['initial_files']))
        c.execute("update hub.binding set epoch=epoch+1 where project_id=%s",(PROJECT,))
        c.execute("insert into desk.log(actor,action,target,project_id) values('local-dba','云盘负责人绑定为经办人',%s,%s)",(LOGIN,PROJECT))
        c.execute('reset role')
    if not c.execute("select to_regprocedure('hub.ready()')").fetchone()[0]:
        c.execute("set local role zr_owner")
        c.execute('CREATE OR REPLACE FUNCTION hub.ready()'+(ROOT/'cloud_identity.sql').read_text().split('CREATE OR REPLACE FUNCTION hub.ready()')[1])
        c.execute('reset role')
    verify(c.execute("select login,level from hub.cloud_account(%s)",(uid,)).fetchall()==[(LOGIN,'operator')])
    verify(c.execute("select count(distinct local_id) from hub.protected where project_id=%s",(PROJECT,)).fetchone()[0]==int(SETTINGS['initial_files']))
    verify(not c.execute("select hub.is_cloud('admin')").fetchone()[0] and admin()==before)
def intake(c):
    if c.execute("select to_regclass('hub.job')").fetchone()[0]:return
    verify(c.execute("select count(*) from hub.file where project_id=%s and state='正常' and local_id is not null",(PROJECT,)).fetchone()[0]==int(SETTINGS['initial_files']))
    verify(c.execute("select count(*) from hub.protected where project_id=%s",(PROJECT,)).fetchone()[0]==int(SETTINGS['initial_files']))
    c.execute(migration((ROOT/'cloud_intake.sql').read_text()))
    verify(c.execute("select count(*) from hub.excluded where project_id=%s",(PROJECT,)).fetchone()[0]==int(SETTINGS['excluded_files']))
    verify(not c.execute("select has_table_privilege('zr_web','hub.file','SELECT')").fetchone()[0])
def history(c):
    def check(q):
        row=c.execute(q).fetchone()
        return next(iter(row.values())) if isinstance(row,dict) else row[0]
    if not check("select to_regclass('hub.opinion_history')"):
        verify(check("select count(*) from hub.protected")==int(SETTINGS['initial_files']))
        c.execute("set local lock_timeout='3s'")
        c.execute("lock table hub.feedback in share row exclusive mode")
        # Install before any human activity. Never silently skip a pre-existing decision.
        verify(check("select count(*) from hub.feedback")==0)
        c.execute((ROOT/'cloud_history.sql').read_text())
    verify(not check("select has_table_privilege('zr_web','hub.opinion_history','SELECT')"))
    verify(not check("select has_table_privilege('zr_sync','hub.opinion_history','SELECT')"))
    verify(check("select count(*) from pg_trigger where tgname in ('keep_opinion','principal_rule','forget_receipts') and tgenabled='O'")==3)
    verify(check("select count(*) from hub.signin s join desk.account a using(project_id,login) where a.level='operator' and a.login<>'admin'")==1)
if __name__=='__main__':
    with psycopg.connect() as c:
        if c.info.dbname!='zr_workbench' or sys.argv[1:] not in (['identity'],['check-identity'],['intake'],['history']):raise SystemExit('usage: identity | check-identity | intake | history')
        if sys.argv[1:]==['check-identity']:verify(c.execute("select to_regclass('hub.signin')").fetchone()[0])
        if sys.argv[1:]==['intake']:
            intake(c)
        elif sys.argv[1:]==['history']:history(c)
        else:apply(c)
    if sys.argv[1:]==['history']:print('PASS opinions protected and manual identities constrained');sys.exit(0)
    if sys.argv[1:]==['intake']:print('PASS cloud task schema and permission boundaries');sys.exit(0)
    print('PASS 1 operator bound to the verified project owner, originals gated, local administrator unchanged')
