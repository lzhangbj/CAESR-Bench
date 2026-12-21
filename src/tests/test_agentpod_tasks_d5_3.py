"""Model-free tests of D5.3 (tasks/d5_3.py). No cluster: generated plan, alias
rewrite, launcher, warmup, materials, outcome config, decoder, validate, development spec."""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d5_3

CASE = 'C1_reserved'
_CANDIDATE_REL = '.cache/harbor/agentpod/c2-d53/scripts/candidate'


def _candidate() -> Path:
    """The example D5.3 candidate. It lives in the untracked ``.cache`` of the workspace, so a git
    worktree created under that ``.cache`` finds it in an enclosing directory."""
    here = Path(__file__).resolve().parents[2]
    for root in (here, *here.parents):
        if (root / _CANDIDATE_REL).is_dir():
            return root / _CANDIDATE_REL
    return here / _CANDIDATE_REL


CANDIDATE = _candidate()
pytestmark = pytest.mark.skipif(not (d5_3.BASE / 'publication').is_dir(), reason='C2 D5.3 tree not present')


@pytest.fixture(scope='module')
def ev():
    return d5_3.d53_evaluation()


@pytest.fixture(scope='module')
def bound(ev, tmp_path_factory):
    from caesrbench.harbor.schema import canonical_bytes
    plan = tmp_path_factory.mktemp('plan') / 'invocations.json'
    plan.write_bytes(canonical_bytes(d5_3.generate_plan(ev.path('package'), ev.path('static_input'))) + b'\n')
    return replace(ev, sources={**ev.sources, 'invocations': str(plan)})


@pytest.fixture(scope='module')
def loaded(bound):
    return bound.load()


@pytest.fixture(scope='module')
def rows(loaded):
    return ec.plan_rows(loaded['invocations'], [CASE])[CASE]


def test_generated_plan_and_runtime(ev, loaded, bound):
    raw = json.loads(Path(bound.sources['invocations']).read_bytes())
    assert raw['schema'] == 'harbor-artifact-invocations-v2' and len(raw['rows']) == 24
    assert {r['case_id'] for r in raw['rows']} == set(loaded['static_input']['binding']['case_ids'])
    assert raw['binding_sha256'] == loaded['binding_sha256']
    rt = loaded['v2']['runtime']
    assert rt['runtime_inputs'] == 49137 and rt['matched'] == 49128
    assert rt['by_prefix'] == {'bundle_manifest': 1, 'assets/runtimes/D5.3/extra/': 132,
                               'assets/runtimes/D5.3/rootfs/': 49004}
    assert len(rt['absent_allowed']) == 8 and 'rootfs/opt/lib/libcuda.so.1' in rt['absent_allowed']
    assert bound.cases_for(loaded) == __import__('caesrbench.agentpod.evaluate_c2', fromlist=['x']).corpus_order(loaded['static_input']['binding'], loaded['invocations'])      # default: every case
    assert bound.cases_for(loaded)[0] == CASE and bound.cases_for(loaded, [CASE]) == [CASE]
    assert not any('runtime_inputs_sha256' in r for r in loaded['invocations']['rows'])


def test_alias_rewrite(loaded):
    rw = loaded['v2']['rewrites']
    assert rw[f'{CASE}/execution'] == [
        {'field': 'argv[0]', 'from': '/usr/bin/python3', 'to': '/opt/caesrbench/runtime/bin/python3'},
        {'field': 'argv[10]', 'from': '/output/prediction.npz', 'to': '/work/output/prediction.npz'},
        {'field': 'data_plan.output_root', 'from': '/output', 'to': '/work/output'}]
    assert rw[f'{CASE}/judge'][0]['field'] == 'argv[0]' and rw[f'{CASE}/judge'][1]['to'] == '/work/output/report.json'
    assert len(rw) == 24 and all(len(v) == 3 for v in rw.values())


