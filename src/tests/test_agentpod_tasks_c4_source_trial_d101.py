"""D10.1 source-trial adapter: interface, trial public form, package builders (no simulation).

Model-free; never reaches the cluster (kubectl is a stub that fails).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_source_trial as st
from caesrbench.agentpod.tasks import c4_source_trial_d101 as ad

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


class D101SourceTrialTests(unittest.TestCase):

    def _release_or_skip(self):
        try:
            return ad.release()
        except Exception as exc:  # noqa: BLE001 - the release trees exist on the maintainer host only
            self.skipTest(f'D10.1 release not available: {exc}')

    def _sequences_or_skip(self):
        if not ad.sequences_file().is_file():
            self.skipTest('private D10.1 test sequences not on this host')

    def _tmp_path(self) -> Path:
        d = Path(tempfile.mkdtemp(prefix='c4-d101-test-'))
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def test_templates_hold_all_former_parameters_and_render_the_delivered_files(self):
        names = ad.parameter_names()
        self.assertEqual(len(names), 33)
        for n, template in ad.TEMPLATES.items():
            text = ad.render(template.read_text())
            self.assertNotIn('@@', text)
            self.assertEqual(text, (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_text())
        for n in ad.PACKAGE_OURS:
            text = (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_text()
            self.assertTrue('PARAMETERS' not in text and 'parameters' not in text)
            self.assertFalse(any(name in text for name in names))

    def test_render_substitutes_exact_floats(self):
        text = ('a=@@v:drawer_viscosity:8.@@ b=@@n:arm_elbow_gain:5000.0@@ c=@@s:drawer_mass:1.8:3.36@@ '
                'cap=5.@@x:gripper_force_limit:cap:5.@@')
        self.assertEqual(ad.render(text), 'a=8. b=-5000.0 c=1.8 cap=5.')
        out = ad.render(text, {'drawer_viscosity': 9.25, 'arm_elbow_gain': 4100.5, 'drawer_mass': 4.0,
                               'gripper_force_limit': 3.0})
        self.assertEqual(out, f'a={9.25!r} b={-4100.5!r} c={1.8 * (4.0 / 3.36)!r} cap=5.;cap=cap*{3.0 / 5.0!r}')
        with self.assertRaises(ValueError):
            ad.render(text, {'drawer_viscosity': float('nan')})

    def test_write_package_on_a_synthetic_tree(self):
        tmp_path = self._tmp_path()
        tree = tmp_path / 'public' / ad.PACKAGE_DIR
        tree.mkdir(parents=True)
        for n in ad.PACKAGE_FROM_TREE:
            (tree / n).write_text(f'# {n}\n')
        orig = ad.write_package(tmp_path / 'orig', None, public_root=tmp_path / 'public')
        self.assertEqual(sorted(p.name for p in orig.iterdir()), sorted(ad.PACKAGE_FILES))
        for n in ad.PACKAGE_OURS:
            self.assertEqual((orig / n).read_bytes(), (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_bytes())
        pkg = ad.write_package(tmp_path / 'changed', {'lid_damping': 0.0375, 'tray_mass': 0.52},
                               public_root=tmp_path / 'public')
        model = (pkg / 'model.py').read_text()
        self.assertTrue('damping=0.0375' in model and repr(.23 * (0.52 / .4)) in model)
        self.assertEqual((pkg / 'runtime.py').read_text(), (orig / 'runtime.py').read_text())
        with self.assertRaises(ValueError) as err:
            ad.write_package(tmp_path / 'bad', {'not_a_quantity': 1.0}, public_root=tmp_path / 'public')
        self.assertNotIn('not_a_quantity', str(err.exception))

    def test_hidden_values_from_a_synthetic_case(self):
        tmp_path = self._tmp_path()
        case = {'cases': [{'truth': {'records': [
            {'element': 'parameters', 'change_type': 'parameter_change', 'field': 'lid_mass', 'estimate': 1.0},
            {'element': 'parameters', 'change_type': 'parameter_change', 'field': 'pad_friction[0]',
             'estimate': .5}]}}]}
        f = tmp_path / 'case.json'
        f.write_text(json.dumps(case))
        self.assertEqual(ad.hidden_values(f), {'lid_mass': 1.0, 'pad_friction': .5})

    def test_runner_text_compiles_and_names_the_markers(self):
        compile(ad.RUNNER, 'runner.py', 'exec')
        self.assertFalse(any(k in ad.RUNNER for k in ('@LIMITS@', '@MARKERS@', '@JOBS@')))
        self.assertTrue(ad.MARKER_POINTS == len(ad.MARKERS) == 12)
        self.assertEqual(len(ad.SEQUENCE_SECONDS_LIMITS), len(ad.ORIGINAL_SECONDS))
        self.assertTrue(all(lim == max(60, int(5 * s))
                            for lim, s in zip(ad.SEQUENCE_SECONDS_LIMITS, ad.ORIGINAL_SECONDS)))

    def test_trial_public_form_names_no_former_parameter(self):
        rel = self._release_or_skip()
        overrides, omit = ad.public_form()
        files = st.delivered(rel.public, overrides, omit)
        for rel_path in ('field_contract.json', 'original_parameters.json', 'original.xml',
                         f'{ad.PACKAGE_DIR}/identities.py', f'{ad.PACKAGE_DIR}/field_contract.json'):
            self.assertNotIn(rel_path, files)
        names = ad.parameter_names()
        for rel_path, path in files.items():
            if Path(path).suffix not in ('.py', '.md', '.json', '.txt', '.xml'):
                continue
            text = Path(path).read_text(errors='ignore')
            self.assertTrue('PARAMETERS' not in text, rel_path)
            self.assertFalse([n for n in names if n in text], rel_path)
            self.assertFalse(re.search(r'\b(33|thirty-three)\b.{0,40}(parameter|quantit)', text), rel_path)
        st.check_delivery(ad.TASK_ID, rel.public, overrides, omit, ad.MANIFEST)

    def test_generated_files_are_current(self):
        self._release_or_skip()
        for n, text in ad.generated_texts().items():
            self.assertTrue((ad.OVERRIDE_DIR / n).read_text() == text, n)

    def test_interface_complete(self):
        self._release_or_skip()
        self._sequences_or_skip()
        self.assertEqual(st.interface_problems(ad), [])
        frames, windows = ad.expected_frames(), ad.scored_windows()
        self.assertTrue(len(frames) == len(windows) == len(ad.sequence_seconds_limits()) == 11)
        self.assertTrue(all(0 <= w[0] < w[1] <= f for w, f in zip(windows, frames)))

    def test_delivered_sequences_hold_only_controls_and_initial_settings(self):
        self._sequences_or_skip()
        data = ad.sequences_bytes()
        self.assertEqual(st.sequence_key_problems(data), [])
        for s in json.loads(data)['sequences']:
            self.assertLessEqual(set(s), {'id', 'kind', 'timestep', 'control_period', 'configuration', 'reset',
                                          'commands'})
            self.assertLessEqual(set(s['reset']), {'arm_q', 'warmup_seconds', 'initial_joints', 'initial_bodies'})

    def test_delivered_literals_one_form_and_no_imports_of_omitted_modules(self):
        rel = self._release_or_skip()
        overrides, omit = ad.public_form()
        self.assertEqual(st.delivered_literal_problems(ad, overrides), [])
        self.assertEqual(st.missing_import_problems(rel.public, overrides, omit), [])
        self.assertIn('c4_metric.json', omit)
        self.assertFalse(hasattr(ad, 'LITERAL_DIGITS_LIMIT'))

    def test_normalized_release_files_differ_only_in_number_form(self):
        rel = self._release_or_skip()
        for n in ad.PACKAGE_NORMALIZED:
            d = self._tmp_path()
            shutil.copyfile(rel.public / ad.PACKAGE_DIR / n, d / n)
            self.assertGreater(st.normalize_literals(d / n), 0, n)
            self.assertEqual((d / n).read_text(), (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_text(), n)

    def test_runner_parallelism_matches_max_parallel(self):
        self.assertIn(f"ap.add_argument('--jobs', type=int, default={ad.MAX_PARALLEL})", ad.RUNNER)
        limits = sorted(ad.SEQUENCE_SECONDS_LIMITS, reverse=True)
        self.assertGreaterEqual(ad.TOTAL_SECONDS_LIMIT, st.runner_seconds_needed(ad.SEQUENCE_SECONDS_LIMITS, ad.MAX_PARALLEL))

    def test_evaluation_public_dirs_and_floor(self):
        rel = self._release_or_skip()
        self.assertEqual(ad.EVALUATION_PUBLIC_DIRS, ['artifacts/d10_1_workbench/robot_assets_ur10e'])
        self.assertTrue(all((rel.public / d).is_dir() for d in ad.EVALUATION_PUBLIC_DIRS))
        self.assertEqual(ad.RUNTIME_PYTHON, '/opt/caesrbench/runtime/bin/python3')
        self.assertEqual(ad.POSITION_FLOOR_M, 1e-6)


if __name__ == '__main__':
    unittest.main()
