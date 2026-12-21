"""D11.3 source-trial adapter: interface, public form, package builders and the runner.

Model-free; never reaches the cluster (kubectl is a stub that fails); no release interpreter and no
MuJoCo are started. Checks that need the D11.3 release, the private sequences or numpy (the runner's
marker arithmetic) are skipped where those are absent.

    cd src && python3 -B -m unittest tests.test_agentpod_tasks_c4_source_trial_d113
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_source_trial as st
from caesrbench.agentpod.tasks import c4_source_trial_d113 as m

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


NAMES = ('modulus', 'body_friction', 'thread_friction', 'parameters.py', 'NOMINAL', 'RANGES', 'PRECISION',
         'ticket', 'diagnosis.json', 'field_contract', 'All three', 'three fields')
FORM_PKG = m.OVERRIDE_DIR / m.PACKAGE_DIR
MINI_XML = ''.join(f'<geom name="wall_{k}_{j}" type="box" size="1" friction=".55 .001 .0001" />\n'
                   for k in range(4) for j in range(16)) + '<geom name="pad" friction=".55 .002 .0001" />\n'


def _release():
    try:
        rel = m.release()
        return rel if rel.public.is_dir() else None
    except Exception:  # noqa: BLE001 - release absent on this host
        return None


def _sequences_present() -> bool:
    try:
        m.sequences_bytes()
        return True
    except Exception:  # noqa: BLE001 - private sequences absent or not pinned here
        return False


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='d113-test-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)


class InterfaceTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(m.TASK_ID, 'D11.3')
        self.assertEqual(m.SUBMISSION_DIR, '/work/submission/' + m.SUBMISSION_REL)
        self.assertTrue(m.RUNTIME_PYTHON)
        self.assertLessEqual(set(m.REQUIRED_FILES), set(m.PACKAGE_FILES))
        self.assertEqual({'.py', '.xml', '.json', '.cpp', '.stl'}, {Path(n).suffix for n in m.PACKAGE_FILES})
        self.assertTrue(4 <= m.MARKER_POINTS == len(m.MARKERS) <= 12)
        self.assertTrue(0 < m.POSITION_FLOOR_M < 1e-3)
        lim = m.sequence_seconds_limits()
        self.assertEqual(len(lim), len(m.ORIGINAL_SECONDS))
        self.assertEqual(len(lim), len(m.WINDOWS))
        self.assertTrue(all(x >= 60 for x in lim))
        self.assertNotIn('@', m.RUNNER.split('"""', 2)[2].split('def load')[0])  # no unrendered placeholder

    def test_total_limit_covers_parallel_sequences_and_warmup(self):
        self.assertIn(f'JOBS = {m.MAX_PARALLEL}\n', m.RUNNER)          # MAX_PARALLEL is what the runner does
        self.assertIn(f'WARMUP_SECONDS = {m.RUNNER_WARMUP_SECONDS}\n', m.RUNNER)
        need = st.runner_seconds_needed(m.sequence_seconds_limits(), m.MAX_PARALLEL, m.RUNNER_WARMUP_SECONDS)
        self.assertGreaterEqual(m.TOTAL_SECONDS_LIMIT, need)

    def test_private_dir_has_no_environment_override(self):
        import inspect
        src = inspect.getsource(m)
        self.assertNotIn('environ', inspect.getsource(m.private_dir))
        self.assertNotIn('CAESRBENCH_C4_SRC_TRIAL', src)
        from caesrbench.agentpod.tasks import c4_d10_cases
        self.assertEqual(m.private_dir(), c4_d10_cases.workspace() / m.PRIVATE_REL)
        self.assertTrue(m.PRIVATE_REL.startswith('.cache/harbor/agentpod/c4-private/'))

    def test_runner_compiles(self):
        compile(m.RUNNER, 'runner.py', 'exec')


