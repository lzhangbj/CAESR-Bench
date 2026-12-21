"""Model-free tests of D6.2: plan from the recorded invocations, commands and
launchers, runtime manifest check, decoder on the old report, prevalidation, TaskSpec.
case-set selection (v2 default, v1 by environment) and, when the private
v2 set is present on this machine, its plan rows (opaque ids, neutral controls path, no
comparison step). No cluster, no submitted code executed."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d6_2

CASE = 'test_H1_a'
OLD_ARTIFACT = d6_2.LOOP / d6_2.OLD_RUN / 'accepted/artifact'
pytestmark = pytest.mark.skipif(not (d6_2.LOOP / d6_2.PREP).is_dir() or not d6_2.SEALED.is_dir(),
                                reason='C2 prepared D6.2 tree or sealed runtime not present')


V2_PRESENT = (d6_2.CASES_V2 / 'manifest.json').is_file()
needs_v2 = pytest.mark.skipif(not V2_PRESENT, reason='private D6.2 v2 case set not present on this machine')


@pytest.fixture(scope='module')
def ev():
    return d6_2.d62_evaluation(cases='v1')


@pytest.fixture(scope='module')
def loaded(ev):
    return ev.load()


def test_plan_for_test_H1_a(ev, loaded):
    assert ev.cases_for(loaded) == __import__('caesrbench.agentpod.evaluate_c2', fromlist=['x']).corpus_order(loaded['static_input']['binding'], loaded['invocations'])      # default: every case
    assert ev.cases_for(loaded)[0] == CASE and ev.cases_for(loaded, [CASE]) == [CASE]
    rows = ec.plan_rows(loaded['invocations'], [CASE])[CASE]
    ex, ju = rows['execution'], rows['judge']
    assert ex['argv'] == ['python3', '/public/run_material.py', '--material', '/work/submission/material.py',
                          '--controls', f'/package/releases/c2-release-20261105-r2/tasks/D6.2/private/{CASE}_controls.json',
                          '--protocol', '/public/protocol.json', '--output', '/work/output/prediction']
    assert ex['expected_outputs'] == ['prediction/prediction.npz', 'prediction/report.json']
    assert cs.accepted_paths(ex) == ('/work/submission',) and cs.stage_input(ex) is None
    assert set(cs.split_static(cs.static_files(ex))) == {'/public', '/package'}
    assert cs.stage_input(ju) == ('/upstream', 'execution', True, '')
    jg = cs.split_static(cs.static_files(ju))
    assert f'releases/c2-release-20261105-r2/tasks/D6.2/private/{CASE}_reference.npz' in jg['/package']
    assert not any('/private/test_' in k and CASE not in k for k in jg['/package'])
    profile = loaded['static_input']['profile']
    res, r = ev.resources(profile, 'execution')
    assert (res.cpu, res.memory, res.workspace, res.gpu, r['seconds']) == ('16', '32768Mi', '65536Mi', 0, 1200)
    res, r = ev.resources(profile, 'judge')
    assert (res.gpu, r['seconds']) == (0, 600)
    env, _ = d6_2.guest_environment()
    cmd = d6_2.command_line(ex['argv'], env, file_kib=65536 * 1024)
    assert 'ordinary-exec' not in cmd and 'mkdir' not in cmd
    assert cmd.endswith("exec env -i HOME=/work TMPDIR=/tmp /opt/caesrbench/runtime/bin/python3 /public/run_material.py "
                        "--material /work/submission/material.py --controls /package/releases/c2-release-20261105-r2/"
                        f"tasks/D6.2/private/{CASE}_controls.json --protocol /public/protocol.json "
                        "--output /work/output/prediction")
    cmp = d6_2.command_line(ev.comparison_argv('/work/output', '/upstream', '/stage/d6-judge.json'), env,
                            file_kib=1, stdout='/work/output/comparison.json')
    assert cmp.endswith('/opt/vendor/caesrbench/harbor/d62_native_compare.py --release-root '
                        '/package/releases/c2-release-20261105-r2 --upstream /upstream --native '
                        '/work/output/native.json --context /stage/d6-judge.json --public /public '
                        '> /work/output/comparison.json')
    with pytest.raises(ValueError):
        d6_2.command_line(['bash', '-c', 'x'], env, file_kib=1)
    # the judge config gets the submission inventory as a literal (D6InvocationsEvaluation)
    lit = d6_2.accepted_literals(ju, d6_2.submission_receipt_values(OLD_ARTIFACT))
    cfg = {c['guest_path']: cs.resolve_template(c['template'], cs.stage_receipts(
        {'status': 'completed', 'capture_failures': {}})) for c in lit['data_plan']['configs']}
    acc = json.loads((d6_2.LOOP / d6_2.OLD_RUN / 'accepted/acceptance.json').read_bytes())
    assert cfg == {'/stage/d6-judge.json': {'accepted_inventory_sha256': acc['inventory_sha256'],
                                            'binding_sha256': loaded['binding_sha256'], 'case_id': CASE,
                                            'execution_status': 'completed', 'task_id': 'D6.2'}}


def test_launchers_and_runtime(tmp_path):
    env, python = d6_2.guest_environment()
    assert python == '/opt/d62/bin/python'
    bins = d6_2.development_launchers()
    text = bins['python3'].decode()
    assert bins['python'] == bins['python3'] and text.rstrip().endswith('exec /opt/d62/bin/python "$@"')
    for k, v in env.items():
        assert (f'export {k}=' in text) == (k not in ('HOME', 'TMPDIR'))
    assert 'export PYTHONPATH=/public\n' in text and 'export OMP_NUM_THREADS=1\n' in text
    judge = d6_2.python_launcher(env, python, pythonpath='/opt/vendor:/public').decode()
    assert 'export PYTHONPATH=/opt/vendor:/public\n' in judge
    assert bins['c2-public-test'] == (b'#!/bin/sh\nexec /opt/caesrbench/runtime/bin/python3 /public/c2_tools.py '
                                      b'run-demo "$@"\n')
    r = d6_2.verify_runtime(hash_files=False)
    assert r['files'] == 22277 and r['symlinks']['bin/python'] == '/usr/bin/python3.10'


def test_decoder_on_old_report(ev):
    old = json.loads((d6_2.LOOP / d6_2.VERIFIER / CASE / 'judge/outputs/native.json').read_bytes())
    rec = {'status': 'completed', 'capture_failures': {}}
    out = ev.decode('D6.2', old, CASE, rec)
    assert out['valid'] is True and out['status'] == 'evaluated'
    assert round(out['score_percent'], 4) == 14.4149
    assert round(out['scores']['tail_25'], 4) == 14.4149
    with pytest.raises(ValueError):
        ev.decode('D6.2', old, 'test_H1_b', rec)


def test_prevalidation(ev, tmp_path):
    out = ev.prevalidate(OLD_ARTIFACT, tmp_path / 'ok')
    assert out['matches_old_accepted'] is True
    assert set(out['files']) == {'material.py', 'params.json', 'summary.md'}
    bad = tmp_path / 'bad-src'
    shutil.copytree(OLD_ARTIFACT, bad)
    (bad / 'material.py').chmod(0o644)
    (bad / 'material.py').write_text('def broken(:\n')
    with pytest.raises(ValueError):
        ev.prevalidate(bad, tmp_path / 'bad')


def test_taskspec(tmp_path, monkeypatch):
    monkeypatch.setenv(d6_2.CASE_SET_ENV, 'v1')
    spec = d6_2.d62()
    assert spec.evaluation.case_set == 'v1' 
    assert spec.task_id == 'D6.2' and spec.evaluation is not None
    assert not {'LD_LIBRARY_PATH', 'PYTHONPATH', 'PYTHONHOME'} & set(spec.env)
    assert {m.target for m in spec.materials} == {'/opt/d62', '/public'}
    assert (spec.dev_resources.cpu, spec.dev_resources.gpu, spec.dev_seconds) == ('16', 1, 3600)
    pub = next(m for m in spec.materials if m.target == '/public')
    assert set(pub.overrides) == set(d6_2.OVERRIDE_FILES) and all(Path(p).is_file() for p in pub.overrides.values())
    # contract.json/task_contract.json keep the old operation names as JSON keys (structure
    # unchanged); their values are checked in test_agentpod_tasks_c2_stale.py
    text = '\n'.join(Path(p).read_text() for n, p in pub.overrides.items()
                     if n not in ('contract.json', 'task_contract.json'))
    for stale in ('get_time', '20/40/50-minute', 'inspect_task', 'timeout_seconds', 'periodic-20m'):
        assert stale not in text
    assert 'c2-public-test' in (d6_2.OVERRIDES / 'DEVELOPMENT.md').read_text()
    budget = json.loads((d6_2.OVERRIDES / 'budget.json').read_text())
    assert budget['agent_time_policy'] == 'single-10m-notice-v1' and budget['reminder_interval_seconds'] is None
    ok, why = spec.validate(OLD_ARTIFACT)
    assert ok, why
    bad = tmp_path / 'bad'
    shutil.copytree(OLD_ARTIFACT, bad)
    (bad / 'material.py').chmod(0o644)
    (bad / 'material.py').write_text('def broken(:\n')
    assert spec.validate(bad)[0] is False
    nosum = tmp_path / 'nosum'
    shutil.copytree(OLD_ARTIFACT, nosum)
    (nosum / 'summary.md').unlink()
    assert spec.validate(nosum)[0] is False
    mats = spec.prepare_materials(tmp_path / 'host')
    assert [m.target for m in mats] == ['/opt/caesrbench/runtime/bin']
    assert sorted(p.name for p in (tmp_path / 'host/runtime-bin').iterdir()) == ['c2-public-test', 'python', 'python3']


# --------------------------------------------------------------------------- job c2-clean 2
def _fake_case(ev, loaded, case, tmp_path):
    """``ev.case`` with ``run_stages`` replaced by a host fake that writes each declared output;
    returns (case record, stages run)."""
    from unittest import mock
    import asyncio
    import hashlib
    old = json.loads((d6_2.LOOP / d6_2.VERIFIER / f'{CASE}/judge/outputs/native.json').read_bytes())
    calls = []

    async def fake(stages, run_dir, **kw):
        st = stages[0]
        calls.append(st)
        out = Path(run_dir) / 'outputs' / st.name
        rows = {}
        for o in st.outputs:
            p = out / o
            p.parent.mkdir(parents=True, exist_ok=True)
            data = (json.dumps(dict(old, case=case)).encode() if o.endswith('native.json') else
                    b'{"passed": true}' if o.endswith(d6_2.COMPARISON) else b'{}')
            p.write_bytes(data)
            rows[o] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        return {'ok': True, 'cleanup_all_gone': True, 'outputs': {st.name: str(out)},
                'stages': {st.name: {'ok': True, 'cleanup': True, 'outputs': rows,
                                     'run': {'exit_code': 0, 'timed_out': False, 'seconds': 1.0}}}}
    rows = ec.plan_rows(loaded['invocations'], [case])[case]
    run_dir = tmp_path / 'run'
    ctx = {'run_dir': run_dir, 'order_id': 't', 'kube': mock.Mock(), 'cleanups': [], 'store': run_dir / 'host/store',
           'submission': OLD_ARTIFACT, 'profile': loaded['static_input']['profile'],
           'bin': {'execution': [], 'judge': []}}
    with mock.patch.object(d6_2, 'run_stages', fake):
        rec = asyncio.run(ev.case(case, rows, ctx))
    return rec, calls


def test_comparison_step_only_for_test_H1_a(ev, loaded, tmp_path):
    rec, calls = _fake_case(ev, loaded, CASE, tmp_path / 'a')
    assert 'error' not in rec, rec.get('error')
    judge = calls[1]
    assert [s.name for s in judge.steps] == ['judge', 'comparison']
    assert judge.outputs == ['output/native.json', 'output/comparison.json']
    assert rec['same_capture_comparison'] == {'passed': True} and rec['comparison_command']
    rec, calls = _fake_case(ev, loaded, 'test_H1_b', tmp_path / 'b')
    assert 'error' not in rec, rec.get('error')
    judge = calls[1]
    assert [s.name for s in judge.steps] == ['judge'] and judge.outputs == ['output/native.json']
    assert rec['same_capture_comparison'] == {'ran': False,
                                              'reason': 'old comparison script supports only test_H1_a'}
    assert rec['comparison_command'] is None and rec['ok'] is True and rec['status'] == 'evaluated'


# --------------------------------------------------------------------------- per-case parallelism
def test_d6_chain_and_d62_parallel_cases(tmp_path, monkeypatch):
    """D6InvocationsEvaluation (D6.1, D6.3: the chain's loop) and D62Evaluation (own evaluate)."""
    import asyncio
    from unittest import mock

    from test_agentpod_tasks_d4 import PAR_CASES, PAR_SOURCES, check_parallel_runs, par_base, par_loaded, par_patches
    from caesrbench.agentpod.tasks import c2_d6

    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)
    for cls, extra in ((c2_d6.D6InvocationsEvaluation, ()), (d6_2.D62Evaluation, ('verify_runtime',))):
        class Par(cls):
            def load(self):
                return par_loaded()

            def prevalidate(self, submission_dir, dest):
                Path(dest).mkdir(parents=True)
                return {}

            def launchers(self, profile, host):
                return {'mounts': {}, 'record': {}}

        def run(run_dir, parallel, log, Par=Par):
            ev = Par(task_id='D6.x', base=par_base(tmp_path), sources=PAR_SOURCES, runtime_manifest_sha256='x',
                     runtime_mounts={}, submission_paths={}, entrypoints={}, decode=lambda *a: {},
                     aggregate=log.aggregate)
            with par_patches(), mock.patch.object(d6_2, 'verify_runtime', lambda *a: {}), \
                    mock.patch.object(Par, 'case', lambda self, c, rows, ctx: log.run(c, ctx)):
                return asyncio.run(ev.evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES, parallel_cases=parallel))
        sub = tmp_path / cls.__name__
        sub.mkdir()
        # D6.2 has no 12-case aggregation (score = mean); the chain aggregates when given one
        check_parallel_runs(run, sub, aggregate_full=cls is not d6_2.D62Evaluation)


