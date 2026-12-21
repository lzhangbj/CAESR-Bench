"""Official score of the public evaluate command (dt8 E3): C2 rescale, C3 reference-step table, C1/C4 unchanged.
Model-free; no Pods, no materials."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from caesrbench.agentpod import evaluate as ev_cli
from caesrbench.agentpod import official_score as osc
from caesrbench.agentpod.tasks import c2_official as co
from caesrbench.agentpod.tasks import c2_scales as cs
from caesrbench.agentpod.tasks import c3_reference_steps as rs

# A D8.1 replay as the evaluation records it (completion 60, success, 1364 control ticks; simulator R 1000).
D81_RESULT = {'completion_score': 60.0, 'control_ticks': 1364, 'efficiency_score': 29.32551319648094,
              'score': 89.32551319648094, 'success': True, 'valid': True}


def _d8_dir(tmp_path: Path, task='D8.1') -> tuple[Path, dict]:
    d = tmp_path / 'run'
    d.mkdir()
    res = {'ok': True, 'score': D81_RESULT['score'], 'task': task, 'result': dict(D81_RESULT),
           'cleanup_all_gone': True}
    (d / 'evaluation.json').write_text(json.dumps(res))
    (d / 'replay.json').write_text(json.dumps({'task_id': task, 'result': dict(D81_RESULT)}))
    return d, res


def test_d81_official_score_is_the_reference_table_score(tmp_path):
    d, res = _d8_dir(tmp_path)
    out = osc.apply('D8.1', d, res)
    assert out['evaluation_score'] == 89.32551319648094
    assert out['score'] == 74.66275659824046                       # the official (recorded) D8.1 score
    assert out['official_scoring']['table_version'] == rs.load_table()['version']
    doc = json.loads((d / rs.EVIDENCE_NAME).read_text())
    assert doc['score'] == out['score'] and doc['simulator_score'] == out['evaluation_score']
    assert res['score'] == 89.32551319648094                        # the evaluation's own dict is not changed


def test_c3_inconsistent_evidence_fails_loudly(tmp_path):
    d, res = _d8_dir(tmp_path)
    out = osc.apply('D8.1', d, {**res, 'score': 88.0})
    assert out['score'] is None and out['evaluation_score'] == 88.0 and 'official_score_error' in out
    with pytest.raises(osc.OfficialScoreError):
        osc.official('D8.1', d, {**res, 'score': 88.0})


def test_c3_not_ok_has_no_official_score(tmp_path):
    d, res = _d8_dir(tmp_path)
    out = osc.apply('D8.1', d, {**res, 'ok': False, 'score': None})
    assert out['score'] is None and out['evaluation_score'] is None and 'official_score_error' not in out


def test_task_without_entry_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.delitem(cs.TABLE, 'D4.1')
    with pytest.raises(osc.OfficialScoreError, match='no metric-scale entry'):
        osc.official('D4.1', tmp_path, {'ok': True, 'score': 50.0})
    monkeypatch.setattr(rs, 'TASKS', tuple(t for t in rs.TASKS if t != 'D9.5'))
    with pytest.raises(osc.OfficialScoreError, match='no reference-step entry'):
        osc.official('D9.5', tmp_path, {'ok': True, 'score': 50.0})


def _c2_dir(tmp_path, cases):
    d = tmp_path / 'c2'
    d.mkdir()
    (d / 'run.json').write_text(json.dumps({'cases': cases, 'results': {c: {'ok': True} for c in cases}}))
    return d


def test_c2_official_score_is_the_rescaled_total(tmp_path, monkeypatch):
    d = _c2_dir(tmp_path, ['b', 'a'])
    seen = {}

    def fake(task, eval_dir, cases, *, stored_total, corpus=None):
        seen.update(task=task, eval_dir=eval_dir, cases=cases, stored_total=stored_total)
        return {'total': {'old': stored_total, 'new': 40.46668033554038}, 'max_abs_diff': 0.0}
    monkeypatch.setattr(cs, 'rescale_evaluation', fake)
    out = osc.apply('D4.1', d, {'ok': True, 'score': 54.91690962107146, 'cleanup_all_gone': True})
    assert out['score'] == 40.46668033554038 and out['evaluation_score'] == 54.91690962107146
    assert seen == {'task': 'D4.1', 'eval_dir': d, 'cases': ['b', 'a'], 'stored_total': 54.91690962107146}
    assert json.loads((d / cs.RESULT_FILE).read_text())['total']['new'] == 40.46668033554038
    # a partial evaluation: no official total (never the evaluation's own partial mean)
    monkeypatch.setattr(cs, 'rescale_evaluation', lambda *a, **k: {'total': {'new': None}, 'max_abs_diff': None})
    part = osc.apply('D4.1', d, {'ok': True, 'score': 51.0})
    assert part['score'] is None and part['evaluation_score'] == 51.0 and 'partial' in part['official_scoring']['note']
    # a failed rescale: no score, the reason, never the raw score as official
    def boom(*a, **k):
        raise cs.RescaleMismatch('old-scale total differs')
    monkeypatch.setattr(cs, 'rescale_evaluation', boom)
    bad = osc.apply('D4.1', d, {'ok': True, 'score': 51.0})
    assert bad['score'] is None and 'old-scale total differs' in bad['official_score_error']


def test_c2_pending_scale_keeps_the_frozen_scale_score(tmp_path, monkeypatch):
    monkeypatch.setitem(cs.TABLE, 'D6.1', {**cs.TABLE['D6.1'], 'pending': {'reason': 'r', 'by': 'b', 'since': 's'}})
    out = osc.official('D6.1', tmp_path, {'ok': True, 'score': 18.0})
    assert out['score'] == 18.0 and 'pending' in out['official_scoring']['note']


@pytest.mark.parametrize('task', ['D1.1', 'D2.1', 'D3.1', 'D10.1', 'D11.1', 'D12.3'])
def test_c1_c4_results_unchanged(tmp_path, task):
    res = {'ok': True, 'score': 99.5, 'cleanup_all_gone': True}
    assert osc.apply(task, tmp_path, res) is res
    assert osc.official(task, tmp_path, res) is None
    assert list(tmp_path.iterdir()) == []


def _run_main(monkeypatch, tmp_path, task, result, capsys):
    run_dir = tmp_path / 'run'

    async def fake_evaluate(task_id, submission, rd, **kw):
        rd = Path(rd)
        rd.mkdir(parents=True, exist_ok=True)
        if task_id == 'D8.1':
            _, res = _d8_dir(tmp_path / 'src')
            for name in ('evaluation.json', 'replay.json'):
                (rd / name).write_bytes((tmp_path / 'src' / 'run' / name).read_bytes())
        ev_cli._save_result(rd, result)
        return result
    monkeypatch.setattr(ev_cli, 'evaluate_task', fake_evaluate)
    rc = ev_cli.main(['--task', task, '--submission', str(tmp_path), '--run-dir', str(run_dir)])
    out = json.loads(capsys.readouterr().out)
    return rc, out, json.loads((run_dir / 'evaluation_result.json').read_text())


def test_cli_prints_and_records_official_and_evaluation_score(tmp_path, monkeypatch, capsys):
    (tmp_path / 'src').mkdir()
    res = {'ok': True, 'score': D81_RESULT['score'], 'task': 'D8.1', 'result': dict(D81_RESULT),
           'cleanup_all_gone': True}
    rc, out, saved = _run_main(monkeypatch, tmp_path, 'D8.1', res, capsys)
    assert rc == 0
    for doc in (out, saved):
        assert doc['score'] == 74.66275659824046 and doc['evaluation_score'] == 89.32551319648094
        assert doc['official_scoring']['method'] == 'c3_reference_steps.rescore'


def test_cli_c1_output_unchanged(tmp_path, monkeypatch, capsys):
    res = {'ok': True, 'score': 97.8, 'cleanup_all_gone': True}
    rc, out, saved = _run_main(monkeypatch, tmp_path, 'D3.1', res, capsys)
    assert rc == 0 and out == {'ok': True, 'score': 97.8, 'cleanup_all_gone': True} and saved == res


def test_cli_fails_when_no_official_score(tmp_path, monkeypatch, capsys):
    monkeypatch.delitem(cs.TABLE, 'D5.1')
    rc, out, saved = _run_main(monkeypatch, tmp_path, 'D5.1', {'ok': True, 'score': 50.0, 'cleanup_all_gone': True},
                               capsys)
    assert rc == 1 and out['score'] is None and out['evaluation_score'] == 50.0 and saved['score'] is None


def test_c2_official_reads_the_evaluation_score_of_an_official_result(tmp_path):
    """c2_official cross-checks the evaluation's own total with run.json and rescales it itself: with the
    evaluate command's official result it reads 'evaluation_score', not the official 'score'."""
    d = tmp_path / 'ev'
    d.mkdir()
    (d / 'run.json').write_text(json.dumps({'cases': ['a'], 'results': {'a': {'ok': True}}, 'score': 54.9,
                                            'cleanup_all_gone': True, 'aggregate': {'primary_metric': 'm'}}))
    (d / 'evaluation_result.json').write_text(json.dumps({'ok': True, 'score': 40.4, 'evaluation_score': 54.9,
                                                          'official_scoring': {}}))
    res = co.evaluation_outcome(d, ['a'], ['a'])
    assert res['status'] == 'scored' and res['score'] == 54.9
    (d / 'evaluation_result.json').write_text(json.dumps({'ok': True, 'score': 54.9}))     # older records
    assert co.evaluation_outcome(d, ['a'], ['a'])['score'] == 54.9


