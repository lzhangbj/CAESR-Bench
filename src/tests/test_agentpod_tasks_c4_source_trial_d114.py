"""D11.4 adapter of the source trial (:mod:`c4_source_trial_d114`). Model-free, no cluster.

Interface conformance with :mod:`c4_source_trial`; the trial ``/public`` (overrides + the delivered
remainder of the release's public tree, as text) has no parameter entry, field contract, names of the
formerly tunable quantities, ranges or statements about the changed count, and its tracked manifest
is the generated one; package builders on a synthetic mini package; the runner (output layout of
:func:`c4_source_trial.read_output`) on synthetic packages (needs an interpreter with numpy:
``CAESRBENCH_SRC_TRIAL_PYTHON``, else skipped). The release tree is only read (never executed);
tests that need it or the private sequences are skipped without them.
"""
from __future__ import annotations

import ast
import json
import shutil
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_source_trial as st  # noqa: E402
from caesrbench.agentpod.tasks import c4_source_trial_d114 as A  # noqa: E402

FORBIDDEN = ['thrust_coefficient', 'force_gain', 'linear_yaw_damping', 'yaw_damping', 'thrust coefficient',
             'force gain', 'yaw damping', 'ORIGINAL', 'NOMINAL', 'RANGES', 'PRECISION', 'FIELDS',
             'parameters.py', 'field_contract', 'ticket', 'TICKET', 'precision_log', 'diagnosis.json',
             'submission_template', 'check_submission', 'three fields', 'three public', 'All three',
             'twice', 'log precision', 'log-ratio', 'hypothesis param', 'World(parameters']


def _release_public():
    try:
        return A.release().public
    except Exception:  # noqa: BLE001 - release not present on this host
        return None


def _have_sequences():
    try:
        A.sequences_bytes()
        return True
    except Exception:  # noqa: BLE001 - private directory not present
        return False


class Interface(unittest.TestCase):
    def test_constants(self):
        for name in st.REQUIRED_ATTRS:
            self.assertTrue(hasattr(A, name), name)
        self.assertEqual(A.TASK_ID, 'D11.4')
        self.assertEqual(A.SUBMISSION_DIR, f'/work/submission/{A.SUBMISSION_REL}')
        self.assertEqual(A.PACKAGE_DIR, 'src/caesrbench/tasks/d11_4_surface_craft_v2')
        self.assertTrue(set(A.REQUIRED_FILES) <= set(A.PACKAGE_FILES))
        self.assertEqual({Path(n).suffix for n in A.PACKAGE_FILES}, {'.py'})
        self.assertTrue(4 <= A.MARKER_POINTS == len(A.MARKERS) <= 12)
        self.assertGreater(A.POSITION_FLOOR_M, 0)
        self.assertIsNone(A.ERROR_CAP_M)
        self.assertEqual(A.sequence_seconds_limits(), [int(max(60, 5 * x)) for x in A.ORIGINAL_SECONDS])
        self.assertEqual(A.TOTAL_SECONDS_LIMIT, sum(A.sequence_seconds_limits()) + st.TOTAL_MARGIN_SECONDS)
        self.assertEqual(A.RUNTIME_PYTHON, '/opt/caesrbench/runtime/bin/python3')
        self.assertIn('FileClient', A.RUNTIME_NOTE)
        self.assertTrue((A.OVERRIDE_DIR / 'TASK.md').is_file())
        tree = ast.parse(A.RUNNER)                      # in memory; no bytecode file
        consts = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body
                  if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                  and n.targets[0].id in ('LIMITS', 'MARKERS')}
        self.assertEqual(consts, {'LIMITS': A.sequence_seconds_limits(), 'MARKERS': A.MARKERS})

    def test_trial_model_has_no_parameter_entry(self):
        text = (A.OVERRIDE_DIR / A.PACKAGE_DIR / 'model.py').read_text()
        self.assertIn('def __init__(self):', text)
        self.assertIn('def rhs(t, s, action):', text)
        for bad in ('parameters', 'kt', 'gain', 'damping', 'ORIGINAL', 'FIELDS'):
            self.assertNotIn(bad, text)
        self.assertEqual(A.render_model(text, {}), text)  # every snippet exactly once

    def test_render_model(self):
        text = (A.OVERRIDE_DIR / A.PACKAGE_DIR / 'model.py').read_text()
        out = A.render_model(text, {'thrust_coefficient': 1.25e-4, 'force_gain': 0.75, 'linear_yaw_damping': 0.625})
        self.assertIn('thrust=0.000125*shaft*abs(shaft)', out)
        self.assertIn('force_rudder=-3.0*speed*', out)
        self.assertIn('-0.625*r-0.12*r*abs(r)', out)
        with self.assertRaises(ValueError):
            A.render_model(text, {'force_gain': -1.0})
        with self.assertRaises(ValueError):
            A.render_model(text.replace('thrust=0.0001*shaft*abs(shaft)', ''), {})


