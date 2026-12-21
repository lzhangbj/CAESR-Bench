"""Model-free tests of the D5.1-D5.5 per-group metric scales.

Stored judge reports of earlier runs (read-only evidence under ``.cache/harbor/agentpod``) are used where present;
tests needing them are skipped when they are missing. No cluster, no Pod, no model.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
from pathlib import Path
from caesrbench import site_config

import numpy as np
import pytest

from caesrbench.agentpod.tasks import c2_official as co
from caesrbench.agentpod.tasks import c2_scales as cs

AP = site_config.WORKSPACE / '.cache/harbor/agentpod'
OVERRIDES = Path(cs.__file__).resolve().parent / 'overrides'
HOLD54 = AP / 'c2-d54params/abl/round4/runs/HOLD'
KIMI54 = AP / 'c2-phase2/runs/1200/D5.4/kimi-k3.1-pro/attempt-1/eval'
STORED = {      # task -> evaluation directories with stored reports (all cases present in each)
    'D5.1': ['c2-official/runs/1800/D5.1/dryrun-fake/attempt-1/eval', 'c2-d51d/real-1-eval'],
    'D5.2': ['c2-d52/eval-1', 'c2-d52/real-1-eval', 'c2-hide/D5.2/eval-3'],
    'D5.3': ['c2-d53/eval-1', 'c2-d53/real-1-eval'],
    'D5.4': ['c2-d54params/abl/round4/runs/HOLD', 'c2-phase2/runs/1200/D5.4/gpt-6.1-sol/attempt-1/eval',
             'c2-phase2/runs/1200/D5.4/kimi-k3.1-pro/attempt-1/eval'],
    'D5.5': ['c2-d55/real-1-eval', 'c2-clean/d55-reg', 'c2-hide/D5.5/eval-3'],
}
TAILS = [f'score_tail_{t}' for t in cs.TAILS]

# Pinned numbers, written by load_scales.py from c2-scale-measure scales.json / rescore.json
# (regenerate, do not edit by hand). Table unit: mm, or the quantity's own unit.
# BEGIN PINNED
MEASURE_REVISION = 3
PINNED_P = {'D5.1': 5.731836875943356, 'D5.2': 2.322690318163672, 'D5.3': 1.8124999832548203, 'D5.4': 2.901785714285715, 'D5.5': 4.322916666666667}
PINNED = {      # task -> group -> (old scale, m, resulting scale)
    'D5.1': {'scored_body_points': (5.0, 548.9012497219918, 27.44506248609959)},
    'D5.2': {'cloth': (10.0, 325.3913679380294, 16.269568396901473), 'object_surface': (10.0, 230.9084097968683, 11.545420489843416)},
    'D5.3': {'chain': (5.0, 1152.613654119401, 57.63068270597005), 'shafts': (4.0, 254.2559324925373, 12.712796624626867), 'idler': (2.0, 2.4293241877444847, 5.437499949764461)},
    'D5.4': {'robot_body': (10.0, 175.145177757361, 8.757258887868051), 'robot_feet': (10.0, 158.48937908936534, 8.705357142857144), 'cart_chassis': (10.0, 78.1866131468076, 8.705357142857144), 'cart_wheels': (10.0, 78.94983156210594, 8.705357142857144)},
    'D5.5': {'body_points': (100.0, 544.0283531877067, 27.201417659385335), 'volume_regions': (1.0, 0.18108329451922064, 0.009054164725961033), 'velocity_regions': (1.0, 0.6431022316551064, 0.03215511158275532)},
}
MEASURE_CASES = {      # task -> [(evaluation dir, case, new tail-25 score)]
    'D5.1': [('c2-official/runs/1800/D5.1/dryrun-fake/attempt-1/eval', '000', 73.92374408853023)],
    'D5.2': [('c2-d52/eval-1', 'D2_box_diagonal_ordinary_1', 95.20253124795745)],
    'D5.3': [('c2-d53/real-1-eval', 'C1_reserved', 18.08111861041038)],
    'D5.4': [('c2-phase2/runs/1200/D5.4/kimi-k3.1-pro/attempt-1/eval', 'ordinary_pitch_0p97', 13.819250450700515), ('c2-phase2/runs/1200/D5.4/kimi-k3.1-pro/attempt-1/eval', 'challenge_replant_0p97', 13.94218710405899), ('c2-phase2/runs/1200/D5.4/kimi-k3.1-pro/attempt-1/eval', 'V2', 13.993268104548505), ('c2-phase2/runs/1200/D5.4/kimi-k3.1-pro/attempt-1/eval', 'challenge_combo_1p06', 13.955073753132126)],
    'D5.5': [('c2-d55/real-1-eval', 'ordinary_left', 46.68443525265346)],
}
MEASURE_D51_DRYRUN_TOTAL = (14.890783703086617, 38.57900596411392)      # (old, new) case mean of 12, or None
MEASURE_KIMI54_TOTAL = (15.917511864561869, 14.148492118696078)      # (old, new) case mean of 12, or None
MEASURE_HOLD54_TOTAL = (4.926535318729294, 4.321381181326129)      # (old, new) case mean of 12, or None
# END PINNED


def _reports(rel: str) -> list:
    return sorted((AP / rel).glob('cases/*/report.json'))


def _pending(task: str) -> bool:
    try:
        cs.scales(task)
        return False
    except cs.PendingScale:
        return True


# --------------------------------------------------------------------------- the table
def test_coefficients_and_formula():
    assert cs.COEF_PIXEL == 3.0 and cs.COEF_HOLD == 0.05 and cs.TOLERANCE == 1e-9
    assert set(cs.TABLE) == {'D5.1', 'D5.2', 'D5.3', 'D5.4', 'D5.5', 'D4.1', 'D4.2', 'D4.3', 'D4.4', 'D4.5',
                             'D6.1', 'D6.2', 'D6.3', 'D6.4', 'D6.5'}      # D6: test_agentpod_tasks_c2_scales_d6.py
    for task, entry in cs.TABLE.items():      # D4 scales: test_agentpod_tasks_c2_scales_d4.py
        for g, e in entry['groups'].items():
            if e['m'] is cs.PENDING or (e['pixel'] and entry['p_mm'] is cs.PENDING):
                with pytest.raises(cs.PendingScale, match='pending'):
                    cs.group_scale(task, g)
                continue
            three = 3 * entry['p_mm'] * e.get('pixel_to_unit', 1.0) if e['pixel'] else None
            want = max(three, 0.05 * e['m']) if three is not None and e.get('use_pixel_term', True) else 0.05 * e['m']
            got = cs.group_scale(task, g)
            assert got['scale'] == want and got['unit'] == e['unit']
            if e.get('use_pixel_term', True):      # a named exception differs from the formula (D4.1)
                assert math.isclose(got['scale'], e['scale_measured'], rel_tol=1e-12)      # = the measured value


def test_pinned_numbers():
    assert cs.MEASURE_REVISION == MEASURE_REVISION and cs.D5_TABLE_VERSION.endswith(f'-r{MEASURE_REVISION}')
    for task, p in PINNED_P.items():
        assert cs.TABLE[task]['p_mm'] == p, task
    old = {'D5.1': {'scored_body_points': 5.0}, 'D5.2': {'cloth': 10.0, 'object_surface': 10.0},
           'D5.3': {'chain': 5.0, 'shafts': 4.0, 'idler': 2.0},
           'D5.4': {g: 10.0 for g in ('robot_body', 'robot_feet', 'cart_chassis', 'cart_wheels')},
           'D5.5': {'body_points': 100.0, 'volume_regions': 1.0, 'velocity_regions': 1.0}}
    for task, groups in old.items():
        assert {g: e['old_scale'] for g, e in cs.TABLE[task]['groups'].items()} == groups
    for task, groups in PINNED.items():
        for g, (o, m, scale) in groups.items():
            e = cs.TABLE[task]['groups'][g]
            assert (e['old_scale'], e['m'], e['scale_measured']) == (o, m, scale), (task, g)
            assert math.isclose(cs.group_scale(task, g)['scale'], scale, rel_tol=1e-12)
    # D5.5 volume and velocity have no pixel equivalent; every other group does
    assert [g for t, x in cs.TABLE.items() if t.startswith('D5') for g, e in x['groups'].items() if not e['pixel']] == \
        ['volume_regions', 'velocity_regions']
    assert cs.TABLE['D5.5']['groups']['volume_regions']['unit'] == 'relative_L1'


def test_coefficient_change_is_one_line(monkeypatch):
    monkeypatch.setattr(cs, 'COEF_PIXEL', 4.0)
    assert cs.group_scale('D5.4', 'cart_chassis')['scale'] == 4.0 * cs.TABLE['D5.4']['p_mm']
    monkeypatch.setattr(cs, 'COEF_HOLD', 0.1)
    assert cs.group_scale('D5.4', 'robot_feet')['scale'] == 0.1 * cs.TABLE['D5.4']['groups']['robot_feet']['m']


def test_pending_raises(monkeypatch):
    table = copy.deepcopy(cs.TABLE)
    table['D5.4']['groups']['robot_feet']['m'] = cs.PENDING
    monkeypatch.setattr(cs, 'TABLE', table)
    with pytest.raises(cs.PendingScale, match="D5.4 metric scale of group 'robot_feet' is pending"):
        cs.scales('D5.4')
    if HOLD54.is_dir():
        r = json.loads(next(iter(_reports('c2-d54params/abl/round4/runs/HOLD'))).read_text())
        with pytest.raises(cs.PendingScale):
            cs.rescale_report('D5.4', r)


def test_d54_atlas_layout():
    assert sum(n for _, n in cs.D54_ATLAS_GROUPS) == 5248 and all(n % 128 == 0 for _, n in cs.D54_ATLAS_GROUPS)
    atlas = site_config.C2_LOOP / 'r25/D5/d54-pkg-v7/publication/package/assets/scoring/D5.4-atlas/atlas.npz'
    if not atlas.is_file():
        pytest.skip('frozen D5.4 atlas not on this host')
    from caesrbench.agentpod.evaluate_common import sha256_file
    assert sha256_file(atlas) == cs.D54_ATLAS_SHA256
    with np.load(atlas, allow_pickle=False) as a:
        assert a['groups'].tolist() == [g for g, n in cs.D54_ATLAS_GROUPS for _ in range(n)]


# --------------------------------------------------------------------------- stored reports
@pytest.mark.parametrize('task,rel', [(t, r) for t, rs in STORED.items() for r in rs])
def test_stored_reports_old_scale_reproduced(task, rel, monkeypatch):
    files = _reports(rel)
    if not files:
        pytest.skip(f'{rel} not on this host')
    if _pending(task):          # recovery and exactness do not depend on the new numbers: use placeholders
        table = copy.deepcopy(cs.TABLE)
        table[task]['p_mm'] = table[task]['p_mm'] or 1.0
        for e in table[task]['groups'].values():
            e['m'] = e['m'] or 100.0
        monkeypatch.setattr(cs, 'TABLE', table)
    for f in files:
        r = json.loads(f.read_text())
        out = cs.rescale_report(task, r)
        assert out['max_abs_diff'] is not None and out['max_abs_diff'] <= cs.TOLERANCE
        assert out['old'] == {k: r[k] for k in TAILS}
        assert sum(g['units'] for g in out['groups'].values()) == r['unit_count']
        assert set(out['groups']) == set(cs.TABLE[task]['groups'])
        assert all(0 <= v <= 100 for v in out['new'].values())


@pytest.mark.parametrize('task', sorted(MEASURE_CASES))
def test_new_values_equal_the_measure_order(task):
    """Case scores at the new scales = the measure order's offline rescoring (rescore.json)."""
    rows = [(rel, c, want) for rel, c, want in MEASURE_CASES[task] if (AP / rel / 'cases' / c / 'report.json').is_file()]
    if not rows:
        pytest.skip(f'no stored report of {task} on this host')
    for rel, case, want in rows:
        got = cs.rescale_report(task, json.loads((AP / rel / 'cases' / case / 'report.json').read_text()))
        assert math.isclose(got['new']['score_tail_25'], want, rel_tol=0, abs_tol=1e-9), (task, case)