def test_plan_first_case(ev, loaded, rows):
    ex, ju = rows['execution'], rows['judge']
    ref = f'/package/assets/references/D5.3/{CASE}/data'
    assert ex['argv'] == ['/opt/caesrbench/runtime/bin/python3', '/package/src/caesrbench/harbor/tasks/d5_stage.py',
                          'command', '--submission', '/submission', '--initial', f'{ref}/initial_state.npz',
                          '--controls', f'{ref}/controls.json', '--output', '/work/output/prediction.npz']
    assert ex['expected_outputs'] == ['prediction.npz'] and ex['data_plan']['output_root'] == '/work/output'
    assert cs.accepted_paths(ex) == ('/submission', '/work/submission') and cs.stage_input(ex) is None
    files = cs.static_files(ex)
    assert len(files) == 66
    assert sorted(g for g in files if '/references/' in g) == [f'{ref}/controls.json', f'{ref}/initial_state.npz']
    assert '/package/src/caesrbench/tasks/c2_common/submission.py' in files
    assert len([g for g in files if g.startswith('/package/tasks/D5.3/public/')]) == 62
    assert ju['argv'] == ['/opt/caesrbench/runtime/bin/python3', '/package/src/caesrbench/harbor/tasks/d5_stage.py',
                          'judge', '--task', 'D5.3', '--case', CASE, '--package', '/package', '--capture', '/upstream',
                          '--output', '/work/output/report.json', '--outcome', '/stage/outcome.json']
    assert cs.stage_input(ju) == ('/upstream', 'execution', True, '') and cs.accepted_paths(ju) == ()
    assert f'{ref}/reference.npz' in cs.static_files(ju)
    prof = loaded['static_input']['profile']
    res, r = ev.resources(prof, 'execution')
    assert (res.cpu, res.memory, res.workspace, res.gpu, r['seconds']) == ('16', '32768Mi', '65536Mi', 1, 1200)
    assert res.container_env == {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
    res, r = ev.resources(prof, 'judge')
    assert (res.gpu, r['seconds'], res.container_env) == (0, 600, {})
    cmd = ec.command_line(ex['argv'], file_kib=65536 * 1024, output_root='/work/output')
    assert 'mkdir /work/output || exit 92' in cmd
    assert cmd.endswith('ordinary-exec /opt/caesrbench/runtime/bin/python3 '
                        '/package/src/caesrbench/harbor/tasks/d5_stage.py command --submission /submission '
                        f'--initial {ref}/initial_state.npz --controls {ref}/controls.json '
                        '--output /work/output/prediction.npz')


def test_launcher_and_warmup(ev, loaded, tmp_path):
    script = d5_3.d53_launcher_script(ev.path('runtime'), ev.path('package'))
    assert 'unset PYTHONHOME\n' in script and 'export PYTHONPATH=/public:/opt/share:/opt/vendor\n' in script
    assert 'export LD_LIBRARY_PATH=/opt/lib:/opt/share/lib\n' in script
    assert 'export PATH=/opt/caesrbench/runtime/bin:/usr/bin:/bin\n' in script
    assert 'OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1' in script and script.endswith('exec "$@"\n')
    b = ev.launchers(loaded['static_input']['profile'], tmp_path)
    assert set(b['record']['execution']) == set(b['record']['judge']) == {'ordinary-exec', 'python', 'python3'}
    assert (tmp_path / 'runtime-bin/execution/python3').read_text() == '#!/bin/sh\nexec /opt/python/bin/python "$@"\n'
    assert (tmp_path / 'runtime-bin/judge/ordinary-exec').read_text() == script
    w = d5_3.warmup_argv('execution', 1, 1024)
    assert w[0] == 'bash' and 'nvidia-smi -L' in w[2] and 'ordinary-exec python3 -c' in w[2]
    assert "/dev/nvidia-uvm" in w[2] and 'import PIL.Image' in w[2]
    j = d5_3.warmup_argv('judge', 0, 1024)[2]
    assert 'nvidia-smi' not in j and 'assert not list(pathlib.Path(' in j and 'nvidia-uvm' not in j


def test_stage_materials(bound, rows, tmp_path):
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    mats, rec = bound.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                      nested={'/submission': (sub, ('/work/submission',))})
    assert [(m.target, m.aliases) for m in mats] == [('/package', ()), ('/submission', ('/work/submission',)),
                                                     ('/public', ()), ('/opt/vendor/caesrbench', ())]
    assert not any('reference.npz' in k for k in rec['materials']['/package'])
    assert set(rec['materials']['/opt/vendor/caesrbench']) == {'harbor/tasks/d5_stage.py',
                                                               'tasks/c2_common/submission.py'}
    up = tmp_path / 'up'
    up.mkdir()
    (up / 'prediction.npz').write_bytes(b'x')
    mats, rec = bound.stage_materials(rows['judge'], tmp_path / 'ju', tmp_path / 'store',
                                      configs={'/stage/outcome.json': {'status': 'completed'}},
                                      nested={'/upstream': up})
    assert [m.target for m in mats] == ['/package', '/stage', '/upstream', '/public', '/opt/vendor/caesrbench',
                                        '/opt/vendor/scripts']
    assert 'tasks/d5_3_chain/scoring.py' in rec['materials']['/opt/vendor/caesrbench']
    assert json.loads((tmp_path / 'ju/stage-tree/outcome.json').read_text()) == {'status': 'completed'}