class MiniPackage(unittest.TestCase):
    def test_build_package_on_synthetic_public(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'public'
            pkg = root / A.PACKAGE_DIR
            pkg.mkdir(parents=True)
            for name in ('__init__.py', 'parameters.py', 'field_api.py', 'submission.py', 'extra.py', 'model.py'):
                (pkg / name).write_text(f'# {name}\n')
            out = A.build_package(Path(tmp) / 'built', {'linear_yaw_damping': 0.25}, public_root=root)
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             sorted(['__init__.py', 'extra.py', 'model.py', 'world.py', 'contract.py',
                                     'service.py', 'file_client.py', *A.NORMALISED]))
            self.assertIn('-0.25*r-0.12*r*abs(r)', (out / 'model.py').read_text())
            self.assertIn('thrust=0.0001*shaft', (out / 'model.py').read_text())
            self.assertEqual((out / 'file_client.py').read_bytes(), A.NETWORK_CLIENT.read_bytes())
            with self.assertRaises(FileExistsError):
                A.build_package(out, {}, public_root=root)
            empty = Path(tmp) / 'empty'
            empty.mkdir()
            A.original_package(empty, public_root=root)
            priv = Path(tmp) / 'case.json'
            priv.write_text(json.dumps({'cases': [{'id': 'x', 'parameters': {
                'thrust_coefficient': 2e-4, 'force_gain': 0.5, 'linear_yaw_damping': 0.75}}]}))
            text = (A.truth_package(Path(tmp) / 'truth', private_file=priv, public_root=root) / 'model.py').read_text()
            for snip in ('thrust=0.0002*shaft', 'force_rudder=-2.0*speed*', '-0.75*r-0.12'):
                self.assertIn(snip, text)


@unittest.skipIf(_release_public() is None, 'C4 release not present')
class PublicForm(unittest.TestCase):
    def test_delivery_and_text_search(self):
        root = _release_public()
        overrides, omit = A.public_form()
        self.assertEqual(Path(overrides['manifest.json']).read_text(), A.generated_texts()['manifest.json'])
        st.check_delivery(A.TASK_ID, root, overrides, omit)
        files = st.delivered(root, overrides, omit)
        for rel in omit:
            self.assertNotIn(rel, files)
        self.assertIn(f'{A.PACKAGE_DIR}/model.py', files)
        self.assertEqual(files[f'{A.PACKAGE_DIR}/file_client.py'], A.NETWORK_CLIENT)
        pkg = {k[len(A.PACKAGE_DIR) + 1:] for k in files if k.startswith(A.PACKAGE_DIR + '/')}
        self.assertEqual(pkg, set(A.PACKAGE_FILES))
        hits = []
        for rel, src in sorted(files.items()):
            if Path(src).suffix.lower() not in ('.py', '.md', '.json', '.txt'):
                continue
            text = Path(src).read_text(errors='replace')
            hits += [(rel, w) for w in FORBIDDEN if w in text]
        self.assertEqual(hits, [])
        task = Path(overrides['TASK.md']).read_text()
        self.assertIn('/work/submission/sim', task)
        self.assertIn('5 times', task)

    def test_normalised_copies_differ_from_the_release_only_in_number_form(self):
        root = _release_public()
        with tempfile.TemporaryDirectory() as tmp:
            for n in A.NORMALISED:
                fresh = Path(tmp) / n
                shutil.copyfile(root / A.PACKAGE_DIR / n, fresh)
                st.normalize_literals(fresh)
                self.assertEqual(fresh.read_text(), (A.OVERRIDE_DIR / A.PACKAGE_DIR / n).read_text(), n)

    def test_interface_score_binding_points_to_the_task_text(self):
        for name in ('interface.json', 'instruction_config.json', 'manifest.json'):
            text = (A.OVERRIDE_DIR / name).read_text()
            self.assertEqual(json.loads(text)['score_binding'],
                             {'trial': 'The scoring of this trial is described in TASK.md.'}, name)
            self.assertNotIn('c4-score', text, name)

    def test_delivered_numbers_one_form_and_no_missing_imports(self):
        overrides, omit = A.public_form()
        self.assertIn('c4_metric.json', omit)
        self.assertEqual(st.delivered_literal_problems(A, overrides), [])
        self.assertEqual(st.delivered_literal_problems(A, overrides, _release_public(), omit), [])
        self.assertEqual(st.missing_import_problems(_release_public(), overrides, omit), [])

    def test_original_package_matches_public_except_trial_files(self):
        root = _release_public()
        with tempfile.TemporaryDirectory() as tmp:
            out = A.original_package(Path(tmp) / 'orig')
            self.assertEqual(sorted(p.name for p in out.iterdir()), sorted(A.PACKAGE_FILES))
            for n in ('renderer.py', 'client.py'):          # delivered unchanged from the release
                self.assertEqual((out / n).read_bytes(), (root / A.PACKAGE_DIR / n).read_bytes())
            for n in A.NORMALISED:                            # the tracked copies (numbers in one form)
                self.assertEqual((out / n).read_bytes(), (A.OVERRIDE_DIR / A.PACKAGE_DIR / n).read_bytes())


