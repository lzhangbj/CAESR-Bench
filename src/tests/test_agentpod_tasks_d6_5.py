"""Model-free tests of D6.5: the TCP transport with the unchanged d65 protocol
(a trivial stand-in material defined here, never a submission), the single-connection and
peer-IP rule, timeout/EOF mapping, the N1 plan, the decoder, validate and the TaskSpec.
No cluster."""
from __future__ import annotations

import copy
import json
import shutil
import socket
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d6_5
from caesrbench.agentpod.tasks import d6_5_guest as g
from caesrbench.tasks.d6_5_permanent import adapter

OLD_ARTIFACT = d6_5.LOOP / d6_5.SOURCES['old_accepted'] / 'artifact'
_have_tree = (d6_5.LOOP / d6_5.SOURCES['static_input']).is_file() and d6_5.RUNTIME.is_dir()
needs_tree = pytest.mark.skipif(not _have_tree, reason='C2 loop tree or D6.5 runtime not present')

STAND_IN = '''
import numpy as np
from caesrbench.tasks.d6_5_permanent.adapter import DomainError
import time
class Material:
    def initial_state(self, context):
        return {"n": np.zeros(1), "tri": int(context["triangle_count"])}
    def evaluate(self, F, state):
        if MODE == "sleep":
            time.sleep(5)
        if MODE == "domain":
            raise DomainError("bad geometry")
        U = 0.5 * (F ** 2).sum(axis=(1, 2))
        return U, F.copy(), {"n": state["n"] + 1, "tri": state["tri"]}
'''


def write_material(tmp_path: Path, mode: str = 'plain') -> Path:
    p = tmp_path / f'material_{mode}.py'
    p.write_text(f'MODE = {mode!r}\n' + STAND_IN)
    return p


def fake_runner(results: dict):
    """What the original runner does with its material, in miniature: initial state, one trial
    (deepcopied state), commit check + deepcopy, checkpoint serialization through runner.json."""
    def run(inputs, material_path, out):
        m = ns.load_material(material_path)
        state = m.initial_state({'triangle_count': 512})
        F = np.random.default_rng(1).normal(size=(512, 3, 2))
        U, P, trial = m.evaluate(F, copy.deepcopy(state))
        m.check_state(trial)
        committed = copy.deepcopy(trial)
        cp = m.checkpoint(committed)
        results.update(F=F, U=U, P=P, checkpoint=json.loads(ns.json.dumps({'state': cp})))
        return True
    ns = SimpleNamespace(run=run, json=json, Environment=None, load_material=None)
    return ns


def listener():
    ls = g.make_listener(0, '127.0.0.1')
    return ls, ls.getsockname()[1]


def start_material(cfg, results):
    def target():
        results['material'] = g.run_material(cfg, adapter=adapter, check_identity=False)
    t = threading.Thread(target=target, daemon=True)
    t.start()
    return t


# --------------------------------------------------------------------------- transport
def test_helpers_are_the_unchanged_old_files():
    assert g.helper_identity() == {'d65_material_guest.py': g.GUEST_SHA256,
                                   'd65_material_protocol.py': g.PROTOCOL_SHA256}
    assert g.P.SCHEMA == 'harbor-d65-material-rpc-v2'
    assert g.DeadlineTransport.__mro__[1] is g.G.PipeTransport
    assert d6_5.HELPERS == {'d65_material_guest.py': g.GUEST_SHA256, 'd65_material_protocol.py': g.PROTOCOL_SHA256}


