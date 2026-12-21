"""Model-free tests of D5.1 on the shared C2 chain (tasks/c2_d5.py, tasks/d5.py).
No cluster: v2 plan adaptation, launcher, materials, outcome config, decoding, prevalidation."""
from __future__ import annotations

import json
import os
import shutil

import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_d5
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d5

CASE = '000'
ACCEPTED = d5.BASE / 'd51-launch/prepared/run/accepted/artifact'
pytestmark = pytest.mark.skipif(not (d5.BASE / 'd51/publication').is_dir(), reason='C2 D5.1 tree not present')


@pytest.fixture(scope='module')
def ev():
    return d5.d51_evaluation()


@pytest.fixture(scope='module')
def loaded(ev):
    return ev.load()


@pytest.fixture(scope='module')
def rows(loaded):
    return ec.plan_rows(loaded['invocations'], [CASE])[CASE]


def test_v2_adaptation(loaded):
    inv, v2 = loaded['invocations'], loaded['v2']
    assert inv['schema'] == ec.INVOCATIONS_SCHEMA and inv['adapted_from'] == c2_d5.V2_SCHEMA
    assert not any('runtime_inputs_sha256' in r for r in inv['rows']) and 'runtime_inputs' not in inv
    rt = v2['runtime']
    assert rt['matched_rootfs_files'] == rt['rootfs_files'] == 48995 and rt['runtime_inputs'] == 49004
    assert 'opt/lib/libcuda.so.1' in rt['absent_allowed'] and len(rt['absent_allowed']) == 9
    assert v2['rewrites'][f'{CASE}/execution'] == [
        {'field': 'argv[9]', 'from': '/output', 'to': '/work/output'},
        {'field': 'data_plan.output_root', 'from': '/output', 'to': '/work/output'}]
    assert v2['rewrites'][f'{CASE}/judge'][0] == {'field': 'argv[12]', 'from': '/output/report.json',
                                                  'to': '/work/output/report.json'}
    assert all(len(rw) == 2 for rw in v2['rewrites'].values()) and len(v2['rewrites']) == 24


def test_alias_rewrite_only_prefix():
    t = c2_d5.OUTPUT_ALIAS
    assert c2_d5.alias_path('/output', t) == '/work/output'
    assert c2_d5.alias_path('/output/x/report.json', t) == '/work/output/x/report.json'
    assert c2_d5.alias_path('/outputs', t) == '/outputs' and c2_d5.alias_path('/a/output', t) == '/a/output'
    row = {'argv': ['x', '--o', '/output'], 'data_plan': {'output_root': '/output'},
           'expected_outputs': ['a.json'], 'runtime_inputs_sha256': 'z'}
    out, rw = c2_d5.adapt_row(row)
    assert out['argv'] == ['x', '--o', '/work/output'] and 'runtime_inputs_sha256' not in out
    assert row['argv'][2] == '/output' and len(rw) == 2


