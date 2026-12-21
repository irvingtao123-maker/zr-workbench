"""Synthetic browser-scoped SSO regression tests; no external network or database."""
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from flask import Flask, g
import cloud_oidc as oc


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


if __name__ == '__main__':
    unittest.main()