@pytest.mark.parametrize('task,rel,const', [
    ('D5.1', 'c2-official/runs/1800/D5.1/dryrun-fake/attempt-1/eval', 'MEASURE_D51_DRYRUN_TOTAL'),
    ('D5.4', 'c2-phase2/runs/1200/D5.4/kimi-k3.1-pro/attempt-1/eval', 'MEASURE_KIMI54_TOTAL'),
    ('D5.4', 'c2-d54params/abl/round4/runs/HOLD', 'MEASURE_HOLD54_TOTAL')])
def test_totals_equal_the_measure_order(task, rel, const):
    want = globals()[const]
    ev = AP / rel
    if want is None or not (ev / 'run.json').is_file():
        pytest.skip(f'{rel}: no stored evaluation or no 12-case measure value')
    ov = json.loads((ev / 'run.json').read_text())
    out = cs.rescale_evaluation(task, ev, list(ov['cases']), stored_total=ov['score'])
    assert math.isclose(out['total']['old'], want[0], abs_tol=1e-9)
    assert math.isclose(out['total']['new'], want[1], abs_tol=1e-9)
    assert out['total']['primary_metric'] == 'scores.tail_25.avg' and out['table_version'] == cs.TABLE_VERSION


def test_tampered_reports_are_refused():
    files = _reports('c2-d54params/abl/round4/runs/HOLD')
    if not files:
        pytest.skip('D5.4 hold-still reports not on this host')
    r = json.loads(files[0].read_text())
    bad = dict(r, score_tail_25=r['score_tail_25'] + 1e-6)
    with pytest.raises(cs.RescaleMismatch, match='score_tail_25'):
        cs.rescale_report('D5.4', bad)
    bad = dict(r, raw_unit_errors=r['raw_unit_errors'][:-128], unit_weights=r['unit_weights'][:-128],
               unit_scales=r['unit_scales'][:-128])
    with pytest.raises(cs.RescaleError):
        cs.rescale_report('D5.4', bad)
    bad = copy.deepcopy(r)
    bad['groups']['robot_feet']['rms_m'] *= 1.01           # the group layout no longer reproduces the report
    with pytest.raises(cs.RescaleError, match='RMS of robot_feet'):
        cs.rescale_report('D5.4', bad)
    with pytest.raises(cs.RescaleError, match='no metric-scale entry'):
        cs.unit_kinds('D1.1', r, np.zeros(3), np.ones(3) / 3)


