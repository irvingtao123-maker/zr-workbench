"""No network or project data. All settings and directories are synthetic."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import deployment as d
import ops_watch
import schema_release
import trace_data


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        self.path = self.home / 'test.json'
        self.path.write_text('{}')
        self.path.chmod(0o600)
        env = patch.dict(os.environ, {'ZR_DEPLOYMENT': str(self.path)}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_paths_and_permissions(self):
        self.assertEqual(d.load(), {})
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            d.load()
        self.path.chmod(0o600)
        link = self.home / 'link'
        link.symlink_to(self.path)
        with self.assertRaises(ValueError):
            d.private_bytes(link)
        with self.assertRaises(ValueError):
            d.private_bytes(d.REPO / 'README.md')
        with self.assertRaises(ValueError):
            d.private_bytes(self.path, 1)

    def test_no_linked_copies(self):
        os.link(self.path, self.home / 'copy')
        with self.assertRaises(ValueError):
            d.load()

    def test_migration_guard_and_hash(self):
        with patch.dict(d.SETTINGS, {'private_exclusion': '示意'}):
            text = schema_release.script('cloud_archive.sql')
            self.assertNotIn('__PRIVATE_EXCLUSION__', text)
            self.assertIn('示意', text)
            self.assertEqual(schema_release.expected()[0][2], schema_release.checksum(text))
            for content in ('', '__PRIVATE_EXCLUSION__'*2):
                with self.assertRaises(ValueError):
                    d.migration(content)
            for bad in ("示意'", '示意|其他', '.*', None, '示意\n'):
                d.SETTINGS['private_exclusion'] = bad
                with self.assertRaises(RuntimeError):
                    schema_release.expected()

    def test_separate_storage(self):
        with patch.object(d, 'ROOTS', ('synthetic',)), patch.dict(d.SETTINGS, {'archive_root': str(self.home)}):
            self.assertEqual(d.archive_root(), self.home)
            (self.home / 'synthetic').symlink_to(d.REPO)
            with self.assertRaises(RuntimeError):
                d.archive_root()
            d.SETTINGS['archive_root'] = str(d.REPO)
            with self.assertRaises(RuntimeError):
                d.archive_root()

    def test_optional_trace(self):
        with patch.object(trace_data, 'TRACE', {}):
            self.assertEqual(trace_data.trace_index(self.fail), {})
        trace = dict(label='合成', bank='样本', report_label='样本', principal='12.50')
        for seq in (None, [0], [True], [1, 1], [2, 1], [1, 2]):
            self.path.write_text(json.dumps({'trace': dict(trace, sequences=seq)}))
            if seq == [1, 2]:
                self.assertEqual(d.load()['trace']['sequences'], seq)
            else:
                with self.assertRaises(ValueError):
                    d.load()

    def test_login_item_paths_only(self):
        os.environ.update(ZR_OCR_ROOT=str(self.home), ZR_TEST_VALUE='synthetic', ZR_PYTHON='relative')
        env = ops_watch.launch_agent()['EnvironmentVariables']
        self.assertEqual(set(env), {'ZR_OCR_ROOT', 'ZR_DEPLOYMENT', 'PATH'})
        self.assertEqual(env['ZR_DEPLOYMENT'], str(self.path))


if __name__ == '__main__':
    unittest.main()