def test_round_trip_over_tcp(tmp_path):
    ls, port = listener()
    res: dict = {}
    t = start_material({'host': '127.0.0.1', 'port': port, 'seconds': 30,
                        'material': str(write_material(tmp_path))}, res)
    code, rec = g.run_solver({'seconds': 30, 'peer_ip': '127.0.0.1', 'inputs': 'x', 'out': 'y',
                              'state_dir': str(tmp_path / 'state')},
                             listener=ls, runner=fake_runner(res), adapter=adapter, check_identity=False)
    t.join(10)
    assert code == 0 and rec['status'] == 'finished' and rec['material_failure'] is None
    F = res['F']
    assert np.array_equal(res['U'], 0.5 * (F ** 2).sum(axis=(1, 2))) and np.array_equal(res['P'], F)
    assert res['checkpoint']['state'] == {'n': {'__array__': [1.0], 'dtype': '<f8', 'shape': [1]}, 'tri': 512}
    assert rec['calls'] == {'checkpoint_state': 1, 'check_state': 1, 'deepcopy_state': 2, 'evaluate': 1,
                            'initial_state': 1, 'serialize_checkpoint': 1, **({'release': rec['calls']['release']}
                                                                              if 'release' in rec['calls'] else {})}
    assert rec['connection']['peer'] == '127.0.0.1' and rec['connection']['rejected_peers'] == []
    assert json.loads((tmp_path / 'state/accepted.json').read_text())['peer'] == '127.0.0.1'
    code_m, mrec = res['material']
    assert code_m == 0 and mrec['status'] == 'closed'          # the solver closed after its last call


def test_domain_error_crosses_unchanged(tmp_path):
    ls, port = listener()
    res: dict = {}
    t = start_material({'host': '127.0.0.1', 'port': port, 'seconds': 30,
                        'material': str(write_material(tmp_path, 'domain'))}, res)
    code, rec = g.run_solver({'seconds': 30, 'peer_ip': '127.0.0.1', 'inputs': 'x', 'out': 'y'},
                             listener=ls, runner=fake_runner(res), adapter=adapter, check_identity=False)
    t.join(10)
    assert code == g.EXIT_FAILED and rec['status'] == 'failed' and rec['material_failure'] is None
    assert 'DomainError' in rec['error'] or 'rejected trial geometry' in rec['error']


def test_one_connection_only_from_the_peer_ip():
    ls, port = listener()
    out: dict = {}
    th = threading.Thread(target=lambda: out.update(r=g.accept_one(ls, '127.0.0.2', time.monotonic() + 20)),
                          daemon=True)
    th.start()
    wrong = socket.create_connection(('127.0.0.1', port), 5)          # source 127.0.0.1: closed at once
    assert wrong.recv(1) == b''
    wrong.close()
    right = socket.create_connection(('127.0.0.1', port), 5, source_address=('127.0.0.2', 0))
    th.join(10)
    conn, info = out['r']
    assert info['peer'] == '127.0.0.2' and info['rejected_peers'] == ['127.0.0.1']
    assert conn.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) == 1
    with pytest.raises(ConnectionRefusedError):                         # listener closed after the accept
        socket.create_connection(('127.0.0.1', port), 5, source_address=('127.0.0.2', 0))
    conn.close()
    right.close()


def test_no_connection_before_deadline_is_a_timeout():
    ls, port = listener()
    code, rec = g.run_solver({'seconds': 0.5, 'peer_ip': '127.0.0.1', 'inputs': 'x', 'out': 'y'},
                             listener=ls, runner=fake_runner({}), adapter=adapter, check_identity=False)
    assert code == g.EXIT_TIMEOUT and rec['status'] == 'material_failure' and rec['phase'] == 'connect'
    assert rec['material_failure']['kind'] == 'timeout'
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(('127.0.0.1', port), 2)


def test_silent_material_times_out_at_the_case_limit(tmp_path):
    ls, port = listener()
    res: dict = {}
    start_material({'host': '127.0.0.1', 'port': port, 'seconds': 30,
                    'material': str(write_material(tmp_path, 'sleep'))}, res)
    t0 = time.monotonic()
    code, rec = g.run_solver({'seconds': 2.0, 'peer_ip': '127.0.0.1', 'inputs': 'x', 'out': 'y'},
                             listener=ls, runner=fake_runner({}), adapter=adapter, check_identity=False)
    assert time.monotonic() - t0 < 4.5
    assert code == g.EXIT_TIMEOUT and rec['status'] == 'material_failure'
    assert rec['material_failure']['kind'] == 'timeout' and rec['material_failure']['operation'] == 'evaluate'


