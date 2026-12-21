"""D10 second version ("v2").

Two forms, chosen by the pin file's ``cases``:

* ``cases: 1`` (the default): ONE changed world per task; the session form
  is the frozen release's single-case form (one file, old validation, old public-check, judging
  against the tree's own private case) with the v2 tree as the source and ``overrides/D10.N.v2/``
  as the texts (:class:`TestSingleCase`, :class:`TestSingleCaseProbe`, :class:`TestTexts`);
* ``cases: 3`` (earlier the same day, kept but unused by default): three hidden cases in one
  session, three submission files, mean of the three case scores (the other classes, each with an
  explicit ``cases: 3`` pin).

Also: :mod:`c4_d10_cases` (source ``v2`` default / ``release``, pins, no silent fallback),
``c4_entry.py`` with a D10 case table, ``validate`` of several files, ``d10_case_file``, and
:mod:`c4_public_manifest` for v2 trees.

The real single-case trees do not exist when this is written. The frozen release stands in for the
v2 tree; private values are never read: case tables are generated here from values drawn in the
test, and the single-case judgment runs on a probe tree built by the v2 builder from the frozen
D10.5 with a synthetic private case (deleted afterwards). D10.1 runs with the frozen contract (10
editable parameters; the real v2 tree carries the 33-parameter contract). Model-free, no cluster;
the release tests skip when the C4 releases are absent. unittest; runs under pytest too.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_d10_cases, c4_host, c4_public_manifest as pm, c4_release, d10  # noqa: E402

TASKS = ('D10.1', 'D10.2', 'D10.3', 'D10.4', 'D10.5')
RELEASES = c4_release.releases_root()
HAVE_RELEASES = all((RELEASES / f'{t}.descriptor.json').is_file() for t in TASKS)
ORIGINAL_ONLY_SCORE = 4.7619          # one case answered with its three fields at their original values


def contract(task: str) -> dict:
    return json.loads((c4_release.release(task).public / 'field_contract.json').read_text())


def draw_case(task: str, rng: random.Random) -> list:
    """Three changed fields (positive log-ratio scalars of the contract's first entries) with
    values drawn here: original times a factor in [1.3, 2.0] or its inverse."""
    fields = [f for f in contract(task)['fields'][:12]
              if f['shape'] == [] and f['precision_units'] == 'log-ratio' and f['original'] > 0]
    out = []
    for f in rng.sample(fields, 3):
        factor = rng.uniform(1.3, 2.0)
        out.append({k: f[k] for k in ('element', 'change_type', 'field')}
                   | {'estimate': f['original'] * (factor if rng.random() < 0.5 else 1 / factor)})
    return out


def originals(task: str, records: list) -> list:
    by = {(f['element'], f['change_type'], f['field']): f['original'] for f in contract(task)['fields']}
    return [dict(r, estimate=by[(r['element'], r['change_type'], r['field'])]) for r in records]


def copy_v2_overrides(root: Path, tasks=TASKS, *, manifest: bool = False, stand_in: bool = True) -> Path:
    """Temporary copies of ``overrides/D10.N.v2/`` under ``root`` (the committed files are never
    changed). ``manifest``: keep the generated hash manifest (else the copy has none, the state
    before the trees were built). ``stand_in``: the copy's instruction_config.json takes the
    non-text keys of the frozen release, the stand-in for the v2 tree (the committed override
    carries the built tree's, e.g. a new contract_sha256 for D10.1 and D10.3)."""
    for task in tasks:
        dst = root / f'{task}.v2'
        shutil.copytree(d10.override_dir(task, v2=True), dst)
        if not manifest:
            (dst / d10.PUBLIC_MANIFESTS[task]).unlink(missing_ok=True)
        cfg = dst / 'instruction_config.json'
        if stand_in and cfg.is_file():
            over = json.loads(cfg.read_text())
            tree = json.loads((c4_release.release(task).public / 'instruction_config.json').read_text())
            over = {k: (v if k in c4_d10_cases.INSTRUCTION_TEXT_KEYS else tree[k]) for k, v in over.items()}
            cfg.write_text(json.dumps(over, indent=2, ensure_ascii=False) + '\n')
    return root


def real_trees_present() -> bool:
    """The real v2 trees and case tables are on this machine and pinned (no patching)."""
    try:
        for task in TASKS:
            c4_d10_cases.selection(task, 'v2')
        return True
    except (OSError, ValueError, c4_release.ReleaseError):
        return False


class V2Env(unittest.TestCase):
    """A temporary pin file and case-table directory; the frozen release stands in for the v2 tree."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d10v2-')
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        m = c4_d10_cases
        saved = (m.PIN_FILE, m.WORKSPACE, m.REPO, m.v2_releases_root, os.environ.pop(m.SOURCE_ENV, None))

        def restore():
            m.PIN_FILE, m.WORKSPACE, m.REPO, m.v2_releases_root, env = saved
            os.environ.pop(m.SOURCE_ENV, None)
            if env is not None:
                os.environ[m.SOURCE_ENV] = env
        self.addCleanup(restore)
        m.WORKSPACE = m.REPO = self.tmp
        m.PIN_FILE = self.tmp / 'pins.json'
        m.v2_releases_root = lambda data=None: RELEASES
        self.write_pins({})
        self.n = 0

    CASES_FORM = 3            # the three-case form unless a class says otherwise

    def write_pins(self, tasks, **kw):
        data = {'schema': c4_d10_cases.SCHEMA, 'directory': 'v2', 'cases': self.CASES_FORM, 'tasks': tasks}
        data.update(kw)
        c4_d10_cases.PIN_FILE.write_text(json.dumps(data))

    def call(self, task, command, payload, timeout=None):
        self.n += 1
        rel = c4_release.release(task)
        return c4_host.run_entry(rel, command, {'release': str(rel.root), 'task_id': task, **payload},
                                 self.tmp / 'calls' / f'{self.n:03d}-{command}', timeout=timeout)

    def make_tables(self, task, seed=7):
        """Three synthetic case tables of ``task`` (values drawn here) in the stand-in directory,
        pinned; returns the three truth record lists."""
        rng = random.Random(f'{task}-{seed}')
        truths, pins = [], {}
        for k in c4_d10_cases.CASES:
            records = draw_case(task, rng)
            out = self.call(task, 'd10_case_file', {'case_id': f'{task}-t{seed}-{k}', 'records': records},
                            timeout=300)
            self.assertTrue(out['ok'], out)
            data = (json.dumps(out['table'], indent=2, sort_keys=True) + '\n').encode()
            path = c4_d10_cases.table_path(task, k)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o600)
            pins[f'case_{k}'] = hashlib.sha256(data).hexdigest()
            truths.append(records)
        tasks = json.loads(c4_d10_cases.PIN_FILE.read_text())['tasks']
        tasks[task] = {'release_sha256': c4_release.release(task).release_sha256, 'case_tables': pins}
        self.write_pins(tasks)
        return truths

    def submission(self, task, per_case, name='sub'):
        sub = self.tmp / name / 'submission'
        for k, records in zip(c4_d10_cases.CASES, per_case):
            if records is None:
                continue
            (sub / f'case_{k}').mkdir(parents=True, exist_ok=True)
            data = records if isinstance(records, bytes) else json.dumps(records).encode()
            (sub / f'case_{k}' / d10.SUBMISSION_FILES[task]).write_bytes(data)
        sub.mkdir(parents=True, exist_ok=True)
        return sub


# --------------------------------------------------------------------------- source and pins
class TestSource(V2Env):
    def test_sources_and_no_silent_fallback(self):
        m = c4_d10_cases
        self.assertEqual(m.source_setting(), 'v2')                    # the default
        os.environ[m.SOURCE_ENV] = 'release'
        self.assertEqual(m.source_setting(), 'release')
        self.assertEqual(m.source_setting('v2'), 'v2')               # the argument wins
        os.environ[m.SOURCE_ENV] = 'newest'
        with self.assertRaises(ValueError):
            m.source_setting()
        os.environ.pop(m.SOURCE_ENV)
        with self.assertRaisesRegex(ValueError, 'no pinned v2 release'):
            m.selection('D10.2')                                     # not pinned: no fallback
        with self.assertRaises(ValueError):
            m.selection('D11.1', 'v2')
        pin = {'release_sha256': 'a' * 64, 'case_tables': {f'case_{k}': 'b' * 64 for k in m.CASES}}
        self.write_pins({'D10.2': pin})
        m.v2_releases_root = lambda data=None: self.tmp / 'none'
        with self.assertRaisesRegex(FileNotFoundError, 'not on this machine'):
            m.selection('D10.2')                                     # pinned, tree absent
        self.write_pins({'D10.2': dict(pin, case_tables={'case_1': 'b' * 64})})
        with self.assertRaisesRegex(ValueError, 'malformed'):
            m.selection('D10.2')
        self.write_pins({}, directory='../x')
        with self.assertRaises(ValueError):
            m.pins()
        self.write_pins({}, schema='other')
        with self.assertRaises(ValueError):
            m.pins()
        for bad in (2, None, True, '1'):
            self.write_pins({}, cases=bad)
            with self.assertRaisesRegex(ValueError, 'cases must be'):
                m.pins()

    def test_single_case_pins(self):
        """cases: 1: a pin is release_sha256 + case (1-3), nothing else; no fallback either."""
        m = c4_d10_cases
        good = {'release_sha256': 'a' * 64, 'case': 2}
        for pin in ({'release_sha256': 'a' * 64}, dict(good, case=4), dict(good, case=True), dict(good, case='2'),
                    dict(good, case_tables={f'case_{k}': 'b' * 64 for k in m.CASES}),
                    dict(good, release_sha256='A' * 64)):
            self.write_pins({'D10.2': pin}, cases=1)
            with self.assertRaisesRegex(ValueError, 'malformed', msg=pin):
                m.selection('D10.2')
        self.write_pins({}, cases=1)
        with self.assertRaisesRegex(ValueError, 'no pinned v2 release'):
            m.selection('D10.2')
        self.write_pins({'D10.2': good}, cases=1)
        m.v2_releases_root = lambda data=None: self.tmp / 'none'
        with self.assertRaisesRegex(FileNotFoundError, 'not on this machine'):
            m.selection('D10.2')
        # a three-case pin (tables) under cases: 3 may carry a case index too; under cases: 1 a
        # table pin is malformed (checked above)

    def test_tracked_pin_file(self):
        """The tracked pins: the single-case form, the d10-v4 (count-hidden) directory, no case tables, no values."""
        data = json.loads(Path(c4_d10_cases.__file__).with_name('c4_d10_cases.json').read_text())
        self.assertEqual(data['schema'], c4_d10_cases.SCHEMA)
        self.assertEqual(data['cases'], 1)
        self.assertEqual(data['directory'], '.cache/harbor/agentpod/c4-private/d10-v4')
        self.assertTrue(set(data['tasks']) <= set(TASKS))
        for pin in data['tasks'].values():
            self.assertEqual(set(pin), {'release_sha256', 'case'})
            self.assertIn(pin['case'], c4_d10_cases.CASES)
        self.assertNotIn('estimate', json.dumps(data))
        self.assertNotIn('case_tables', json.dumps(data))


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestSelection(V2Env):
    def test_release_source_is_the_frozen_release(self):
        sel = c4_d10_cases.selection('D10.3', 'release')
        self.assertEqual(sel.release.root, c4_release.release('D10.3').root)
        self.assertIsNone(sel.tables)
        self.assertFalse(sel.v2)
        self.assertEqual((sel.cases, sel.case), (1, None))
        self.assertEqual(sel.forbidden_roots(), [])

    def test_v2_selection_and_pins(self):
        m = c4_d10_cases
        pins = {'release_sha256': c4_release.release('D10.5').release_sha256,
                'case_tables': {f'case_{k}': 'c' * 64 for k in m.CASES}}
        self.write_pins({'D10.5': pins})
        with self.assertRaisesRegex(FileNotFoundError, 'case table'):
            m.selection('D10.5')                                     # tables absent
        for k in m.CASES:
            p = m.table_path('D10.5', k)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f'{{"k": {k}}}\n')
        sel = m.selection('D10.5')
        self.assertTrue(sel.v2)
        self.assertEqual((sel.cases, sel.case), (3, None))
        self.assertEqual([t['case'] for t in sel.tables], [1, 2, 3])
        self.assertEqual(sel.case_table(2), {'path': str(m.table_path('D10.5', 2)), 'sha256': 'c' * 64})
        self.assertEqual(sel.forbidden_roots(), [self.tmp / 'v2' / 'case-tables'])
        # the pins computed from the trees on disk, written by the CLI; --check then passes
        import contextlib
        import io
        quiet = contextlib.redirect_stdout(io.StringIO())
        with quiet:
            self.assertEqual(m.main(['--check', '--task', 'D10.5']), 1)
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):   # single-case form only
                m.main(['--write', '--task', 'D10.5', '--case', 'D10.5=1'])
            self.assertEqual(m.main(['--write', '--task', 'D10.5']), 0)
        written = json.loads(m.PIN_FILE.read_text())['tasks']['D10.5']
        self.assertEqual(written['case_tables']['case_2'],
                         hashlib.sha256(m.table_path('D10.5', 2).read_bytes()).hexdigest())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.main(['--check', '--task', 'D10.5']), 0)
        # a release.json that differs from its pin
        self.write_pins({'D10.5': dict(written, release_sha256='0' * 64)})
        with self.assertRaisesRegex(ValueError, 'differs from its pin'):
            m.selection('D10.5')
        # a linked table is not a table
        self.write_pins({'D10.5': written})
        p = m.table_path('D10.5', 3)
        p.unlink()
        p.symlink_to(m.table_path('D10.5', 1))
        with self.assertRaises(FileNotFoundError):
            m.selection('D10.5')


# --------------------------------------------------------------------------- entry script
@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestEntry(V2Env):
    def test_case_file_and_judge_with_table(self):
        task = 'D10.2'
        truths = self.make_tables(task)
        table = c4_d10_cases.selection(task).case_table(1)
        data = json.loads(Path(table['path']).read_text())
        self.assertEqual(data['version'], 'c4-agent-cases-v1')
        self.assertEqual(len(data['cases']), 1)
        self.assertEqual(data['task_id'], task)
        f = self.tmp / 'sub.json'
        f.write_text(json.dumps(truths[0]))
        out = self.call(task, 'judge', {'file': str(f), 'work_dir': str(self.tmp / 'j1'), 'case_table': table})
        self.assertTrue(out['ok'], out)
        self.assertAlmostEqual(out['score'], 100.0, places=6)
        self.assertEqual(out['case_id'], f'{task}-t7-1')
        # the bytes must be the pinned ones
        with self.assertRaisesRegex(c4_host.C4HostError, 'differs from its pin'):
            self.call(task, 'judge', {'file': str(f), 'work_dir': str(self.tmp / 'j2'),
                                      'case_table': dict(table, sha256='0' * 64)})
        # another task's table is not bound to this package
        with self.assertRaises(c4_host.C4HostError):
            self.call('D10.5', 'judge', {'file': str(f), 'work_dir': str(self.tmp / 'j3'), 'case_table': table})
        # a file inside the release is refused
        rel = c4_release.release(task)
        with self.assertRaisesRegex(c4_host.C4HostError, 'outside the release'):
            self.call(task, 'judge', {'file': str(f), 'work_dir': str(self.tmp / 'j4'), 'case_table': {
                'path': str(rel.private_cases), 'sha256': hashlib.sha256(rel.private_cases.read_bytes()).hexdigest()}})
        # a D11 task takes no case table
        with self.assertRaisesRegex(c4_host.C4HostError, 'D10 and D12'):
            self.call('D11.1', 'judge', {'file': str(f), 'work_dir': str(self.tmp / 'j5'), 'case_table': table})
        # an unchanged field is not a case
        with self.assertRaises(c4_host.C4HostError):
            self.call(task, 'd10_case_file', {'case_id': 'x', 'records': originals(task, truths[0])}, timeout=300)

    def test_validate_several_files(self):
        task = 'D10.4'
        good = self.tmp / 'a.json'
        good.write_text(json.dumps(draw_case(task, random.Random(3))))
        bad = self.tmp / 'b.json'
        bad.write_text('[]')
        out = self.call(task, 'validate', {'files': [str(good), str(good), str(good)]})
        self.assertTrue(out['ok'], out)
        self.assertEqual(len(out['results']), 3)
        out = self.call(task, 'validate', {'files': [str(good), str(bad), str(good)]})
        self.assertFalse(out['ok'])
        self.assertEqual(out['failed_index'], 1)


# --------------------------------------------------------------------------- d10 v2 form
@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestValidation(V2Env):
    def test_three_files_accepted_and_failures_name_the_case(self):
        for task in TASKS:
            with self.subTest(task=task):
                pins = {'release_sha256': c4_release.release(task).release_sha256,
                        'case_tables': {f'case_{k}': 'd' * 64 for k in c4_d10_cases.CASES}}
                for k in c4_d10_cases.CASES:
                    p = c4_d10_cases.table_path(task, k)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text('{}\n')                      # validation never reads a table
                tasks = json.loads(c4_d10_cases.PIN_FILE.read_text())['tasks']
                self.write_pins(dict(tasks, **{task: pins}))
                rng = random.Random(task)
                cases = [draw_case(task, rng) for _ in range(3)]
                cases[1] = originals(task, cases[1])                    # an unsolved case: originals
                sub = self.submission(task, cases, name=f'{task}-ok')
                (sub / d10.SUBMISSION_FILES[task]).write_text('ignored')  # a top-level file is ignored
                self.assertEqual(d10.validate_d10(task, sub), (True, d10.ACCEPTED_V2))
                ok, reason = d10.validate_d10(task, self.submission(task, [cases[0], None, cases[2]],
                                                                    name=f'{task}-missing'))
                self.assertFalse(ok)
                self.assertTrue(reason.startswith('case 2:'), reason)
                self.assertIn(f'case_2/{d10.SUBMISSION_FILES[task]}', reason)
                ok, reason = d10.validate_d10(task, self.submission(task, [cases[0], cases[1], b'{"x": 1}'],
                                                                    name=f'{task}-bad'))
                self.assertFalse(ok)
                self.assertTrue(reason.startswith('case 3 ('), reason)
                self.assertNotIn('Traceback', reason)

    def test_link_is_refused(self):
        task = 'D10.3'
        self.write_pins({task: {'release_sha256': c4_release.release(task).release_sha256,
                                'case_tables': {f'case_{k}': 'd' * 64 for k in c4_d10_cases.CASES}}})
        for k in c4_d10_cases.CASES:
            p = c4_d10_cases.table_path(task, k)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('{}\n')
        cases = [draw_case(task, random.Random(k)) for k in range(3)]
        sub = self.submission(task, cases)
        target = sub / 'case_1' / 'diagnosis.json'
        real = self.tmp / 'real.json'
        real.write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to(real)
        ok, reason = d10.validate_d10(task, sub)
        self.assertFalse(ok)
        self.assertIn('case 1:', reason)
        self.assertIn('link', reason)

    def test_release_form_unchanged(self):
        task = 'D10.5'
        sub = self.tmp / 'old' / 'submission'
        sub.mkdir(parents=True)
        (sub / 'diagnosis.json').write_text(json.dumps(draw_case(task, random.Random(1))))
        self.assertEqual(d10.validate_d10(task, sub, source='release'), (True, d10.ACCEPTED))
        ok, reason = d10.validate_d10(task, self.submission(task, [draw_case(task, random.Random(1))] * 3),
                                      source='release')
        self.assertFalse(ok)
        self.assertIn('/work/submission/diagnosis.json is missing', reason)


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestEvaluation(V2Env):
    def evaluate(self, task, sub, name):
        return asyncio.run(d10.D10Evaluation(task, case_source='v2').evaluate(sub, self.tmp / 'runs' / name))

    def test_mean_of_three_cases(self):
        for task in ('D10.2', 'D10.1'):          # D10.1 with the frozen contract (see the module note)
            with self.subTest(task=task):
                truths = self.make_tables(task)
                sel = c4_d10_cases.selection(task)
                res = self.evaluate(task, self.submission(task, truths, name=f'{task}-exact'), f'{task}-exact')
                self.assertTrue(res['ok'], res.get('error'))
                self.assertAlmostEqual(res['score'], 100.0, places=6)
                self.assertEqual(res['case_source'], 'v2')
                self.assertEqual(res['release_sha256'], sel.release.release_sha256)
                self.assertEqual(res['case_table_sha256'], [t['sha256'] for t in sel.tables])
                self.assertEqual([c['case'] for c in res['cases']], [1, 2, 3])
                self.assertEqual([c['case_id'] for c in res['cases']], [f'{task}-t7-{k}' for k in (1, 2, 3)])
                for c in res['cases']:
                    self.assertEqual(c['status'], 'completed')
                    self.assertTrue(Path(c['report']).is_file())
                    self.assertTrue(Path(c['report']).is_relative_to(self.tmp / 'runs' / f'{task}-exact'))
                saved = json.loads((self.tmp / 'runs' / f'{task}-exact' / 'evaluation.json').read_text())
                self.assertEqual(saved['score'], res['score'])
                self.assertEqual(len(saved['cases']), 3)
                # every case answered with its original values
                res = self.evaluate(task, self.submission(task, [originals(task, t) for t in truths], name=f'{task}-o'),
                                    f'{task}-o')
                self.assertTrue(res['ok'], res.get('error'))
                self.assertAlmostEqual(res['score'], ORIGINAL_ONLY_SCORE, places=4)
                # a mixture: the mean of the three case scores
                mixed = [truths[0], originals(task, truths[1]), truths[2]]
                res = self.evaluate(task, self.submission(task, mixed, name=f'{task}-m'), f'{task}-m')
                self.assertAlmostEqual(res['score'], (200 + ORIGINAL_ONLY_SCORE) / 3, places=3)
                self.assertEqual([round(c['score'], 4) for c in res['cases']], [100.0, ORIGINAL_ONLY_SCORE, 100.0])
                # one case's file holds another case's answer: that case alone loses
                swapped = [truths[0], truths[2], truths[2]]
                res = self.evaluate(task, self.submission(task, swapped, name=f'{task}-s'), f'{task}-s')
                self.assertTrue(res['ok'], res.get('error'))
                self.assertLess(res['cases'][1]['score'], 100.0)
                self.assertAlmostEqual(res['cases'][2]['score'], 100.0, places=6)

    def test_no_score_without_all_cases(self):
        task = 'D10.2'
        truths = self.make_tables(task)
        res = self.evaluate(task, self.submission(task, [truths[0], None, truths[2]]), 'missing')
        self.assertFalse(res['ok'])
        self.assertIsNone(res['score'])
        self.assertIn('case 2', res['error'])
        self.assertEqual(res['cases'], [])                             # nothing judged
        # a table that differs from its pin: refused, no score
        tasks = json.loads(c4_d10_cases.PIN_FILE.read_text())['tasks']
        tasks[task]['case_tables']['case_2'] = '0' * 64
        self.write_pins(tasks)
        res = self.evaluate(task, self.submission(task, truths, name='pin'), 'pin')
        self.assertFalse(res['ok'])
        self.assertIsNone(res['score'])
        self.assertIn('case 2', res['error'])
        self.assertIn('differs from its pin', res['error'])
        self.assertEqual(res['cases'][0]['status'], 'completed')
        self.assertTrue(json.loads((self.tmp / 'runs' / 'pin' / 'evaluation.json').read_text())['score'] is None)
        # not pinned at all: no score, never the frozen case instead
        self.write_pins({})
        res = self.evaluate(task, self.submission(task, truths, name='unpinned'), 'unpinned')
        self.assertFalse(res['ok'])
        self.assertIn('no pinned v2 release', res['error'])

    def test_release_evaluation_has_one_file(self):
        task = 'D10.3'
        sub = self.tmp / 'old' / 'submission'
        sub.mkdir(parents=True)
        (sub / 'diagnosis.json').write_text(json.dumps(draw_case(task, random.Random(2))))
        res = asyncio.run(d10.D10Evaluation(task, case_source='release').evaluate(sub, self.tmp / 'rel'))
        self.assertTrue(res['ok'], res.get('error'))
        self.assertEqual(res['case_source'], 'release')
        self.assertNotIn('cases', res)
        self.assertEqual(res['release']['release_sha256'], c4_release.release(task).release_sha256)


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestSpec(V2Env):
    def stand_in_overrides(self, task):
        """Copies of overrides/<task>.v2 and overrides/<task> with a stand-in manifest in the v2 copy."""
        root = copy_v2_overrides(self.tmp / 'overrides', (task,))
        shutil.copytree(d10.override_dir(task), root / task, dirs_exist_ok=True)
        (root / f'{task}.v2' / d10.PUBLIC_MANIFESTS[task]).write_text('{}\n')
        return root

    def test_v2_requires_the_generated_manifest(self):
        root = copy_v2_overrides(self.tmp / 'overrides', stand_in=False)          # copies without it
        with mock.patch.object(d10, 'OVERRIDES', root):
            for task in TASKS:
                with self.subTest(task=task):
                    name = d10.PUBLIC_MANIFESTS[task]
                    with self.assertRaisesRegex(ValueError, f'{name} missing'):
                        d10.override_files(task, v2=True)
                    (root / f'{task}.v2' / name).write_text('{}\n')
                    self.assertEqual(d10.override_files(task, v2=True)[name], root / f'{task}.v2' / name)

    def test_v2_spec(self):
        task = 'D10.1'
        self.make_tables_light(task)
        with mock.patch.object(d10, 'OVERRIDES', self.stand_in_overrides(task)):
            spec = d10.d10_task(task)
            self.assertEqual(spec.instruction_path, d10.OVERRIDES / 'D10.1.v2' / 'TASK.md')
            self.assertEqual(spec.runtime_note, d10.RUNTIME_NOTE_V2)
            self.assertIn('three submission files', spec.runtime_note)
            (public,) = [m for m in spec.materials if m.target == '/public']
            self.assertEqual(public.overrides['TASK.md'], d10.OVERRIDES / 'D10.1.v2' / 'TASK.md')
            self.assertIn('src/caesrbench/runtime/agent_time.py', public.overrides)
            host = self.tmp / 'host'
            spec.prepare_materials(host)
            self.assertIn('/work/submission/case_$k/submission.json', (host / 'bin/public-check').read_text())
            self.assertEqual(spec.evaluation.case_source, 'v2')
            old = d10.d10_task(task, 'release')
            self.assertEqual(old.instruction_path, d10.OVERRIDES / task / 'TASK.md')
            self.assertEqual(old.evaluation.case_source, 'release')
        # materials from the case-table directory or the tree's private/controller are refused
        sel = c4_d10_cases.selection(task)
        for bad in (sel.forbidden_roots()[0] / 'D10.1', sel.release.root / 'private',
                    sel.release.root / 'controller'):
            with self.assertRaises(AssertionError):
                d10.check_material_sources(sel.release, [d10.Material.dir(bad, '/x')],
                                           extra_forbidden=sel.forbidden_roots())

    def make_tables_light(self, task):
        pins = {'release_sha256': c4_release.release(task).release_sha256,
                'case_tables': {f'case_{k}': 'd' * 64 for k in c4_d10_cases.CASES}}
        for k in c4_d10_cases.CASES:
            p = c4_d10_cases.table_path(task, k)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('{}\n')
        self.write_pins({task: pins})


class TestPublicCheck(unittest.TestCase):
    def test_launcher_checks_three_files(self):
        with tempfile.TemporaryDirectory(prefix='test-d10v2-pc-') as tmp:
            tmp = Path(tmp)
            stub = tmp / 'check.sh'
            stub.write_text('#!/bin/sh\ngrep -q bad "$1" && { echo "format error"; exit 1; }\nexit 0\n')
            stub.chmod(0o755)
            for task in TASKS:
                with self.subTest(task=task):
                    text = d10.launchers(task, v2=True)['public-check']
                    self.assertEqual(d10.launchers(task)['public-check'],
                                     d10.PUBLIC_CHECK.format(name=d10.SUBMISSION_FILES[task]))
                    name = d10.SUBMISSION_FILES[task]
                    self.assertIn(f'/work/submission/case_$k/{name}', text)
                    sub = tmp / task
                    script = tmp / f'{task}.sh'
                    script.write_text(text.replace('/work/submission', str(sub)).replace(
                        '/opt/caesrbench/runtime/bin/python /public/check_submission.py', str(stub)))
                    self.assertEqual(subprocess.run(['sh', '-n', str(script)]).returncode, 0)
                    for k in (1, 3):
                        (sub / f'case_{k}').mkdir(parents=True)
                        (sub / f'case_{k}' / name).write_text('ok')
                    res = subprocess.run(['sh', str(script)], capture_output=True, text=True)
                    self.assertEqual(res.returncode, 1)
                    self.assertIn('case 2: ', res.stdout)
                    self.assertIn('missing', res.stdout)
                    self.assertIn('format only; no correctness feedback', res.stdout)
                    (sub / 'case_2').mkdir()
                    (sub / 'case_2' / name).write_text('bad')
                    res = subprocess.run(['sh', str(script)], capture_output=True, text=True)
                    self.assertEqual(res.returncode, 1)
                    self.assertIn('case 2: format check failed', res.stdout)
                    (sub / 'case_2' / name).write_text('ok')
                    res = subprocess.run(['sh', str(script)], capture_output=True, text=True)
                    self.assertEqual(res.returncode, 0, res.stdout)
                    self.assertIn('all three case files pass', res.stdout)


# --------------------------------------------------------------------------- single-case form
class SingleEnv(V2Env):
    """``cases: 1`` pins; the frozen release stands in for the v2 tree (validation, spec)."""
    CASES_FORM = 1

    def pin(self, task, case=2, sha=None):
        tasks = json.loads(c4_d10_cases.PIN_FILE.read_text())['tasks']
        tasks[task] = {'release_sha256': sha or c4_release.release(task).release_sha256, 'case': case}
        self.write_pins(tasks)

    def single(self, task, data, name='single'):
        sub = self.tmp / name / 'submission'
        sub.mkdir(parents=True)
        (sub / d10.SUBMISSION_FILES[task]).write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        return sub


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestSingleCase(SingleEnv):
    def test_selection_and_cli(self):
        import contextlib
        import io
        m = c4_d10_cases
        self.pin('D10.5', case=3)
        sel = m.selection('D10.5')
        self.assertTrue(sel.v2)
        self.assertEqual((sel.cases, sel.case, sel.tables), (1, 3, None))
        self.assertEqual(sel.release.root, c4_release.release('D10.5').root)
        self.assertEqual(sel.forbidden_roots(), [])
        self.assertFalse(m.case_tables_root().exists())                 # never looked for
        self.write_pins({'D10.5': {'release_sha256': '0' * 64, 'case': 1}})
        with self.assertRaisesRegex(ValueError, 'differs from its pin'):
            m.selection('D10.5')
        self.write_pins({})
        quiet = contextlib.redirect_stdout(io.StringIO())
        with quiet:
            self.assertEqual(m.main(['--write', '--task', 'D10.5']), 1)  # no case index: refused
        self.assertEqual(json.loads(m.PIN_FILE.read_text())['tasks'], {})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.main(['--write', '--task', 'D10.5', '--case', 'D10.5=2']), 0)
        rel_sha = c4_release.release('D10.5').release_sha256
        data = json.loads(m.PIN_FILE.read_text())
        self.assertEqual(data['tasks'], {'D10.5': {'release_sha256': rel_sha, 'case': 2}})
        self.assertEqual((data['cases'], data['directory']), (1, 'v2'))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.main(['--check', '--task', 'D10.5']), 0)
            self.assertEqual(m.main(['--write', '--task', 'D10.5']), 0)   # keeps the pinned index
            self.assertEqual(m.main(['--write', '--task', 'D10.5', '--case', 'D10.5=3']), 0)
        self.assertEqual(json.loads(m.PIN_FILE.read_text())['tasks']['D10.5']['case'], 3)
        for argv in (['--write', '--case', 'D10.5=4'], ['--write', '--case', 'D10.5'], ['--check', '--case', 'D10.5=1'],
                     ['--write', '--case', 'D10.5=1', '--case', 'D10.5=2'], ['--write', '--case', 'D11.1=1']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                m.main(argv)

    def test_one_file_old_validation(self):
        for task in TASKS:
            with self.subTest(task=task):
                self.pin(task)
                name = d10.SUBMISSION_FILES[task]
                rng = random.Random(task)
                sub = self.single(task, draw_case(task, rng), name=f'{task}-ok')
                self.assertEqual(d10.validate_d10(task, sub), (True, d10.ACCEPTED))
                self.assertEqual(d10.validate_d10(task, self.single(task, originals(task, draw_case(task, rng)),
                                                                    name=f'{task}-o')), (True, d10.ACCEPTED))
                missing = self.tmp / f'{task}-missing' / 'submission'
                missing.mkdir(parents=True)
                self.assertEqual(d10.validate_d10(task, missing), (
                    False, f'/work/submission/{name} is missing or not a regular file (a link is not accepted)'))
                # the three-case layout is not this form's submission
                three = self.submission(task, [draw_case(task, rng)] * 3, name=f'{task}-three')
                ok, reason = d10.validate_d10(task, three)
                self.assertFalse(ok)
                self.assertIn(f'/work/submission/{name} is missing', reason)
                ok, reason = d10.validate_d10(task, self.single(task, b'{"x": 1}', name=f'{task}-bad'))
                self.assertFalse(ok)
                self.assertNotIn('Traceback', reason)
                self.assertNotIn('case ', reason)

    def test_spec_is_the_frozen_form_with_v2_sources(self):
        task = 'D10.1'
        self.pin(task)
        root = copy_v2_overrides(self.tmp / 'overrides', (task,))
        shutil.copytree(d10.override_dir(task), root / task, dirs_exist_ok=True)
        (root / f'{task}.v2' / d10.PUBLIC_MANIFESTS[task]).write_text('{}\n')
        with mock.patch.object(d10, 'OVERRIDES', root):
            spec = d10.d10_task(task)
            self.assertEqual(spec.instruction_path, root / 'D10.1.v2' / 'TASK.md')
            self.assertEqual(spec.runtime_note, d10.RUNTIME_NOTE)
            (public,) = [m for m in spec.materials if m.target == '/public']
            self.assertEqual(public.overrides['TASK.md'], root / 'D10.1.v2' / 'TASK.md')
            self.assertEqual(public.overrides['manifest.json'], root / 'D10.1.v2' / 'manifest.json')
            self.assertIn('src/caesrbench/runtime/agent_time.py', public.overrides)
            host = self.tmp / 'host'
            spec.prepare_materials(host)
            self.assertEqual((host / 'bin/public-check').read_text(),
                             d10.PUBLIC_CHECK.format(name='submission.json'))
            self.assertEqual(spec.evaluation.case_source, 'v2')
            self.assertIn('one case (case 2)', spec.notes)
            (root / 'D10.1.v2' / 'manifest.json').unlink()
            with self.assertRaisesRegex(ValueError, 'manifest.json missing'):
                d10.d10_task(task)                                       # the generated manifest is required
        sel = c4_d10_cases.selection(task)
        for bad in (sel.release.root / 'private', sel.release.root / 'controller'):
            with self.assertRaises(AssertionError):
                d10.check_material_sources(sel.release, [d10.Material.dir(bad, '/x')],
                                           extra_forbidden=sel.forbidden_roots())


PROBE_TASK = 'D10.5'
PROBE: dict = {}


def _chmod_writable(root: Path):
    for dirpath, dirnames, _ in os.walk(root):
        for d in dirnames:
            p = Path(dirpath) / d
            if not p.is_symlink():
                p.chmod(0o700)
    root.chmod(0o700)


def build_probe(base: Path) -> dict:
    """A v2 tree of D10.5 built by the v2 builder from the frozen release with exactly one change:
    a synthetic one-case private file (three fields, values drawn here; sealed by the builder)."""
    from caesrbench.agentpod.tasks import c4_d10_v2_build as vb
    task = PROBE_TASK
    rel = c4_release.release(task)
    c = rel.static_config['c4_publication']
    rng = random.Random(int.from_bytes(os.urandom(8), 'big'))
    fields = [f for f in contract(task)['fields'] if f['shape'] == [] and f['precision_units'] == 'log-ratio'
              and f['submission_domain']['kind'] == 'positive']
    truth, original = [], []
    for f in rng.sample(fields, 3):
        ident = dict(element=f['element'], change_type=f['change_type'], field=f['field'])
        truth.append(dict(ident, estimate=float(f['original']) * math.exp(rng.uniform(0.15, 0.6) * rng.choice((-1, 1)))))
        original.append(dict(ident, estimate=f['original']))
    binding = vb.case_binding(rel.root)
    body = dict(task_id=task, task_version=binding['task_version'], contract_sha256=binding['contract_sha256'],
                model_sha256=binding['model_sha256'], case_id=f'{task}-single-probe', records=truth)
    case = dict(version='c4-agent-cases-v1', task_id=task, public_manifest_sha256=binding['public_manifest_sha256'],
                cases=[dict(id=f'{task}-single-probe', truth=dict(body, snapshot_sha256='0' * 64))])
    ov = base / 'overlay'
    private_rel = Path(c['private_cases']['root']).relative_to(rel.root).as_posix() + '/' + c['private_cases']['file']
    (ov / 'files' / private_rel).parent.mkdir(parents=True)
    (ov / 'files' / private_rel).write_text(json.dumps(case, indent=2) + '\n')
    (ov / 'overlay.json').write_text(json.dumps({'task': task, 'note': 'unit-test single-case probe'}) + '\n')
    out = base / 'releases'
    out.mkdir()
    record = vb.build(task, ov, out, RELEASES)
    return dict(out=out, release_sha256=record['release_sha256'], truth=truth, original=original)


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestSingleCaseProbe(SingleEnv):
    """Judging in the single-case v2 form against a v2 tree's own private case (the probe tree)."""

    @classmethod
    def setUpClass(cls):
        PROBE['base'] = Path(tempfile.mkdtemp(prefix='test-d10v2-probe-'))
        try:
            PROBE.update(build_probe(PROBE['base']))
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        base = PROBE.pop('base', None)
        PROBE.clear()
        if base is not None and base.exists():
            _chmod_writable(base)
            shutil.rmtree(base)

    def setUp(self):
        super().setUp()
        c4_d10_cases.v2_releases_root = lambda data=None: PROBE['out']
        self.pin(PROBE_TASK, case=2, sha=PROBE['release_sha256'])

    def evaluate(self, sub, name):
        return asyncio.run(d10.D10Evaluation(PROBE_TASK, case_source='v2').evaluate(sub, self.tmp / 'runs' / name))

    def test_judged_against_the_trees_own_case(self):
        task, name = PROBE_TASK, d10.SUBMISSION_FILES[PROBE_TASK]
        sel = c4_d10_cases.selection(task)
        self.assertEqual(sel.release.root, PROBE['out'] / task)
        self.assertNotEqual(sel.release.release_sha256, c4_release.release(task).release_sha256)
        self.assertEqual(d10.validate_d10(task, self.single(task, PROBE['truth'], name='v')), (True, d10.ACCEPTED))
        res = self.evaluate(self.single(task, PROBE['truth'], name='exact'), 'exact')
        self.assertTrue(res['ok'], res.get('error'))
        self.assertAlmostEqual(res['score'], 100.0, places=6)
        self.assertEqual(res['status'], 'completed')
        self.assertEqual((res['case_source'], res['cases'], res['case']), ('v2', 1, 2))
        self.assertEqual(res['release_sha256'], PROBE['release_sha256'])
        self.assertEqual(res['release'], {'root': str(PROBE['out'] / task), 'release_sha256': PROBE['release_sha256']})
        self.assertEqual(res['submission_file'], name)
        self.assertIsInstance(res['submission_sha256'], str)
        for k in ('case_table_sha256', 'submission_files'):
            self.assertNotIn(k, res)
        self.assertTrue(Path(res['report']).is_relative_to(self.tmp / 'runs' / 'exact'))
        saved = json.loads((self.tmp / 'runs' / 'exact' / 'evaluation.json').read_text())
        self.assertEqual((saved['score'], saved['cases'], saved['case']), (res['score'], 1, 2))
        # right fields with their original values
        res = self.evaluate(self.single(task, PROBE['original'], name='orig'), 'orig')
        self.assertTrue(res['ok'], res.get('error'))
        self.assertAlmostEqual(res['score'], ORIGINAL_ONLY_SCORE, places=4)

    def test_missing_file_no_score(self):
        task, name = PROBE_TASK, d10.SUBMISSION_FILES[PROBE_TASK]
        three = self.submission(task, [PROBE['truth']] * 3, name='three')     # the three-case layout
        res = self.evaluate(three, 'three')
        self.assertFalse(res['ok'])
        self.assertIsNone(res['score'])
        self.assertIn(f'/work/submission/{name} is missing', res['error'])
        # a pin that does not match the tree: no score, never the frozen case instead
        self.pin(task, sha='0' * 64)
        res = self.evaluate(self.single(task, PROBE['truth'], name='pin'), 'pin')
        self.assertFalse(res['ok'])
        self.assertIn('differs from its pin', res['error'])


# --------------------------------------------------------------------------- texts
# D10.1's candidate-list statements: the only text differences of the single-case v2 texts from
# the frozen form's (frozen text -> v2 text, each occurring once).
D101_CANDIDATES = {
    'TASK.md': [
        ('The convenience `PARAMETERS` dictionary is not a shortlist of eligible answers.\n',
         'The `PARAMETERS` dictionary of the public model holds its 33 editable parameters;\n'
         'field_contract.json lists exactly these 33 parameters, and the changed\n'
         'quantities are among them.\n'),
        ("The complete field identity contract is field_contract.json. It is not a shortlist of this instance's "
         'changed fields. The physical boundaries in section 3 still apply: the broad original-model identity '
         'catalogue may also describe fixed properties. A format-valid identity does not establish that it is '
         'permitted to change or actually changed. Use INTERFACE.md to query fields without reading the entire '
         'catalogue into context.',
         'The field identity contract is field_contract.json. Its 33 entries are the 33 editable parameters of '
         'the public model, and the changed quantities are among them. A format-valid identity does not '
         'establish that it changed.')],
    'INTERFACE.md': [
        ('The field catalogue can be large. Query it locally and print only the fields you need:',
         'field_contract.json has 33 entries, one per editable parameter of the public model. Query it locally:')],
}
D101_BOUNDARIES = D101_CANDIDATES['TASK.md'][0]
# Count-hidden texts: besides D10.1's candidate statements, a text may differ
# from the frozen form only in blocks of lines that state the number of changed fields/records (or the
# submission-template sentence), and no text may state that number any more.
COUNT_OLD = re.compile(r'three|record_count|format skeleton', re.I)
COUNT_STATED = re.compile(r'exactly three|three (changed(?!-world)|distinct|records|field|physical|canonical)|record_count|'
                          r'changed_field_count', re.I)


def count_hidden_diff(tc, expected: str, actual: str, label):
    """Every changed block of ``expected`` (frozen form) states the count; ``actual`` states none."""
    a, b = expected.splitlines(), actual.splitlines()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != 'equal':
            tc.assertTrue(i2 > i1 and COUNT_OLD.search('\n'.join(a[i1:i2])), (label, a[i1:i2], b[j1:j2]))
    tc.assertIsNone(COUNT_STATED.search(actual), label)


THREE_CASE_WORDING = ('cases/case_', 'case_<k>', 'case_1', 'three cases', 'Three cases', 'mean of the three',
                      'per case', 'each case')


class TestTexts(unittest.TestCase):
    """Rule (single-case, count-hidden form): ``overrides/D10.N.v2/`` = the files of ``overrides/D10.N/``
    with D10.1's candidate-list statements and the statements of the number of changed fields changed
    (:func:`count_hidden_diff`), plus an ``instruction_config.json`` for D10.2/D10.5 (the frozen form
    delivers the tree's own, which states the count); non-text keys of instruction_config.json are
    synced from the built tree; the generated manifest of each form is its own."""

    def text(self, task, name):
        return (d10.override_dir(task, v2=True) / name).read_text()

    def frozen(self, task, name):
        return (d10.override_dir(task) / name).read_text()

    def test_same_files_as_the_frozen_form(self):
        """The same files (D10.1's agent_time.py among them; instruction_config.json only where the
        frozen form has one); the v2 manifest may be absent only before the trees are built."""
        for task in TASKS:
            with self.subTest(task=task):
                name = d10.PUBLIC_MANIFESTS[task]
                old = {p.relative_to(d10.override_dir(task)).as_posix() for p in d10.override_dir(task).rglob('*')
                       if p.is_file()}
                new = {p.relative_to(d10.override_dir(task, v2=True)).as_posix()
                       for p in d10.override_dir(task, v2=True).rglob('*') if p.is_file()}
                self.assertIn(name, old)
                extra = {'instruction_config.json'} if task in ('D10.2', 'D10.5') else set()
                self.assertEqual(new | {name}, old | extra)
        self.assertEqual(self.text('D10.1', 'src/caesrbench/runtime/agent_time.py'),
                         self.frozen('D10.1', 'src/caesrbench/runtime/agent_time.py'))
        for task in ('D10.2', 'D10.5'):
            self.assertFalse((d10.override_dir(task) / 'instruction_config.json').exists())

    def test_texts_equal_the_frozen_form(self):
        for task in TASKS:
            for name in ('TASK.md', 'RUNTIME.md', 'INTERFACE.md'):
                with self.subTest(task=task, file=name):
                    expected = self.frozen(task, name)
                    for a, b in (D101_CANDIDATES.get(name, []) if task == 'D10.1' else []):
                        self.assertEqual(expected.count(a), 1, a)
                        expected = expected.replace(a, b)
                    count_hidden_diff(self, expected, self.text(task, name), (task, name))

    def test_instruction_config_equals_the_frozen_form(self):
        """Text keys as in the frozen form (D10.1's boundaries: the candidate statement); the same
        keys in the same order; non-text keys are the built tree's (checked by the sync check)."""
        for task in TASKS:
            path = d10.override_dir(task, v2=True) / 'instruction_config.json'
            if not path.is_file():
                continue
            if task in ('D10.2', 'D10.5') and not HAVE_RELEASES:
                continue    # their frozen form is the release tree's own file: not on this machine
            with self.subTest(task=task):
                new = json.loads(path.read_text())
                old = json.loads(self.frozen(task, 'instruction_config.json') if task not in ('D10.2', 'D10.5')
                                 else (c4_release.release(task).public / 'instruction_config.json').read_text())
                self.assertEqual(list(new), list(old))
                if task == 'D10.1':
                    a, b = D101_BOUNDARIES
                    self.assertTrue(old['boundaries'].startswith(a))
                    old['boundaries'] = b + old['boundaries'][len(a):]
                for k in c4_d10_cases.INSTRUCTION_TEXT_KEYS:
                    if isinstance(new.get(k), str) and isinstance(old.get(k), str):
                        count_hidden_diff(self, old[k], new[k], (task, k))
                    else:
                        self.assertEqual(new.get(k), old.get(k), k)
                self.assertIsNone(COUNT_STATED.search(json.dumps(new)), task)
                self.assertEqual(new['submission_path'], f'/work/submission/{d10.SUBMISSION_FILES[task]}')

    def test_no_three_case_wording(self):
        for task in TASKS:
            root = d10.override_dir(task, v2=True)
            for p in sorted(root.rglob('*')):
                if not p.is_file() or p.name == d10.PUBLIC_MANIFESTS[task]:
                    continue
                text = p.read_text()
                for w in THREE_CASE_WORDING:
                    with self.subTest(task=task, file=p.name, wording=w):
                        self.assertNotIn(w, text)

    def test_d101_candidates(self):
        t = self.text('D10.1', 'TASK.md')
        self.assertIn('The `PARAMETERS` dictionary of the public model holds its 33 editable parameters', t)
        self.assertIn('Its 33 entries are the 33 editable parameters of the public model, and the changed '
                      'quantities are among them.', t)
        self.assertNotIn('not a shortlist', t)
        self.assertNotIn('not a shortlist', self.text('D10.1', 'instruction_config.json'))
        self.assertIn('field_contract.json has 33 entries', self.text('D10.1', 'INTERFACE.md'))
        cfg = json.loads(self.text('D10.1', 'instruction_config.json'))
        sections = re.split(r'\n## \d\. [^\n]*\n\n', t)
        self.assertEqual(sections[3].rstrip('\n'), cfg['boundaries'])       # as documents() builds it

    def test_d103_thrust_floor_and_collisions(self):
        texts = ' '.join(self.text('D10.3', n) for n in ('TASK.md', 'RUNTIME.md', 'INTERFACE.md',
                                                         'instruction_config.json'))
        # any stated thrust precision floor is 0.001 (none is stated in these texts: only the contract has it)
        for m in re.finditer(r'thrust[^.]{0,200}?(?:precision|floor)[^.]*|(?:precision|floor)[^.]{0,200}?thrust[^.]*',
                             texts, re.I):
            self.assertIn('0.001', m.group(0))
            self.assertNotIn('0.02', m.group(0))
        self.assertIn('A collision, drift, ground impact or inversion is a\nvalid outcome.', self.text('D10.3', 'TASK.md'))


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestSyncInstructionConfig(V2Env):
    """--sync-instruction-config with the frozen release standing in for the built v2 tree."""

    def test_sync(self):
        import contextlib
        import io
        root = copy_v2_overrides(self.tmp / 'overrides', manifest=True)
        with mock.patch.object(d10, 'OVERRIDES', root):
            # against the stand-in every non-text key already equals the tree's
            for task in TASKS:
                self.assertEqual(c4_d10_cases.sync_instruction_config(task, write=False), [], task)
            # count-hidden trees: D10.2 and D10.5 have a text override too
            self.assertTrue((root / 'D10.5.v2' / 'instruction_config.json').exists())
            cfg = root / 'D10.3.v2' / 'instruction_config.json'
            before = json.loads(cfg.read_text())
            before['supplied'] = 'a text the override owns'                    # text keys are kept
            cfg.write_text(json.dumps(before, indent=2, ensure_ascii=False) + '\n')
            stale = dict(before, contract_sha256='0' * 64, samples=1)
            cfg.write_text(json.dumps(stale, indent=2, ensure_ascii=False) + '\n')
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(c4_d10_cases.main(['--sync-instruction-config', '--check', '--task', 'D10.3']), 1)
            self.assertIn('differs', out.getvalue())
            self.assertEqual(json.loads(cfg.read_text()), stale)                # --check writes nothing
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(c4_d10_cases.main(['--sync-instruction-config', '--task', 'D10.3']), 0)
            self.assertIn("['samples', 'contract_sha256']", out.getvalue())
            after = json.loads(cfg.read_text())
            self.assertEqual(after, before)                                     # tree values, texts kept
            self.assertEqual(list(after), list(before))
            tree = json.loads((c4_release.release('D10.3').public / 'instruction_config.json').read_text())
            self.assertNotEqual(after['supplied'], tree['supplied'])            # the override's text stays
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(c4_d10_cases.main(['--sync-instruction-config', '--check', '--task', 'D10.3']), 0)
            # a key the override lacks (or adds) is refused, nothing written
            del stale['quickstart_shell']
            cfg.write_text(json.dumps(stale))
            with self.assertRaisesRegex(ValueError, 'different keys'):
                c4_d10_cases.sync_instruction_config('D10.3')
            self.assertEqual(json.loads(cfg.read_text()), stale)


# --------------------------------------------------------------------------- v2 public manifest
@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestV2Manifest(unittest.TestCase):
    """c4_public_manifest for a v2 tree (the frozen release stands in for it)."""

    def test_derive_v2(self):
        with tempfile.TemporaryDirectory(prefix='test-d10v2-pm-') as tmp:
            root = copy_v2_overrides(Path(tmp) / 'overrides', ('D10.2', 'D10.4'))   # no manifest yet
            with mock.patch.object(d10, 'OVERRIDES', root), mock.patch.object(pm, 'V2_TASKS', ('D10.2',)):
                import contextlib
                import io
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(pm.main(['--v2-releases', str(RELEASES)]), 1)        # missing
                self.assertIn('missing', out.getvalue())
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(pm.main(['--v2-releases', str(RELEASES), '--write']), 0)
                    self.assertEqual(pm.main(['--v2-releases', str(RELEASES), '--check']), 0)
                target = root / 'D10.2.v2' / 'package_manifest.json'
                obj = json.loads(target.read_text())
                frozen = json.loads((c4_release.release('D10.2').public / 'package_manifest.json').read_text())
                self.assertEqual(list(obj['files']), list(frozen['files']))
                for rel in ('TASK.md', 'RUNTIME.md', 'INTERFACE.md'):
                    self.assertEqual(obj['files'][rel],
                                     hashlib.sha256((root / 'D10.2.v2' / rel).read_bytes()).hexdigest())
            # instruction_config: only text keys may differ from the v2 tree's own file
            with mock.patch.object(d10, 'OVERRIDES', root):
                pm.check_v2_instruction_config('D10.4', RELEASES)
                cfg = root / 'D10.4.v2' / 'instruction_config.json'
                obj = json.loads(cfg.read_text())
                obj['contract_sha256'] = '0' * 64
                cfg.write_text(json.dumps(obj))
                with self.assertRaisesRegex(ValueError, 'contract_sha256'):
                    pm.check_v2_instruction_config('D10.4', RELEASES)
        # the frozen manifests are unaffected
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pm.main(['--check']), 0)


@unittest.skipUnless(HAVE_RELEASES and real_trees_present(), 'the real D10 v2 trees are not on this machine')
class TestRealTrees(unittest.TestCase):
    """With the real, pinned v2 trees: the functions under the four --check commands report no
    difference for the committed pins, instruction_config overrides and manifests. Reads only."""

    def test_committed_files_match_the_trees(self):
        data = c4_d10_cases.pins()
        releases = c4_d10_cases.v2_releases_root(data)
        for task in TASKS:
            with self.subTest(task=task):
                sel = c4_d10_cases.selection(task, 'v2')
                self.assertEqual(sel.cases, data['cases'])
                if data['cases'] == 1:          # the tree's own single case; no tables
                    self.assertIsNone(sel.tables)
                    self.assertEqual(sel.case, data['tasks'][task]['case'])
                    self.assertFalse((c4_d10_cases.case_tables_root(data) / task).exists())
                else:
                    self.assertEqual(len(sel.tables), 3)
                # c4_d10_cases --check
                self.assertEqual(c4_d10_cases.computed_pin(task, data), data['tasks'][task])
                # c4_d10_cases --sync-instruction-config --check
                self.assertEqual(c4_d10_cases.sync_instruction_config(task, data, write=False), [])
                # c4_public_manifest --v2-releases --check
                target = pm.v2_override_path(task, releases)
                self.assertTrue(target.is_file(), target)
                text, _, unlisted = pm.derive_v2(task, releases)
                self.assertEqual(target.read_text(), text)
                self.assertEqual(unlisted, [])
        # c4_public_manifest --check (frozen releases, all fifteen C4 tasks)
        for task in pm.TASKS:
            with self.subTest(task=task):
                self.assertEqual(pm.override_path(task).read_text(), pm.derive(task)[0])


# Unit tests never reach the cluster: while this module's tests run,
# the first kubectl on PATH is a script that only fails, for this process and every child.
_NO_CLUSTER = {}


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


if __name__ == '__main__':
    unittest.main()
