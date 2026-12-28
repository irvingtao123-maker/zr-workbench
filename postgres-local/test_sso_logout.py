"""Synthetic browser-scoped SSO regression tests; no external network or database."""
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from flask import Flask, g
import cloud_oidc as oc
from project_access import personal_root


class LogoutTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        oc.install(self.app, lambda *_: None, lambda *_: None)
        self.base = oc.ORIGIN
        # The built-in test client does not mount nginx; apply the cookie path
        # mapping explicitly for the single-use logout route.
        self.app.wsgi_app = self.mount(self.app.wsgi_app)
        self.pools = (oc.PENDING, oc.TICKETS, oc.ACTIVE, oc.BROWSERS, oc.LOGOUTS)
        for pool in self.pools:
            pool.clear()

    @staticmethod
    def mount(app):
        def wrapped(environ, start_response):
            path = environ["PATH_INFO"]
            if path.startswith(oc.PREFIX + "/"):
                environ["PATH_INFO"] = path[len(oc.PREFIX):]
            return app(environ, start_response)
        return wrapped

    def tearDown(self):
        for pool in self.pools:
            pool.clear()

    def test_personal_drive_must_match_current_browser_and_directory(self):
        key='b'*43
        expiry=time.monotonic()+60
        oc.BROWSERS[key]=(expiry,)
        oc.ACTIVE['one']=(expiry,'u','personal-access','id-token',key)
        listing={'value':[{'driveType':'project','id':'test$name','root':{'id':'test$name'}}]}
        root='test$name!dir'
        with self.app.test_request_context(headers={'Cookie':f'{oc.SSO_BROWSER}={key}'}),patch.object(oc,'cloud') as read:
            g.digest='one'
            for invalid in (None,'test/foreign','..','test$name!dir?x','test$name!dir\n'):
                self.assertIsNone(personal_root(invalid))
            read.assert_not_called()
            read.return_value=listing
            self.assertIsNone(personal_root('other!dir'))
            self.assertEqual(personal_root('test$name'),'test$name')
            for item in ({'id':root},{'id':'other','folder':{}},{'id':root,'folder':{},'deleted':{}}):
                read.side_effect=[listing,item]
                self.assertIsNone(personal_root(root))
            read.side_effect=[listing,{'id':root,'folder':{}}]
            self.assertEqual(personal_root(root),root)
            read.assert_called_with('/graph/v1.0/drives/test%24name/items/test%24name%21dir',access='personal-access')
            read.side_effect=TimeoutError()
            self.assertIsNone(personal_root(root))
            def revoke(*args,**kw):
                oc.invalidate_browser(key)
                return listing
            read.side_effect=revoke
            self.assertIsNone(personal_root('test$name'))
            read.reset_mock()
            self.assertIsNone(personal_root(root))
            read.assert_not_called()

    def test_explicit_logout_only_own_browser(self):
        web = self.app.test_client()
        web.get(oc.PREFIX+'/oidc/start', base_url=self.base)
        key = next(iter(oc.BROWSERS))
        other = 'b' * 43
        expiry = time.monotonic() + 60
        oc.BROWSERS[other] = (expiry,)
        oc.ACTIVE.update({'one': (expiry, 'u', 'access', 'id-token', key),
                          'two': (expiry, 'u', 'access', 'id-token', key),
                          'other': (expiry, 'u', 'access', 'id-token', other)})
        with self.app.test_request_context(headers={'Cookie': f'{oc.SSO_BROWSER}={key}'}):
            result = oc.begin_logout('one')
        self.assertEqual(set(oc.ACTIVE), {'other'})
        url = urlsplit(result)
        self.assertNotIn('id-token', result)
        stranger = self.app.test_client()
        self.assertEqual(stranger.get(url.path + '?' + url.query, base_url=self.base).status_code, 403)
        res = web.get(url.path + '?' + url.query, base_url=self.base)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(parse_qs(urlsplit(res.location).query)['id_token_hint'], ['id-token'])
        self.assertEqual(web.get(url.path + '?' + url.query, base_url=self.base).status_code, 403)
        self.assertEqual(parse_qs(urlsplit(web.get(oc.PREFIX+'/oidc/start', base_url=self.base).location).query)['prompt'], ['login'])

    def test_original_cloud_logout_and_cookie_binding(self):
        web = self.app.test_client()
        web.get(oc.PREFIX+'/oidc/start', base_url=self.base)
        key = next(iter(oc.BROWSERS))
        expiry = time.monotonic() + 60
        oc.ACTIVE['one'] = (expiry, 'u', 'access', 'id-token', key)
        user = {'login': 'operator'}
        with self.app.test_request_context():
            g.digest, g.user = 'one', user
            with self.assertRaises(Exception) as error:
                oc.require_current(lambda *_: user)
            self.assertEqual(error.exception.code, 401)
        with self.app.test_request_context():
            with self.assertRaises(Exception) as error:
                oc.require_logout_browser('one')
            self.assertEqual(error.exception.code, 401)
        with self.app.test_request_context(headers={'Cookie': f'{oc.SSO_BROWSER}={key}'}):
            oc.require_logout_browser('one')
        self.assertEqual(web.get(oc.PREFIX+'/oidc/cloud-ended', base_url=self.base,
                                 headers={'Sec-Fetch-Site': 'cross-site'}).status_code, 403)
        self.assertIn('one', oc.ACTIVE)
        self.assertEqual(web.get(oc.PREFIX+'/oidc/cloud-ended', base_url=self.base).status_code, 204)
        self.assertNotIn('one', oc.ACTIVE)
        self.assertFalse(oc.PENDING)


    def form(self, web):
        url = web.get(oc.PREFIX+'/oidc/start?parallel=1&reauth=1', base_url=self.base).location
        return parse_qs(urlsplit(url).query)['state'][0]

    def renew(self, web, state, origin=None):
        return web.post(oc.PREFIX+'/oidc/renew',base_url=self.base,
                        headers={'Origin':origin or self.base,'X-Desk-Login':state}).status_code

    def test_idle_form_renews_once_without_extending_session(self):
        web=self.app.test_client()
        state=self.form(web)
        expiry=next(iter(oc.BROWSERS.values()))[0]
        now=time.monotonic()+720
        callback=oc.PREFIX+'/oidc/callback?code=sample&state='+state
        with patch.object(oc.time,'monotonic',return_value=now),patch.object(oc,'exchange',return_value=('uid','token',now+60,'hint')) as exchange:
            self.assertEqual(self.renew(web,state),204)
            self.assertEqual(next(iter(oc.BROWSERS.values()))[0],expiry)
            self.assertFalse(oc.ACTIVE or oc.TICKETS)
            self.assertIn('#cloud-login.',web.get(callback,base_url=self.base).location)
            self.assertEqual(self.renew(web,state),409)
            self.assertIn('#cloud-failed',web.get(callback,base_url=self.base).location)
            exchange.assert_called_once()

    def test_renewal_rejects_other_origins_browsers_and_logged_out_tabs(self):
        web=self.app.test_client()
        state=self.form(web)
        other=self.form(web)
        self.assertEqual(self.renew(web,state,'https://example.invalid'),403)
        self.assertEqual(self.renew(self.app.test_client(),state),409)
        self.assertEqual(self.renew(web,state[:25]+other[25:]),409)
        self.assertEqual(self.renew(web,state),204)
        self.assertEqual(self.renew(web,other),204)
        web.get(oc.PREFIX+'/oidc/cloud-ended',base_url=self.base)
        self.assertEqual(self.renew(web,state),409)
        self.assertEqual(self.renew(web,other),409)

    def test_login_deadlines_still_apply(self):
        web=self.app.test_client()
        state=self.form(web)
        other=self.form(web)
        now=time.monotonic()
        with patch.object(oc.time,'monotonic',return_value=now+301),patch.object(oc,'exchange') as exchange:
            result=web.get(oc.PREFIX+'/oidc/callback?code=sample&state='+state,base_url=self.base)
            self.assertIn('#cloud-failed',result.location)
            exchange.assert_not_called()
        with patch.object(oc.time,'monotonic',return_value=now+oc.LOGIN_LIMIT+1):
            self.assertEqual(self.renew(web,other),409)
            self.assertFalse(oc.PENDING)


if __name__ == '__main__':
    unittest.main()
