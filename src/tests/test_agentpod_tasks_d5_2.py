"""Model-free tests of D5.2 (tasks/d5_2.py). No cluster: TaskSpec check, launchers,
chain plan (gate + first case rows), host gate verdict on synthetic outputs, decoding, validate."""
from __future__ import annotations

import json
import os
import shutil

import pytest

from caesrbench.agentpod.evaluate_common import check_output_files
from caesrbench.agentpod.tasks import d5_2

OLD = d5_2.OLD_VERIFIER
ACCEPTED = d5_2.OLD_RUN / 'accepted/artifact'
CASE = 'D2_box_diagonal_ordinary_1'
OLD_PLUGIN = '940b9b861ecf7d16d3965ea53e6219dea3744bab65adf12f779435f2aad9c076'
PARAMS = {'friction': 0.15, 'state': 'stateless'}
pytestmark = pytest.mark.skipif(not d5_2.PKG.is_dir() or not OLD.is_dir(), reason='C2 D5.2 tree not present')


@pytest.fixture(scope='module')
def spec():
    return d5_2.d52()


def test_taskspec_check_env_and_text(spec):
    r = spec.check()
    assert r['ok'], r['problems'][:5]
    assert set(r['overrides']['/public']) == set(d5_2.OVERRIDE_FILES)
    assert 'LD_LIBRARY_PATH' not in spec.env and 'PYTHONHOME' not in spec.env and 'PYTHONPATH' not in spec.env
    assert spec.env['PATH'].split(':')[1] == d5_2.RUNTIME_BIN
    assert spec.instruction_paths == [d5_2.OVERRIDES / 'TASK.md']
    text = (d5_2.OVERRIDES / 'TASK.md').read_text()
    assert 'get_time' not in text and '20/40/50' not in text and 'caesrbench-submit' in text
    assert (d5_2.OVERRIDES / 'PROMPT.md').read_text() == text
    budget = json.loads((d5_2.OVERRIDES / 'budget.json').read_text())
    assert budget['agent_time_policy'] == 'single-10m-notice-v1' and budget['reminder_interval_seconds'] is None
    assert {m.target for m in spec.materials} == {'/opt/python', '/opt/lib', '/opt/share', '/public'}
    res = spec.dev_resources
    assert (res.cpu, res.memory, res.workspace, res.gpu) == ('16', '32768Mi', '65536Mi', 1)
    assert spec.dev_seconds == 3600 and isinstance(spec.evaluation, d5_2.D52Evaluation)


def test_launchers_carry_the_library_path():
    launchers = d5_2.d43_launchers('simulation')
    assert set(launchers) == {'python', 'python3', 'd43-exec'} and launchers['python'] == launchers['python3']
    text = launchers['python'].decode()
    assert 'export LD_LIBRARY_PATH=' in text and ':/opt/lib:' in text and 'nvidia/cuda_runtime/lib' in text
    assert text.rstrip().endswith('exec /opt/python/bin/python "$@"')
    assert launchers['d43-exec'].decode().rstrip().endswith('exec "$@"')


# sha256 of the development launchers, pinned from the code BEFORE the change
# (.cache/harbor/agentpod/c2-d52fix/launchers-before.txt); they must stay byte-identical.
DEV_LAUNCHER_SHA256 = {'python': '01dd9e4fb4127142f663d3586be4188436a9cbb341226aaee645da74c04e2572',
                       'python3': '01dd9e4fb4127142f663d3586be4188436a9cbb341226aaee645da74c04e2572',
                       'd43-exec': 'f6256269721cf89bc34bd06cba371d8d31aec3759fdac5da1e0207b32102c30c'}


def test_development_launchers_unchanged():
    import hashlib
    dev = d5_2.d43_launchers('development')
    assert {n: hashlib.sha256(d).hexdigest() for n, d in dev.items()} == DEV_LAUNCHER_SHA256
    assert all(d5_2.LAUNCHER_PYTHONPATH_OLD.encode() in d for d in dev.values())


def test_evaluation_launchers_name_no_submission():
    dev, ev = d5_2.d43_launchers('development'), d5_2.d43_launchers('simulation')
    assert set(ev) == set(dev)
    for n, data in ev.items():
        text = data.decode()
        lines = [ln for ln in text.splitlines() if 'PYTHONPATH' in ln]
        assert lines == ['export PYTHONPATH=/public/sdk'], (n, lines)
        assert 'submission' not in text and '/work:' not in text
        # only the PYTHONPATH line differs from the development launcher
        assert text == dev[n].decode().replace(d5_2.LAUNCHER_PYTHONPATH_OLD, d5_2.LAUNCHER_PYTHONPATH_NEW)