# ----------------------------------------------------------------------- dt10/dt11: C1 scales, the agent run
def test_c1_tasks_with_reset_scales_get_the_official_score(tmp_path, monkeypatch):
    """dt10 A2: D1.2, D1.4 and D2.5 (active entries of c1_scales.json) are rescored from the stored judge report
    (c1_rescale.json); a C1 task without an entry and an invalid submission are unchanged."""
    from caesrbench.agentpod.tasks import c1_scales
    assert {t for t in ('D1.1', 'D1.2', 'D1.3', 'D1.4', 'D1.5', 'D2.1', 'D2.5', 'D3.5')
            if c1_scales.active_entries(t)} == {'D1.2', 'D1.4', 'D2.5'}
    (tmp_path / c1_scales.REPORT_NAME).write_text('{}')
    monkeypatch.setattr(c1_scales, '_load_report', lambda p: {'report': str(p)})
    monkeypatch.setattr(c1_scales, 'rescale_report', lambda task, report, table: {
        'schema': c1_scales.SCHEMA, 'task': task, 'total_old': 73.573, 'total_new': 79.612, 'max_abs_diff': 0.0})
    res = {'ok': True, 'status': 'evaluated', 'score': 73.573, 'cleanup_all_gone': True}
    out = osc.apply('D1.2', tmp_path, res)
    assert out['score'] == 79.612 and out['evaluation_score'] == 73.573
    assert out['official_scoring']['method'] == 'c1_scales.rescale_report'
    assert json.loads((tmp_path / c1_scales.RESULT_FILE).read_text())['total_new'] == 79.612
    inv = {'ok': True, 'status': 'invalid_submission', 'score': None, 'cleanup_all_gone': True}
    assert osc.apply('D1.2', tmp_path, inv) is inv
    # the stored score is not the report's: no official score
    bad = osc.finish('D1.2', tmp_path, {**res, 'score': 70.0})
    assert bad['score'] is None and bad['ok'] is False and 'official_score_error' in bad