class FormTest(unittest.TestCase):
    def test_form_package_names_nothing(self):
        for n in m.PACKAGE_OURS:
            text = (FORM_PKG / n).read_text()
            for name in NAMES:
                self.assertNotIn(name, text, (n, name))
            self.assertNotIn('from .parameters', text)
        # the stepping path imports nothing outside the package (contract.py needs caesrbench.*)
        for n in ('physics.py', 'native.py', 'native_build.py', 'world.py'):
            top = [ln for ln in (FORM_PKG / n).read_text().splitlines() if ln.startswith(('import', 'from'))]
            self.assertEqual([ln for ln in top if 'contract' in ln or 'caesrbench' in ln], [], n)
        for n in ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'interface.json'):
            text = (m.OVERRIDE_DIR / n).read_text()
            for name in NAMES:
                self.assertNotIn(name, text, (n, name))

    def test_anchors_occur_once_and_nominal_render_is_the_form(self):
        files = {n: (FORM_PKG / n).read_text() for n in ('physics.py', 'contact_native.cpp')}
        for name, pairs in m.ANCHORS.items():
            for anchor, _ in pairs:
                self.assertEqual(files[name].count(anchor), 1, anchor)
        out = m.render(dict(files, **{'scene.xml': MINI_XML}), *m.NOMINAL)
        self.assertEqual(out['physics.py'], files['physics.py'])
        # the C++ file writes its constants in the compact style (.18); the rendered value is the same
        self.assertEqual(out['contact_native.cpp'], files['contact_native.cpp'].replace('-.18*', '-0.18*'))

    def test_native_call_passes_no_scalar_constant(self):
        call = [ln for ln in (FORM_PKG / 'native.py').read_text().splitlines() if 'self._advance(' in ln][0]
        self.assertIn('self.bottle,self.cap,self.native_state.ctypes.data,', call)
        self.assertNotIn('c_double', (FORM_PKG / 'native.py').read_text())
        self.assertIn('int bottle,int cap,double*state,int steps)', (FORM_PKG / 'contact_native.cpp').read_text())

    def test_render_values(self):
        files = {n: (FORM_PKG / n).read_text() for n in ('physics.py', 'contact_native.cpp')}
        files['scene.xml'] = MINI_XML
        out = m.render(files, 1.5e8, 0.4, 0.21)
        self.assertIn('D=150000000.0*0.00085**3', out['physics.py'])
        self.assertIn(f'/16)*{1000 * (1.5e8 / 180e6)!r}\n', out['physics.py'])
        self.assertIn('friction=-0.21*abs(flank)', out['physics.py'])
        self.assertIn('friction=-0.21*std::abs(flank)', out['contact_native.cpp'])
        self.assertEqual(out['scene.xml'].count('friction="0.4 .001 .0001"'), 64)
        self.assertIn('friction=".55 .002 .0001"', out['scene.xml'])
        with self.assertRaises(ValueError):
            m.render(dict(files, **{'scene.xml': MINI_XML.replace('wall_0_0', 'x')}), 1.5e8, 0.4, 0.21)
        with self.assertRaises(ValueError):
            m.render(files, float('nan'), 0.4, 0.21)
        with self.assertRaises(ValueError):
            m.render(dict(files, **{'contact_native.cpp': files['contact_native.cpp'] * 2}), 1.5e8, 0.4, 0.21)


class BuilderTest(_Tmp):
    def _mini_public(self):
        pub = self.tmp / 'public'
        (pub / m.PACKAGE_DIR).mkdir(parents=True)
        (pub / m.DATA_DIR).mkdir(parents=True)
        for n in m.PACKAGE_KEPT + ('parameters.py', 'field_api.py'):
            (pub / m.PACKAGE_DIR / n).write_text(f'# {n}\n')
        for n in m.MOVED:
            (pub / m.DATA_DIR / n).write_text(MINI_XML if n == 'scene.xml' else f'{n}\n')
        return pub

    def test_package_builders(self):
        pub = self._mini_public()
        orig = m.original_package(self.tmp / 'o', public_root=pub)
        self.assertEqual(sorted(p.name for p in orig.iterdir()), sorted(m.PACKAGE_FILES))
        self.assertEqual((orig / 'physics.py').read_text(), (FORM_PKG / 'physics.py').read_text())
        priv = self.tmp / 'case.json'
        priv.write_text(json.dumps({'cases': [{'id': 'x', 'parameters': {
            'modulus': 2.0e8, 'body_friction': 0.6, 'thread_friction': 0.1}}]}))
        truth = m.truth_package(self.tmp / 't', private_file=priv, public_root=pub)
        self.assertIn('D=200000000.0*', (truth / 'physics.py').read_text())
        self.assertEqual((truth / 'scene.xml').read_text().count('friction="0.6 .001 .0001"'), 64)
        self.assertIn('friction=-0.1*std::abs(flank)', (truth / 'contact_native.cpp').read_text())
        with self.assertRaises(FileExistsError):
            m.original_package(self.tmp / 'o', public_root=pub)