def test_invalid_without_unit_errors_is_zero():
    out = cs.rescale_report('D5.4', {'case': 'x', 'valid': False, **{k: 0.0 for k in TAILS}})
    assert out['new'] == {k: 0.0 for k in TAILS} and out['max_abs_diff'] is None
    with pytest.raises(cs.RescaleError, match='no raw_unit_errors'):
        cs.rescale_report('D5.4', {'case': 'x', 'valid': True, **{k: 50.0 for k in TAILS}})


# --------------------------------------------------------------------------- the official command
def _hold_eval(tmp_path) -> tuple[Path, list, float]:
    if not _reports('c2-d54params/abl/round4/runs/HOLD'):
        pytest.skip('D5.4 hold-still reports not on this host')
    ov = json.loads((HOLD54 / 'run.json').read_text())
    ev = tmp_path / 'eval'
    for c in ov['cases']:
        (ev / 'cases' / c).mkdir(parents=True)
        shutil.copyfile(HOLD54 / 'cases' / c / 'report.json', ev / 'cases' / c / 'report.json')
    (ev / 'run.json').write_text(json.dumps({'cases': ov['cases'], 'score': ov['score'],
                                             'results': {c: {'ok': True} for c in ov['cases']}}))
    return ev, list(ov['cases']), ov['score']


