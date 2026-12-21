"""D10.3 adapter of the source trial (:mod:`c4_source_trial_d103`). Model-free, no cluster, nothing executed.

Interface conformance and the package builders run on synthetic material. The public-form checks
need the D10.3 release tree on this machine (skipped otherwise); they only read files. No private
value, test sequence or hidden quantity is read or asserted here.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import unittest
from pathlib import Path

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_source_trial_d103 as ad  # noqa: E402

ORIGINAL = [1.7e-05] * 4 + [0.08] * 4 + [0.16, 0.12]
# words that would name or list the formerly tunable quantities, or the removed diagnosis files
FORBIDDEN = re.compile(r'field_contract|fields\.json|original\.json|precision_scales|diagnosis\.json|check_submission'
                       r'|submission_template|thrust_coefficient|response_time|fore_aft_drag|lateral_drag'
                       r'|motor_tau|\bParameters\b|from_vector')


def _release_public():
    try:
        return ad.release().public
    except Exception:  # noqa: BLE001 - no release tree on this machine
        return None


def _mini_model(values) -> str:
    lines = ['import numpy as np', 'class World:', '    def step(self,u):']
    for pattern, a, b in ad.ANCHORS:
        lines.append('        ' + ad._fill(pattern, values[a:b]))
    return '\n'.join(lines) + '\n'


class Interface(unittest.TestCase):
    def test_names(self):
        self.assertEqual(ad.TASK_ID, 'D10.3')
        self.assertEqual(ad.SUBMISSION_DIR, '/work/submission/sim')
        self.assertEqual(ad.SUBMISSION_DIR, '/work/submission/' + ad.SUBMISSION_REL)
        self.assertEqual(ad.PACKAGE_DIR, 'sim')
        self.assertTrue(4 <= ad.MARKER_POINTS <= 12)
        self.assertEqual(len(ad.MARKER_OFFSETS), ad.MARKER_POINTS)
        self.assertGreater(ad.POSITION_FLOOR_M, 0)
        for name in ('public_form', 'truth_package', 'original_package', 'sequences_file', 'sequences_bytes',
                     'sequences_sha256', 'expected_frames', 'private_dir', 'resources', 'release',
                     'sequence_seconds_limits'):
            self.assertTrue(callable(getattr(ad, name)), name)
        self.assertTrue(set(ad.REQUIRED_FILES) <= set(ad.PACKAGE_FILES))
        self.assertEqual({Path(n).suffix for n in ad.PACKAGE_FILES}, {'.py', '.json'})
        self.assertRegex(ad.SEQUENCES_SHA256, r'^[0-9a-f]{64}$')

    def test_limits(self):
        limits = ad.sequence_seconds_limits()
        self.assertEqual(len(limits), ad.SEQUENCE_COUNT)
        self.assertEqual(len(ad.ORIGINAL_SECONDS), ad.SEQUENCE_COUNT)
        for lim, s in zip(limits, ad.ORIGINAL_SECONDS):
            self.assertGreaterEqual(lim, max(60, 5 * s))
            self.assertLess(lim, max(60, 5 * s) + 1)
        # the runner starts every sequence at once: the longest limit plus the skeleton's margin
        self.assertEqual(ad.MAX_PARALLEL, ad.SEQUENCE_COUNT)
        self.assertEqual(ad.TOTAL_SECONDS_LIMIT, max(limits) + 120)
        self.assertIn("default=0, help='children at a time (0: all)'", ad.RUNNER)
        self.assertIn('TOTAL = %d' % ad.TOTAL_SECONDS_LIMIT, ad.RUNNER)
        from caesrbench.agentpod.tasks import c4_source_trial as st
        if ad.sequences_file().is_file():
            self.assertEqual(st.interface_problems(ad), [])
        self.assertLessEqual(sum(ad.ORIGINAL_SECONDS), 600)

    def test_runner_text(self):
        compile(ad.RUNNER, 'runner.py', 'exec')
        for token in ('@LIMITS@', '@TOTAL@', '@STEPS@', '@OFFSETS@'):
            self.assertNotIn(token, ad.RUNNER)
        self.assertIn('wind_record.json', ad.RUNNER)
        self.assertIn('World()', ad.RUNNER)
        self.assertIn('reset(', ad.RUNNER)
        self.assertIn('qpos[:7]', ad.RUNNER)
        self.assertNotIn('import sim.', ad.RUNNER)
        self.assertNotIn('window', ad.RUNNER)          # every frame is written; windows are host-side

    def test_skeleton_conformance(self):
        from caesrbench.agentpod.tasks import c4_source_trial as st
        self.assertIn(ad.TASK_ID, st.TASKS)
        self.assertIs(st.adapter(ad.TASK_ID), ad)
        self.assertTrue((ad.OVERRIDE_DIR / 'TASK.md').is_file())
        self.assertEqual(st.program_seconds(ad), ad.TOTAL_SECONDS_LIMIT)

    @unittest.skipUnless(ad.sequences_file().is_file() and ad.windows_file().is_file(),
                         'private test sequences not on this machine')
    def test_sequences_pin_frames_and_windows(self):
        frames = ad.expected_frames()
        self.assertEqual(frames, [ad.COMMANDS_PER_SEQUENCE + 1] * ad.SEQUENCE_COUNT)  # truth-independent length
        wins = ad.scored_windows()
        self.assertEqual(len(wins), ad.SEQUENCE_COUNT)
        for w, n in zip(wins, frames):
            self.assertTrue(w is None or 0 <= w[0] < w[1] <= n)

    @unittest.skipUnless(ad.sequences_file().is_file(), 'private test sequences not on this machine')
    def test_pod_sequence_bytes_carry_nothing_truth_derived(self):
        rx = re.compile(r'window|score|truth|onset|expected|reference|limit', re.I)
        bad = []

        def walk(x, where):
            if isinstance(x, dict):
                for k, v in x.items():
                    if rx.search(k):
                        bad.append(where + '/' + k)
                    walk(v, where + '/' + k)
            elif isinstance(x, list):
                for i, v in enumerate(x):
                    walk(v, where)
        data = json.loads(ad.sequences_bytes())
        walk(data, '')
        self.assertEqual(bad, [])
        self.assertEqual(set(data), {'version', 'control_dt', 'physics_steps_per_command', 'wind_record', 'sequences'})
        for s in data['sequences']:
            self.assertEqual(set(s), {'initial', 'commands'})

class Builders(unittest.TestCase):
    def test_delivered_model_has_the_anchors_with_original_values(self):
        text = (ad.OVERRIDE_DIR / 'sim' / 'model.py').read_text()
        self.assertEqual(ad._original_from_text(text), ORIGINAL)
        self.assertEqual(ad.render(ORIGINAL), text)
        self.assertNotRegex(text, FORBIDDEN)

    def test_render_on_synthetic_text(self):
        text = _mini_model(ORIGINAL)
        new = [2.0e-05, 1.8e-05, 1.7e-05, 1.6e-05, 0.05, 0.09, 0.1, 0.07, 0.2, 0.3]
        out = ad.render(new, text)
        self.assertEqual(ad._original_from_text(out), new)
        self.assertEqual(out, _mini_model(new))
        self.assertEqual(ad.render(ORIGINAL, out), text)
        self.assertIn('np.array([2e-05,1.8e-05,1.7e-05,1.6e-05])', out)   # unequal per-rotor values: array

    def test_equal_per_rotor_values_are_one_literal(self):
        text = _mini_model(ORIGINAL)
        self.assertNotIn('np.array([1.7e-05', text)
        self.assertIn('ctrl[::2]=1.7e-05*', text)
        self.assertIn('/0.08)', text)
        new = [1.9e-05] * 4 + [0.07] * 4 + [0.16, 0.12]
        out = ad.render(new, text)
        self.assertIn('ctrl[::2]=1.9e-05*', out)
        self.assertIn('/0.07)', out)
        self.assertEqual(ad._original_from_text(out), new)

    def test_render_refuses(self):
        text = _mini_model(ORIGINAL)
        for bad in (ORIGINAL[:9], ORIGINAL[:9] + [math.nan], ORIGINAL[:9] + [math.inf], ORIGINAL[:9] + [0.0],
                    ORIGINAL[:9] + [-0.1]):
            with self.assertRaises(ValueError):
                ad.render(bad, text)
        with self.assertRaises(ValueError):
            ad.render(ORIGINAL, text + text)            # anchor twice
        with self.assertRaises(ValueError):
            ad.render(ORIGINAL, 'import numpy as np\n')  # anchor missing

    def test_apply_records(self):
        recs = [{'element': 'aircraft', 'field': 'fore_aft_drag', 'estimate': 0.3},
                {'element': 'aircraft', 'field': 'lateral_drag', 'estimate': 0.2}]
        v = ad.apply_records(ORIGINAL, recs)
        self.assertEqual(v[8], 0.3)
        self.assertEqual(v[9], 0.2)
        self.assertEqual(sum(a != b for a, b in zip(v, ORIGINAL)), 2)
        with self.assertRaises(ValueError):
            ad.apply_records(ORIGINAL, [{'element': 'aircraft', 'field': 'mass', 'estimate': 1.0}])

    def test_build_package_synthetic_tree(self):
        with tempfile.TemporaryDirectory() as d:
            tree = Path(d) / 'tree'
            tree.mkdir(parents=True)
            (tree / 'wind_record.json').write_text('{"times": []}\n')
            new = list(ORIGINAL)
            new[3] = 1.9e-05
            pkg = ad.build_package(Path(d) / 'pkg', new, tree, _mini_model(ORIGINAL))
            self.assertEqual(sorted(p.name for p in pkg.iterdir()), sorted(ad.PACKAGE_FILES))
            self.assertEqual((pkg / 'model.py').read_text(), _mini_model(new))
            self.assertEqual((pkg / 'wind_record.json').read_text(), '{"times": []}\n')
            for n in ('__init__.py', 'scene.py', 'wind.py'):
                self.assertEqual((pkg / n).read_bytes(), (ad.OVERRIDE_DIR / 'sim' / n).read_bytes())


@unittest.skipIf(_release_public() is None, 'D10.3 release tree not on this machine')
class PublicForm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.public = _release_public()
        cls.overrides, cls.omit = ad.public_form()
        omit = set(cls.omit)
        cls.files = {p.relative_to(cls.public).as_posix(): p for p in sorted(cls.public.rglob('*'))
                     if p.is_file() and not p.is_symlink() and p.relative_to(cls.public).as_posix() not in omit}
        cls.files.update({k: Path(v) for k, v in cls.overrides.items()})

    def test_omitted(self):
        for rel in ('original.json', 'fields.json', 'precision_scales.json', 'field_contract.json',
                    'sdk/field_contract.json', 'sdk/contract.py', 'sdk/model.py', 'submission_template.json',
                    'check_submission.py'):
            self.assertNotIn(rel, self.files)
        self.assertFalse([r for r in self.files if r.startswith('src/')])
        self.assertFalse(set(self.omit) & set(self.overrides))

    def test_package_delivered(self):
        for n in ad.PACKAGE_FILES:
            self.assertIn(f'sim/{n}', self.files)
        self.assertEqual(self.files['sim/wind_record.json'].read_bytes(), self.files['wind_record.json'].read_bytes())

    def test_no_list_names_or_count(self):
        from caesrbench.agentpod.tasks import c4_delivery_check
        hits = []
        for rel, p in self.files.items():
            if p.suffix.lower() not in c4_delivery_check.TEXT_SUFFIXES or rel == 'manifest.json':
                continue
            for k, line in enumerate(p.read_text(errors='ignore').splitlines(), 1):
                if FORBIDDEN.search(line) or c4_delivery_check.D10_COUNT.search(line):
                    hits.append((rel, k, line[:100]))
        self.assertEqual(hits, [])

    def test_manifest_lists_delivered_files(self):
        man = json.loads(self.files['manifest.json'].read_text())
        want = {rel: hashlib.sha256(p.read_bytes()).hexdigest() for rel, p in self.files.items() if rel != 'manifest.json'}
        self.assertEqual(man['files'], want)
        self.assertNotIn('field_contract_sha256', man)

    def test_number_form_and_imports(self):
        from caesrbench.agentpod.tasks import c4_source_trial as st
        self.assertEqual(st.delivered_literal_problems(ad, self.overrides), [])
        self.assertEqual(st.missing_import_problems(self.public, self.overrides, self.omit), [])

    def test_package_copies_differ_from_release_only_in_number_form(self):
        # sim/scene.py and sim/wind.py are the release's sdk/scene.py and sdk/wind.py with the numbers
        # written in the one form: normalising a fresh copy of the release file gives the tracked file.
        from caesrbench.agentpod.tasks import c4_source_trial as st
        for name in ('scene.py', 'wind.py'):
            with tempfile.TemporaryDirectory() as d:
                copy = Path(d) / name
                copy.write_bytes((self.public / 'sdk' / name).read_bytes())
                st.normalize_literals(copy)
                self.assertEqual(copy.read_bytes(), (ad.OVERRIDE_DIR / 'sim' / name).read_bytes(), name)
            self.assertEqual(self.files[f'sim/{name}'], ad.OVERRIDE_DIR / 'sim' / name)

    def test_metric_file_not_delivered(self):
        self.assertIn('c4_metric.json', self.omit)
        self.assertNotIn('c4_metric.json', self.files)

    def test_original_values_match_delivered_model(self):
        self.assertEqual(ad.original_values(), ORIGINAL)


if __name__ == '__main__':
    unittest.main()
