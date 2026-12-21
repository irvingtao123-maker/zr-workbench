"""Local DBA only. Use the verified immutable Graph user ID, never a display name."""
import argparse,psycopg
from hub_sync import PROJECT
a=argparse.ArgumentParser()
a.add_argument('operation',choices=['bind','unbind'])
a.add_argument('login')
a.add_argument('--subject')
a.add_argument('--reason',required=True)
args=a.parse_args()
if not args.reason.strip() or len(args.reason)>120:raise SystemExit('请填写核验依据编号')
with psycopg.connect() as c:
    b=c.execute("""select members, healthy and checked>now()-interval '90 seconds'
    from hub.binding where project_id=%s for update""",(PROJECT,)).fetchone()
    if args.operation=='bind':
        if not b or not b[1] or args.subject not in b[0] or b[0][args.subject][0] not in ('admin','lawyer'):
            raise SystemExit('请检查同步时间及有效内部成员身份')
        if not c.execute("""select 1 from desk.account where project_id=%s and login=%s and enabled
            and level in ('admin','operator','lawyer') for update""",(PROJECT,args.login)).fetchone():
            raise SystemExit('本地账号未启用或无权查阅')
        c.execute('insert into hub.principal values(%s,%s,%s)',(PROJECT,args.login,args.subject))
        subject=args.subject
    else:
        rec=c.execute('delete from hub.principal where project_id=%s and login=%s returning subject',(PROJECT,args.login)).fetchone()
        if not rec:raise SystemExit('尚未绑定')
        subject=rec[0]
    c.execute('update hub.binding set epoch=epoch+1 where project_id=%s',(PROJECT,))
    c.execute("insert into desk.log(actor,action,target,project_id) values('local-dba',%s,%s,%s)",
              ('云盘身份'+args.operation,' / '.join([args.login,subject,args.reason]),PROJECT))
print('已记录身份变更')