def test_closed_material_is_eof(tmp_path):
    ls, port = listener()

    def dead_peer():                       # reads the first request, then closes
        s = socket.create_connection(('127.0.0.1', port), 5)
        size = struct.unpack('>Q', s.recv(8, socket.MSG_WAITALL))[0]
        s.recv(size, socket.MSG_WAITALL)
        s.close()
    threading.Thread(target=dead_peer, daemon=True).start()
    code, rec = g.run_solver({'seconds': 20, 'peer_ip': '127.0.0.1', 'inputs': 'x', 'out': 'y'},
                             listener=ls, runner=fake_runner({}), adapter=adapter, check_identity=False)
    assert code == g.EXIT_FAILED and rec['status'] == 'material_failure'
    assert rec['material_failure']['kind'] in ('eof', 'reset')
    assert rec['material_failure']['operation'] == 'initial_state' and rec['material_failure']['call'] == 1


def test_material_role_refuses_trusted_paths(tmp_path):
    code, rec = g.run_material({'host': '127.0.0.1', 'port': 1, 'seconds': 1, 'material': 'x', 'inputs': 'y'},
                               adapter=adapter, check_identity=False)
    assert code == g.EXIT_FAILED and 'trusted case/output paths' in rec['end']


def test_failure_kinds_and_record_parsing():
    assert g.failure_kind(TimeoutError()) == 'timeout'
    assert g.failure_kind(ConnectionResetError()) == 'reset'
    assert g.failure_kind(g.P.ProtocolError('Material channel closed before a complete frame')) == 'eof'
    assert g.failure_kind(g.P.ProtocolError('Replayed or foreign material response')) == 'protocol'
    text = 'noise\nWB_D65_SOLVER={"a": 1}\n'
    assert d6_5.parse_record(text, 'WB_D65_SOLVER=') == {'a': 1}
    assert d6_5.parse_record('WB_D65_SOLVER=[1]', 'WB_D65_SOLVER=') is None
    assert d6_5.parse_record('WB_D65_SOLVER={bad', 'WB_D65_SOLVER=') is None


# --------------------------------------------------------------------------- plan, commands, decoder
@needs_tree
def test_plan_for_N1_and_commands():
    ev = d6_5.d65_evaluation()
    loaded = ev.load()
    assert ev.cases_for(loaded) == ['N1']
    rows = ec.plan_rows(loaded['invocations'], ['N1'])['N1']
    ex, ju = rows['execution'], rows['judge']
    assert d6_5.ec_original_inputs(ex['argv']) == '/public/cases/N1/inputs.json'
    assert cs.accepted_paths(ex) == ('/work/submission',) and ex['expected_outputs'] == ['result/trajectory.npz']
    assert cs.stage_input(ju) == ('/upstream', 'execution', True, '')
    jg = cs.split_static(cs.static_files(ju))
    private = [k for k in jg['/package'] if '/private/' in k and k.endswith('.npz')]
    assert private == ['releases/c2-release-20261105-r2/tasks/D6.5/release-r2/private/N1.npz']
    assert not any('/private/' in k for g_ in cs.split_static(cs.static_files(ex)).values() for k in g_)
    profile = loaded['static_input']['profile']
    res, r = ev.resources(profile, 'execution')
    assert (res.cpu, res.memory, res.workspace, res.gpu, r['seconds']) == ('16', '32768Mi', '65536Mi', 0, 1200)
    res, r = ev.resources(profile, 'judge')
    assert (res.gpu, r['seconds']) == (0, 600)
    env = d6_5.guest_environment()
    cmd = d6_5.judge_command(ju['argv'], env, file_kib=1)
    assert 'PYTHONPATH=/opt/vendor:/public' in cmd and cmd.endswith(' '.join(ju['argv'][1:]))
    with pytest.raises(ValueError):
        d6_5.judge_command(['bash', '-c', 'x'], env, file_kib=1)
    scmd = d6_5.role_command(env, 'solver', {'peer_ip': '192.0.2.1'})
    assert '/runtime/bin/python -B /opt/d65/d6_5_guest.py solver' in scmd and 'PYTHONPATH=/public' in scmd
    lit = cs.resolve_template(  # judge config with the submission inventory as a literal
        d6_5.accepted_literals(ju, d6_5.submission_receipt_values(OLD_ARTIFACT))['data_plan']['configs'][0]['template'],
        cs.stage_receipts({'status': 'candidate_failed', 'capture_failures': {'N1': 'Submission execution failed'}}))
    acc = json.loads((d6_5.LOOP / d6_5.SOURCES['old_accepted'] / 'acceptance.json').read_bytes())
    assert lit == {'accepted_inventory_sha256': acc['inventory_sha256'], 'binding_sha256': loaded['binding_sha256'],
                   'case_id': 'N1', 'execution_status': 'candidate_failed', 'task_id': 'D6.5'}


