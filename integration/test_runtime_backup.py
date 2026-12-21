"""Rebuild inputs must survive the runtime archive without private local state."""
from pathlib import Path
import runpy
import shlex
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RuntimeArchive(unittest.TestCase):
    def test_roundtrip_build_sources(self):
        tool = runpy.run_path(str(ROOT / 'backup-platform.py'))
        with tempfile.TemporaryDirectory() as tmp:
            arc = Path(tmp) / 'app.tar.gz'
            dest = Path(tmp) / 'restored'
            dest.mkdir()
            tool['runtime_tar'](arc)
            tool['restore_runtime'](arc, dest)
            for directory, recipe in [('', 'Workbench.Dockerfile'), ('integration', 'Dockerfile')]:
                base = ROOT / directory
                for line in (base / recipe).read_text().splitlines():
                    if not line.startswith('COPY ') or '--from=' in line:
                        continue
                    for pattern in shlex.split(line)[1:-1]:
                        paths = list(base.glob(pattern))
                        self.assertTrue(paths, pattern)
                        for source in paths:
                            if source.is_file():
                                rel = source.relative_to(ROOT)
                                self.assertEqual((dest / rel).read_bytes(), source.read_bytes(), str(rel))
            for name in ('sankey.mjs', 'sankey.d.mts', 'sankey.mjs.LICENSE.txt',
                         'LICENSE-echarts', 'NOTICE-echarts', 'rebuild.cjs'):
                self.assertTrue((dest / 'overlay' / 'asset-chart' / name).is_file(), name)
            for name in ('case-card.LICENSE.txt', 'case-icons.LICENSE.txt'):
                self.assertTrue((dest / 'overlay' / name).is_file(), name)
            for name in ('.local', 'postgres-local', 'openspec', '.git', '.gstack'):
                self.assertFalse((dest / name).exists(), name)

    def test_exclude_unlisted_scripts(self):
        tool = runpy.run_path(str(ROOT / 'backup-platform.py'))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime = tool['runtime_tar']
            runtime.__globals__.update(ROOT=base, RUNTIME=('overlay',))
            folder = base / 'overlay'
            folder.mkdir()
            for name in ('private.js', 'notes.txt', 'test.key', 'test.mts', 'case-card.LICENSE.txt'):
                (folder / name).write_text('fixture')
            runtime(base / 'app.tar.gz')
            with tool['tarfile'].open(base / 'app.tar.gz') as arc:
                self.assertEqual(arc.getnames(), ['overlay/case-card.LICENSE.txt'])
