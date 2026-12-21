"""Per-case retry of C2 evaluations: only the case that failed for an
infrastructure reason runs again; candidate or judge verdicts are never retried."""
import asyncio
import json

from caesrbench.agentpod.tasks import c2_stages as cs


class Fake(cs.InvocationsEvaluation):
    def __init__(self, script):
        self.script = {c: list(v) for c, v in script.items()}
        self.calls = []

    async def case(self, case, rows, ctx):
        self.calls.append(case)
        kind = self.script[case].pop(0)
        cdir = ctx['run_dir'] / 'cases' / case
        cdir.mkdir(parents=True)                       # as the real case(): fails if the old try is still there
        (cdir / 'execution').mkdir()
        (cdir / 'execution' / 'big.bin').write_bytes(b'x' * 10)
        (cdir / 'execution' / 'execution-record.json').write_text('{}')
        if kind == 'ok':
            rec = {'case': case, 'ok': True, 'report_sha256': 'h', 'score_percent': 50.0}
        elif kind == 'infra':
            rec = {'case': case, 'ok': False,
                   'error': 'RuntimeError: execution infrastructure failure: PodStartFailed: pod not found'}
        else:
            rec = {'case': case, 'ok': False, 'error': 'RuntimeError: judge failed: exit 1'}
        (cdir / 'case.json').write_text(json.dumps(rec))
        return rec


def run(ev, cases, tmp_path):
    ctx = {'run_dir': tmp_path}
    return asyncio.run(ev.run_cases(cases, {c: {} for c in cases}, ctx, 2))


def test_only_failed_case_reruns(tmp_path):
    ev = Fake({'a': ['ok'], 'b': ['infra', 'ok']})
    results, evidence = run(ev, ['a', 'b'], tmp_path)
    assert ev.calls.count('a') == 1 and ev.calls.count('b') == 2
    assert results['a']['ok'] and results['b']['ok']
    assert evidence['case_retries'] == {'b': 1}
    assert results['b']['earlier_tries'][0]['try'] == 1
    kept = tmp_path / 'cases-retried' / 'b.try1'
    assert (kept / 'try.json').is_file() and (kept / 'execution' / 'execution-record.json').is_file()
    assert not (kept / 'execution' / 'big.bin').exists()
    assert json.loads((tmp_path / 'cases' / 'b' / 'case.json').read_text())['earlier_tries']


def test_verdicts_are_not_retried(tmp_path):
    ev = Fake({'a': ['judge']})
    results, evidence = run(ev, ['a'], tmp_path)
    assert ev.calls == ['a'] and evidence['case_retries'] == {} and not results['a']['ok']


def test_tries_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv(cs.CASE_TRIES_ENV, '3')
    ev = Fake({'a': ['infra', 'infra', 'infra', 'ok']})
    results, evidence = run(ev, ['a'], tmp_path)
    assert ev.calls == ['a', 'a', 'a'] and not results['a']['ok'] and evidence['case_retries'] == {'a': 2}


def test_tries_env_refused(monkeypatch):
    monkeypatch.setenv(cs.CASE_TRIES_ENV, '9')
    try:
        cs.case_tries()
    except ValueError:
        return
    raise AssertionError('accepted 9')