def test_execution_record_from_two_pod_overview():
    ok = {'stages': {'execution': {'run': {'exit_code': 0, 'timed_out': False, 'seconds': 230.0}, 'cleanup': True,
                                   'outputs': {'result/trajectory.npz': {'bytes': 9, 'sha256': 'a' * 64}}}},
          'outputs': {'execution': '/x'}}
    rec = cs.execution_record('N1', ok, ['trajectory.npz'], 'result')
    assert rec['status'] == 'completed' and rec['capture_failures'] == {}
    bad = copy.deepcopy(ok)
    bad['stages']['execution']['run']['exit_code'] = g.EXIT_TIMEOUT
    rec = cs.execution_record('N1', bad, ['trajectory.npz'], 'result')
    assert rec['status'] == 'candidate_failed' and rec['capture_failures'] == {'N1': 'Submission execution failed'}
    gone = copy.deepcopy(ok)
    gone['stages']['execution']['cleanup'] = False
    assert cs.execution_record('N1', gone, ['trajectory.npz'], 'result')['status'] == 'infrastructure_error'


def test_decoder_on_synthetic_report():
    from caesrbench.tasks.c2_common.reporting import TAILS
    row = {'task_id': 'D6.5', 'case': 'N1', 'metric_version': 'c2-observable-v1:D6.5', 'valid': True,
           'score_percent': 41.5, **{f'score_tail_{t}': 40.0 + i for i, t in enumerate(TAILS)}}
    out = d6_5.decode('D6.5', row, 'N1', {'status': 'completed', 'capture_failures': {}})
    assert out['valid'] and out['status'] == 'evaluated' and out['score_percent'] == 41.5
    assert out['scores'] == {f'tail_{t}': 40.0 + i for i, t in enumerate(TAILS)}
    failed = d6_5.decode('D6.5', dict(row, valid=False), 'N1',
                         {'status': 'candidate_failed', 'capture_failures': {'N1': 'Submission execution failed'}})
    assert failed['status'] == 'task_failed' and set(failed['scores'].values()) == {0.0}
    with pytest.raises(ValueError):
        d6_5.decode('D6.5', dict(row, case='N2'), 'N1', {'status': 'completed', 'capture_failures': {}})


# --------------------------------------------------------------------------- development TaskSpec
@needs_tree
def test_taskspec_validate_and_texts(tmp_path):
    spec = d6_5.d65()
    assert spec.task_id == 'D6.5' and spec.evaluation is not None
    assert not {'LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'} & set(spec.env)
    assert (spec.dev_resources.cpu, spec.dev_resources.gpu, spec.dev_seconds) == ('16', 1, 3600)
    assert {m.target for m in spec.materials} == {'/runtime', '/public'}
    launcher = d6_5.python_launcher(d6_5.guest_environment()).decode()
    assert 'export PYTHONHOME=/runtime' in launcher and 'export PYTHONPATH=/public' in launcher
    assert 'HOME=/work\n' not in launcher and launcher.rstrip().endswith('exec /runtime/bin/python "$@"')
    text = '\n'.join((d6_5.OVERRIDES / n).read_text() for n in ('TASK.md', 'DEVELOPMENT.md', 'SDK.md', 'TASK_DETAILS.md'))
    for stale in ('get_time', '20/40/50-minute', 'inspect_task', 'timeout_seconds'):
        assert stale not in text
    assert 'calls your material over a network connection' in (d6_5.OVERRIDES / 'SDK.md').read_text()
    budget = json.loads((d6_5.OVERRIDES / 'budget.json').read_text())
    assert budget['agent_time_policy'] == 'single-10m-notice-v1' and budget['reminder_interval_seconds'] is None
    good = tmp_path / 'good'
    shutil.copytree(OLD_ARTIFACT, good)
    assert spec.validate(good)[0] is True
    no_summary = tmp_path / 'nosum'
    shutil.copytree(OLD_ARTIFACT, no_summary)
    (no_summary / 'summary.md').unlink()
    assert spec.validate(no_summary)[0] is False
    linked = tmp_path / 'linked'
    shutil.copytree(OLD_ARTIFACT, linked)
    (linked / 'extra.py').symlink_to(linked / 'material.py')
    assert spec.validate(linked)[0] is False
    broken = tmp_path / 'broken'
    shutil.copytree(OLD_ARTIFACT, broken)
    (broken / 'material.py').chmod(0o644)
    (broken / 'material.py').write_text('def (:\n')
    assert spec.validate(broken)[0] is False


