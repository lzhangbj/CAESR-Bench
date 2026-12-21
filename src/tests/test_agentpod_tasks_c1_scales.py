"""Model-free tests of ``tasks.c1_scales``: re-set scales of C1 score leaves.

Synthetic reports only: the stored numbers are produced by the frozen code (``c1_scoring.camera_quality``,
``c1_scoring.aggregate``, ``d2_reconstruction.evaluation.credit``) or by an independent copy of the frozen D2.5
aggregation. No evidence is read, no cluster, no Pod, no model."""
from __future__ import annotations

import copy
import io
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from caesrbench.agentpod.tasks import c1_scales as cs
from caesrbench.tasks import c1_scoring
try:        # the D2.5 judge module imports Pillow, which the controller environment does not need
    from caesrbench.tasks.d2_reconstruction.evaluation import credit as frozen_credit
except ImportError:
    frozen_credit = None
NEEDS_D25 = unittest.skipIf(frozen_credit is None, 'D2.5 judge module not importable (Pillow missing)')

PIN = 'a945f134cb3db203ae5abadc4bf9c16dacef35e725e694c17b00ed4dc7d24ecf'


def _inactive(task, leaf):
    t = copy.deepcopy(cs.load_table())
    t['tasks'][task][leaf]['active'] = False
    return cs.validate_table(t)


def _table(task, leaf, *, m, p=0.0):
    t = copy.deepcopy(cs.load_table())
    t['table_version'] = 'c1-scales-test'
    t['tasks'][task][leaf].update(active=True, m=m, p=p, m_source='synthetic', scale=cs.proposed_scale(m, p))
    return cs.validate_table(t)


def _cam_rows(errors):
    return [dict(id=f'i{k:02d}', center_error_normalized=e, rotation_degrees=1.0 + k, focal_relative_error=.01 * k,
                 intrinsics_error_normalized=dict(cx=0.0, cy=0.001 * k, skew=0.0),
                 distortion_error=[0.0, 0.0, 0.0, 0.0, 0.0]) for k, e in enumerate(errors)]


def d1_report(task='D1.2', errors=(0.013, 0.021, 0.18, 0.05, 2.3, 0.0)):
    rows = _cam_rows(errors)
    cams = c1_scoring.camera_quality(rows, task)
    others = {'D1.2': dict(surface=.61, depth=.67, appearance=.69),
              'D1.4': dict(surface=.3, body_fit=.2, silhouette=.4, appearance=.5)}[task]
    meas = {**{k: dict(quality=v) for k, v in others.items()}, **cams}
    agg = c1_scoring.aggregate(task, meas)
    return dict(task_id=task, camera_diagnostics=rows, category_scoring=agg, primary_score=agg['score'])


def _frozen_lidar(targets, obs, scale):
    """Independent copy of supported_nominal_lidar.evaluate_nominal_lidar_geometry's aggregation (equal weights,
    numpy sum as observed on the official reports)."""
    grouped = {}
    for o in obs:
        s = frozen_credit(o['point_to_surface_m'], scale) if o['available'] else 0.
        grouped.setdefault((o['target_id'], o['time']), []).append(s)
    per = {t: float(np.mean([float(np.mean(v)) for g, v in grouped.items() if g[0] == t])) for t in targets}
    return float(np.sum(np.asarray([per[t] for t in targets]) * (1 / len(targets)))), per


def d25_report(missing=(), scale=.03):
    rng = np.random.default_rng(7)
    targets = ['v0', 'v1', 'v2']
    obs = []
    for time in (0.07, 1.4, 2.9):
        for t in targets:
            for k in range(4):
                d = float(abs(rng.normal(0, .08 + .3 * targets.index(t))))
                avail = (t, time, k) not in missing
                obs.append(dict(id=f'{int(time * 1e6)}:{k}', target_id=t, time=time, available=avail,
                                point_to_surface_m=d if avail else None, score=None))
        obs += [dict(id=f'{int(time * 1e6)}:c{k}', target_id='__context__', time=time, available=True,
                     point_to_surface_m=.01 * k, score=None) for k in range(3)]
    score, per = _frozen_lidar(targets, obs, scale)
    meas = dict(dynamic_lidar=score, static_lidar=.675, dynamic_appearance=.47, static_appearance=.165,
                state=.305, temporal=.19, interaction=.61)
    agg = c1_scoring.aggregate('D2.5', {k: dict(quality=v) for k, v in meas.items()})
    geo = dict(score=score, scale_m=scale, targets={t: dict(score=per[t]) for t in targets}, observations=obs)
    return dict(task_id='D2.5', overall_score=agg['score'],
                components=dict(geometry=geo, context=dict(score=.675)), category_scoring=agg)


