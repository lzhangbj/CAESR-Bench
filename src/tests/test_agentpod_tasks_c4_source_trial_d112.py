"""D11.2 source-trial adapter: interface, public form, package builders and the runner.

Model-free: no release interpreter, no MuJoCo, never reaches the cluster (kubectl is a stub that
fails). Release-dependent checks are skipped when the D11.2 release is not on this host."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import c4_source_trial_d112 as m

NAMES = ('fit_clearance', 'bore_tilt', 'sliding_friction', 'parameters.py', 'diagnosis.json',
         'field_contract', 'NOMINAL', 'RANGES')

_NO_CLUSTER: dict = {}


def _no_cluster_on():
    import os as _os, tempfile as _tempfile
    from pathlib import Path as _Path
    d = _Path(_tempfile.mkdtemp(prefix='c4-no-cluster-'))
    (d / 'kubectl').write_text('#!/bin/sh\necho "unit tests never reach the cluster" >&2\nexit 97\n')
    (d / 'kubectl').chmod(0o755)
    _NO_CLUSTER.update(dir=d, path=_os.environ.get('PATH', ''))
    _os.environ['PATH'] = f'{d}{_os.pathsep}{_NO_CLUSTER["path"]}'


def _no_cluster_off():
    import os as _os, shutil as _shutil
    if _NO_CLUSTER:
        _os.environ['PATH'] = _NO_CLUSTER['path']
        _shutil.rmtree(_NO_CLUSTER['dir'], ignore_errors=True)
        _NO_CLUSTER.clear()


def setUpModule():
    _no_cluster_on()


def tearDownModule():
    _no_cluster_off()


def _release_public():
    try:
        return m.release().public
    except Exception:  # noqa: BLE001 - release absent on this host
        return None


MINI_MODEL = textwrap.dedent('''\
    def build():
        slot=(0.0144,0.0044)
        yz[:,0]=yz[:,0]/math.cos(math.radians(2.5))-x*math.tan(math.radians(2.5))
        meshgeom(sleeve,f'bushing_{k}_{i}',v,'steel',7800,0.3)
        a=dict(friction=vec([0.3,0.001,1e-05]),priority='2')
        b=dict(friction=vec([0.3,0.001,1e-05]),priority='2')
        c=dict(friction=vec([0.3,0.3,0.001,1e-05,1e-05]))
    ''')


def _mini_public(tmp_path):
    pkg = tmp_path / 'public' / m.PACKAGE_DIR
    pkg.mkdir(parents=True)
    (pkg / 'model.py').write_text('OLD MODEL')
    (pkg / 'parameters.py').write_text('NOMINAL=1')
    (pkg / 'field_api.py').write_text('x=1')
    (pkg / 'control.py').write_text('CONTROL=1')
    return tmp_path / 'public'


FAKE_WORLD = textwrap.dedent('''\
    from .helper import STEP
    class _B:
        def __init__(self, i): self.id = i
    class _M:
        def body(self, name): return _B({'peg': 0, 'sleeve': 1}[name])
    class _D:
        def __init__(self): self.xpos = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]; self.xquat = [[1.0, 0, 0, 0], [1.0, 0, 0, 0]]
    class World:
        def __init__(self, *, render=True):
            assert render is False
            self.model = _M(); self.data = _D()
        def step(self, action):
            if action[0] < 0: raise RuntimeError('boom')
            self.data.xpos[0][0] += STEP * action[0]
        def close(self): pass
    ''')


class D112SourceTrialTest(unittest.TestCase):
    def _tmp_path(self) -> Path:
        d = Path(tempfile.mkdtemp(prefix='c4-d112-test-'))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def test_interface_constants(self):
        self.assertEqual(m.TASK_ID, 'D11.2')
        self.assertEqual(m.PACKAGE_DIR, 'src/caesrbench/tasks/d11_2_insertion')
        self.assertTrue(m.SUBMISSION_DIR == '/work/submission/sim' == f'/work/submission/{m.SUBMISSION_REL}')
        self.assertTrue(0 < m.POSITION_FLOOR_M < 1e-3)
        self.assertTrue(m.ERROR_CAP_M is None and m.MARKER_POINTS == 8)
        self.assertEqual(m.EVALUATION_PUBLIC_DIRS, ['data/d11_2_insertion/panda'])
        self.assertIn("FileClient", m.RUNTIME_NOTE)
        limits = m.sequence_seconds_limits()
        self.assertTrue(len(limits) == len(m.ORIGINAL_SECONDS) == len(m.WINDOWS) >= 6)
        self.assertTrue(all(x == max(60, int(5 * o)) for x, o in zip(limits, m.ORIGINAL_SECONDS)))
        self.assertEqual(m.MAX_PARALLEL, 1)                                 # the runner runs one at a time
        self.assertGreaterEqual(m.TOTAL_SECONDS_LIMIT, sum(limits) + 120)
        self.assertIn('c4_metric.json', m.OMIT)
        self.assertLessEqual(set(m.REQUIRED_FILES), set(m.PACKAGE_FILES))
        self.assertEqual(len(m.pins()['sequences_sha256']), 64)
        for name in ('public_form', 'truth_package', 'original_package', 'sequences_bytes', 'expected_frames',
                     'scored_windows', 'release', 'private_dir'):
            self.assertTrue(callable(getattr(m, name)), name)
        compile(m.RUNNER, 'runner.py', 'exec')
        self.assertTrue('@LIMITS@' not in m.RUNNER and '@MARKERS@' not in m.RUNNER)

    def test_skeleton_interface_and_sequences(self):
        from caesrbench.agentpod.tasks import c4_source_trial as st
        try:
            m.sequences_bytes()
        except (OSError, ValueError):
            self.skipTest('private D11.2 sequences not available')
        self.assertEqual(st.interface_problems(m), [])
        frames, windows = m.expected_frames(), m.scored_windows()
        self.assertTrue(len(frames) == len(windows) == len(m.WINDOWS) >= 6)
        self.assertTrue(all(f <= 301 for f in frames))                      # at most 10 s of simulated time
        self.assertTrue(all(0 < a < b <= f and b - a <= 30 for (a, b), f in zip(windows, frames)))
        raw = m.sequences_bytes()                                           # actions only: no trusted-side metadata
        self.assertFalse(re.search(rb'window|score|truth|onset|expected|reference|limit', raw))
        self.assertTrue(all(set(s) == {'actions'} for s in json.loads(raw)['sequences']))

    def test_form_names_nothing(self):
        files, omit = m.public_form(None)
        self.assertTrue(f'{m.PACKAGE_DIR}/parameters.py' in omit and 'field_contract.json' in omit)
        self.assertFalse(set(files) & set(omit))
        for rel, path in files.items():
            text = path.read_text()
            for name in NAMES:
                self.assertNotIn(name, text, (rel, name))
        model = files[f'{m.PACKAGE_DIR}/model.py'].read_text()
        self.assertTrue('def build():' in model and 'from .parameters' not in model)
        for key, anchor in m.ANCHORS.items():
            self.assertEqual(model.count(anchor), (2 if key == 'friction_geom' else 1), key)
        nominal = m.render_model(model, *m.NOMINAL)  # the public literals are the original values
        self.assertEqual(nominal, model)

    def test_delivered_remainder_names_nothing(self):
        public = _release_public()
        if public is None:
            self.skipTest('D11.2 release not available')
        files, omit = m.public_form(None)
        for p in sorted(public.rglob('*')):
            rel = p.relative_to(public).as_posix()
            if not p.is_file() or rel in omit or rel in files or p.suffix in ('.obj', '.stl'):
                continue
            text = p.read_text(errors='replace')
            for name in NAMES:
                self.assertNotIn(name, text, (rel, name))
        frozen = json.loads((public / 'manifest.json').read_text())  # noqa: F841 - the frozen manifest parses
        self.assertEqual(files['manifest.json'].read_text(), m.generated_texts(public)['manifest.json'])
        from caesrbench.agentpod.tasks import c4_source_trial as st
        self.assertGreater(st.check_delivery('D11.2', public, files, omit), 0)
        self.assertEqual(st.delivered_literal_problems(m, files), [])
        self.assertEqual(st.missing_import_problems(public, files, omit), [])

    def test_normalized_release_copies_differ_only_in_number_form(self):
        public = _release_public()
        if public is None:
            self.skipTest('D11.2 release not available')
        from caesrbench.agentpod.tasks import c4_source_trial as st
        files, _ = m.public_form(None)
        tmp_path = self._tmp_path()
        for rel in m.NORMALIZED_RELEASE_FILES:
            fresh = tmp_path / Path(rel).name
            shutil.copyfile(public / rel, fresh)
            self.assertGreater(st.normalize_literals(fresh), 0, rel)
            self.assertEqual(fresh.read_text(), files[rel].read_text(), rel)

    def test_render_model_values(self):
        out = m.render_model(MINI_MODEL, 0.0007, -1.5, 0.45)
        self.assertIn(f'slot=({.014 + .0007!r},{.004 + .0007!r})', out)
        self.assertIn('/math.cos(math.radians(-1.5))-x*math.tan(math.radians(-1.5))', out)
        self.assertTrue(out.count('0.45') == 5 and '[0.3' not in out and ',0.3)' not in out)  # 4 sites, the pair twice
        self.assertEqual(m.render_model(MINI_MODEL, *m.NOMINAL), MINI_MODEL)
        with self.assertRaises(ValueError):
            m.render_model(MINI_MODEL.replace('slot=(0.0144,0.0044)', ''), 0.0004, 2.5, 0.3)
        with self.assertRaises(ValueError):
            m.render_model(MINI_MODEL, float('nan'), 2.5, 0.3)

    def test_package_builders(self):
        tmp_path = self._tmp_path()
        public = _mini_public(tmp_path)
        orig = m.original_package(tmp_path / 'original', public_root=public)
        names = sorted(p.name for p in orig.iterdir())
        self.assertTrue('parameters.py' not in names and 'field_api.py' not in names and 'control.py' in names)
        form_model = m.FORM / m.PACKAGE_DIR / 'model.py'
        self.assertEqual((orig / 'model.py').read_text(), form_model.read_text())
        priv = tmp_path / 'case.json'
        priv.write_text(json.dumps({'cases': [{'id': 'x', 'parameters': {
            'fit_clearance_m': 0.0006, 'bore_tilt_deg': -1.0, 'sliding_friction': 0.5}}]}))
        truth = m.truth_package(tmp_path / 'truth', private_file=priv, public_root=public)
        self.assertEqual(truth, tmp_path / 'truth')
        text = (truth / 'model.py').read_text()
        self.assertTrue(text == m.render_model(form_model.read_text(), 0.0006, -1.0, 0.5) != form_model.read_text())
        again = m.original_package(tmp_path / 'truth', public_root=public)   # replaces the directory
        self.assertEqual((again / 'model.py').read_text(), form_model.read_text())

    def test_runner_on_fake_package(self):
        tmp_path = self._tmp_path()
        pkg = tmp_path / 'sim'
        pkg.mkdir()
        (pkg / '__init__.py').write_text('')
        (pkg / 'helper.py').write_text('STEP = 0.5\n')
        (pkg / 'world.py').write_text(FAKE_WORLD)
        seqs = tmp_path / 'seq.json'
        seqs.write_text(json.dumps({'sequences': [{'id': 'a', 'actions': [[1.0] * 16, [2.0] * 16]},
                                                  {'id': 'b', 'actions': [[1.0] * 16, [-1.0] * 16],
                                                   'seconds_limit': 5}]}))
        (tmp_path / 'runner.py').write_text(m.RUNNER)
        out = tmp_path / 'out'
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable, '-I', '-B', str(tmp_path / 'runner.py'), '--package', str(pkg),
                        '--sequences', str(seqs), '--out', str(out)], check=True, env=env, cwd=tmp_path)
        from caesrbench.agentpod.tasks import c4_source_trial as st
        rows = st.read_output(out, [3, 3], m.MARKER_POINTS)
        a, b = rows
        self.assertTrue(a['status'] == 'ok' and a['frames'] == 3 and len(a['values']) == 3 * 8 * 3)
        self.assertAlmostEqual(a['values'][(2 * 8 + 0) * 3], 1.5)      # frame 2, peg marker 0: x moved 0.5 + 1.0
        self.assertEqual(list(a['values'][(2 * 8 + 4) * 3:(2 * 8 + 4) * 3 + 3]), [1.0, 0.025, 0.025])  # sleeve marker 0
        self.assertTrue(b['status'] == 'failed' and 'boom' in b['error'] and b['values'] is None)
        self.assertFalse((out / 'seq_1.f64').exists())
        self.assertEqual(sorted(p.name for p in out.iterdir()), ['result.json', 'seq_0.f64'])
        self.assertFalse(list(pkg.rglob('*.pyc')))


if __name__ == '__main__':
    unittest.main()
