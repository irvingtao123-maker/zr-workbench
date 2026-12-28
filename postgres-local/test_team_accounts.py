"""Synthetic-only self-service regression tests."""
import unittest
from unittest.mock import patch
from uuid import uuid4
from werkzeug.exceptions import BadRequest,TooManyRequests
import team_accounts as team
import team_directory as directory
import cloud_oidc as oc


class TeamSecurity(unittest.TestCase):
    def test_display(self):
        self.assertEqual(team.clean_display('  朱律师  '),'朱律师')
        for bad in ('管理员','ＡＤＭＩＮ','<img>','a\u202eb','甲'*21):
            with self.assertRaises(BadRequest):
                team.clean_display(bad)

    def test_secret(self):
        digest=team.ph.hash('synthetic')
        self.assertFalse(team.valid_code(digest,'other'))
        self.assertTrue(team.valid_code(digest,'synthetic'))

    def test_attempts(self):
        with patch.object(team,'attempts',team.deque()):
            for _ in range(5):team.throttle('alice')
            with self.assertRaises(TooManyRequests):team.throttle('alice')
            team.throttle('bob')

    def test_scope(self):
        uid=str(uuid4())
        with patch.object(directory,'local_owner',return_value=(uid,'token')),patch.object(directory,'call') as call:
            with self.assertRaises(directory.DirectoryError):
                directory.update_member(uid,'admin',reset='dummy')
            call.assert_not_called()
            other=str(uuid4())
            for enabled,login in ((False,'member'),(True,'other'),(True,'member')):
                call.side_effect=[dict(id=other,accountEnabled=enabled,onPremisesSamAccountName=login),
                                  dict(value=[dict(appRoleId='different-role')])]
                with self.assertRaises(directory.DirectoryError):
                    directory.update_member(other,'member',display='test')
            self.assertTrue(all(args.args[0]=='GET' for args in call.call_args_list))

    def test_revoke(self):
        with patch.object(oc,'ACTIVE',{'a':(2,'one','a'),'b':(2,'two','b')}), patch.object(
                oc,'TICKETS',{'ticket':(2,'one','a')}), patch.object(oc,'BROWSERS',{'a':(2,),'b':(2,)}):
            team.forget('one')
            self.assertFalse(oc.TICKETS)
            self.assertEqual(list(oc.ACTIVE),['b'])
            self.assertEqual(oc.BROWSERS,{'a':(2,True),'b':(2,)})

class TeamIntake(unittest.TestCase):
    def test_permissions(self):
        from types import SimpleNamespace
        from flask import g, request
        from werkzeug.exceptions import Forbidden
        import service as api
        from io import BytesIO
        from desk_http import team_member
        for endpoint in ('upload','note','begin_transfer','put_chunk','finish_transfer',
                         'task','category','recycle','expand','accounts','new_project','manage','link'):
            for cloud,shadow,valid,level,database in (
                (True,False,True,'lawyer','zr_workbench'),(False,False,True,'lawyer','zr_workbench'),
                (True,True,True,'lawyer','zr_workbench'),(True,False,False,'lawyer','zr_workbench'),
                (True,False,True,'reader','zr_workbench'),(True,False,True,'lawyer','zr_project_123456789abc')):
                allowed=(cloud and not shadow and valid and level=='lawyer' and database=='zr_workbench')
                data=dict(relative='test.txt',file=(BytesIO(b'test'),'test.txt'))
                with self.subTest(endpoint=endpoint,valid=valid,level=level,allowed=allowed),patch.dict(
                        api.app.config,TEAM_ACCOUNTS=True),api.app.test_request_context('/api/upload',method='POST',data=data),patch.object(
                        api,'one',return_value={'ok':valid}):
                    request.url_rule=SimpleNamespace(endpoint=endpoint)
                    g.user={'level':level};g.cloud=cloud;g.shadow=shadow
                    g.c=SimpleNamespace(close=lambda:None,info=SimpleNamespace(dbname=database))
                    g.team_work=team_member(api.app,api.one)
                    self.assertEqual(g.team_work,allowed)
                    if allowed:api.guard('operator','admin')
                    else:self.assertRaises(Forbidden,api.guard,'operator','admin')
                    self.assertRaises(Forbidden,api.guard,'admin')

    def test_both_directions(self):
        import service as api
        from flask import g
        from werkzeug.exceptions import Forbidden
        for level in ('operator','lawyer'):
            with api.app.test_request_context('/api/tasks', method='POST'):
                g.user={'level':level}
                g.team_work=True
                api.guard('lawyer')
                api.guard('operator')
                self.assertRaises(Forbidden,api.guard,'admin')
                g.shadow='separate'
                self.assertRaises(Forbidden,api.guard,'operator' if level=='lawyer' else 'lawyer')

    def test_legacy_upload_is_not_a_team_delivery(self):
        from flask import g
        from werkzeug.exceptions import Forbidden
        import service as api
        with api.app.test_request_context('/api/upload',method='POST'):
            g.team_work=True
            g.user={'level':'lawyer'}
            self.assertRaises(Forbidden,api.guard,'admin','operator')

    def test_followup_is_not_a_notice(self):
        import desk_refresh
        self.assertEqual(desk_refresh.read_register('会议纪要\n下一步请跟进债权人会议通知。'),(None,None))
        self.assertIsNotNone(desk_refresh.read_register('会议通知\n通知日期：2024年1月1日\n召开日期：2024年1月8日')[0])