def _run_dir(tmp_path):
    rd = tmp_path / 'run'
    (rd / 'submissions' / '03-explicit').mkdir(parents=True)
    (rd / 'result.json').write_text(json.dumps({'final': {'n': 3}, 'submission': {'valid': True,
                                                                                  'path': 'submissions/03-explicit'}}))
    return rd


def test_agent_run_records_the_official_score(tmp_path):
    """dt11 A1: the agent run's in-run evaluation goes through the same official-score step as the evaluate
    command: score.json 'score' is official, 'evaluation_score' the evaluation's own; evaluation_result.json too."""
    from caesrbench.agentpod import run as run_mod
    rd = _run_dir(tmp_path)

    async def fake_eval(task, sub, eval_dir, order_id):
        eval_dir.mkdir()
        res = {'ok': True, 'score': D81_RESULT['score'], 'task': task, 'result': dict(D81_RESULT),
               'cleanup_all_gone': True}
        (eval_dir / 'evaluation.json').write_text(json.dumps(res))
        (eval_dir / 'replay.json').write_text(json.dumps({'task_id': task, 'result': dict(D81_RESULT)}))
        ev_cli._save_result(eval_dir, res)
        return res
    rec = run_mod.evaluate_and_score('D8.1', rd, {'ok': True, 'cleanup_all_gone': True}, secrets=[],
                                     order_id='t', budget_default=3600, evaluate=fake_eval)
    saved = json.loads((rd / 'score.json').read_text())
    for doc in (rec, saved):
        assert doc['status'] == 'scored' and doc['score'] == 74.66275659824046
        assert doc['evaluation_score'] == 89.32551319648094
        assert doc['evaluation']['official_scoring']['method'] == 'c3_reference_steps.rescore'
    er = json.loads((rd / 'eval' / 'evaluation_result.json').read_text())
    assert er['score'] == 74.66275659824046 and (rd / 'eval' / rs.EVIDENCE_NAME).is_file()


def test_agent_run_without_official_score_is_not_scored(tmp_path, monkeypatch):
    from caesrbench.agentpod import run as run_mod
    monkeypatch.delitem(cs.TABLE, 'D4.1')
    rd = _run_dir(tmp_path)

    async def fake_eval(task, sub, eval_dir, order_id):
        eval_dir.mkdir()
        return {'ok': True, 'score': 37.2, 'cleanup_all_gone': True}
    rec = run_mod.evaluate_and_score('D4.1', rd, {'ok': True, 'cleanup_all_gone': True}, secrets=[],
                                     order_id='t', budget_default=3600, evaluate=fake_eval)
    assert rec['status'] == 'evaluation_failed' and rec['score'] is None
    assert rec['evaluation_score'] == 37.2 and 'official_score_error' in rec['evaluation']