def test_plan_case_000(ev, loaded, rows):
    assert ev.cases_for(loaded) == __import__('caesrbench.agentpod.evaluate_c2', fromlist=['x']).corpus_order(loaded['static_input']['binding'], loaded['invocations'])      # default: every case
    assert ev.cases_for(loaded)[0] == CASE and ev.cases_for(loaded, [CASE]) == [CASE]
    ex, ju = rows['execution'], rows['judge']
    assert ex['argv'] == ['python', '/package/tasks/D5.1/stage_code/rollout.py', '--public',
                          '/package/tasks/D5.1/package/public', '--submission', '/submission', '--episode',
                          f'/package/tasks/D5.1/package/private/cases/{CASE}', '--output', '/work/output',
                          '--seconds', '1200']
    assert ex['expected_outputs'] == ['response_states.json', 'execution_summary.json']
    assert cs.accepted_paths(ex) == ('/submission',) and cs.stage_input(ex) is None
    assert cs.stage_input(ju) == ('/upstream', 'execution', True, '') and cs.accepted_paths(ju) == ()
    files = cs.static_files(ex)
    case_dir = f'/package/tasks/D5.1/package/private/cases/{CASE}'
    assert files[f'{case_dir}/control.json'] == (
        f'tasks/D5.1/package/private/cases/{CASE}/control.json',
        '2d795476c18f4d8e9c0c04d1f60057f2ac94173a08a2a76a9f0373e1e9eb4a4d')
    private = sorted(g for g in files if '/private/' in g)
    assert private == [f'{case_dir}/{n}' for n in ('control.json', 'initial_state.json', 'output_times_s.json')]
    assert len([g for g in files if g.startswith('/package/tasks/D5.1/package/public/')]) == 86
    jf = cs.static_files(ju)
    assert f'{case_dir}/reference_states.json' in jf
    assert ju['argv'][-4:] == ['--output', '/work/output/report.json', '--outcome', '/stage/outcome.json']
    prof = loaded['static_input']['profile']
    res, r = ev.resources(prof, 'execution')
    assert (res.cpu, res.memory, res.workspace, res.gpu, r['seconds']) == ('16', '32768Mi', '65536Mi', 1, 1200)
    assert res.container_env == {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
    res, r = ev.resources(prof, 'judge')
    assert (res.gpu, r['seconds'], res.container_env) == (0, 600, {})
    cmd = ec.command_line(ex['argv'], file_kib=65536 * 1024, output_root='/work/output')
    assert 'mkdir /work/output || exit 92' in cmd
    assert cmd.endswith('ordinary-exec python /package/tasks/D5.1/stage_code/rollout.py --public '
                        '/package/tasks/D5.1/package/public --submission /submission --episode '
                        f'/package/tasks/D5.1/package/private/cases/{CASE} --output /work/output --seconds 1200')


def test_launcher(ev, loaded, tmp_path):
    script = c2_d5.d5_launcher_script('D5.1', ev.path('runtime') / 'rootfs', 16)
    assert 'export PATH=/public:/opt/caesrbench/runtime/bin:/usr/bin:/bin:/opt/python/bin' in script
    assert '/opt/python/lib/python3.12/site-packages/nvidia/cublas/lib' in script
    assert 'OMP_NUM_THREADS=16' in script and 'export PYTHONPATH=/public:/public/sdk:/opt/vendor' in script
    b = ev.launchers(loaded['static_input']['profile'], tmp_path)
    assert set(b['record']['execution']) == {'ordinary-exec', 'python', 'python3'}
    assert (tmp_path / 'runtime-bin/execution/python').read_text() == '#!/bin/sh\nexec /opt/python/bin/python "$@"\n'
    w = c2_d5.warmup_argv('execution', 1, 1024)
    assert w[0] == 'bash' and 'nvidia-smi -L' in w[2] and 'ordinary-exec python3 -c' in w[2]
    assert 'nvidia-smi' not in c2_d5.warmup_argv('judge', 0, 1024)[2]


def test_stage_materials(ev, rows, tmp_path):
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    mats, rec = ev.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                   nested={'/submission': sub})
    assert [(m.target, m.aliases) for m in mats] == [('/package', ()), ('/submission', ('/work/submission',)),
                                                     ('/public', ())]
    assert not any('reference_states' in k for k in rec['materials']['/package'])
    up = tmp_path / 'up'
    up.mkdir()
    (up / 'response_states.json').write_text('[]')
    mats, rec = ev.stage_materials(rows['judge'], tmp_path / 'ju', tmp_path / 'store',
                                   configs={'/stage/outcome.json': {'status': 'completed'}},
                                   nested={'/upstream': up})
    assert [m.target for m in mats] == ['/package', '/stage', '/upstream', '/public', '/opt/vendor/caesrbench',
                                        '/opt/vendor/scripts']
    assert 'tasks/d5_0_v3/point_score.py' in rec['materials']['/opt/vendor/caesrbench']
    assert json.loads((tmp_path / 'ju/stage-tree/outcome.json').read_text()) == {'status': 'completed'}
    assert not any(m.aliases for m in mats)
    assert not any(str(s.path).startswith(str(sub)) for m in mats for s in m.sources)


def _overview(exit_code, outputs):
    rec = {'run': {'exit_code': exit_code, 'timed_out': False, 'seconds': 1.0}, 'cleanup': True}
    ov = {'stages': {'execution': rec}, 'outputs': {}, 'error': None}
    if outputs is not None:
        rec['outputs'] = {f'output/{n}': {'bytes': 1, 'sha256': 'a' * 64} for n in outputs}
        ov['outputs'] = {'execution': '/x'}
    return ov


def test_outcome_config(rows):
    names = ['response_states.json', 'execution_summary.json']
    tmpl = rows['judge']['data_plan']['configs'][0]
    assert tmpl['guest_path'] == '/stage/outcome.json'
    ok = cs.execution_record(CASE, _overview(0, names), names, 'output')
    assert cs.resolve_template(tmpl['template'], cs.stage_receipts(ok)) == {'status': 'completed'}
    failed = cs.execution_record(CASE, _overview(1, names), names, 'output')
    assert cs.resolve_template(tmpl['template'], cs.stage_receipts(failed)) == {'status': 'candidate_failed'}
    assert failed['capture_failures'] == {CASE: 'Submission execution failed'}