def test_evaluation_launcher_transformation_is_checked():
    good = d5_2.d43_launchers('development')['python']
    assert d5_2.evaluation_launcher(good).count(b'export PYTHONPATH=/public/sdk\n') == 1
    old = d5_2.LAUNCHER_PYTHONPATH_OLD.encode()
    bad = [good.replace(old, b''),                                   # no PYTHONPATH line
           good.replace(old, old + old),                             # twice
           good.replace(old, b'export PYTHONPATH=/public/sdk:/submission\n'),   # other text
           good.replace(old, old + b'export PYTHONPATH="$PYTHONPATH:/work/submission"\n'),
           good + b'# /submission\n']                                # submission named elsewhere
    for data in bad:
        with pytest.raises(ValueError):
            d5_2.evaluation_launcher(data)


def test_extra_py_files_are_still_a_valid_submission(spec, tmp_path):
    """The validator does not reject unknown files: a stray .py stays a valid submission."""
    sub = tmp_path / 'sub'
    shutil.copytree(ACCEPTED, sub)
    (sub / 'numpy.py').write_text('raise SystemExit(99)\n')
    (sub / 'pkg').mkdir()
    (sub / 'pkg/json.py').write_text('x = 1\n')
    ok, msg = spec.validate(sub)
    assert ok, msg
    pre = d5_2.D52Evaluation().prevalidate(sub, tmp_path / 'copy')
    assert 'numpy.py' in pre['files'] and pre['params'] == {'friction': PARAMS['friction'], 'state': PARAMS['state']}


def test_plan_rows_match_stage_plans():
    p = d5_2.plan(PARAMS, CASE, 'D2_box_diagonal')
    rows, pub = p['rows'], '/package/tasks/D5.2/public'
    common = ['--plugin', '/upstream/candidate.so', '--friction', '0.15', '--state', 'stateless']
    assert rows['gate_compile']['argv'] == ['python', pub + '/sdk/compile_plugin.py', '/submission/contact.cu', '/output']
    assert rows['gate_compile']['pod_argv'][-1] == '/work/output'
    assert rows['gate_rollout']['argv'] == ['python', pub + '/sdk/simulate.py', '--root', '/output', '--case',
                                            'D2_box_diagonal', *common]
    assert rows['gate_rollout']['pod_argv'][3] == '/work/output' and rows['gate_rollout']['pod_argv'][7] == \
        '/work/upstream/candidate.so'
    assert rows['execution']['argv'] == ['python', pub + '/sdk/simulate.py', '--root', '/output', '--case',
                                         'D2_box_diagonal', *common, '--control',
                                         f'/package/assets/references/D5.2/{CASE}/controls.json']
    assert rows['execution']['pod_argv'][7] == '/upstream/candidate.so'      # real /upstream mount in execution
    assert rows['judge']['argv'][:3] == ['/opt/python/bin/python', '/package/src/caesrbench/harbor/tasks/d5_stage.py',
                                         'judge'] and rows['judge']['pod_argv'][-1] == '/work/output/report.json'
    assert d5_2.plan(PARAMS, CASE, 'x', candidate_failed=True)['rows']['judge']['argv'][-1] == '--candidate-failed'
    # the old compiler command used exactly this public path (rpath of the plugin)
    old = json.loads((OLD / 'global/gate/gate_compile/outputs/compile.json').read_bytes())['command']
    assert f'-Xlinker={pub}/native/uipc/_native' in old