# --------------------------------------------------------------------------- job c2-clean 1 and 3
def test_two_pod_overview_output_failures():
    """D6.5's own overview (no run_stages): the capture comes from the TRUSTED solver Pod, so a
    missing, refused (SourceRefused) or rejected trajectory after the solver's exit 0 is an
    infrastructure error (execute() records it as RuntimeError); a non-zero exit is the candidate's."""
    run = {'exit_code': 0, 'timed_out': False, 'seconds': 230.0}
    for err in ('RuntimeError: trusted solver exited 0 without result/trajectory.npz',
                'RuntimeError: trusted solver capture copy-out failed: SourceRefused: download of '
                '/work/output/result/trajectory.npz refused: WB_LINK',
                'RuntimeError: trusted solver capture rejected: result/trajectory.npz: file type not allowed',
                'KubeError: download of /work/output/result/trajectory.npz failed (rc=137): reset'):
        ov = {'stages': {'execution': {'run': dict(run), 'cleanup': True}}, 'outputs': {}, 'error': err}
        assert cs.execution_record('N1', ov, ['trajectory.npz'], 'result')['status'] == 'infrastructure_error', err
    ov = {'stages': {'execution': {'run': dict(run, exit_code=g.EXIT_TIMEOUT), 'cleanup': True}}, 'outputs': {},
          'error': None}
    assert cs.execution_record('N1', ov, ['trajectory.npz'], 'result')['capture_failures'] == {
        'N1': 'Submission execution failed'}


def test_two_pods_use_the_public_helpers(tmp_path):
    """Solver Pod first with an empty egress list, execution Pod second with exactly the solver's
    (ip, port); both through evaluate_common.start_offline_pod; a solver address change after
    the execution Pod exists is refused (infrastructure) and both Pods are still stopped."""
    import asyncio
    from unittest import mock
    from caesrbench.agentpod import evaluate_common as ecm
    from caesrbench.agentpod import nodes
    ev = d6_5.d65_evaluation()
    loaded = ev.load()
    row = ec.plan_rows(loaded['invocations'], ['N1'])['N1']['execution']
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'material.py').write_text('')
    started, stopped = [], []

    class Env:
        def __init__(self, name):
            self.pod_name, self.pod_uid, self.pvc_uids, self.pod_spec = name, 'uid-' + name, {}, {}

    async def start(**kw):
        started.append(kw)
        return Env(kw['name'])

    async def stop(e, kube, rid):
        stopped.append(e.pod_name)
        return {'all_gone': True, 'confirmed_gone_by_uid': {f'pod/{e.pod_name}={e.pod_uid}': True}}
    ips = iter(['192.0.2.5', '192.0.2.6', '192.0.2.9'])        # solver, execution, solver re-read (changed)

    async def ip(kube, env):
        return next(ips), 'node'
    ctx = {'profile': loaded['static_input']['profile'], 'store': tmp_path / 'store', 'submission': sub,
           'order_id': 't', 'kube': mock.Mock()}
    with mock.patch.object(ecm, 'start_offline_pod', start), mock.patch.object(d6_5, 'stop_pod', stop), \
            mock.patch.object(ecm, 'pod_ip', ip), mock.patch.object(nodes, 'exclusion_details', return_value={}):
        out = asyncio.run(ev.execute('N1', row, ctx, tmp_path / 'x'))
    assert [kw['name'].rsplit('-', 1)[1] for kw in started] == ['sol', 'mat']
    assert started[0]['egress'] == [] and started[1]['egress'] == [('192.0.2.5', ev.port)]
    assert not any(m.target == '/work/submission' for m in started[0]['mounts'])
    assert any(m.target == '/work/submission' for m in started[1]['mounts'])
    assert 'changed after the execution Pod was created' in out['overview']['error']
    assert sorted(stopped) == sorted(kw['name'] for kw in started)