def test_rescaled_outcome_record_note_and_result_file(tmp_path):
    ev, cases, old = _hold_eval(tmp_path)
    res = co.rescaled_outcome('D5.4', ev, cases, {'status': 'scored', 'score': old, 'note': '12/12 cases'})
    out = json.loads((ev / cs.RESULT_FILE).read_text())
    assert res['status'] == 'scored' and res['score'] == out['total']['new'] != old
    if MEASURE_HOLD54_TOTAL is not None:                                       # measurement, same reports
        assert math.isclose(res['score'], MEASURE_HOLD54_TOTAL[1], abs_tol=1e-9)
    assert f'old-scale score {old!r}' in res['note'] and cs.TABLE_VERSION in res['note']
    assert 'not necessarily bit-identical' in res['note'] and res['note'].startswith('12/12 cases; ')
    assert out['schema'] == cs.SCHEMA and out['total']['old'] == old and set(out['cases']) == set(cases)
    assert out['scales']['cart_chassis']['scale'] == 3 * cs.TABLE['D5.4']['p_mm']
    assert all(set(c) >= {'old', 'new', 'max_abs_diff'} for c in out['cases'].values())
    assert set(co.normalize(dict(score=res['score'], status='scored', note=res['note']))) <= set(co.FIELDS)


def test_rescaled_outcome_refusals(tmp_path, monkeypatch):
    ev, cases, old = _hold_eval(tmp_path)
    res = co.rescaled_outcome('D5.4', ev, cases, {'status': 'scored', 'score': old + 1e-6, 'note': 'n'})
    assert res['status'] == 'infra_error' and res['score'] is None
    assert 'exactness check failed' in res['note'] and repr(old + 1e-6) in res['note'] and repr(old) in res['note']
    assert 'error' in json.loads((ev / cs.RESULT_FILE).read_text())
    table = copy.deepcopy(cs.TABLE)
    table['D5.4']['groups']['robot_body']['m'] = cs.PENDING
    monkeypatch.setattr(cs, 'TABLE', table)
    res = co.rescaled_outcome('D5.4', ev, cases, {'status': 'scored', 'score': old, 'note': 'n'})
    assert res['status'] == 'infra_error' and 'metric scales pending' in res['note'] and repr(old) in res['note']