class TableTest(unittest.TestCase):
    def test_pin_and_placeholders(self):
        data = cs.TABLE_PATH.read_bytes()
        self.assertEqual(cs._sha256(data), cs.TABLE_SHA256)
        self.assertEqual(cs.TABLE_SHA256, PIN)
        t = cs.load_table()
        self.assertEqual(set(t['tasks']), {'D1.2', 'D1.4', 'D2.5'})
        self.assertEqual(set(t['tasks']['D2.5']), {'dynamic_lidar'})          # static_lidar not listed
        self.assertEqual(t['table_version'], 'c1-scales-2026-11-13-r3')
        self.assertEqual(set(cs.active_entries('D1.2', t)), {'camera_position'})
        self.assertEqual(set(cs.active_entries('D2.5', t)), {'dynamic_lidar'})
        self.assertEqual(set(cs.active_entries('D1.4', t)), {'camera_position'})   # r3: judge patch v2
        self.assertEqual(t['tasks']['D1.4']['camera_position']['scale'], 0.05 * 2.2580249892200976)
        self.assertIn('cube', t['tasks']['D1.4']['camera_position']['m_source'])
        self.assertEqual(t['tasks']['D1.2']['camera_position']['scale'], 0.05 * 1.69463158250072)
        self.assertEqual(t['tasks']['D2.5']['dynamic_lidar']['scale'], 0.05 * 16.883463774865895)
        for leaves in t['tasks'].values():
            for e in leaves.values():
                self.assertEqual(e['rule'], 'max(3p, 0.05 m)')
                self.assertEqual(e['decided'], '2026-11-13')

    def test_wrong_pin_refused(self):
        with self.assertRaises(cs.RescaleError):
            cs.load_table(sha256='0' * 64)

    def test_active_entry_scale_must_follow_rule(self):
        t = _table('D1.2', 'camera_position', m=2.0)
        self.assertEqual(t['tasks']['D1.2']['camera_position']['scale'], 0.1)
        t['tasks']['D1.2']['camera_position']['scale'] = 0.2
        with self.assertRaises(cs.RescaleError):
            cs.validate_table(t)

    def test_rule(self):
        self.assertEqual(cs.proposed_scale(2.0, 0.0), 0.1)
        self.assertEqual(cs.proposed_scale(2.0, 0.05), 0.15000000000000002)
        for bad in (math.inf, math.nan, 0.0, -1.0, None):
            with self.assertRaises(cs.NonFiniteBaseline):
                cs.proposed_scale(bad, 0.0)