# --------------------------------------------------------------------------- per-case parallelism
def test_d65_parallel_cases(tmp_path, monkeypatch):
    import asyncio
    from unittest import mock

    from test_agentpod_tasks_d4 import PAR_CASES, PAR_SOURCES, check_parallel_runs, par_base, par_loaded, par_patches

    class Par(d6_5.D65Evaluation):
        def load(self):
            return par_loaded()

        def prevalidate(self, submission_dir, dest):
            Path(dest).mkdir(parents=True)
            return {}

        def guest(self):
            return {}

    vendor = SimpleNamespace(check=lambda: [], mount=lambda: None)
    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)
    monkeypatch.delenv(d6_5.PROBE_ENV, raising=False)

    def run(run_dir, parallel, log):
        ev = Par(task_id='D6.5', base=par_base(tmp_path), sources=PAR_SOURCES, runtime_manifest_sha256='x',
                 runtime_mounts={}, submission_paths={}, entrypoints={}, decode=lambda *a: {})
        with par_patches(), mock.patch.object(d6_5, 'verify_runtime', lambda *a: {}), \
                mock.patch.object(d6_5, 'vendor_material', lambda base: (vendor, {})), \
                mock.patch.object(Par, 'case', lambda self, c, rows, ctx: log.run(c, ctx)):
            return asyncio.run(ev.evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES, parallel_cases=parallel))
    check_parallel_runs(run, tmp_path, aggregate_full=False)


# --------------------------------------------------------------------------- public solver override
FROZEN_SOLVER = d6_5.LOOP / d6_5.SOURCES['package'] / 'harbor_public/D6.5' / d6_5.SOLVER_REL
REMOVED = ('plastic', 'hardening', 'yield_stress', 'linear_hardening')


@needs_tree
def test_solver_override_differs_only_in_the_signature_line():
    old = FROZEN_SOLVER.read_bytes().split(b'\n')
    new = d6_5.SOLVER_OVERRIDE.read_bytes().split(b'\n')
    assert cs.sha256_file(FROZEN_SOLVER) == d6_5.SOLVER_BASE_SHA256
    assert cs.sha256_file(d6_5.SOLVER_OVERRIDE) == d6_5.SOLVER_OVERRIDE_SHA256
    assert len(old) == len(new)
    assert [i + 1 for i, (a, b) in enumerate(zip(old, new)) if a != b] == [13]
    assert new[12] == b' def __init__(self,n=17):'
    assert old[12].startswith(b' def __init__(self,n=17,') and all(n.encode() + b'=' in old[12] for n in REMOVED)
    text = d6_5.SOLVER_OVERRIDE.read_text()
    assert not any(n in text for n in REMOVED)


@needs_tree
def test_solver_override_hash_check(tmp_path):
    si = json.loads((d6_5.LOOP / d6_5.SOURCES['static_input']).read_bytes())
    prefix = 'harbor_public/D6.5/'
    manifest = {f['path'][len(prefix):]: f['sha256'] for f in si['binding']['public_files']
                if f['path'].startswith(prefix)}
    assert manifest[d6_5.SOLVER_REL] == d6_5.SOLVER_BASE_SHA256
    delivered = d6_5.delivered_public_manifest(manifest)
    assert delivered[d6_5.SOLVER_REL] == d6_5.SOLVER_OVERRIDE_SHA256
    assert {k: v for k, v in delivered.items() if k != d6_5.SOLVER_REL} == \
        {k: v for k, v in manifest.items() if k != d6_5.SOLVER_REL}
    modified = tmp_path / 'equilibrium.py'
    modified.write_bytes(d6_5.SOLVER_OVERRIDE.read_bytes() + b'# x\n')
    with pytest.raises(ValueError, match='override differs'):
        d6_5.check_solver_override(d6_5.SOLVER_BASE_SHA256, modified)
    with pytest.raises(ValueError, match='override differs'):
        d6_5.check_solver_override(d6_5.SOLVER_BASE_SHA256, tmp_path / 'missing.py')
    link = tmp_path / 'link.py'
    link.symlink_to(d6_5.SOLVER_OVERRIDE)
    with pytest.raises(ValueError, match='override differs'):
        d6_5.check_solver_override(d6_5.SOLVER_BASE_SHA256, link)
    with pytest.raises(ValueError, match='not the frozen file'):
        d6_5.check_solver_override('0' * 64)
    with pytest.raises(ValueError, match='not the frozen file'):
        d6_5.delivered_public_manifest({k: v for k, v in manifest.items() if k != d6_5.SOLVER_REL})