def test_non_d5_and_unscored_unchanged(tmp_path):
    res = {'status': 'scored', 'score': 41.5, 'note': 'n'}
    assert co.rescaled_outcome('D1.1', tmp_path, [], dict(res)) == res      # D6.1/D6.4 pending: *_d6.py
    for st in ('infra_error', 'error', 'submitted_eval_pending', 'invalid_submission'):
        r = {'status': st, 'score': None, 'note': 'n'}
        assert co.rescaled_outcome('D5.4', tmp_path, [], dict(r)) == r
    assert not (tmp_path / cs.RESULT_FILE).exists()
    assert cs.applies('D6.1') and not cs.applies('D1.1') and cs.applies('D5.1')


def test_missing_report_counts_only_as_recorded_invalid(tmp_path):
    ev, cases, old = _hold_eval(tmp_path)
    shutil.rmtree(ev / 'cases' / cases[0])
    with pytest.raises(cs.RescaleError, match='no report.json'):
        cs.rescale_evaluation('D5.4', ev, cases, stored_total=None)
    ov = json.loads((ev / 'run.json').read_text())
    ov['results'][cases[0]] = {'ok': True, 'valid': False, 'status': 'task_failed'}
    (ev / 'run.json').write_text(json.dumps(ov))
    out = cs.rescale_evaluation('D5.4', ev, cases, stored_total=None)
    assert out['cases'][cases[0]]['new'] == {k: 0.0 for k in TAILS}


# --------------------------------------------------------------------------- texts the agent reads
TEXT_FILES = {
    'D5.1': ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'TASK_DETAILS.md', 'EVALUATION.md',
             'evaluation.json'),
    'D5.2': ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'CORPUS.md'),
    'D5.3': ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'TASK_DETAILS.md', 'CORPUS.md'),
    'D5.4': ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'TASK_DETAILS.md', 'CORPUS.md'),
    'D5.5': ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'CORPUS.md', 'EVALUATION.md'),
}


@pytest.mark.parametrize('task', sorted(TEXT_FILES))
def test_override_texts_state_the_table(task):
    d = cs.describe(task)
    for name in TEXT_FILES[task]:
        if name == 'evaluation.json':           # a number, not a sentence: test_d51_evaluation_json_*
            continue
        text = (OVERRIDES / task / name).read_text()
        if name.endswith('.json'):
            data = json.loads(text)
            metric = data['metric'] if name == 'contract.json' else data
            assert metric['scales'].startswith(d['scales']) and d['rule'] in metric['scales'], (task, name)
        else:
            assert d['scales'] in text and d['rule'] in text, (task, name)
        assert 'max(3 x p, 0.05 x m)' in text


def test_override_delivery_lists():
    from caesrbench.agentpod.tasks import d5, d5_2, d5_3, d5_4, d5_5
    assert set(d5.METRIC_TEXT_FILES) == set(TEXT_FILES['D5.1']) <= set(d5.OVERRIDE_FILES)
    assert set(d5_3.METRIC_TEXT_FILES) == set(TEXT_FILES['D5.3']) <= set(d5_3.OVERRIDE_FILES)
    assert set(TEXT_FILES['D5.2']) <= set(d5_2.OVERRIDE_FILES) == set(d5_2.EVALUATION_OVERRIDE_FILES)
    assert set(TEXT_FILES['D5.4']) <= set(d5_4.TEXT_OVERRIDES) | set(d5_4.HIDE_OVERRIDES)
    assert set(d5_5.METRIC_TEXT_FILES) == set(TEXT_FILES['D5.5']) <= set(d5_5.OVERRIDE_FILES)
    assert set(d5_5.METRIC_TEXT_OVERRIDES) == {f'{d5_5.PUBLIC_REL}/{n}' for n in TEXT_FILES['D5.5']}
    assert isinstance(d5.d51_evaluation(), d5.D51Evaluation)