def test_stage_objects(tmp_path):
    ev = d5_2.D52Evaluation()
    sub, plug, ctrl, tasks, up, bindir = (tmp_path / n for n in ('sub', 'plug', 'ctrl', 'tasks', 'up', 'bin'))
    for d in (sub, plug, ctrl, tasks, up, bindir):
        d.mkdir()
    gate = ev.gate_stage(PARAMS, sub, bindir)
    assert [s.name for s in gate.steps] == ['compile', 'pin', 'rollout'] and gate.steps[0].allow_failure
    assert gate.resources.gpu == 1 and '.so' in gate.output_suffixes and gate.output_root == '/work'
    targets = {m.target: m for m in gate.materials}
    assert targets['/package/tasks/D5.2/public'].aliases == ('/public',)
    assert targets['/submission'].aliases == ('/stage/submission',)
    ex = ev.execution_stage(PARAMS, CASE, 'D2_box_diagonal', plug, ctrl, bindir)
    t = {m.target for m in ex.materials}
    assert {'/upstream', f'/package/assets/references/D5.2/{CASE}', '/package/tasks/D5.2/public'} <= t
    assert '/submission' not in t and ex.resources.gpu == 1 and ex.seconds == 1200
    assert ex.outputs == [f'output/D2_box_diagonal/{n}' for n in ('trajectory.npz', 'frame_stats.json', 'receipt.json')]
    ju = ev.judge_stage(PARAMS, CASE, 'D2_box_diagonal', up, tasks, candidate_failed=False)
    jt = {m.target: m for m in ju.materials}
    assert ju.resources.gpu == 0 and ju.seconds == 600 and ju.outputs == ['report.json']
    assert jt['/package/src/caesrbench'].aliases == ('/opt/vendor/caesrbench',)
    py = jt['/opt/python']
    assert [s.into for s in py.sources[1:]] == [f'{d5_2.SITE}/trimesh', f'{d5_2.SITE}/igl']
    host = tmp_path / 'case'
    controls, task_dir = ev.stage_case_inputs(CASE, host)
    assert sorted(p.name for p in controls.iterdir()) == ['controls.json']          # never trajectory.npz
    assert {'references.json', 'cases.json', 'corpus.json'} <= {p.name for p in task_dir.iterdir()}


def _gate_outputs(tmp_path, *, frame_rows=None, plugin_bytes=None):
    out = tmp_path / 'out'
    (out / 'gate-compile').mkdir(parents=True)
    (out / 'upstream').mkdir()
    (out / 'output/D2_box_diagonal').mkdir(parents=True)
    shutil.copyfile(OLD / 'global/gate/gate_compile/outputs/compile.json', out / 'gate-compile/compile.json')
    for d in ('gate-compile', 'upstream'):
        shutil.copyfile(OLD / 'global/gate/gate_compile/outputs/candidate.so', out / d / 'candidate.so')
    if plugin_bytes is not None:
        (out / 'upstream/candidate.so').write_bytes(plugin_bytes)
    src = OLD / 'global/gate/gate_rollout/outputs/D2_box_diagonal'
    for n in ('trajectory.npz', 'frame_stats.json', 'receipt.json'):
        shutil.copyfile(src / n, out / 'output/D2_box_diagonal' / n)
    if frame_rows is not None:
        rows = json.loads((src / 'frame_stats.json').read_bytes())[:frame_rows]
        (out / 'output/D2_box_diagonal/frame_stats.json').write_text(json.dumps(rows))
    return out


def _overview(out, *, compile_rc=0, pin_rc=0, rollout_rc=0, pin_sha=OLD_PLUGIN):
    steps = [{'name': 'compile', 'ran': True, 'exit_code': compile_rc, 'timed_out': False},
             {'name': 'pin', 'ran': True, 'exit_code': pin_rc, 'stdout_tail': f'WB_GATE_PLUGIN_SHA256={pin_sha}\n'},
             {'name': 'rollout', 'ran': rollout_rc is not None, 'exit_code': rollout_rc, 'timed_out': False}]
    return {'stages': {'gate': {'cleanup': True, 'steps': steps, 'outputs': check_output_files(
        out, suffixes=('.json', '.npz', '.so'), max_bytes=1 << 30)}}, 'outputs': {'gate': str(out)}}


def test_gate_verdict_pass(tmp_path):
    ev = d5_2.D52Evaluation()
    ev.check_metric()
    out = _gate_outputs(tmp_path)
    v = d5_2.gate_verdict(_overview(out), out, truth_path=ev.gate_truth())
    assert v['status'] == 'gate_passed' and v['valid'] is True and v['plugin_sha256'] == OLD_PLUGIN, v