@unittest.skipIf(_release() is None, 'D11.3 release not available on this host')
class DeliveryTest(unittest.TestCase):
    def test_delivery_check_and_names(self):
        rel = m.release()
        ov, om = m.public_form()
        n = st.check_delivery(m.TASK_ID, rel.public, ov, om, m.MANIFEST)
        files = st.delivered(rel.public, ov, om)
        self.assertEqual(n, len(files))
        self.assertNotIn(f'{m.PACKAGE_DIR}/parameters.py', files)
        self.assertNotIn('c4_metric.json', files)
        for rel_path, p in files.items():
            if p.suffix in ('.stl', '.blend'):
                continue
            text = p.read_text(errors='ignore')
            for name in NAMES:
                self.assertNotIn(name, text, (rel_path, name))

    def test_generated_texts_are_tracked(self):
        for name, text in m.generated_texts().items():
            self.assertEqual((m.OVERRIDE_DIR / name).read_text(), text, name)

    def test_number_form_copies_differ_only_in_number_form(self):
        pub = m.release().public / m.PACKAGE_DIR
        tmp = Path(tempfile.mkdtemp(prefix='d113-norm-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        for n in m.NUMBER_FORM_ONLY:
            shutil.copyfile(pub / n, tmp / n)
            st.normalize_literals(tmp / n)
            self.assertEqual((tmp / n).read_text(), (FORM_PKG / n).read_text(), n)

    def test_cpp_differs_from_release_only_in_the_scalar_argument_and_first_comment(self):
        rel = (m.release().public / m.DATA_DIR / 'contact_native.cpp').read_text()
        want = rel.replace('int bottle,int cap,double mu,double*state,int steps)',
                           'int bottle,int cap,double*state,int steps)').replace(
            'friction=-mu*std::abs(flank)', 'friction=-.18*std::abs(flank)').replace(
            '// Same fixed-step forces as contact.py,',          # names a file that is not delivered
            '// Same fixed-step forces as ContactWorld.thread_force in physics.py,')
        self.assertNotEqual(want, rel)
        self.assertEqual((FORM_PKG / 'contact_native.cpp').read_text(), want)

    def test_number_forms_and_imports(self):
        ov, om = m.public_form()
        self.assertEqual(st.delivered_literal_problems(m, ov), [])
        self.assertEqual(st.missing_import_problems(m.release().public, ov, om), [])


@unittest.skipIf(not _sequences_present(), 'private D11.3 sequences not on this host')
class SequencesTest(unittest.TestCase):
    def test_sequences_pinned_and_windows(self):
        frames = m.expected_frames()
        self.assertEqual(len(frames), len(m.WINDOWS))
        self.assertTrue(all(0 <= a < b <= f for (a, b), f in zip(m.scored_windows(), frames)))
        self.assertEqual(st.sequence_key_problems(m.sequences_bytes()), [])
        self.assertEqual(st.interface_problems(m), [])


FAKE_WORLD = textwrap.dedent('''\
    from .helper import STEP
    class _B:
        def __init__(self, i): self.id = i
    class _M:
        def body(self, name): return _B(0 if name in ('bottle',) else 1)
    class _D:
        def __init__(self):
            self.xpos = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
            self.xmat = [[1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0], [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0]]
    class World:
        def __init__(self, *, render=True):
            assert render is False
            self.model = _M(); self.data = _D()
        def step(self, action):
            if action[0] < 0: raise RuntimeError('boom')
            self.data.xpos[0][0] += STEP * action[0]
        def close(self): pass
    ''')


@unittest.skipIf(importlib.util.find_spec('numpy') is None,
                 'the runner computes markers with numpy (present in the evaluation runtime, not in this python)')
class RunnerTest(_Tmp):
    def test_runner_on_fake_package(self):
        pkg = self.tmp / 'sim'
        pkg.mkdir()
        (pkg / '__init__.py').write_text('')
        (pkg / 'helper.py').write_text('STEP = 0.5\n')
        (pkg / 'world.py').write_text(FAKE_WORLD)
        seqs = self.tmp / 'seq.json'
        seqs.write_text(json.dumps({'sequences': [{'actions': [[1.0] * 46, [2.0] * 46]},
                                                  {'actions': [[1.0] * 46, [-1.0] * 46]}]}))
        (self.tmp / 'runner.py').write_text(m.RUNNER)
        out = self.tmp / 'out'
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable, '-I', '-B', str(self.tmp / 'runner.py'), '--package', str(pkg),
                        '--sequences', str(seqs), '--out', str(out)], check=True, env=env, cwd=self.tmp)
        rows = st.read_output(out, [3, 3], m.MARKER_POINTS)
        self.assertEqual(rows[0]['status'], 'ok')
        self.assertEqual(rows[1]['status'], 'failed')
        self.assertIn('boom', rows[1]['error'])
        v = rows[0]['values']
        self.assertAlmostEqual(v[2 * m.MARKER_POINTS * 3], 1.5)          # bottle origin after 0.5 + 1.0
        self.assertAlmostEqual(v[2 * m.MARKER_POINTS * 3 + 3], 1.5 + 0.045)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ['result.json', 'seq_0.f64'])
        self.assertEqual(list(pkg.rglob('*.pyc')), [])


if __name__ == '__main__':
    unittest.main()