# --------------------------------------------------------------------------- case sets
def test_case_set_selection(monkeypatch):
    monkeypatch.delenv(d6_2.CASE_SET_ENV, raising=False)
    assert d6_2.case_set() == 'v2'
    monkeypatch.setenv(d6_2.CASE_SET_ENV, 'v1')
    assert d6_2.case_set() == 'v1' and d6_2.case_set('v2') == 'v2'
    monkeypatch.setenv(d6_2.CASE_SET_ENV, 'v3')
    with pytest.raises(ValueError):
        d6_2.case_set()
    v1 = d6_2.d62_evaluation(cases='v1')
    assert v1.sources == d6_2.SOURCES and v1.comparison_case == d6_2.COMPARISON_CASE
    assert len(d6_2.CASES_V2_MANIFEST_SHA256) == 64


@pytest.fixture(scope='module')
def ev2():
    return d6_2.d62_evaluation(cases='v2')


@needs_v2
def test_v2_default_and_plan(ev2, monkeypatch):
    monkeypatch.delenv(d6_2.CASE_SET_ENV, raising=False)
    assert d6_2.d62_evaluation().case_set == 'v2'
    assert d6_2.verify_cases_v2()['manifest_sha256'] == d6_2.CASES_V2_MANIFEST_SHA256
    assert ev2.case_set == 'v2' and ev2.comparison_case is None and ev2.sources == d6_2.SOURCES_V2
    loaded = ev2.load()
    order = ec.corpus_order(loaded['static_input']['binding'], loaded['invocations'])
    assert order == [f'c{i:02d}' for i in range(1, 13)]
    assert ev2.cases_for(loaded, order) == order
    rows = ec.plan_rows(loaded['invocations'], order)
    text = json.dumps(loaded['invocations']['rows'])
    assert 'test_' not in text and '/private/demo_' not in text
    for c in order:
        ex, ju = rows[c]['execution'], rows[c]['judge']
        assert ex['argv'][ex['argv'].index('--controls') + 1] == d6_2.V2_CONTROLS
        files = cs.static_files(ex)
        assert files[d6_2.V2_CONTROLS][0] == str(d6_2.CASES_V2 / f'private/{c}_controls.json')
        assert not any(re.search(r'c\d\d', gp) for gp in files)          # no id reaches the execution Pod
        assert cs.accepted_paths(ex) == ('/work/submission',)
        assert ju['argv'][ju['argv'].index('--case') + 1] == c
        jf = cs.static_files(ju)
        pre = '/package/releases/c2-release-20261105-r2/tasks/D6.2/private/'
        assert {gp for gp in jf if gp.startswith(pre)} == {f'{pre}{c}_controls.json', f'{pre}{c}_reference.npz',
                                                            }
        assert jf[f'{pre}{c}_reference.npz'][0] == str(d6_2.CASES_V2 / f'private/{c}_reference.npz')
        val = ju['data_plan']['configs'][0]['template']['value']
        assert val['case_id']['value'] == c and val['binding_sha256']['value'] == loaded['binding_sha256']


@needs_v2
def test_v2_no_comparison_step(ev2, tmp_path):
    loaded = ev2.load()
    rec, calls = _fake_case(ev2, loaded, 'c01', tmp_path / 'v2')
    assert 'error' not in rec, rec.get('error')
    judge = calls[1]
    assert [s.name for s in judge.steps] == ['judge'] and judge.outputs == ['output/native.json']
    assert rec['same_capture_comparison'] == d6_2.COMPARISON_DROPPED and rec['comparison_command'] is None
    assert d6_2.V2_CONTROLS in rec['execution_command'] and 'c01' not in rec['execution_command']