def test_gate_verdict_fail_and_infra(tmp_path):
    truth = d5_2.D52Evaluation().gate_truth()
    out = _gate_outputs(tmp_path / 'a', frame_rows=4799)
    v = d5_2.gate_verdict(_overview(out), out, truth_path=truth)
    assert v['status'] == 'gate_failed' and v['valid'] is False and 'frame_stats' in v['reason']
    v = d5_2.gate_verdict(_overview(out, compile_rc=1, pin_rc=4, rollout_rc=None), out, truth_path=truth)
    assert v['status'] == 'gate_failed' and v['reason'].startswith('compile failed')
    out2 = _gate_outputs(tmp_path / 'b')
    v = d5_2.gate_verdict(_overview(out2, rollout_rc=1), out2, truth_path=truth)
    assert v['status'] == 'gate_failed' and 'rollout' in v['reason']
    out3 = _gate_outputs(tmp_path / 'c', plugin_bytes=b'changed')
    v = d5_2.gate_verdict(_overview(out3), out3, truth_path=truth)
    assert v['status'] == 'infrastructure_error' and 'identity changed' in v['reason']
    v = d5_2.gate_verdict({'stages': {'gate': {'cleanup': False}}, 'error': 'x'}, out2, truth_path=truth)
    assert v['status'] == 'infrastructure_error'


def test_pin_line_parsing():
    assert d5_2.PLUGIN_LINE.findall('x\nWB_GATE_PLUGIN_SHA256=' + 'a' * 64 + '\n') == ['a' * 64]
    assert 'rm -rf "$o" && mkdir "$o"' in d5_2.PIN_SCRIPT and 'chmod 0444' in d5_2.PIN_SCRIPT


def test_decoder_and_gate_failure_rows():
    from caesrbench.agentpod.tasks.c2_d5 import aggregate_d5, decode_d5
    ev = d5_2.D52Evaluation()
    corpus, order = ev.corpus(), ev.case_ids()
    decode = decode_d5(corpus)
    report = {'case': CASE, 'metric_version': 'c2-observable-v1:D5.2', 'valid': True, 'score_percent': 61.0,
              **{f'score_tail_{t}': 50.0 + t / 10 for t in (10, 25, 50, 100)}}
    d = decode('D5.2', report, CASE, {'status': 'completed', 'capture_failures': {}})
    assert d['valid'] is True and d['status'] == 'evaluated' and d['score_percent'] == 52.5
    with pytest.raises(ValueError):
        decode('D5.2', dict(report, case='other'), CASE, {'status': 'completed', 'capture_failures': {}})
    with pytest.raises(ValueError):
        decode('D5.2', report, CASE, {'status': 'candidate_failed', 'capture_failures': {CASE: 'x'}})
    rows = d5_2.gate_failure_reports(order)
    assert len(rows) == 12 and all(r['reason'] == d5_2.GATE_FAILED and r['probe_status'] == 'not_executed'
                                   for r in rows.values())
    reports = {c: (r, decode('D5.2', r, c, {'status': 'candidate_failed', 'capture_failures': {c: d5_2.GATE_FAILED}}))
               for c, r in rows.items()}
    assert all(x[1]['status'] == 'task_failed' and x[1]['score_percent'] == 0.0 for x in reports.values())
    assert aggregate_d5(corpus)('D5.2', reports)['score'] == 0.0


def test_validate_accepts_and_rejects(spec, tmp_path):
    ok, why = spec.validate(ACCEPTED)
    assert ok, why
    bad = tmp_path / 'bad'
    shutil.copytree(ACCEPTED, bad)
    (bad / 'params.json').write_text(json.dumps({'friction': 0.1, 'state': 'other'}))
    assert spec.validate(bad)[0] is False
    (bad / 'params.json').unlink()
    assert spec.validate(bad)[0] is False


def test_old_case_outputs_pass_host_check():
    rows = check_output_files(OLD / f'cases/{CASE}/execution/outputs', suffixes=('.json', '.npz'), max_bytes=96 << 20)
    assert set(rows) == {f'D2_box_diagonal/{n}' for n in ('trajectory.npz', 'frame_stats.json', 'receipt.json')}


# --------------------------------------------------------------------------- job c2-clean 1
# Invalid candidate outputs (gate rollout and case execution) are candidate failures; the real
# run_stages runs with fake offline Pods whose filesystem is a host directory.
import asyncio  # noqa: E402
import dataclasses  # noqa: E402
import io  # noqa: E402
import shlex  # noqa: E402
import tarfile  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from caesrbench.agentpod import evaluate_common as ecm  # noqa: E402
from caesrbench.agentpod import nodes  # noqa: E402
from caesrbench.agentpod.environment import safe_extract  # noqa: E402
from caesrbench.agentpod.environment import SourceRefused  # noqa: E402
from caesrbench.agentpod.backend_common import KubeError  # noqa: E402