def _overview(exit_code, outputs):
    rec = {'run': {'exit_code': exit_code, 'timed_out': False, 'seconds': 1.0}, 'cleanup': True}
    ov = {'stages': {'execution': rec}, 'outputs': {}, 'error': None}
    if outputs is not None:
        rec['outputs'] = {f'output/{n}': {'bytes': 1, 'sha256': 'a' * 64} for n in outputs}
        ov['outputs'] = {'execution': '/x'}
    return ov


def test_outcome_config(rows):
    tmpl = rows['judge']['data_plan']['configs'][0]
    assert tmpl['guest_path'] == '/stage/outcome.json'
    ok = cs.execution_record(CASE, _overview(0, ['prediction.npz']), ['prediction.npz'], 'output')
    assert cs.resolve_template(tmpl['template'], cs.stage_receipts(ok)) == {'status': 'completed'}
    failed = cs.execution_record(CASE, _overview(0, []), ['prediction.npz'], 'output')
    assert cs.resolve_template(tmpl['template'], cs.stage_receipts(failed)) == {'status': 'candidate_failed'}
    assert failed['capture_failures'] == {CASE: 'Capture directory missing'}


def test_decoder_synthetic_reports(ev):
    from caesrbench.tasks.d5_common.current import zero
    good = {'case': CASE, 'metric_version': 'c2-observable-v1:D5.3', 'valid': True, 'score_percent': 41.5,
            **{f'score_tail_{t}': v for t, v in ((10, 30.0), (25, 41.5), (50, 55.0), (100, 70.0))}}
    rec = {'status': 'completed', 'capture_failures': {}}
    d = ev.decode('D5.3', good, CASE, rec)
    assert (d['status'], d['valid'], d['score_percent'], d['primary_metric']) == ('evaluated', True, 41.5,
                                                                                  'scores.tail_25.avg')
    bad = dict(zero('D5.3', 'Candidate execution failed'), case=CASE)
    d = ev.decode('D5.3', bad, CASE, {'status': 'candidate_failed', 'capture_failures': {CASE: 'x'}})
    assert (d['status'], d['valid'], d['score_percent']) == ('task_failed', False, 0.0)
    with pytest.raises(ValueError):
        ev.decode('D5.3', good, CASE, {'status': 'candidate_failed', 'capture_failures': {CASE: 'x'}})
    with pytest.raises(ValueError):
        ev.decode('D5.3', dict(good, case='C2_reserved'), CASE, rec)


@pytest.fixture(scope='module')
def spec():
    return d5_3.d53()