def test_public_alias_overrides(tmp_path):
    from caesrbench.agentpod.tasks import d5
    from caesrbench.agentpod.tasks.spec import Material
    base = tmp_path / 'pub'
    base.mkdir()
    (base / 'METRIC.md').write_text('old')
    new = tmp_path / 'METRIC.md'
    new.write_text('new')
    mats = [Material.dir(tmp_path, '/work/x', name='x'), Material.dir(base, '/public', name='alias0')]
    rec = {}
    d5.public_alias_overrides(mats, rec, {'METRIC.md': new})
    assert mats[1].overrides == {'METRIC.md': new} and mats[0].overrides == {}
    assert rec['public_overrides']['METRIC.md']['base_sha256'] is not None
    with pytest.raises(ValueError, match='expected one /public'):
        d5.public_alias_overrides(mats[:1], {}, {'METRIC.md': new})


# --------------------------------------------------------------------------- follow-up 2: D5.1 evaluation.json
D51_PACKAGE = site_config.C2_LOOP / 'r25/D5/d51/publication/package'
D51_EVALUATION_REL = 'tasks/D5.1/package/public/evaluation.json'


def test_d51_evaluation_json_agent_copy_shows_the_new_scale():
    base = D51_PACKAGE / D51_EVALUATION_REL
    if not base.is_file():
        pytest.skip('D5.1 package not on this host')
    b = json.loads(base.read_text())
    o = json.loads((OVERRIDES / 'D5.1/evaluation.json').read_text())
    assert b['tau_mm'] == 5.0 and o['tau_mm'] == cs.scales('D5.1')['scored_body_points']
    assert {k: v for k, v in o.items() if k != 'tau_mm'} == {k: v for k, v in b.items() if k != 'tau_mm'}
    assert list(o) == list(b)                                           # structure and key order unchanged


def test_d51_evaluation_json_judge_keeps_the_frozen_file(tmp_path, monkeypatch):
    """The override reaches the development /public and the execution Pod's /public alias only; the judge's
    /public alias carries no override and the judge's own input (/package/<rel>) is the bound, frozen file."""
    from caesrbench.agentpod.evaluate_common import sha256_file
    from caesrbench.agentpod.tasks import c2_d5, d5
    from caesrbench.agentpod.tasks.spec import Material
    assert 'evaluation.json' in d5.OVERRIDE_FILES and 'evaluation.json' in d5.METRIC_TEXT_FILES
    pub = tmp_path / 'pub'
    pub.mkdir()
    (pub / 'evaluation.json').write_text('{}')
    monkeypatch.setattr(c2_d5.D5InvocationsEvaluation, 'stage_materials',
                        lambda self, row, sdir, store, **kw: ([Material.dir(pub, '/public', name='alias0')], {}))
    ev = d5.d51_evaluation()
    mats, _ = ev.stage_materials({'stage_id': 'judge'}, tmp_path, tmp_path, configs={}, nested={})
    assert mats[0].overrides == {}
    mats, rec = ev.stage_materials({'stage_id': 'execution'}, tmp_path, tmp_path, configs={}, nested={})
    assert mats[0].overrides['evaluation.json'] == d5.OVERRIDES / 'evaluation.json'
    si = json.loads((d5.BASE / 'd51/static-input.json').read_text())
    want = {f['path']: f['sha256'] for f in si['binding']['public_files']}[D51_EVALUATION_REL]
    frozen = D51_PACKAGE / D51_EVALUATION_REL
    assert sha256_file(frozen) == want != sha256_file(d5.OVERRIDES / 'evaluation.json')
    assert json.loads(frozen.read_text())['tau_mm'] == 5.0
    assert ('/public', d5.PUBLIC_REL) in ev.guest_aliases['judge']        # judge /public = the frozen package tree


# --------------------------------------------------------------------------- follow-up 2: historical thresholds
HISTORICAL = ('Current scoring follows METRIC.md and metric.json; the thresholds below are historical pass/fail '
              'criteria and are not used for scoring.')