NAN_JSON = b'[{"x": NaN}]'


class _Res:
    def __init__(self, stdout='', stderr='', return_code=0):
        self.stdout, self.stderr, self.return_code = stdout, stderr, return_code


class FakePod:
    """``answers``: ``{command substring: (exit code, stdout)}``; first match wins, else 0."""

    def __init__(self, root, answers=None, transport=False):
        self.root, self.answers, self.transport = Path(root), answers or {}, transport
        self.pod_name, self.pod_uid, self.pvc_uids = 'p', 'u', {}
        self.max_transfer_bytes, self.commands = 1 << 30, []

    def _p(self, path):
        return self.root / path.lstrip('/')

    async def exec(self, command, cwd=None, env=None, timeout_sec=None):
        if command.startswith('[ -e'):
            have = [a[6] for a in (shlex.split(p) for p in command.split('; '))
                    if a[:2] == ['[', '-e'] and self._p(a[2]).exists()]
            return _Res(stdout='\n'.join(have))
        if command.startswith('mkdir -p'):
            return _Res()
        self.commands.append(command)
        for key, (rc, out) in self.answers.items():
            if key in command:
                return _Res(stdout=out, return_code=rc)
        return _Res()

    async def kill_all(self):
        return 0

    def _tar(self, p, arc):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w') as tf:
            tf.add(p, arcname=arc)
        buf.seek(0)
        return buf

    async def download_file(self, src, dst):
        p = self._p(src)
        if self.transport:
            raise KubeError(f'download of {src} failed (rc=137): connection reset')
        if p.is_symlink():                   # as environment._download_sync since d9e25f6c
            raise SourceRefused(src, 'link')
        if not p.is_file():
            raise SourceRefused(src, 'missing' if not p.exists() else 'not_file')
        return safe_extract(self._tar(p, p.name), Path(dst).parent, max_bytes=self.max_transfer_bytes,
                            single_file_target=Path(dst))


def _with_pods(coro_fn, pods):
    it = iter(pods)

    async def start(**kw):
        return next(it)

    async def stop(e, kube, rid):
        return {'all_gone': True}
    with mock.patch.object(ecm, 'start_offline_pod', start), mock.patch.object(ecm, 'stop_pod', stop), \
            mock.patch.object(nodes, 'exclusion_details', return_value={'nodes': []}):
        return asyncio.run(coro_fn())


def _gate_pod(tmp_path, *, frame_stats=None, drop=(), transport=False):
    """Fake gate Pod holding the old gate files under /work (as after compile/pin/rollout)."""
    out = _gate_outputs(tmp_path / 'files')
    root = tmp_path / 'pod'
    shutil.copytree(out, root / 'work')
    if frame_stats is not None:
        (root / 'work/output/D2_box_diagonal/frame_stats.json').write_bytes(frame_stats)
    for rel in drop:
        (root / 'work' / rel).unlink()
    answers = {'compile_plugin.py': (0, ''), 'WB_GATE_PLUGIN': (0, f'WB_GATE_PLUGIN_SHA256={OLD_PLUGIN}\n'),
               'simulate.py': (0, '')}
    return FakePod(root, answers, transport)


def _run_gate(tmp_path, pod, **replace):
    ev = d5_2.D52Evaluation()
    st = dataclasses.replace(ev.gate_stage(PARAMS, ACCEPTED, tmp_path / 'bin'), materials=[], warmup_argv=None,
                             **replace)
    gdir = tmp_path / 'gate'
    go = _with_pods(lambda: ecm.run_stages([st], gdir, shared_seconds=d5_2.GATE_SECONDS, order_id='t',
                                           kube=mock.Mock()), [pod])
    out = Path(go['outputs']['gate']) if 'gate' in (go.get('outputs') or {}) else gdir / 'outputs/gate'
    return go, d5_2.gate_verdict(go, out, truth_path=ev.gate_truth())