def _report(valid=True, tail=50.0):
    r = {'case': CASE, 'metric_version': 'c2-observable-v1:D5.1', 'valid': valid, 'score_percent': tail,
         'invalid_reasons': [] if valid else ['execution_failure']}
    r.update({f'score_tail_{t}': (tail if valid else 0.0) for t in (10, 25, 50, 100)})
    return r


def test_decoder(ev):
    done = {'status': 'completed', 'capture_failures': {}}
    out = ev.decode('D5.1', _report(), CASE, done)
    assert (out['valid'], out['status'], out['score_percent'], out['aggregate']) == (True, 'evaluated', 50.0, 'partial')
    assert out['primary_metric'] == 'scores.tail_25.avg' and out['coverage']['evaluated_cases'] == [CASE]
    failed = {'status': 'candidate_failed', 'capture_failures': {CASE: 'Submission execution failed'}}
    out = ev.decode('D5.1', _report(valid=False), CASE, failed)
    assert (out['valid'], out['status'], out['score_percent']) == (False, 'task_failed', 0.0)
    with pytest.raises(ValueError):
        ev.decode('D5.1', _report(), CASE, failed)
    with pytest.raises(ValueError):
        ev.decode('D5.1', _report(), '001', done)


def test_prevalidation(ev, tmp_path):
    src = tmp_path / 'accepted'
    shutil.copytree(ACCEPTED, src)
    out = ev.prevalidate(src, tmp_path / 'ok')
    assert out['matches_old_accepted'] is True and set(out['files']) >= {'main.py', 'submission.json', 'summary.md'}
    bad = tmp_path / 'bad-src'
    shutil.copytree(ACCEPTED, bad)
    os.chmod(bad, 0o755)
    os.symlink('main.py', bad / 'link.py')
    with pytest.raises(ValueError):
        ev.prevalidate(bad, tmp_path / 'bad')


def test_aggregate_full_corpus(ev, loaded):
    cases = ev.cases_for(loaded, ec.corpus_order(loaded['static_input']['binding'], loaded['invocations']))
    reports = {c: (dict(_report(tail=40.0 if c.startswith('challenge') else 60.0), case=c), None) for c in cases}
    out = ev.aggregate('D5.1', reports)
    assert out['score'] == pytest.approx(50.0) and out['result']['coverage']['complete_corpus'] is True


def test_taskspec_builds():
    spec = d5.d51()
    assert spec.task_id == 'D5.1' and spec.evaluation is not None and 'c2-d51d' in spec.notes
    assert {m.target for m in spec.materials} == {'/opt/python', '/opt/lib', '/opt/share', '/public'}
    ok, _ = spec.validate(ACCEPTED)
    assert ok


# --------------------------------------------------------------------------- development
REPLACED = ('Use get_time; retries never reset the clock.',
            'The trusted controller provides the fixed deadline and elapsed 20/40/50-minute notices.',
            'c2-public-test', 'get_time',
            'Restricted tools expose only the operations listed above; the file is not permission to invoke a shell.',
            'Use explicit submit in the controller (finish is a compatible alias on the restricted component service).',
            'Isolated terminal, files and image tools')


@pytest.fixture(scope='module')
def spec():
    return d5.d51()


def test_dev_check_and_resources(spec):
    out = spec.check()
    assert out['ok'], out['problems']
    r = spec.dev_resources
    assert (r.cpu, r.memory, r.workspace, r.gpu, spec.dev_seconds) == ('16', '32768Mi', '65536Mi', 1, 3600)
    assert [m.target for m in spec.materials] == ['/opt/python', '/opt/lib', '/opt/share', '/public']


def test_dev_env_has_no_runtime_library_settings(spec):
    for k in ('LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'):
        assert k not in spec.env and k not in spec.dev_resources.container_env
    path = spec.env['PATH'].split(':')
    assert path.index(d5.RUNTIME_BIN) < path.index('/usr/bin') and path.index('/public') < path.index('/usr/bin')
    assert '/opt/python/bin' not in path


def test_dev_launchers(spec, ev, tmp_path):
    [m] = spec.prepare_materials(tmp_path)
    assert m.target == d5.RUNTIME_BIN == ec.RUNTIME_BIN
    b = tmp_path / 'runtime-bin'
    assert sorted(os.listdir(b)) == ['ordinary-exec', 'python', 'python3', 'wb-entry-check.py']   # c2-s16 hook
    want = c2_d5.d5_launcher_script('D5.1', ev.path('runtime') / 'rootfs', 16)
    assert (b / 'ordinary-exec').read_text() == want
    assert 'export LD_LIBRARY_PATH=' in want and 'export PYTHONHOME=/opt/python' in want
    for n in ('python3', 'python'):
        assert (b / n).read_bytes() == (b'#!/bin/sh\nexec /opt/caesrbench/runtime/bin/ordinary-exec '
                                        b'/opt/python/bin/python "$@"\n')
        assert os.access(b / n, os.X_OK)
    w = spec.warmup_argv
    assert w[0] == 'bash' and 'nvidia-smi -L' in w[2] and 'ordinary-exec python3 -c' in w[2]
    assert spec.warmup_timeout_sec == c2_d5.WARMUP_SECONDS