@pytest.mark.skipif(not CANDIDATE.is_dir(), reason='the c2-d53 example candidate (untracked .cache) is not present')
def test_validate(spec, tmp_path):
    good = tmp_path / 'good'
    shutil.copytree(CANDIDATE, good)
    ok, reason = spec.validate(good)
    assert ok, reason
    nosum = tmp_path / 'nosum'
    shutil.copytree(CANDIDATE, nosum)
    (nosum / 'summary.md').unlink()
    assert spec.validate(nosum)[0] is False
    linked = tmp_path / 'linked'
    shutil.copytree(CANDIDATE, linked)
    os.symlink('main.py', linked / 'other.py')
    assert spec.validate(linked)[0] is False
    badcmd = tmp_path / 'badcmd'
    shutil.copytree(CANDIDATE, badcmd)
    (badcmd / 'submission.json').write_text('{"command": "python3 main.py"}')
    assert spec.validate(badcmd)[0] is False


def test_development_spec(spec, tmp_path):
    assert not {'LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'} & set(spec.env)
    assert spec.env['PATH'].index(d5_3.RUNTIME_BIN) < spec.env['PATH'].index('/usr/bin')
    r = spec.dev_resources
    assert (r.cpu, r.memory, r.workspace, r.gpu, spec.dev_seconds) == ('16', '32768Mi', '65536Mi', 1, 3600)
    assert [m.target for m in spec.materials] == ['/opt/python', '/opt/lib', '/opt/share', '/public']
    assert str(spec.materials[2].sources[0].path).endswith('rootfs/opt/d53-extra')
    assert set(spec.materials[3].overrides) == set(d5_3.OVERRIDE_FILES)
    assert 'nvidia-smi -L' in spec.warmup_argv[2]
    mats = spec.prepare_materials(tmp_path)
    assert [m.target for m in mats] == [d5_3.RUNTIME_BIN]
    assert (tmp_path / 'runtime-bin/python3').read_bytes() == d5_3.PYTHON_LAUNCHER
    assert (tmp_path / 'runtime-bin/ordinary-exec').read_text() == d5_3.d53_launcher_script(
        spec.evaluation.path('runtime'), spec.evaluation.path('package'))


def test_overrides_text(spec):
    text = Path(spec.instruction_path).read_text()
    assert spec.instruction_path == d5_3.OVERRIDES / 'TASK.md'
    for gone in ('get_time', 'CPU-only', '20/40/50-minute', 'Use explicit submit in the controller',
                 'not permission to invoke a shell'):
        assert gone not in text
    assert 'caesrbench-submit' in text and 'caesrbench-time' in text and 'one visible H100 GPU' in text
    assert (d5_3.OVERRIDES / 'PROMPT.md').read_text() == text
    for n in ('SDK.md', 'TASK_DETAILS.md', 'contract.json'):
        assert 'CPU-only' not in (d5_3.OVERRIDES / n).read_text()
    assert 'inspect_image' not in (d5_3.OVERRIDES / 'TASK_DETAILS.md').read_text()
    base = d5_3.BASE / 'publication/package' / d5_3.PUBLIC_REL
    b, o = json.loads((base / 'budget.json').read_text()), json.loads((d5_3.OVERRIDES / 'budget.json').read_text())
    assert (o['agent_time_policy'], o['reminder_interval_seconds']) == ('single-10m-notice-v1', None)
    assert {k: v for k, v in o.items() if k not in ('agent_time_policy', 'reminder_interval_seconds')} == \
        {k: v for k, v in b.items() if k not in ('agent_time_policy', 'reminder_interval_seconds')}
    c, oc = json.loads((base / 'contract.json').read_text()), json.loads((d5_3.OVERRIDES / 'contract.json').read_text())
    # common_operations values name the new harness's commands (keys unchanged)
    assert oc['submission'] == c['submission'] and {k for k in c if c[k] != oc[k]} == {'tools', 'metric',
                                                                                        'common_operations'}
    assert set(oc['common_operations']) == set(c['common_operations'])
    # only the metric's scales sentence differs (per-group scales, tasks/c2_scales.py)
    assert {k for k in c['metric'] if c['metric'][k] != oc['metric'][k]} == {'scales'}