def test_gate_invalid_rollout_outputs_fail_the_gate(tmp_path):
    go, v = _run_gate(tmp_path / 'ok', _gate_pod(tmp_path / 'ok'))
    assert v['status'] == 'gate_passed', (go.get('error'), v)
    go, v = _run_gate(tmp_path / 'nan', _gate_pod(tmp_path / 'nan', frame_stats=NAN_JSON))
    assert 'non-finite' in go['error']
    assert v['status'] == 'gate_failed' and v['valid'] is False, v
    assert v['reason'] == 'gate rollout outputs invalid: output/D2_box_diagonal/frame_stats.json: non-finite number'
    assert v['output_check']['side'] == 'candidate'
    go, v = _run_gate(tmp_path / 'miss', _gate_pod(tmp_path / 'miss', drop=('output/D2_box_diagonal/trajectory.npz',)))
    assert go['reason'] == 'outputs_missing' and v['status'] == 'gate_failed', v
    pod = _gate_pod(tmp_path / 'big')
    trusted = sum(p.stat().st_size for d in ('gate-compile', 'upstream') for p in (pod.root / 'work' / d).iterdir())
    go, v = _run_gate(tmp_path / 'big', pod, output_max_bytes=trusted + 1024)
    assert v['status'] == 'gate_failed' and v['reason'].endswith('Capture size exceeded'), (go.get('error'), v)
    # a failed compile with unreadable outputs is still the compile failure
    pod = _gate_pod(tmp_path / 'cc', frame_stats=NAN_JSON)
    pod.answers['compile_plugin.py'] = (1, '')
    go, v = _run_gate(tmp_path / 'cc', pod)
    assert v['status'] == 'gate_failed' and v['reason'].startswith('compile failed'), v


def test_gate_transport_error_stays_infrastructure(tmp_path):
    go, v = _run_gate(tmp_path, _gate_pod(tmp_path, transport=True))
    assert v['status'] == 'infrastructure_error' and v['output_check']['side'] == 'infrastructure', v


def _d52_case(tmp_path, files, *, transport=False):
    ev = d5_2.D52Evaluation()
    refs, corpus = ev.references(), ev.corpus()
    shape = refs[CASE]['shape_id']
    plugin_dir = tmp_path / 'plugin'
    plugin_dir.mkdir(parents=True)
    shutil.copyfile(OLD / 'global/gate/gate_compile/outputs/candidate.so', plugin_dir / 'candidate.so')
    bindir = tmp_path / 'bin'
    d5_2.write_launchers(bindir, 'simulation')
    xroot, jroot = tmp_path / 'pod-x', tmp_path / 'pod-j'
    for n, data in files.items():
        p = xroot / f'work/output/{shape}/{n}'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    report = {'case': CASE, 'metric_version': 'c2-observable-v1:D5.2', 'valid': False, 'score_percent': 0.0,
              'invalid_reasons': ['execution_failure'], **{f'score_tail_{t}': 0.0 for t in (10, 25, 50, 100)}}
    (jroot / 'work/output').mkdir(parents=True)
    (jroot / 'work/output/report.json').write_text(json.dumps(report))
    xpod, jpod = FakePod(xroot, transport=transport), FakePod(jroot)
    real = ecm.run_stages

    async def no_materials(stages, *a, **kw):       # the runtime trees are not needed by fake Pods
        return await real([dataclasses.replace(s, materials=[], warmup_argv=None) for s in stages], *a, **kw)
    reports, cleanups = {}, []
    with mock.patch.object(ecm, 'run_stages', no_materials):
        rec = _with_pods(lambda: ev.case(CASE, shape, PARAMS, plugin_dir, bindir, tmp_path / 'run', 't', mock.Mock(),
                                         cleanups, reports, corpus, OLD_PLUGIN), [xpod, jpod])
    return rec, xpod, jpod


def test_case_invalid_outputs_are_decoded_candidate_failures(tmp_path):
    good = {n: (OLD / f'cases/{CASE}/execution/outputs/D2_box_diagonal/{n}').read_bytes()
            for n in ('trajectory.npz', 'frame_stats.json', 'receipt.json')}
    for i, (files, text) in enumerate([(dict(good, **{'frame_stats.json': NAN_JSON}), 'non-finite number'),
                                       ({k: v for k, v in good.items() if k != 'trajectory.npz'}, 'missing capture'),
                                       (dict(good, **{'receipt.json': b'{"a": '}), None)]):
        rec, xpod, jpod = _d52_case(tmp_path / str(i), files)
        assert 'error' not in rec, rec.get('error')
        assert rec['execution']['status'] == 'candidate_failed', rec['execution']
        if text is not None:
            assert text in rec['execution']['capture_failures'][CASE]
        assert len(jpod.commands) == 1 and '--candidate-failed' in jpod.commands[0]
        assert (rec['status'], rec['valid'], rec['score_percent'], rec['ok']) == ('task_failed', False, 0.0, True)
    rec, xpod, jpod = _d52_case(tmp_path / 't', good, transport=True)
    assert rec['execution']['status'] == 'infrastructure_error' and not jpod.commands
    assert 'execution infrastructure failure' in rec['error']