class D1Test(unittest.TestCase):
    def test_bit_for_bit_at_frozen_scale(self):
        for task in ('D1.2', 'D1.4'):
            rep = d1_report(task)
            out = cs.rescale_report(task, rep, _table(task, 'camera_position', m=0.02 / 0.05))   # 0.02 = frozen
            self.assertEqual(out['leaves']['camera_position']['scale'], 0.02)
            self.assertEqual(out['total_new'], rep['category_scoring']['score'])
            self.assertEqual(out['qualities_new'], out['qualities_old'])
            self.assertEqual(out['max_abs_diff'], 0.0)

    def test_new_scale_changes_only_the_leaf(self):
        rep = d1_report()
        out = cs.rescale_report('D1.2', rep, _table('D1.2', 'camera_position', m=1.9))
        S = 0.05 * 1.9
        errs = [r['center_error_normalized'] for r in rep['camera_diagnostics']]
        q = math.fsum(2 ** (-(e / S) ** 2) for e in errs) / len(errs)
        self.assertEqual(out['qualities_new']['camera_position'], q)
        for k, v in out['qualities_old'].items():
            if k != 'camera_position':
                self.assertEqual(out['qualities_new'][k], v)
        self.assertAlmostEqual(out['total_new'] - out['total_old'], 8 * (q - out['qualities_old']['camera_position']),
                               places=12)

    def test_d14_half_turn_selected_solution(self):
        rep = d1_report('D1.4')
        q = rep['category_scoring']['leaves']['camera_position']['quality']
        for sel in ('one', 'two'):
            other = 'two' if sel == 'one' else 'one'
            rep['alignment'] = dict(half_turn_tie=dict(triggered=True, selected=sel,
                                                       **{f'leaves_{sel}': dict(camera_position=q),
                                                          f'leaves_{other}': dict(camera_position=q / 3 + .1)}))
            out = cs.rescale_report('D1.4', rep, cs.load_table())          # the real r3 entry
            self.assertEqual(out['leaves']['camera_position']['scale'], 0.05 * 2.2580249892200976)
            self.assertEqual(out['max_abs_diff'], 0.0)
        # top-level rows that are not the selected solution's: refused
        rep['alignment']['half_turn_tie']['leaves_two']['camera_position'] = q / 3 + .1
        rep['alignment']['half_turn_tie']['selected'] = 'two'
        with self.assertRaises(cs.RescaleError):
            cs.rescale_report('D1.4', rep, cs.load_table())
        rep['alignment']['half_turn_tie'] = dict(checked=False, triggered=False, selected=None)   # rule not run
        self.assertEqual(cs.rescale_report('D1.4', rep, cs.load_table())['max_abs_diff'], 0.0)

    def test_perfect_submission(self):
        rep = d1_report(errors=(0.0,) * 6)
        out = cs.rescale_report('D1.2', rep, _table('D1.2', 'camera_position', m=1.9))
        self.assertEqual(out['qualities_new']['camera_position'], 1.0)

    def test_inactive_is_untouched(self):
        rep = d1_report()
        out = cs.rescale_report('D1.2', rep, _inactive('D1.2', 'camera_position'))
        self.assertEqual(out['leaves'], {})
        self.assertEqual(out['total_new'], rep['category_scoring']['score'])

    def test_unreproducible_frozen_leaf_refused(self):
        rep = d1_report()
        rep['category_scoring']['leaves']['camera_position']['quality'] += 1e-6
        with self.assertRaises(cs.RescaleError):
            cs.rescale_report('D1.2', rep, _table('D1.2', 'camera_position', m=1.9))
        rep = d1_report()
        rep['category_scoring']['score'] += 1e-6
        with self.assertRaises(cs.RescaleError):
            cs.rescale_report('D1.2', rep, cs.load_table())

    def test_baseline(self):
        rep = d1_report(errors=(1.0, 2.0, 3.0))
        out = cs.baseline_scale('D1.2', 'camera_position', rep, 0.0)
        self.assertEqual((out['m'], out['scale']), (2.0, 0.1))
        rep['camera_diagnostics'][0]['center_error_normalized'] = math.inf
        with self.assertRaises(cs.NonFiniteBaseline):
            cs.baseline_m('D1.2', 'camera_position', rep)