def test_dev_overrides_and_instruction(spec, ev):
    from caesrbench.agentpod.instruction import instruction_for
    public = [m for m in spec.materials if m.target == '/public'][0]
    assert sorted(public.overrides) == sorted(d5.OVERRIDE_FILES)
    for rel, src in public.overrides.items():
        assert src.is_file() and src.parent == d5.OVERRIDES
    assert spec.instruction_paths == [d5.OVERRIDES / 'TASK.md']
    text = instruction_for(spec, 3600, 600)
    for n in ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'DEVELOPMENT.md'):
        body = (d5.OVERRIDES / n).read_text()
        for s in REPLACED:
            assert s not in body, (n, s)
    for s in REPLACED:
        assert s not in text, s
    assert 'Run `caesrbench-time` to see the deadline; nothing resets the clock.' in text
    assert 'Run `caesrbench-submit` to submit explicitly.' in text
    assert 'one reminder line appears about 10 minutes before it' in text
    assert (d5.OVERRIDES / 'TASK.md').read_bytes() == (d5.OVERRIDES / 'PROMPT.md').read_bytes()
    base = json.loads((ev.path('package') / d5.PUBLIC_REL / 'budget.json').read_text())
    budget = json.loads((d5.OVERRIDES / 'budget.json').read_text())
    assert budget['agent_time_policy'] == 'single-10m-notice-v1' and budget['reminder_interval_seconds'] is None
    assert set(budget) == set(base)
    # stages.development.seconds 6000 -> "given by the instruction" (no program reads it)
    if base.get('stages') != budget.get('stages'):
        assert budget['stages'] == {**base['stages'], 'development': {**base['stages']['development'],
                                                                     'seconds': 'given by the instruction'}}
    assert {k for k in base if base[k] != budget[k]} - {'stages'} == {'agent_time_policy', 'reminder_interval_seconds'}


def test_dev_validate(spec, tmp_path):
    good = tmp_path / 'good'
    shutil.copytree(ACCEPTED, good)
    ok, reason = spec.validate(good)
    assert ok, reason
    link = tmp_path / 'link'
    shutil.copytree(ACCEPTED, link)
    os.chmod(link, 0o755)
    os.symlink('main.py', link / 'extra.py')
    ok, reason = spec.validate(link)
    assert not ok and 'Link' in reason
    nosum = tmp_path / 'nosum'
    shutil.copytree(ACCEPTED, nosum)
    os.chmod(nosum, 0o755)
    os.chmod(nosum / 'summary.md', 0o644)
    (nosum / 'summary.md').unlink()
    ok, reason = spec.validate(nosum)
    assert not ok and 'summary.md' in reason


# --------------------------------------------------------------------------- per-case parallelism
def test_d5_chain_parallel_cases(tmp_path, monkeypatch):
    """D5InvocationsEvaluation (D5.1, D5.3 chain): its own case(), the chain's loop."""
    import asyncio
    from unittest import mock

    from test_agentpod_tasks_d4 import PAR_CASES, PAR_SOURCES, check_parallel_runs, par_base, par_loaded, par_patches

    class Par(c2_d5.D5InvocationsEvaluation):
        def load(self):
            return par_loaded()

        def prevalidate(self, submission_dir, dest):
            Path(dest).mkdir(parents=True)
            return {}

        def launchers(self, profile, host):
            return {'mounts': {}, 'record': {}}

    from pathlib import Path
    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)

    def run(run_dir, parallel, log):
        ev = Par(task_id='D5.1', base=par_base(tmp_path), sources=PAR_SOURCES, runtime_manifest_sha256='x',
                 runtime_mounts={}, submission_paths={}, entrypoints={}, decode=lambda *a: {}, aggregate=log.aggregate)
        with par_patches(), mock.patch.object(Par, 'case', lambda self, c, rows, ctx: log.run(c, ctx)):
            return asyncio.run(ev.evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES, parallel_cases=parallel))
    ov1, ov3 = check_parallel_runs(run, tmp_path)
    assert ov1['v2_adaptation'] == ov3['v2_adaptation']
