"""Local-only self service. OpenCloud owns passwords; only a recovery hash is stored here."""
from collections import deque
import re
import secrets
import threading
import time
import unicodedata
from flask import g, abort, request
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
import cloud_oidc as oc
import team_directory as directory

ph=PasswordHasher()
dummy=ph.hash(secrets.token_urlsafe(24))
attempts=deque()
lock=threading.Lock()


def throttle(key):
    now=time.monotonic()
    with lock:
        while attempts and attempts[0][0]<now-300:
            attempts.popleft()
        if len(attempts)>=40 or sum(k==key for _,k in attempts)>=5:
            abort(429)
        attempts.append((now,key))


def clean_display(name):
    text=unicodedata.normalize('NFKC',name).strip()
    if not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9 ·._-]{0,19}',text):
        abort(400,'显示名限 1 至 20 个字，可用汉字、字母、数字、空格和常用连接符')
    if any(x in text.lower().replace(' ','') for x in ('管理员','admin','系统自动','系统通知')):
        abort(400,'请使用个人显示名')
    return text


def valid_code(digest,value):
    try:
        return ph.verify(digest,value)
    except VerifyMismatchError:
        return False


def install(app,one,field,audit):
    app.config['TEAM_ACCOUNTS']=True

    @app.get('/api/team/names')
    def team_names():
        if g.user['level'] not in ('admin','operator','lawyer','reader'):abort(403)
        conn=g.get('primary') or g.c
        return dict(labels={r['login']:r['label'] for r in conn.execute('select login,label from hub.roster()') if r['label']})

    @app.post('/api/admin/member')
    def admin_member():
        if not g.get('team_owner') or not g.cloud or g.get('shadow'):
            abort(403)
        op=field('action',12)
        name=field('login',32)
        if op not in ('create','reset','role','enable','disable') or not re.fullmatch('[a-z][a-z0-9_]{2,31}',name) or name in ('admin','system_auto'):
            abort(400)
        one("select pg_advisory_xact_lock(hashtextextended('team:'||%s,0))",(name,))
        row=one('select a.level,a.enabled,r.uid,r.pending from desk.account a left join hub.roster() r using(login) where a.login=%s for update of a',(name,))
        title=email=secret=code=uid=None
        if op=='create':
            if row:abort(409,'登录账号已使用')
            title=clean_display(field('display',40))
            email=field('email',254,True).strip() or name+'@example.invalid'
        else:
            if not row or not row['uid']:abort(403)
            if row['pending'] and op!='disable':abort(409,'请等待权限同步')
            if not row['pending'] and row['enabled']==(op=='enable'):abort(409,'状态已变化，请刷新')
            uid=row['uid']
        level=field('level',10) if op in ('role','create') else row['level']
        if level not in ('reader','lawyer'):abort(400)
        if op in ('create','reset'):
            secret=password()
            code=secrets.token_urlsafe(24)
        if op=='create':
            g.c.execute('insert into desk.account(login,project_id,level,secret,enabled) values(%s,%s,%s,%s,false)',
                        (name,g.p,level,ph.hash(secrets.token_urlsafe(48))))
        if op=='reset':
            directory.update_member(uid,name,reset=secret)
        else:
            uid=directory.manage_project(name,uid,level,op,title=title,password=secret,email=email)
        one('select hub.manage_member(%s,%s,%s,%s,%s,%s)',(name,uid,level,title,ph.hash(code) if code else None,op))
        forget(str(uid))
        audit({'create':'创建成员','reset':'重置密码和恢复码','role':'调整项目权限','enable':'恢复项目访问','disable':'暂停项目访问'}[op]+' · '+('只读' if level=='reader' else '项目成员'),name)
        return dict(recovery=code,pending=op in ('create','role','enable'))

    def account(recovering=False):
        if request.host!='localhost:19200':abort(403)
        if not recovering and (not g.cloud or g.user['level'] not in ('lawyer','reader')):abort(403)
        name=field('login',32) if recovering else g.name
        throttle((request.endpoint,name))
        if not re.fullmatch('[a-z][a-z0-9_]{2,31}',name):abort(400)
        one("select pg_advisory_xact_lock(hashtextextended('team:'||%s,0))",(name,))
        member=one('select * from hub.team_member(%s)',(name,))
        if not recovering and (not member or str(member['subject'])!=g.cloud_profile['id']
                or name!=g.cloud_profile['onPremisesSamAccountName']):abort(403)
        return name,member

    @app.errorhandler(directory.DirectoryError)
    def directory_error(exc):
        return dict(error='账号服务未确认更新，请稍后重试或联系管理员'),503

    def password():
        new=field('password')
        if len(new.strip())<12 or new!=field('confirm'):abort(400,'新密码至少 12 位，两次输入需一致')
        return new

    @app.post('/api/team/display')
    def team_display():
        title=clean_display(field('display',40))
        if (not g.cloud and g.user['level']=='admin') or (g.cloud and g.user['level']=='operator'):
            one('select hub.nickname(%s)',(title,))
            audit('修改项目显示名',g.name)
            return dict(display=title)
        name,member=account()
        directory.update_member(member['subject'],name,display=title)
        one('select hub.nickname(%s)',(title,))
        audit('本人修改显示名',name)
        return dict(display=title)

    @app.post('/api/team/password')
    def team_password():
        name,member=account()
        new,old=password(),field('old')
        if new==old:abort(400,'新密码不能和当前密码相同')
        with oc.LOCK:
            active=oc.ACTIVE.get(g.digest)
            if not active or active[1]!=str(member['subject']) or active[-1]!=oc.browser_id():abort(401)
        try:
            directory.call('POST','/graph/v1.0/me/changePassword',
                           {'currentPassword':old,'newPassword':new},access=active[2])
        except directory.DirectoryError:
            abort(400,'改密未通过，请核对当前密码和新密码强度')
        audit('本人修改云盘密码',name)
        redirect_to=oc.begin_logout(g.digest)
        g.touch_session=False
        g.c.execute('delete from desk.session where login=%s',(name,))
        forget(str(member['subject']))
        return dict(ok=True,redirect=redirect_to)

    @app.post('/api/team/recover')
    def team_recover():
        name,member=account(True)
        new=password()
        code=field('recovery',80).strip()
        if not valid_code(member['recovery'] if member else dummy,code) or not member:
            abort(400,'账号或恢复码无效，或成员权限已暂停')
        uid=str(member['subject'])
        g.user=one('select * from hub.cloud_account(%s)',(uid,))
        if not g.user or g.user['login']!=name:abort(403)
        replacement=secrets.token_urlsafe(24)
        if not one('select hub.rotate_code(%s,%s,%s) ok',(name,member['recovery'],ph.hash(replacement)))['ok']:
            abort(409)
        try:
            directory.update_member(uid,name,reset=new)
        except directory.DirectoryError:
            abort(400,'重置未完成，请检查新密码强度或联系管理员')
        forget(uid)
        audit('本人凭单次恢复码重置云盘密码',name)
        return dict(recovery=replacement)


def forget(uid):
    with oc.LOCK:
        for pool in (oc.ACTIVE,oc.TICKETS):
            for key,entry in list(pool.items()):
                if entry[1]==uid:
                    browser=entry[-1]
                    if browser in oc.BROWSERS:
                        oc.BROWSERS[browser]=(oc.BROWSERS[browser][0],True)
                    pool.pop(key,None)