def test_d52_historical_thresholds_marked_numbers_untouched():
    from caesrbench.agentpod.tasks import d5_2
    for name in ('METRIC_SPEC.md', 'TASK_DETAILS.md', 'CORPUS.md'):
        text = (OVERRIDES / 'D5.2' / name).read_text()
        assert name in d5_2.OVERRIDE_FILES and name in d5_2.EVALUATION_OVERRIDE_FILES
        lines = [x for x in text.split('\n') if x.strip()]
        assert lines[0].startswith('# ') and lines[1] == HISTORICAL, name
    spec = (OVERRIDES / 'D5.2/METRIC_SPEC.md').read_text()
    assert '≤10 mm' in spec and '≤30 mm' in spec
    assert '≤10 mm' in (OVERRIDES / 'D5.2/TASK_DETAILS.md').read_text()
    for name in ('TASK.md', 'PROMPT.md'):
        assert ('Historical pass/fail criteria, not used for scoring: keep equal-group mean <=10 mm and both P95 <=30 mm'
                in (OVERRIDES / 'D5.2' / name).read_text())


def test_d5_one_case_evaluation_is_rescaled_per_case_without_total(tmp_path):
    """A partial (one-case) D5 evaluation: per-case rescaling and exactness check, corpus total None, the
    evaluation's partial mean not compared."""
    ev, cases, _ = _hold_eval(tmp_path)
    one = cases[:1]
    rep = json.loads((ev / 'cases' / one[0] / 'report.json').read_text())
    out = cs.rescale_evaluation('D5.4', ev, one, stored_total=float(rep['score']))
    assert out['total']['old'] is None and out['total']['new'] is None
    assert set(out['cases']) == set(one) and out['max_abs_diff'] <= cs.TOLERANCE
    assert out['cases'][one[0]]['new'] == cs.rescale_report('D5.4', rep)['new']
    pending = {'status': 'submitted_eval_pending', 'score': None, 'note': 'partial: 1/12 cases'}
    assert co.rescaled_outcome('D5.4', ev, one, dict(pending)) == pending


# --------------------------------------------------------------------------- D5.4: two case sets (v1 frozen, v2 default)
D54_V2_EVAL = AP / 'c2-keepall/work/runs/1800/D5.4/dryrun-fake/attempt-1/eval'


def test_d54_corpus_follows_the_evaluated_cases(monkeypatch):
    """The corpus used for the total is the case set the evaluated cases belong to: a v2 evaluation (c01..c12) must
    not be aggregated over the frozen v1 corpus ("Duplicate or undeclared case" -> infra_error)."""
    from caesrbench.agentpod.tasks import d5_4
    v1 = json.loads((d5_4.PUB / 'package/tasks/D5.4/corpus.json').read_bytes()) if d5_4.PUB.is_dir() else None
    if v1 is None or not d5_4.CASES_V2.is_dir():
        pytest.skip('D5.4 package or private case set v2 not on this host')
    v2 = d5_4.load_cases_v2()['corpus']
    assert set(v1['cases']).isdisjoint(v2['cases'])
    assert cs.task_corpus('D5.4', list(v1['cases'])) == v1
    assert cs.task_corpus('D5.4', list(v2['cases'])[:3]) == v2
    monkeypatch.setenv(d5_4.CASES_ENV, 'v1')
    assert cs.task_corpus('D5.4') == v1
    assert cs.task_corpus('D5.4', list(v2['cases'])) == v2            # the cases decide, not the environment
    monkeypatch.setenv(d5_4.CASES_ENV, 'v2')
    assert cs.task_corpus('D5.4') == v2
    with pytest.raises(cs.RescaleError):
        cs.task_corpus('D5.4', [v1['cases'][0], v2['cases'][0]])


def test_d54_v2_evaluation_is_rescaled():
    """A stored full evaluation of the v2 cases (the keep-all dry run) gets a total at the old and the new scales."""
    from caesrbench.agentpod.tasks import d5_4
    if not (D54_V2_EVAL / 'run.json').is_file() or not d5_4.CASES_V2.is_dir():
        pytest.skip('stored D5.4 v2 evaluation not on this host')
    cases = list(d5_4.load_cases_v2()['cases'])
    out = cs.rescale_evaluation('D5.4', D54_V2_EVAL, cases, stored_total=None)
    old, new = out['total']['old'], out['total']['new']
    assert 99.0 < old <= 100.0 and 99.0 < new <= 100.0