@NEEDS_D25
class D25Test(unittest.TestCase):
    def test_bit_for_bit_at_frozen_scale(self):
        rep = d25_report(missing={('v1', 1.4, 2)})
        out = cs.rescale_report('D2.5', rep, _table('D2.5', 'dynamic_lidar', m=0.6))   # 0.05 x 0.6 = 0.03
        self.assertEqual(out['leaves']['dynamic_lidar']['scale'], 0.03)
        self.assertEqual(out['total_new'], rep['category_scoring']['score'])
        self.assertEqual(out['max_abs_diff'], 0.0)

    def test_new_scale_and_static_lidar_untouched(self):
        rep = d25_report(missing={('v1', 1.4, 2)})
        out = cs.rescale_report('D2.5', rep, _table('D2.5', 'dynamic_lidar', m=4.0))
        want, _ = _frozen_lidar(['v0', 'v1', 'v2'], rep['components']['geometry']['observations'], 0.2)
        self.assertEqual(out['qualities_new']['dynamic_lidar'], want)
        self.assertGreater(want, out['qualities_old']['dynamic_lidar'])
        self.assertEqual(out['qualities_new']['static_lidar'], out['qualities_old']['static_lidar'])
        self.assertEqual(set(out['leaves']), {'dynamic_lidar'})

    def test_missing_prediction_stays_zero(self):
        missing = {(t, 0.07, k) for t in ('v0', 'v1', 'v2') for k in range(4)}
        rep = d25_report(missing=missing)
        out = cs.rescale_report('D2.5', rep, _table('D2.5', 'dynamic_lidar', m=1000.0))   # huge scale
        self.assertLess(out['qualities_new']['dynamic_lidar'], 2 / 3 + 1e-12)            # one scan time of 3 is 0

    def test_perfect_submission(self):
        rep = d25_report()
        for o in rep['components']['geometry']['observations']:
            o['point_to_surface_m'] = 0.0
        self.assertEqual(cs.dynamic_lidar_quality(rep, 0.2), 1.0)

    def test_unequal_target_weights_refused(self):
        rep = d25_report()
        geo = rep['components']['geometry']
        geo['targets']['v0']['score'] += 1e-6           # stored per-target score no longer reproduced
        with self.assertRaises(cs.RescaleError):
            cs.rescale_report('D2.5', rep, _table('D2.5', 'dynamic_lidar', m=4.0))

    def test_baseline_non_finite_refused(self):
        rep = d25_report(missing={('v2', 2.9, 0)})
        with self.assertRaises(cs.NonFiniteBaseline):
            cs.baseline_scale('D2.5', 'dynamic_lidar', rep, 0.0)
        out = cs.baseline_scale('D2.5', 'dynamic_lidar', d25_report(), 0.0)
        self.assertTrue(math.isfinite(out['m']) and out['scale'] == 0.05 * out['m'])


def _record(task, slug, score, eval_dir, note='cuda_seed=seeded'):
    return {'schema': 'caesrbench-agentpod/score-record/1', 'task': task, 'model': 'Claude Opus 5.5',
            'model_slug': slug, 'model_id': 'claude-opus-5-5', 'cli': 'claude', 'cli_version': '2.1.322',
            'effort': 'high', 'budget_seconds': 3600, 'status': 'scored', 'score': score,
            'budget_used_fraction': 0.6, 'ended_by': 'finish', 'attempt': 1, 'commit': 'b' * 40, 'node': 'node1',
            'run_dir': eval_dir.replace('/eval', '/dev'), 'eval_dir': eval_dir,
            'started_utc': '2026-11-12T19:23:05.408228Z', 'updated_utc': '2026-11-12T20:04:44.940934Z', 'note': note}


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.ws = Path(self._tmp.name)
        self.rep = d1_report()
        ev = 'ev/3600/D1.2/claude-opus-5.5/attempt-1/eval'
        (self.ws / ev).mkdir(parents=True)
        (self.ws / ev / 'report.json').write_text(json.dumps(self.rep))
        self.root = self.ws / 'records'
        self.rpath = self.root / '3600' / 'D1.2' / 'claude-opus-5.5.json'
        self.rpath.parent.mkdir(parents=True)
        self.raw = (json.dumps(_record('D1.2', 'claude-opus-5.5', self.rep['category_scoring']['score'], ev),
                               indent=2) + '\n').encode()
        self.rpath.write_bytes(self.raw)
        self.sup = self.ws / 'superseded'
        self.table = _table('D1.2', 'camera_position', m=1.9)

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_changes_nothing(self):
        buf = io.StringIO()
        rows = cs.rescale_records(self.root, ['D1.2'], self.sup, self.ws, dry_run=True, table=self.table, out=buf)
        self.assertEqual(self.rpath.read_bytes(), self.raw)
        self.assertFalse(self.sup.exists())
        self.assertIn('dry run: nothing written', buf.getvalue())
        self.assertEqual(rows[0]['action'], 'rescale')

    def test_rewrite(self):
        cs.rescale_records(self.root, ['D1.2'], self.sup, self.ws, dry_run=False, table=self.table,
                           out=io.StringIO())
        saved = self.sup / '3600' / 'D1.2' / 'claude-opus-5.5.json'
        self.assertEqual(saved.read_bytes(), self.raw)
        rec = json.loads(self.rpath.read_text())
        want = cs.rescale_report('D1.2', self.rep, self.table)['total_new']
        self.assertEqual(rec['score'], want)
        old = self.rep['category_scoring']['score']
        self.assertIn(f'scales: c1-scales-test (score with the frozen scales: {old!r})', rec['note'])
        self.assertTrue(rec['note'].startswith('cuda_seed=seeded; '))
        # a second run refuses (already rescaled), and the saved original is never overwritten
        with self.assertRaises(cs.RescaleError):
            cs.rescale_records(self.root, ['D1.2'], self.sup, self.ws, dry_run=False, table=self.table,
                               out=io.StringIO())
        self.assertEqual(saved.read_bytes(), self.raw)

    def test_missing_report_refused(self):
        (self.ws / json.loads(self.raw)['eval_dir'] / 'report.json').unlink()
        with self.assertRaises(cs.RescaleError):
            cs.rescale_records(self.root, ['D1.2'], self.sup, self.ws, dry_run=True, table=self.table,
                               out=io.StringIO())

    def test_unreproducible_score_refused(self):
        rec = json.loads(self.raw)
        rec['score'] += 0.5
        self.rpath.write_text(json.dumps(rec, indent=2) + '\n')
        with self.assertRaises(cs.RescaleError):
            cs.rescale_records(self.root, ['D1.2'], self.sup, self.ws, dry_run=True, table=self.table,
                               out=io.StringIO())

    def test_inactive_task_refused(self):
        with self.assertRaises(cs.RescaleError):
            cs.rescale_records(self.root, ['D1.2'], self.sup, self.ws, dry_run=True,
                               table=_inactive('D1.2', 'camera_position'),
                               out=io.StringIO())


