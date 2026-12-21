"""D10.2 adapter of the source trial: interface, public form (no parameter list), package builders.

Model-free; never reaches the cluster (kubectl is a stub that fails)."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import c4_source_trial_d102 as ad

FORBIDDEN = ('field_contract', 'schema_contract', 'schema.json', 'original.json', 'diagnosis.json',
             'check_submission', 'original_parameters', 'validate_parameters', 'submission_template', 'FIELDS',
             'ORIGINAL', 'def parameters', 'changed_field_count', 'record_count')
# the release's compound field names (not plain words such as mass): none may appear in what the agent gets
FIELD_WORDS = sorted({k.split('.')[1] for k in ad.FIELD_KEYS if '_' in k.split('.')[1]})
COUNT = re.compile(r"exactly three|three (changed(?!-world)|distinct|records?\b|fields?\b|physical|canonical|unknown)"
                   r"|\bone or two\b|\btwo or three\b|\b(three|3) (quantities|changes)\b", re.I)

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


class D102SourceTrialTest(unittest.TestCase):
    def _tmp_path(self) -> Path:
        d = Path(tempfile.mkdtemp(prefix='c4-d102-test-'))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def _release_or_skip(self):
        try:
            rel = ad._release()
        except (FileNotFoundError, OSError, ValueError) as exc:
            self.skipTest(f'D10.2 release not on this machine: {exc}')
        if not (rel.public / ad.PACKAGE_DIR / 'model.py').is_file():
            self.skipTest('D10.2 release public tree missing')
        return rel

    def test_interface_constants(self):
        self.assertEqual(ad.TASK_ID, 'D10.2')
        self.assertTrue(ad.SUBMISSION_DIR == '/work/submission/sim' and ad.SUBMISSION_REL == 'sim')
        self.assertEqual(ad.PACKAGE_DIR, 'caesrbench/tasks/d10_2_sweeper_v5')
        self.assertTrue(ad.FIELD_COUNT == 41 and len(set(ad.FIELD_KEYS)) == 41)
        self.assertTrue(4 <= ad.MARKER_POINTS <= 12)
        self.assertTrue(0 < ad.POSITION_FLOOR_M < 1e-3 and 0 < ad.ERROR_CAP_M)
        from caesrbench.agentpod.tasks import c4_source_trial
        self.assertIn('D10.2', c4_source_trial.TASKS)
        self.assertEqual(c4_source_trial.ADAPTER_MODULES['D10.2'], ad.__name__)
        self.assertTrue(all(hasattr(ad, a) for a in c4_source_trial.REQUIRED_ATTRS))
        self.assertTrue(ad.TOTAL_SECONDS_LIMIT > 0 and ad.LIMIT_FLOOR_S == 60 and ad.LIMIT_FACTOR == 5)
        self.assertLessEqual(set(ad.REQUIRED_FILES), set(ad.PACKAGE_FILES))
        for name in ('public_form', 'truth_package', 'original_package', 'sequences_file', 'sequences_bytes',
                     'sequences_sha256', 'expected_frames', 'sequence_seconds_limits', 'scored_windows',
                     'private_dir', 'resources', 'release'):
            self.assertTrue(callable(getattr(ad, name)), name)

    def test_runner_is_plain_python(self):
        tree = ast.parse(ad.RUNNER)
        imported = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertLessEqual(imported, {'argparse', 'importlib', 'json', 'os', 'subprocess', 'sys', 'time', 'numpy'})
        self.assertFalse(re.search(r'@[A-Z]+@', ad.RUNNER))
        compile(ad.RUNNER, 'runner.py', 'exec')
        for call in ("wm.World(str(seq['start']))", 'w.step(', 'w.model.body(', 'w.data.xpos', 'w.data.xmat',
                     'w.close()'):
            self.assertIn(call, ad.RUNNER)
        self.assertTrue('LIMITS = [' in ad.RUNNER and 'TOTAL' in ad.RUNNER and 'limit_s' not in ad.RUNNER)
        self.assertNotIn("'window'", ad.RUNNER)

    def test_limits(self):
        self.assertTrue(ad.limit_for(1.0) == 60.0 and ad.limit_for(13.2) == 66.0)

    def test_templates_have_every_placeholder_once_per_kind(self):
        text = ''.join((ad.BUILD_DIR / f'{n}.tmpl').read_text() for n in ad.TEMPLATES)
        found = {int(x) for x in re.findall(r'@P(\d+)@', text)}
        self.assertEqual(found, set(range(ad.FIELD_COUNT)) - ad.SPECIAL_SLOTS)
        self.assertEqual(text.count('@MASS@'), 1)
        world = (ad.BUILD_DIR / 'world.py.tmpl').read_text()
        self.assertTrue(all(world.count(a) == 1 for a in ad.GAIN_ANCHORS) and 'gains' not in world)

    def test_render_rejects_bad_values(self):
        v = [1.0] * ad.FIELD_COUNT
        with self.assertRaises(ValueError):
            ad.render(v[:-1])
        for bad in (float('nan'), float('inf'), 0.0, -1.0):
            w = list(v)
            w[3] = bad
            with self.assertRaises(ValueError):
                ad.render(w)

    def test_builders_on_synthetic_mini_package(self):
        tmp_path = self._tmp_path()
        tree = tmp_path / 'tree'
        for n in ad.PACKAGE_FROM_TREE:
            (tree / n).parent.mkdir(parents=True, exist_ok=True)
            (tree / n).write_text(f'# {n}\n')
        build = tmp_path / 'build'
        build.mkdir()
        plain = [i for i in range(41) if i not in ad.SPECIAL_SLOTS]
        (build / 'model.py.tmpl').write_text('A = ' + ' + '.join(f'@P{i}@' for i in plain) + '\n@MASS@\n')
        (build / 'world.py.tmpl').write_text(ad.GAIN_ANCHORS[0] + 'x)\n' + ad.GAIN_ANCHORS[1] + 'y)\n')
        over = tmp_path / 'over'
        (over / ad.PACKAGE_DIR).mkdir(parents=True)
        for n in ad.PACKAGE_OURS:
            (over / ad.PACKAGE_DIR / n).write_text(f'# ours {n}\n')
        values = [0.5 + i for i in range(41)]
        out = ad.build_package(tmp_path / 'pkg', values, tree, override_dir=over, build_dir=build)
        self.assertEqual(sorted(p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()),
                         sorted(ad.PACKAGE_FILES))
        self.assertEqual((out / 'cli.py').read_text(), '# ours cli.py\n')
        masses = ', '.join(repr(values[k]) for k in ad.MASS_SLOTS)
        self.assertEqual((out / 'model.py').read_text(),
                         'A = ' + ' + '.join(repr(values[i]) for i in plain) + f'\nmass=({masses})[i]\n')
        g = [repr(values[k]) for k in ad.GAIN_SLOTS]
        self.assertEqual((out / 'world.py').read_text(),
                         f'            desired = np.array([{g[0]}, {g[1]}, 1.0])*np.clip(x)\n'
                         f'            desired[2] = {g[2]}*np.clip(y)\n')
        values[40] = 1e-05
        out = ad.build_package(tmp_path / 'pkg', values, tree, override_dir=over, build_dir=build)   # replaces
        self.assertTrue('1e-05' in (out / 'model.py').read_text() and '@P' not in (out / 'model.py').read_text())

    def test_unit_gains_and_base_step_masses_leave_no_mark(self):
        tmp_path = self._tmp_path()
        build = tmp_path / 'build'
        build.mkdir()
        (build / 'model.py.tmpl').write_text('@MASS@\n')
        (build / 'world.py.tmpl').write_text(ad.GAIN_ANCHORS[0] + 'x)\n' + ad.GAIN_ANCHORS[1] + 'y)\n')
        values = [1.0] * ad.FIELD_COUNT
        for i, k in enumerate(ad.MASS_SLOTS):
            values[k] = 0.024 + 0.002 * (i % 4)
        out = ad.render(values, build)
        self.assertEqual(out['model.py'], ad.MASS_FORM + '\n')
        self.assertEqual(out['world.py'], ad.GAIN_ANCHORS[0] + 'x)\n' + ad.GAIN_ANCHORS[1] + 'y)\n')
        self.assertEqual([0.024 + 0.002 * (i % 4) for i in range(10)][1], 0.026000000000000002)
        values[ad.GAIN_SLOTS[2]] = 0.75                          # brush gain only: one multiplier
        out = ad.render(values, build)
        self.assertEqual(out['world.py'], ad.GAIN_ANCHORS[0] + 'x)\n            desired[2] = 0.75*np.clip(y)\n')
        (build / 'world.py.tmpl').write_text('nothing\n')
        with self.assertRaises(ValueError):                    # an anchor that is gone fails loudly
            ad.render(values, build)

    def test_delivered_package_is_the_rendered_original(self):
        self._release_or_skip()
        tmp_path = self._tmp_path()
        out = ad.original_package(tmp_path / 'orig')
        for n in ad.TEMPLATES:
            self.assertEqual((out / n).read_bytes(), (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_bytes())
            ast.parse((out / n).read_text())

    def test_public_form_has_no_parameter_list(self):
        rel = self._release_or_skip()
        overrides, omit = ad.public_form()
        public = rel.public
        self.assertLessEqual(set(ad.OMIT_FILES), set(omit))
        self.assertTrue(any(o.startswith('caesrbench/tasks/c4_common/') for o in omit))
        self.assertFalse(set(omit) & set(overrides))
        delivered = {p.relative_to(public).as_posix(): p for p in public.rglob('*') if p.is_file()}
        for o in omit:
            delivered.pop(o, None)
        delivered.update(overrides)
        names = set(delivered)
        self.assertTrue(f'{ad.PACKAGE_DIR}/model.py' in names and f'{ad.PACKAGE_DIR}/world.py' in names)
        self.assertFalse(any(n.endswith(('schema.py', 'field_api.py', 'field_contract.json',
                                         'original_parameters.json')) for n in names))
        hits = []
        for rel_name, path in delivered.items():
            if Path(rel_name).suffix not in ('.md', '.txt', '.json', '.py') or rel_name == 'package_manifest.json':
                continue
            text = Path(path).read_text(errors='ignore')
            for w in FORBIDDEN + tuple(FIELD_WORDS):
                if w in text:
                    hits.append((rel_name, w))
            if COUNT.search(text):
                hits.append((rel_name, COUNT.search(text).group(0)))
        self.assertFalse(hits, hits)
        model = Path(delivered[f'{ad.PACKAGE_DIR}/model.py']).read_text()
        world = Path(delivered[f'{ad.PACKAGE_DIR}/world.py']).read_text()
        self.assertTrue('def scene_xml(sequence=' in model and 'values' not in world)
        self.assertTrue("def __init__(self, sequence='s01'" in world and 'def edit(' not in world)
        cfg = json.loads(Path(overrides['instruction_config.json']).read_text())
        self.assertTrue(cfg['submission_path'] == '/work/submission/sim/' and 'contract_sha256' not in cfg)
        task = Path(overrides['TASK.md']).read_text()
        self.assertTrue('/work/submission/sim/' in task and '5 times' in task)

    def test_package_manifest_lists_exactly_the_delivered_files(self):
        rel = self._release_or_skip()
        overrides, omit = ad.public_form()
        files = {p.relative_to(rel.public).as_posix(): p for p in rel.public.rglob('*') if p.is_file()}
        for o in omit:
            files.pop(o, None)
        files.update(overrides)
        man = json.loads(Path(files[ad.MANIFEST]).read_text())
        want = {k: hashlib.sha256(Path(v).read_bytes()).hexdigest() for k, v in files.items() if k != ad.MANIFEST}
        self.assertEqual(man['files'], want)

    def test_runner_parallel_width_is_the_adapter_attribute(self):
        self.assertIn(f'\nPAR = {ad.MAX_PARALLEL}\n', ad.RUNNER)
        self.assertIn(f'\nTOTAL = {ad.TOTAL_SECONDS_LIMIT}\n', ad.RUNNER)
        self.assertIn('len(running) < PAR', ad.RUNNER)

    def test_renderer_copies_differ_from_the_release_only_in_number_form(self):
        rel = self._release_or_skip()
        from caesrbench.agentpod.tasks import c4_source_trial
        tmp_path = self._tmp_path()
        for n in ad.NORMALISED:
            fresh = tmp_path / n
            shutil.copyfile(rel.public / ad.PACKAGE_DIR / n, fresh)
            c4_source_trial.normalize_literals(fresh)
            self.assertEqual(fresh.read_bytes(), (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_bytes(), n)

    def test_delivered_number_literals_have_one_form(self):
        self._release_or_skip()
        from caesrbench.agentpod.tasks import c4_source_trial
        overrides, omit = ad.public_form()
        self.assertEqual(c4_source_trial.delivered_literal_problems(ad, overrides, ad.release().public, omit), [])
        self.assertEqual(c4_source_trial.missing_import_problems(ad.release().public, overrides, omit), [])
        self.assertIn('c4_metric.json', omit)
        self.assertNotIn('c4_metric.json', overrides)
        # numbers inside strings and comments (XML attributes) as well: every decimal is repr(value)
        num = re.compile(r'(?<![\w.])(?:\d+\.\d*|\.\d+|\d+(?=[eE][-+]?\d))(?:[eE][-+]?\d+)?(?![\w.])')
        for rel_name, path in overrides.items():
            if rel_name.endswith('.py'):
                for tok in num.findall(Path(path).read_text()):
                    self.assertEqual(tok, repr(float(tok)), (rel_name, tok))
                    digits = tok.split('e')[0].replace('.', '').replace('-', '').strip('0')
                    self.assertLessEqual(len(digits), 9, (rel_name, tok))

    def test_sequences_conform_when_present(self):
        if not ad.sequences_file().is_file():
            self.skipTest('private sequence file not on this machine')
        from caesrbench.agentpod.tasks import c4_source_trial
        self.assertEqual(c4_source_trial.interface_problems(ad), [])
        frames, wins, limits = ad.expected_frames(), ad.scored_windows(), ad.sequence_seconds_limits()
        self.assertTrue(len(frames) == len(wins) == len(limits) >= 10)
        self.assertTrue(all(0 <= w[0] < w[1] <= f for w, f in zip(wins, frames)))
        self.assertTrue(all(f <= 501 for f in frames) and all(x >= 60 for x in limits))
        self.assertEqual(len(set(frames)), 1)            # uniform length, independent of the truth
        data = json.loads(ad.sequences_bytes())
        self.assertTrue(set(data) == {'sequences'} and all(set(x) == {'start', 'actions'} for x in data['sequences']))
        self.assertFalse(c4_source_trial.FORBIDDEN_SEQUENCE_KEYS.search(
            ' '.join(k for x in data['sequences'] for k in x)))


if __name__ == '__main__':
    unittest.main()