def test_gate_symlinked_rollout_output_fails_the_gate(tmp_path):
    pod = _gate_pod(tmp_path)
    f = pod.root / 'work/output/D2_box_diagonal/frame_stats.json'
    f.rename(f.with_name('real.json'))
    os.symlink('real.json', f)
    go, v = _run_gate(tmp_path, pod)
    assert 'refused: WB_LINK' in go['error']
    assert v['status'] == 'gate_failed' and v['reason'] == 'gate rollout outputs invalid: Nonregular capture', v


# --------------------------------------------------------------------------- per-case parallelism
def test_d52_gate_once_then_parallel_cases(tmp_path, monkeypatch):
    """The gate runs once, before every case; then the cases (1 or 3 at a time)."""
    from types import SimpleNamespace

    from test_agentpod_tasks_d4 import PAR_CASES, check_parallel_refused, check_parallel_runs
    from caesrbench.agentpod.tasks import c2_d5
    from caesrbench.agentpod.tasks import c2_stages as cs

    plugin = b'\x7fELF fake plugin'
    gates = []

    class Par(d5_2.D52Evaluation):
        def corpus(self):
            return {}

        def case_ids(self):
            return list(PAR_CASES)

        def references(self):
            return {c: {'shape_id': f's{c}'} for c in PAR_CASES}

        def prevalidate(self, submission, dest):
            Path(dest).mkdir(parents=True)
            return {'params': {}}

        def check_metric(self):
            return None

        def gate_truth(self):
            return tmp_path / 'truth'

        def verify_inputs(self):
            return {}

        def gate_stage(self, params, submission, bindir):
            return SimpleNamespace(resources=SimpleNamespace(gpu=1))

        def compare_gate(self, verdict, overview):
            return {}

    async def gate_run_stages(stages, run_dir, **kw):
        assert not log_now['log'].events, 'the gate must finish before any case starts'
        gates.append(run_dir)
        out = Path(run_dir) / 'outputs/gate'
        (out / 'upstream').mkdir(parents=True)
        (out / 'upstream/candidate.so').write_bytes(plugin)
        return {'outputs': {'gate': str(out)}, 'cleanup_all_gone': True, 'stages': {'gate': {}}}

    log_now: dict = {}
    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)

    def run(run_dir, parallel, log):
        log_now['log'] = log

        async def fake_case(self, case, shape, params, plugin_dir, bindir, run_dir, order_id, kube, cleanups,
                            reports, corpus, plugin_sha, gauge=None):
            assert shape == f's{case}' and plugin_sha == hashlib.sha256(plugin).hexdigest()
            cleanups.append(True)
            ctx = {'gauge': gauge}
            rec = await log.run(case, ctx)
            reports[case] = ctx['reports'][case]
            return rec
        with mock.patch.object(d5_2, 'write_launchers', lambda bindir, role: {}), \
                mock.patch.object(d5_2, 'plan', lambda *a, **k: {}), \
                mock.patch.object(d5_2, 'gate_verdict', lambda go, out, truth_path: {
                    'status': 'passed', 'plugin_sha256': hashlib.sha256(plugin).hexdigest()}), \
                mock.patch.object(ecm, 'run_stages', gate_run_stages), \
                mock.patch.object(c2_d5, 'aggregate_d5', lambda corpus: log.aggregate), \
                mock.patch.object(Par, 'case', fake_case):
            return asyncio.run(Par().evaluate(tmp_path / 'sub', run_dir, cases=PAR_CASES, kube=mock.Mock(),
                                              parallel_cases=parallel))
    (tmp_path / 'sub').mkdir()
    ov1, ov3 = check_parallel_runs(run, tmp_path)
    assert len(gates) == 3 and ov1['stage_runs'] == ov3['stage_runs'] == 6        # 1 gate + 5 cases each
    assert ov3['parallel']['peak_alive']['gpus'] >= 2

    async def evaluate(run_dir, **kw):
        return await Par().evaluate(tmp_path / 'sub', run_dir, cases=PAR_CASES, **kw)
    check_parallel_refused(evaluate, tmp_path, monkeypatch)


import hashlib  # noqa: E402