class ScoredFieldsTest(unittest.TestCase):
    """The hook ``c1_official._evaluate`` calls for a finished evaluation."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.ev = Path(self._tmp.name)
        self.rep = d1_report()
        (self.ev / 'report.json').write_text(json.dumps(self.rep))
        self.old = self.rep['category_scoring']['score']

    def tearDown(self):
        self._tmp.cleanup()

    def test_inactive_unchanged(self):
        with mock.patch.object(cs, 'load_table', return_value=_inactive('D1.2', 'camera_position')):
            out = cs.scored_fields('D1.2', self.ev, self.old, 'score_status: x')
        self.assertEqual(out, dict(status='scored', score=self.old, note='score_status: x'))
        self.assertFalse((self.ev / cs.RESULT_FILE).exists())

    def test_active(self):
        tbl = _table('D1.2', 'camera_position', m=1.9)
        with mock.patch.object(cs, 'load_table', return_value=tbl):
            out = cs.scored_fields('D1.2', self.ev, self.old, None)
        ev = json.loads((self.ev / cs.RESULT_FILE).read_text())
        self.assertEqual(ev['total_old'], self.old)                       # frozen-scale score kept as evidence
        self.assertEqual(out['score'], ev['total_new'])
        self.assertEqual(out['note'], f'scales: c1-scales-test (score with the frozen scales: {self.old!r})')

    def test_tasks_without_active_entry_need_no_report(self):
        empty = self.ev / 'empty'
        empty.mkdir()
        for task in ('D3.4', 'D1.3', 'D2.1', 'D1.5'):             # real table: not listed
            out = cs.scored_fields(task, empty, 12.5, 'n')
            self.assertEqual(out, dict(status='scored', score=12.5, note='n'))
        self.assertFalse(any(empty.iterdir()))

    def test_rejudge_note_carries_the_new_clause(self):
        old = 'cuda_seed=seeded; scales: c1-scales-x (score with the frozen scales: 1.5); other'
        new = 'score_status: a; scales: c1-scales-y (score with the frozen scales: 2.25)'
        self.assertEqual(cs.carry_clause(old, new),
                         'cuda_seed=seeded; other; scales: c1-scales-y (score with the frozen scales: 2.25)')
        self.assertEqual(cs.carry_clause(old, None), 'cuda_seed=seeded; other')
        self.assertEqual(cs.carry_clause('a; b (x; y)', 'z'), 'a; b (x; y)')
        self.assertIsNone(cs.carry_clause(None, None))

    def test_failure_is_infra_error(self):
        tbl = _table('D1.2', 'camera_position', m=1.9)
        with mock.patch.object(cs, 'load_table', return_value=tbl):
            out = cs.scored_fields('D1.2', self.ev, self.old + 1.0, None)
        self.assertEqual((out['status'], out['score']), ('infra_error', None))
        self.assertIn('rescale failed', out['note'])


if __name__ == '__main__':
    unittest.main()