@needs_tree
def test_solver_override_reaches_development_and_both_evaluation_pods(tmp_path, monkeypatch):
    # v1 case set: the solver override is the only /public override there; the v2
    # overrides are tested in test_agentpod_tasks_d6_5_cases.py
    monkeypatch.setenv(d6_5.CASE_SET_ENV, 'v1')
    import asyncio
    from unittest import mock
    from caesrbench.agentpod import evaluate_common as ecm
    from caesrbench.agentpod import nodes
    # development /public
    spec = d6_5.d65()
    pub = next(m for m in spec.materials if m.target == '/public')
    assert pub.overrides[d6_5.SOLVER_REL] == d6_5.SOLVER_OVERRIDE
    assert pub.check() == []                                 # the frozen base still matches the binding
    rec = pub.override_record()[d6_5.SOLVER_REL]
    assert (rec['base_sha256'], rec['override_sha256']) == (d6_5.SOLVER_BASE_SHA256, d6_5.SOLVER_OVERRIDE_SHA256)
    mount = pub.mount(tmp_path / 'dev')
    staged = Path(mount.sources[-1].path) / d6_5.SOLVER_REL
    assert cs.sha256_file(staged) == d6_5.SOLVER_OVERRIDE_SHA256
    # evaluation: the solver Pod and the execution Pod get the same bytes
    ev = d6_5.d65_evaluation()
    loaded = ev.load()
    rows = ec.plan_rows(loaded['invocations'], ['N1'])['N1']
    row = rows['execution']
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'material.py').write_text('')
    started = []

    class Env:
        def __init__(self, name):
            self.pod_name, self.pod_uid, self.pvc_uids, self.pod_spec = name, 'uid-' + name, {}, {}

    async def start(**kw):
        started.append(kw)
        return Env(kw['name'])

    async def stop(e, kube, rid):
        return {'all_gone': True, 'confirmed_gone_by_uid': {f'pod/{e.pod_name}={e.pod_uid}': True}}
    ips = iter(['192.0.2.5', '192.0.2.6', '192.0.2.9'])

    async def ip(kube, env):
        return next(ips), 'node'
    ctx = {'profile': loaded['static_input']['profile'], 'store': tmp_path / 'store', 'submission': sub,
           'order_id': 't', 'kube': mock.Mock()}
    with mock.patch.object(ecm, 'start_offline_pod', start), mock.patch.object(d6_5, 'stop_pod', stop), \
            mock.patch.object(ecm, 'pod_ip', ip), mock.patch.object(nodes, 'exclusion_details', return_value={}):
        out = asyncio.run(ev.execute('N1', row, ctx, tmp_path / 'x'))
    assert len(started) == 2
    for kw in started:
        m = next(m for m in kw['mounts'] if m.target == '/public')
        last = Path(m.sources[-1].path)
        assert sorted(p.relative_to(last).as_posix() for p in last.rglob('*') if p.is_file()) == [d6_5.SOLVER_REL]
        assert cs.sha256_file(last / d6_5.SOLVER_REL) == d6_5.SOLVER_OVERRIDE_SHA256
        assert cs.sha256_file(Path(m.sources[0].path) / d6_5.SOLVER_REL) == d6_5.SOLVER_BASE_SHA256
    for k in ('solver_materials', 'material_materials'):
        assert out[k]['solver_override'][d6_5.SOLVER_REL]['override_sha256'] == d6_5.SOLVER_OVERRIDE_SHA256
    # the judge row keeps the frozen file (it is not overridden there)
    assert {f['path']: f['sha256'] for f in rows['judge']['inputs']}[
        'harbor_public/D6.5/' + d6_5.SOLVER_REL] == d6_5.SOLVER_BASE_SHA256
    # a row that pins another base file is refused
    bad = copy.deepcopy(row)
    for f in bad['inputs']:
        if f['path'].endswith(d6_5.SOLVER_REL):
            f['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='not the frozen file'):
        d6_5.with_solver_override([], bad)