# --------------------------------------------------------------------------- submit-time build check
def test_build_check_command_line(spec, tmp_path):
    """The gate's compile command adapted to the development container; the script is only parsed here
    (``sh -n``), never run on the host (it writes under /tmp)."""
    import subprocess
    assert spec.submission_python is None
    assert spec.submission_check == [{'argv': ['/bin/sh', '/opt/caesrbench/runtime/bin/wb-build-check'],
                                      'name': 'build', 'timeout_sec': 180, 'tail_lines': 20}]
    s = d5_2.BUILD_CHECK_SCRIPT
    assert ('TMPDIR=$d /opt/caesrbench/runtime/bin/wb-build-python /public/sdk/compile_plugin.py '
            '/work/submission/contact.cu "$d/out" >"$d/log" 2>&1\n') in s
    assert "d=$(mktemp -d /tmp/wb-build-check.XXXXXX)" in s and "trap 'rm -rf \"$d\"' EXIT" in s
    assert 'cd "$d"' in s and '> /work/submission' not in s and '>/work/submission' not in s
    assert s.rstrip().endswith('exit "$rc"')
    assert subprocess.run(['sh', '-n', '-c', s], capture_output=True).returncode == 0
    [m] = spec.prepare_materials(tmp_path)
    b = tmp_path / 'runtime-bin'
    assert sorted(os.listdir(b)) == ['d43-exec', 'python', 'python3', 'wb-build-check', 'wb-build-python']
    assert (b / 'wb-build-check').read_text() == s
    # the evaluation (simulation) launcher: PYTHONPATH /public/sdk only, no submission path
    py = (b / 'wb-build-python').read_bytes()
    assert py == d5_2.d43_launchers('simulation')['python'] and b'submission' not in py
    assert d5_2.LAUNCHER_PYTHONPATH_NEW.encode() in py and os.access(b / 'wb-build-python', os.X_OK)



def test_interaction_coefficients_are_withheld_everywhere(spec):
    """"<withheld>" in files, WB_WITHHELD = -1.0e30 in contact_tabular; the same override set
    for development and the evaluation Pods; no withheld number left in an overridden file."""
    import ast
    src = (d5_2.OVERRIDES / 'sdk/design.py').read_text()
    phys = next(n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Assign)
                and getattr(n.targets[0], 'id', None) == 'PHYSICS')
    kw = {k.arg: ast.literal_eval(k.value) for k in phys.keywords if not isinstance(k.value, ast.Name)}
    for k in ('cloth_table_friction', 'object_table_friction', 'self_friction', 'cloth_object_friction'):
        assert kw[k] == '<withheld>'
    assert kw['contact_stiffness'] == 4e8          # public: the solver library itself reads it
    assert kw['contact_distance_m'] == .001 and kw['thickness_radius_m'] == .0006 and kw['rigid_kappa'] == 1e8
    base = (d5_2.PKG / 'public/public/sdk/design.py').read_text()
    assert [l for l in src.splitlines() if not l.startswith(('PHYSICS=', '# \'<withheld>\''))] == \
        [l for l in base.splitlines() if not l.startswith('PHYSICS=')]
    sim = (d5_2.OVERRIDES / 'sdk/simulate.py').read_text()
    assert 'WB_WITHHELD=-1.0e30\n' in sim and 'contact_stiffness=4e8' not in sim
    abi = (d5_2.OVERRIDES / 'sdk/include/plugin_abi.h').read_text()
    assert '#define WB_WITHHELD (-1.0e30)' in abi and '#define WB_IS_WITHHELD(x)' in abi and '1.0e29' in abi
    dev = next(m for m in spec.materials if m.target == '/public')
    ev = d5_2.D52Evaluation().public_material()
    assert ev.overrides == dev.overrides and set(d5_2.WITHHELD_FILES) <= set(ev.overrides)
    for name in d5_2.OVERRIDE_FILES:
        text = (d5_2.OVERRIDES / name).read_text()
        for bad in ('friction=.18', 'friction=.4', 'friction=.25', 'only hidden',
                    'cloth-body friction is hidden', '不是待猜测物理'):
            assert bad not in text, (name, bad)
    for name in ('TASK.md', 'PROMPT.md', 'TASK_DETAILS.md'):
        text = (d5_2.OVERRIDES / name).read_text()
        assert 'The following quantities are intentionally withheld:' in text and 'WB_IS_WITHHELD(x)' in text