PYTHON = os.environ.get('CAESRBENCH_SRC_TRIAL_PYTHON')

FAKE = '''import numpy as np
from .helper import SPEED
class Boat:
    def __init__(self):
        self.state = np.zeros(14)
    def step(self, action):
        MODE
        self.state[0] += SPEED * action[0]; self.state[5] += action[1]
'''


@unittest.skipUnless(PYTHON, 'set CAESRBENCH_SRC_TRIAL_PYTHON to an interpreter with numpy')
class Runner(unittest.TestCase):
    def test_runner_layout_ok_fail_nan_timeout(self):
        modes = {'ok': 'pass', 'raise': 'raise RuntimeError("boom")', 'nan': 'self.state[1] = float("nan")',
                 'slow': 'import time; time.sleep(3)'}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            runner = re.sub(r'^LIMITS = .*$', 'LIMITS = [6]', A.RUNNER, count=1, flags=re.M)
            (tmp / 'runner.py').write_text(runner)
            (tmp / 'seq.json').write_text(json.dumps({'sequences': [{'actions': [[1.0, 0.1]] * 5}]}))
            for mode, code in modes.items():
                pkg = tmp / f'pkg_{mode}'
                pkg.mkdir()
                (pkg / '__init__.py').write_text('')
                (pkg / 'helper.py').write_text('SPEED = 0.5\n')
                (pkg / 'model.py').write_text(FAKE.replace('MODE', code))
                out = tmp / f'out_{mode}'
                subprocess.run([PYTHON, '-I', '-B', str(tmp / 'runner.py'), '--package', str(pkg),
                                '--sequences', str(tmp / 'seq.json'), '--out', str(out)], check=True, cwd=tmp,
                               env={'PATH': '/usr/bin:/bin', 'TMPDIR': str(tmp)}, timeout=120)
                rows = st.read_output(out, [6], A.MARKER_POINTS)
                self.assertEqual(sorted(p.name for p in out.iterdir()),
                                 ['result.json', 'seq_0.f64'] if mode == 'ok' else ['result.json'])
                if mode == 'ok':
                    self.assertEqual(rows[0]['status'], 'ok')
                    v = rows[0]['values']
                    self.assertEqual(len(v), 6 * A.MARKER_POINTS * 3)
                    self.assertAlmostEqual(v[5 * A.MARKER_POINTS * 3] - v[0], 2.5, delta=0.31)
                else:
                    self.assertNotEqual(rows[0]['status'], 'ok', mode)
                    self.assertIsNone(rows[0]['values'])
                if mode == 'raise':
                    self.assertIn('boom', rows[0]['error'])
                if mode == 'slow':
                    self.assertEqual(rows[0]['status'], 'timeout')
            self.assertEqual(list(tmp.rglob('*.pyc')), [])


@unittest.skipUnless(_have_sequences() and _release_public() is not None, 'private sequences not present')
class Private(unittest.TestCase):
    def test_sequences_and_interface(self):
        self.assertEqual(st.interface_problems(A), [])
        seqs = json.loads(A.sequences_bytes())['sequences']
        self.assertEqual(len(seqs), len(A.ORIGINAL_SECONDS))
        self.assertEqual(len(seqs), st.pins()['tasks'][A.TASK_ID]['sequences'])
        for s, f, w in zip(seqs, A.expected_frames(), A.scored_windows()):
            self.assertTrue(60 <= len(s['actions']) <= 200)          # 3-10 s of 0.05 s actions
            self.assertEqual(f, len(s['actions']) + 1)
            self.assertEqual(w, [1, f])


if __name__ == '__main__':
    unittest.main()
