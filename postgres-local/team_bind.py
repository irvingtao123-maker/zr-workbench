"""Explicit local provisioning from the four verified directory receipts, never from a nickname."""
import json, os, re, secrets, sys
from uuid import UUID
from pathlib import Path
from argon2 import PasswordHasher
import psycopg
import team_directory as directory
from hub_sync import PROJECT

def require(valid):
    if not valid:
        raise ValueError('账号或项目范围不匹配，已停止')

def enroll(root, entries):
    require(root.is_dir() and not root.is_symlink() and not root.stat().st_mode & 0o077)
    owner,token=directory.local_owner()
    checked=[]
    for spec in entries:
        name,level=spec.split('=')
        require(re.fullmatch('[a-z][a-z0-9_]{2,31}',name) and level in ('reader','lawyer'))
        path=root/(name+'.json')
        require(not path.is_symlink() and not path.stat().st_mode & 0o077)
        row=json.loads(path.read_bytes())
        uid=str(UUID(row['id']))
        require(uid!=owner and row['login']==name and re.fullmatch('[A-Za-z0-9_-]{32}',row['recovery']))
        profile=directory.call('GET','/graph/v1.0/users/'+uid,access=token)
        require(profile['id']==uid and profile['onPremisesSamAccountName']==name and profile['accountEnabled'])
        checked.append((name,uid,level,PasswordHasher().hash(row['recovery'])))
    with psycopg.connect() as db:
        require(db.info.dbname=='zr_workbench' and os.environ['PGHOST']==str(Path.home()/'Library/Application Support/ZRLocalPG/socket'))
        db.execute("set local lock_timeout='4s'")
        db.execute(Path(__file__).with_name('team_access.sql').read_text())
        db.execute('select 1 from hub.binding where project_id=%s for update',(PROJECT,))
        for name,uid,level,digest in checked:
            require(not db.execute('select 1 from hub.signin where subject=%s or login=%s',(uid,name)).fetchone())
            db.execute('insert into desk.account(login,project_id,secret,level) values(%s,%s,%s,%s)',
                       (name,PROJECT,PasswordHasher().hash(secrets.token_urlsafe(48)),level))
            db.execute('insert into hub.team(login,project_id,subject,level,recovery) values(%s,%s,%s,%s,%s)',
                       (name,PROJECT,uid,level,digest))
            db.execute('insert into hub.principal(project_id,login,subject) values(%s,%s,%s)',(PROJECT,name,uid))
            require(db.execute('select login,level from hub.cloud_account(%s)',(uid,)).fetchall()==[(name,level)])
            db.execute("insert into desk.log(actor,action,target,project_id) values('local-dba',%s,%s,%s)",
                       ('绑定团队成员 '+level,name,PROJECT))
        require(db.execute("select count(*) from hub.cloud_account(%s) where level='operator'",(owner,)).fetchone()==(1,))
        db.execute("update hub.binding set epoch=epoch+1 where project_id=%s",(PROJECT,))
    print('已绑定并核对成员',len(checked))

if __name__=='__main__':
    if len(sys.argv)<3: raise SystemExit('team_bind.py 私有目录 账号=lawyer|reader ...')
    enroll(Path(sys.argv[1]),sys.argv[2:])
