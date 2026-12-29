"""Flask in-process requests only. No database, live accounts, or HTTP server."""
import gzip
import os
import unittest
from unittest.mock import Mock, patch

import psycopg
from flask import Flask, Response, jsonify

import desk_http


class GzipViews(unittest.TestCase):
    def setUp(self):
        self.rows = {'items': [{'title': '合成材料', 'seq': i} for i in range(400)]}
        self.make_response = lambda: jsonify(self.rows)
        self.db = Mock()
        self.client = self.make_client('1')

    def make_client(self, flag, investigation='product_investigation'):
        app = Flask(__name__)
        app.testing = True

        def one(sql, args=()):
            if 'hub.is_cloud' in sql:
                return {'value': False}
            return {'login': 'synthetic', 'level': 'lawyer', 'project_id': 'fixture'}

        with patch.dict(os.environ, clear=False):
            if flag is None:
                os.environ.pop('ZR_HTTP_GZIP', None)
            else:
                os.environ['ZR_HTTP_GZIP'] = flag
            desk_http.install(app, lambda: self.db, one, lambda: 'localhost')
        for path, endpoint in [('/api/investigation', investigation), ('/api/center', 'center'),
                               ('/api/govern', 'overview_fact'), ('/api/list/<key>', 'listing'),
                               ('/api/home', 'home'), ('/api/opencloud/session', 'session'),
                               ('/api/center/file/<key>', 'extracted')]:
            app.add_url_rule(path, endpoint, lambda **kw: self.make_response(), methods=['GET', 'POST'])
        return app.test_client()

    def get(self, path='/api/center', encoding='gzip', client=None, headers=None, **kwargs):
        h = {'Authorization': 'Bearer ' + 'x' * 43}
        if encoding is not None:
            h['Accept-Encoding'] = encoding
        return (client or self.client).open(path, headers={**h, **(headers or {})}, **kwargs)

    def plain(self, response):
        self.assertNotIn('Content-Encoding', response.headers)
        self.assertTrue(response.cache_control.no_store)

    def test_exact_views_byte_roundtrip_and_headers(self):
        for path in ('/api/investigation', '/api/center', '/api/govern', '/api/list/files'):
            with self.subTest(path=path):
                original = self.get(path, encoding=None)
                self.plain(original)
                response = self.get(path, encoding='br, GZip;q=0.8')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['Content-Encoding'], 'gzip')
                self.assertEqual(gzip.decompress(response.data), original.data)
                self.assertLess(len(response.data), len(original.data))
                self.assertEqual(response.content_length, len(response.data))
                self.assertEqual(response.content_type, original.content_type)
                self.assertTrue(response.cache_control.no_store)
                self.assertIn('Accept-Encoding', response.vary)
                self.assertIn('Accept-Encoding', original.vary)
                self.assertEqual(len(response.headers['X-Request-ID']), 24)
        local = self.make_client('1', 'investigation')
        self.assertEqual(self.get('/api/investigation', client=local).content_encoding, 'gzip')

    def test_projection_query_constraints(self):
        product = '/api/investigation?view=product&key=' + 'a' * 64
        for path in (product, '/api/investigation?view=products',
                     '/api/govern?view=core', '/api/govern?view=candidates&page=0'):
            r = self.get(path)
            self.assertEqual(r.content_encoding, 'gzip')
            self.assertEqual(gzip.decompress(r.data), self.get(path, encoding=None).data)
            self.assertTrue(r.cache_control.no_store)
        for path in (product+'0', product[:-1], product+'&key=extra', product+'&text=echo',
                     '/api/investigation?view=products&key=x', '/api/investigation?view=products&view=products',
                     '/api/govern?view=core&search=free', '/api/center?view=core',
                     '/api/govern?view=candidates&page=0&q=free'):
            self.plain(self.get(path))
        self.make_response = lambda: jsonify(self.rows, session='protected')
        self.plain(self.get(product))

    def test_disabled_unless_opted_in(self):
        for flag in (None, '0', 'yes', 'false'):
            res = self.get(client=self.make_client(flag))
            self.plain(res)
            self.assertNotIn('Accept-Encoding', res.vary)

    def test_encoding_negotiation(self):
        for value in (None, '', 'identity', '*', 'br', 'gzip;q=0', 'gzip;Q=0, *;q=1',
                      'gzip;q=bad', 'gzip;q=0.2, identity;q=1', 'gzip, gzip;q=0'):
            with self.subTest(value=value):
                res = self.get(encoding=value)
                self.plain(res)
                self.assertIn('Accept-Encoding', res.vary)
        self.assertEqual(self.get(encoding='gzip, identity;q=0').content_encoding, 'gzip')

    def test_never_compress_dynamic_or_identity_views(self):
        for path in ('/api/center?view=review', '/api/govern?view=review',
                     '/api/investigation?sha=abc', '/api/investigation?history=1',
                     '/api/investigation?depth=x', '/api/center?text=echo',
                     '/api/home', '/api/opencloud/session', '/api/center/file/test', '/api/list/tasks'):
            with self.subTest(path=path):
                res = self.get(path)
                self.assertEqual(res.status_code, 200)
                self.plain(res)
        self.plain(self.get('/api/investigation', client=self.make_client('1', 'other_handler')))

    def test_non_get_partial_and_no_transform(self):
        res = self.get('/api/investigation', method='POST', json={}, headers={'Origin': 'http://localhost'})
        self.assertEqual(res.status_code, 200)
        self.plain(res)
        self.plain(self.get(method='HEAD'))
        self.plain(self.get(data=b'input'))
        self.plain(self.get(headers={'Range': 'bytes=0-10'}))
        self.plain(self.get(headers={'Cache-Control': 'no-transform'}))
        self.make_response = lambda: (jsonify(self.rows), {'Cache-Control': 'no-transform'})
        res = self.get()
        self.plain(res)
        self.assertTrue(res.cache_control.no_transform)

    def test_sensitive_fields_even_nested(self):
        for field in ('token', 'access_token', 'refreshToken', 'id_token', 'csrfToken', 'password',
                      'clientSecret', 'api_key', 'privateKey', 'session', 'session_id', 'authorization',
                      'identity', 'login', 'actor', 'user', 'username', 'error', 'credentials', 'account'):
            with self.subTest(field=field):
                self.rows['extra'] = [{field: 'sample'}]
                self.plain(self.get())

    def test_no_stream_download_image_or_short_body(self):
        self.make_response = lambda: Response(iter([b'x' * 8000]), mimetype='application/json')
        self.plain(self.get())
        for mimetype in ('image/png', 'application/pdf', 'application/octet-stream', 'text/html'):
            self.make_response = lambda: Response(b'x' * 8000, mimetype=mimetype)
            self.plain(self.get())
        self.make_response = lambda: jsonify(ok=True)
        self.plain(self.get())

    def test_no_credential_attachment_or_integrity_headers(self):
        for name in ('Set-Cookie', 'Authorization', 'Content-Disposition', 'Content-Range',
                     'X-Auth-Token', 'X-Session-ID', 'X-API-Key', 'X-CSRF-Token',
                     'ETag', 'Content-Digest', 'Digest', 'Authentication-Info'):
            with self.subTest(name=name):
                self.make_response = lambda: (jsonify(self.rows), {name: 'example=value'})
                self.plain(self.get())
        self.make_response = lambda: (jsonify(self.rows), {'Content-Encoding': 'br'})
        self.assertEqual(self.get().content_encoding, 'br')

    def test_preserve_vary(self):
        for prior in ('Origin', 'Origin, accept-encoding', '*'):
            self.make_response = lambda: (jsonify(self.rows), {'Vary': prior})
            vary = self.get().headers['Vary'].lower()
            if prior == '*':
                self.assertEqual(vary, '*')
            else:
                self.assertIn('origin', vary)
                self.assertEqual(vary.count('accept-encoding'), 1)

    def test_non_200_auth_and_commit_failure(self):
        unauthorized = self.client.get('/api/center', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(unauthorized.status_code, 401)
        self.plain(unauthorized)
        for status in (201, 206, 400, 403, 409, 500, 503):
            self.make_response = lambda: (jsonify(self.rows), status)
            res = self.get()
            self.assertEqual(res.status_code, status)
            self.plain(res)
        self.make_response = lambda: jsonify(self.rows)
        self.db.commit.side_effect = psycopg.Error()
        res = self.get()
        self.assertEqual(res.status_code, 503)
        self.plain(res)
        self.assertIn('error', res.get_json())
        self.db.rollback.assert_called_once()

    def test_size_threshold(self):
        for size in (4095, 4096):
            raw = b'{"rows":"' + b'x' * (size - 11) + b'"}'
            self.assertEqual(len(raw), size)
            self.make_response = lambda: Response(raw, mimetype='application/json')
            res = self.get()
            if size < 4096:
                self.plain(res)
            else:
                self.assertEqual(gzip.decompress(res.data), raw)

    def test_skip_nonbeneficial_and_failed_compression(self):
        reference = self.get(encoding=None).data
        for args in ({'return_value': reference + b'!'}, {'side_effect': OSError()}):
            with patch.object(desk_http.gzip, 'compress', **args):
                res = self.get()
            self.plain(res)
            self.assertEqual(reference, res.data)


if __name__ == '__main__':
    unittest.main()
