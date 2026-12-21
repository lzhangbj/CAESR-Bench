"""Model-free tests of the shared C2 chain (tasks/c2_stages.py) and D4.1.
No cluster: plan building, capture-failure config, decoding of the old report, prevalidation."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d4

BASE = d4.LOOP / 'r25/D4/d41'
CASE = 'test_stem_bend_r2_01'
pytestmark = pytest.mark.skipif(not BASE.is_dir(), reason='C2 prepared D4.1 tree not present')


@pytest.fixture(scope='module')
def ev():
    return d4.d41_evaluation()


@pytest.fixture(scope='module')
def loaded(ev):
    return ev.load()


def test_plan_from_recorded_invocations(ev, loaded):
    assert ev.cases_for(loaded) == __import__('caesrbench.agentpod.evaluate_c2', fromlist=['x']).corpus_order(loaded['static_input']['binding'], loaded['invocations'])      # default: every case
    assert ev.cases_for(loaded)[0] == CASE and ev.cases_for(loaded, [CASE]) == [CASE]
    rows = ec.plan_rows(loaded['invocations'], [CASE])[CASE]
    ex, ju = rows['execution'], rows['judge']
    assert ex['argv'] == ['python3', '/stage/code/rollout.py', '--public', '/public', '--submission',
                          '/stage/submission', '--episode', '/stage/episode', '--output', '/work/capture',
                          '--seconds', '1200']
    assert ec.special_inputs(ex) == {'accepted': '/stage/submission'}
    assert ec.special_inputs(ju) == {'stage': (f'/stage/captures/{CASE}', 'execution', True)}
    groups = cs.split_static(cs.static_files(ex))
    assert set(groups) == {'/public', '/stage'}
    assert set(groups['/stage']) == {'episode/control.json', 'episode/output_times_s.json',
                                     'runtime/runtime_manifest.json', 'code/public_test.py', 'code/rollout.py',
                                     'code/state_contract.py'}
    assert groups['/stage']['episode/control.json'][0] == f'private/cases/{CASE}/control.json'
    jg = cs.split_static(cs.static_files(ju))
    assert set(jg) == {'/stage'}
    assert f'package/private/cases/{CASE}/reference.npz' in jg['/stage']
    assert not any('private/cases/' in k and CASE not in k for k in jg['/stage'])
    # limits and resources from the profile
    res, r = ev.resources(loaded['static_input']['profile'], 'execution')
    assert (res.cpu, res.memory, res.workspace, res.gpu, r['seconds']) == ('16', '32768Mi', '65536Mi', 1, 1200)
    assert res.container_env == {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
    res, r = ev.resources(loaded['static_input']['profile'], 'judge')
    assert (res.gpu, r['seconds'], res.container_env) == (0, 600, {})
    cmd = ec.command_line(ex['argv'], file_kib=r['workspace_mib'] * 1024, output_root=None)
    assert 'mkdir' not in cmd and cmd.endswith("ordinary-exec python3 /stage/code/rollout.py --public /public "
                                               "--submission /stage/submission --episode /stage/episode "
                                               "--output /work/capture --seconds 1200")


def test_stage_tree_with_mountpoints(ev, loaded, tmp_path):
    rows = ec.plan_rows(loaded['invocations'], [CASE])[CASE]
    up = tmp_path / 'up'
    up.mkdir()
    (up / 'prediction_states.npz').write_bytes(b'x')
    mats, rec = ev.stage_materials(rows['judge'], tmp_path / 'judge', tmp_path / 'store',
                                   configs={'/stage/failures.json': {}}, nested={f'/stage/captures/{CASE}': up})
    targets = [m.target for m in mats]
    assert targets == ['/stage', f'/stage/captures/{CASE}']
    tree = tmp_path / 'judge/stage-tree'
    assert json.loads((tree / 'failures.json').read_text()) == {}
    assert (tree / 'captures' / CASE / cs.MOUNTPOINT).is_file()
    assert (tree / 'code/score.py').is_file()
    assert rec['static_bytes'] < 512 << 20


def _overview(exit_code, outputs, error=None):
    rec = {'run': {'exit_code': exit_code, 'timed_out': False, 'seconds': 1.0}, 'cleanup': True}
    ov = {'stages': {'execution': rec}, 'outputs': {}, 'error': error}
    if outputs is not None:
        rec['outputs'] = {f'capture/{n}': {'bytes': 1, 'sha256': 'a' * 64} for n in outputs}
        ov['outputs'] = {'execution': '/x'}
    return ov


def test_capture_failure_config():
    names = ['prediction_states.npz', 'execution_summary.json']
    ok = cs.execution_record(CASE, _overview(0, names), names, 'capture')
    assert ok['status'] == 'completed' and ok['capture_failures'] == {}
    assert cs.stage_receipts(ok) == {'execution': {'status': 'completed',
                                                   'execution_evidence': {'capture_failures': {}}}}
    tmpl = {'key': ['execution_evidence', 'capture_failures'], 'source': 'stage', 'stage_id': 'execution',
            'type': 'receipt_value'}
    assert ec.resolve_template(tmpl, {}, cs.stage_receipts(ok)) == {}
    failed = cs.execution_record(CASE, _overview(1, names[:1]), names, 'capture')
    assert failed['status'] == 'candidate_failed'
    assert ec.resolve_template(tmpl, {}, cs.stage_receipts(failed)) == {CASE: 'Submission execution failed'}
    missing = cs.execution_record(CASE, _overview(0, names[:1]), names, 'capture')
    assert missing['capture_failures'] == {CASE: 'missing capture execution_summary.json'}
    none = cs.execution_record(CASE, _overview(0, []), names, 'capture')
    assert none['capture_failures'] == {CASE: 'Capture directory missing'}
    infra = cs.execution_record(CASE, {'stages': {'execution': {'cleanup': None}}, 'error': 'x'}, names, 'capture')
    assert infra['status'] == 'infrastructure_error'


def test_decoder_on_old_report(ev):
    old = json.loads((BASE / f'{d4._RUN}/trials/development/verifier/artifact/{CASE}/judge/outputs/report.json')
                     .read_bytes())
    rec = {'status': 'completed', 'capture_failures': {}}
    out = ev.decode('D4.1', old, CASE, rec)
    assert out['valid'] is True and out['valid'] == old['cases'][0]['valid']
    assert round(out['score_percent'], 2) == 39.80
    assert out['primary_metric'] == 'scores.tail_25.avg'
    with pytest.raises(ValueError):
        ev.decode('D4.1', old, CASE, {'status': 'candidate_failed', 'capture_failures': {CASE: 'x'}})
    with pytest.raises(ValueError):
        ev.decode('D4.1', old, 'test_stem_bend_r2_02', rec)


def test_prevalidation(ev, tmp_path):
    src = BASE / f'{d4._RUN}/accepted/artifact'
    out = ev.prevalidate(src, tmp_path / 'ok')
    assert out['matches_old_accepted'] is True and set(out['files']) >= {'main.py', 'submission.json'}
    bad = tmp_path / 'bad-src'
    shutil.copytree(src, bad)
    os.symlink('main.py', bad / 'link.py')
    with pytest.raises(ValueError):
        ev.prevalidate(bad, tmp_path / 'bad')
    nojson = tmp_path / 'nojson-src'
    shutil.copytree(src, nojson)
    (nojson / 'submission.json').unlink()
    with pytest.raises((ValueError, OSError)):
        ev.prevalidate(nojson, tmp_path / 'nojson')


def test_taskspec_builds():
    spec = d4.d41()
    assert spec.task_id == 'D4.1' and spec.evaluation is not None
    assert 'NOT YET RUN' in spec.notes
    assert {m.target for m in spec.materials} == {'/opt/python', '/opt/lib', '/opt/share', '/public'}
    ok, _ = spec.validate(BASE / f'{d4._RUN}/accepted/artifact')
    assert ok


# --------------------------------------------------------------------------- D4.2-D4.5
OLD = {   # task: (case, old verifier dir relative to LOOP, old tail_25, old report sha256)
    'D4.2': ('common_0', 'r25/D4/d42/launch-work/prepared/run/trials/development/verifier/artifact', 0.84,
             'f605374034fac337419bfc98f18d08a2f31230e0dc31662edc8c408b3adebd91'),
    'D4.3': ('core_common_01', 'r25/D4/d43b/launch-work/prepared/run/evaluation', 30.86,
             '8d24ec4a567584c83a7df2b61dc5b4555130ce272db5a8d17716d8866d5bba0c'),
    'D4.5': ('core_regular_01', 'r24/D4/launch-work/prepared/run/trials/development/verifier/artifact', 2.25,
             '6dae40183169d8b2e4aefd62986da0a4d60e20268f7f20b9163fea92d2d85177'),
    'D4.4': ('core_left_01', 'r25/D4/d44/launch-work2/prepared/run/trials/development/verifier/artifact', 84.84,
             'dbd727df24f6f2206d36803dae8c46b470a4ad551b78d902575a4a7405406267'),
}
MULTI = ('/stage/submission', '/submission', '/work/submission')
COMPLETED = {'status': 'completed', 'capture_failures': {}}


@pytest.fixture(scope='module', params=sorted(OLD))
def task(request):
    ev = d4.EVALUATIONS[request.param]()
    return request.param, ev, ev.load()


def _old_report(task_id):
    case, rel, _, sha = OLD[task_id]
    p = d4.LOOP / rel / case / 'judge/outputs/report.json'
    assert cs.sha256_file(p) == sha
    return json.loads(p.read_bytes())


def test_plan_each_task(task):
    task_id, ev, loaded = task
    case = OLD[task_id][0]
    assert ev.cases_for(loaded) == __import__('caesrbench.agentpod.evaluate_c2', fromlist=['x']).corpus_order(loaded['static_input']['binding'], loaded['invocations'])      # default: every case
    assert ev.cases_for(loaded)[0] == case and ev.cases_for(loaded, [case]) == [case]
    rows = ec.plan_rows(loaded['invocations'], [case])[case]
    ex, ju = rows['execution'], rows['judge']
    assert cs.accepted_paths(ex) == (('/stage/submission',) if task_id == 'D4.2' else MULTI)
    assert set(cs.accepted_paths(ex)) <= set(ev.submission_paths['execution'])
    assert cs.stage_input(ex) is None and cs.accepted_paths(ju) == ()
    up = cs.stage_input(ju)
    assert up[1] == 'execution' and up[2] is True
    if task_id == 'D4.3':
        assert up == (f'/stage/score_inputs/{case}/prediction.npz', 'execution', True, 'prediction.npz')
    else:
        assert up[0].endswith(f'/captures/{case}') and up[3] == ''
    profile = loaded['static_input']['profile']
    res, r = ev.resources(profile, 'execution')
    assert (res.cpu, res.memory, res.workspace, res.gpu) == ('16', '32768Mi', '65536Mi', 1)
    assert r['seconds'] == (180 if task_id in ('D4.3', 'D4.4') else 1200)
    assert res.container_env == {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
    res, r = ev.resources(profile, 'judge')
    assert res.gpu == 0 and res.container_env == {}
    for s in ('execution', 'judge'):        # every static input under the cap, per case
        files = cs.static_files(rows[s])
        assert sum((ev.path('package') / src).stat().st_size for src, _ in files.values()) <= ev.static_max_bytes
    # the D4.4 wrapper is not in the recorded argv (it was added by the old worker); the
    # command runs the unchanged argv under ordinary-exec only
    cmd = ec.command_line(ex['argv'], file_kib=65536 * 1024, output_root=None)
    assert 'gvisor_exec' not in cmd and '/trusted' not in cmd
    assert cmd.endswith('ordinary-exec ' + ' '.join(__import__('shlex').quote(a) for a in ex['argv']))
    if task_id == 'D4.4':
        assert ex['data_plan']['output_root'] == '/work/output' and len(ex['expected_outputs']) == 194
        assert ev.output_max_bytes >= 193 * (32 << 20) and ev.output_suffixes == ('.json', '.npz')
        assert ev.driver_alias == ('execution',)
        assert all(t != '/trusted' for _, t, _ in ev.runtime_mounts['execution'])


def test_stage_materials_each_task(task, tmp_path):
    task_id, ev, loaded = task
    case = OLD[task_id][0]
    rows = ec.plan_rows(loaded['invocations'], [case])[case]
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    acc = cs.accepted_paths(rows['execution'])
    mats, _ = ev.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                 nested={acc[0]: (sub, acc[1:])})
    nested = [m for m in mats if m.name.startswith('nested')]
    assert len(nested) == 1 and nested[0].target == '/stage/submission' and nested[0].aliases == acc[1:]
    assert (tmp_path / 'ex/stage-tree/submission' / cs.MOUNTPOINT).is_file()
    cap = tmp_path / 'cap'
    cap.mkdir()
    (cap / 'prediction.npz').write_bytes(b'x')
    ju = rows['judge']
    up_path, _, _, up_file = cs.stage_input(ju)
    configs = {c["guest_path"]: cs.resolve_template(c["template"], cs.stage_receipts(
        {'status': 'completed', 'capture_failures': {}})) for c in ju['data_plan']['configs']}
    if up_file:
        mats, _ = ev.stage_materials(ju, tmp_path / 'ju', tmp_path / 'store', configs=configs, nested={},
                                     files_in={up_path: cap / up_file})
        tree = tmp_path / 'ju/stage-tree'
        linked = tree / up_path[len('/stage/'):]
        assert linked.read_bytes() == b'x' and linked.stat().st_ino == (cap / up_file).stat().st_ino
        assert (linked.parent / 'truth.npz').is_file()
        job = json.loads((tree / 'score_inputs/job.json').read_text())
        assert job['names'] == [case] and job['failures'] == {} and job['tail_fraction'] == 0.25
        assert not any(m.name.startswith('nested') for m in mats)
    else:
        mats, _ = ev.stage_materials(ju, tmp_path / 'ju', tmp_path / 'store', configs=configs,
                                     nested={up_path: cap})
        assert [m.target for m in mats if m.name.startswith('nested')] == [up_path]


def test_decoder_each_task(task):
    task_id, ev, _ = task
    case, _, old_score, _ = OLD[task_id]
    old = _old_report(task_id)
    out = ev.decode(task_id, old, case, COMPLETED)
    assert out['valid'] is True and out['status'] == 'evaluated'
    assert round(out['score_percent'], 2) == old_score
    with pytest.raises(ValueError):
        ev.decode(task_id, old, case, {'status': 'candidate_failed', 'capture_failures': {case: 'x'}})
    if task_id == 'D4.3':
        assert old['dispatch_schema'] == 'd43-per-case-v1'
        bad = dict(old, dispatch_schema='other')
        with pytest.raises(ValueError, match='single-case cloth'):
            ev.decode(task_id, bad, case, COMPLETED)


def test_aggregate_full_corpus(task):
    """The task's own 12-case aggregation (old report replicated under every corpus case)."""
    import copy
    from caesrbench.harbor.tasks.d4 import _native_rows
    task_id, ev, loaded = task
    old = _old_report(task_id)
    reports = {}
    for c in ec.corpus_order(loaded['static_input']['binding'], loaded['invocations']):
        r = copy.deepcopy(old)
        _native_rows(r)[0]['case'] = c
        reports[c] = (r, ev.decode(task_id, r, c, COMPLETED))
    agg = ev.aggregate(task_id, reports)
    assert round(agg['score'], 2) == OLD[task_id][2]
    assert agg['coverage']['complete_corpus'] is True
    if task_id == 'D4.2':
        assert agg['task_verdict']['passed'] is False and set(agg['task_verdict']['families']) == {
            'common', 'mixed', 'shared', 'yaw'}
    elif task_id == 'D4.5':
        assert agg['task_verdict'] == {'successful_cases': 0, 'successful': False}
    else:
        assert agg['task_verdict'] is None


def test_prevalidation_each_task(task, tmp_path):
    task_id, ev, _ = task
    src = ev.path('old_accepted') / 'artifact'
    out = ev.prevalidate(src, tmp_path / 'ok')
    assert out['matches_old_accepted'] is True and 'submission.json' in out['files']
    if task_id == 'D4.5':
        assert out['directories'] == 56 and len(out['files']) == 316
    assert out['check_policy']['kind'] == ('python_batch' if task_id == 'D4.3' else 'command')
    assert out['check_policy']['schema_version'] == (None if task_id == 'D4.4' else '1.0')
    bad = tmp_path / 'bad-src'
    shutil.copytree(src, bad)
    os.symlink('submission.json', bad / 'link.json')
    with pytest.raises(ValueError):
        ev.prevalidate(bad, tmp_path / 'bad')


def test_driver_alias_launchers(tmp_path):
    ev = d4.EVALUATIONS['D4.4']()
    profile = json.loads(ev.path('static_input').read_bytes())['profile']
    b = ev.launchers(profile, tmp_path)
    ex = {m.target: m for m in b['mounts']['execution']}
    assert set(ex) == {ec.RUNTIME_BIN, '/opt/driver'} and {m.target for m in b['mounts']['judge']} == {ec.RUNTIME_BIN}
    link = ex['/opt/driver'].sources[0].path / 'libcuda.so'
    assert link.is_symlink() and os.readlink(link) == cs.DRIVER_TARGET
    assert ex['/opt/driver'].sources[0].kind == 'tree'
    script = (tmp_path / 'runtime-bin/execution/ordinary-exec').read_text()
    assert 'LD_LIBRARY_PATH=/opt/driver:' in script and 'gvisor' not in script


def test_all_taskspecs_build():
    for t in sorted(d4.TASKS):
        spec = d4.TASKS[t]()
        assert spec.task_id == t and spec.evaluation is not None and 'NOT YET RUN' in spec.notes
        ok, _ = spec.validate(spec.evaluation.path('old_accepted') / 'artifact')
        assert ok, t


# --------------------------------------------------------------------------- job c2-clean 1
# Invalid candidate outputs are a candidate failure: the real run_stages with fake offline Pods
# whose container filesystem is a host directory; downloads go through the real safe_extract.
import asyncio  # noqa: E402
import io  # noqa: E402
import shlex  # noqa: E402
import tarfile  # noqa: E402
from unittest import mock  # noqa: E402

from caesrbench.agentpod import evaluate_common as ecm  # noqa: E402
from caesrbench.agentpod import nodes  # noqa: E402
from caesrbench.agentpod.environment import safe_extract  # noqa: E402
from caesrbench.agentpod.environment import SourceRefused  # noqa: E402
from caesrbench.agentpod.backend_common import KubeError  # noqa: E402

NAN_JSON = b'{"x": NaN}'


class _Res:
    def __init__(self, stdout='', stderr='', return_code=0):
        self.stdout, self.stderr, self.return_code = stdout, stderr, return_code


class FakePod:
    """Offline Pod whose filesystem is ``root``; the stage command exits ``rc``;
    ``transport``: every download fails like a broken exec stream."""

    def __init__(self, root, rc=0, transport=False):
        self.root, self.rc, self.transport = Path(root), rc, transport
        self.pod_name, self.pod_uid, self.pvc_uids = 'p', 'u', {}
        self.max_transfer_bytes, self.commands = 1 << 30, []

    def _p(self, path):
        return self.root / path.lstrip('/')

    async def exec(self, command, cwd=None, env=None, timeout_sec=None):
        if command.startswith('[ -e'):
            have = []
            for part in command.split('; '):
                a = shlex.split(part)
                if a[:2] == ['[', '-e'] and self._p(a[2]).exists():
                    have.append(a[6])
            return _Res(stdout='\n'.join(have))
        if command.startswith('mkdir -p'):
            return _Res()
        self.commands.append(command)
        return _Res(return_code=self.rc if 'ordinary-exec' in command or 'simulate' in command else 0)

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
        if not p.exists():
            raise SourceRefused(src, 'missing')
        if not p.is_file():
            raise SourceRefused(src, 'not_file')
        r = safe_extract(self._tar(p, p.name), Path(dst).parent, max_bytes=self.max_transfer_bytes,
                         single_file_target=Path(dst))
        return r

    async def download_dir(self, src, dst):
        if self.transport:
            raise KubeError(f'download of {src} failed (rc=137): connection reset')
        return safe_extract(self._tar(self._p(src), '.'), Path(dst), max_bytes=self.max_transfer_bytes)


def run_with_pods(coro_fn, pods):
    """Await ``coro_fn()`` with ``start_offline_pod`` handing out ``pods`` in order."""
    it, started = iter(pods), []

    async def start(**kw):
        started.append(kw)
        return next(it)

    async def stop(e, kube, rid):
        return {'all_gone': True}
    with mock.patch.object(ecm, 'start_offline_pod', start), mock.patch.object(ecm, 'stop_pod', stop), \
            mock.patch.object(nodes, 'exclusion_details', return_value={'nodes': []}):
        return asyncio.run(coro_fn()), started


def put(root, rel, data):
    p = Path(root) / rel.lstrip('/')
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def chain_overview(tmp_path, files, rc=0, transport=False, **stage_kw):
    """One allow_failure execution stage (outputs ``capture/a.json``, ``capture/b.npz``) on a
    fake Pod holding ``files``: the real ``run_stages`` overview."""
    root = tmp_path / 'pod'
    root.mkdir(parents=True)
    for rel, data in files.items():
        put(root, f'/work/out/{rel}', data)
    st = ecm.Stage('execution', argv=['ordinary-exec', 'x'], materials=[], resources=d4_res(), seconds=10,
                   outputs=['capture/a.json', 'capture/b.npz'], output_root='/work/out', allow_failure=True,
                   output_suffixes=('.json', '.npz'), **stage_kw)
    ov, _ = run_with_pods(lambda: ecm.run_stages([st], tmp_path / 'run', order_id='t', kube=mock.Mock()),
                          [FakePod(root, rc, transport)])
    return ov


def d4_res():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources()


GOOD = {'capture/a.json': b'{"x": 1}', 'capture/b.npz': b'PK'}


@pytest.mark.parametrize('files,kw,text', [
    ({'capture/a.json': NAN_JSON, 'capture/b.npz': b'PK'}, {}, 'capture/a.json: non-finite number'),
    ({'capture/a.json': b'{"x": ', 'capture/b.npz': b'PK'}, {}, None),                 # malformed JSON
    ({'capture/a.json': b'{}', 'capture/b.npz': b'PK', 'capture/c.txt': b'x'}, {}, None),   # unchecked extra
    ({'capture/a.json': b'{}'}, {}, 'missing capture b.npz'),
    ({}, {}, 'Capture directory missing'),
    ({'capture/a.json': b'{}', 'capture/b.npz': b'P' * 4096}, {'output_max_bytes': 1024}, 'Capture size exceeded'),
])
def test_invalid_outputs_are_candidate_failures(tmp_path, files, kw, text):
    names = ['a.json', 'b.npz']
    ov = chain_overview(tmp_path, files, **kw)
    rec = cs.execution_record(CASE, ov, names, 'capture')
    if 'capture/c.txt' in files:             # only declared outputs are copied: completed
        assert rec['status'] == 'completed', rec
        return
    assert ov.get('error'), ov
    assert rec['status'] == 'candidate_failed' and rec['output_check']['side'] == 'candidate', rec
    assert set(rec['capture_failures']) == {CASE}
    if text is not None:
        assert rec['capture_failures'][CASE] == text
    failed = cs.execution_record(CASE, chain_overview(tmp_path / 'rc', files, rc=1, **kw), names, 'capture')
    assert failed['capture_failures'] == {CASE: 'Submission execution failed'}


def test_link_output_and_infrastructure_errors(tmp_path):
    names = ['a.json', 'b.npz']
    # a link to an existing file: present, copy-out refuses it (WB_LINK) -> candidate
    pod = tmp_path / 'l3'
    put(pod / 'pod', '/work/out/capture/a.json', b'{}')
    put(pod / 'pod', '/work/out/capture/x.npz', b'PK')
    os.symlink('x.npz', pod / 'pod/work/out/capture/b.npz')
    st = ecm.Stage('execution', argv=['ordinary-exec'], materials=[], resources=d4_res(), seconds=10,
                   outputs=['capture/a.json', 'capture/b.npz'], output_root='/work/out', allow_failure=True)
    ov, _ = run_with_pods(lambda: ecm.run_stages([st], pod / 'run', order_id='t', kube=mock.Mock()),
                          [FakePod(pod / 'pod')])
    rec = cs.execution_record(CASE, ov, names, 'capture')
    assert rec['status'] == 'candidate_failed' and rec['capture_failures'] == {CASE: 'Nonregular capture'}, rec
    # transport error during copy-out with every output present -> infrastructure
    rec = cs.execution_record(CASE, chain_overview(tmp_path / 't', GOOD, transport=True), names, 'capture')
    assert rec['status'] == 'infrastructure_error' and rec['output_check']['side'] == 'infrastructure'
    # ... but after a non-zero exit it stays the candidate's failure (the old backend captured nothing)
    rec = cs.execution_record(CASE, chain_overview(tmp_path / 't1', GOOD, rc=1, transport=True), names, 'capture')
    assert rec['capture_failures'] == {CASE: 'Submission execution failed'}
    # Pod never ran / cleanup unconfirmed -> infrastructure
    assert cs.output_failure({'stages': {'execution': {'cleanup': True}}, 'error': 'PodStartFailed: x'},
                             'execution')['side'] == 'infrastructure'
    assert cs.output_failure({'stages': {'execution': {'run': {'exit_code': 0}, 'cleanup': False, 'copied': {}}},
                              'error': 'ValueError: x: non-finite number'}, 'execution')['side'] == 'infrastructure'
    # host I/O error in the host check -> infrastructure
    assert cs.output_failure({'stages': {'execution': {'run': {'exit_code': 0}, 'cleanup': True, 'copied': {}}},
                              'error': 'PermissionError: [Errno 13]'}, 'execution')['side'] == 'infrastructure'
    good = chain_overview(tmp_path / 'g', GOOD)
    assert cs.output_failure(good, 'execution') is None
    assert cs.execution_record(CASE, good, names, 'capture')['status'] == 'completed'


def _case_with_fake_pods(ev, case, tmp_path, exec_files, report, *, transport=False, link_from=None):
    """``ev.case`` (D4.1: c2_stages, D5.1: c2_d5) for one case with fake Pods: the execution
    Pod holds ``exec_files`` (relative to its output root), the judge Pod ``report``."""
    loaded = ev.load()
    rows = ec.plan_rows(loaded['invocations'], [case])[case]
    profile = loaded['static_input']['profile']
    sub = tmp_path / 'submission'
    sub.mkdir(parents=True)
    (sub / 'x.json').write_text('{}')
    run_dir = tmp_path / 'run'
    ctx = {'run_dir': run_dir, 'order_id': 't', 'kube': mock.Mock(), 'cleanups': [], 'store': run_dir / 'host/store',
           'submission': sub, 'profile': profile}
    ctx['bin'] = ev.launchers(profile, run_dir / 'host')['mounts']
    xroot, jroot = tmp_path / 'pod-x', tmp_path / 'pod-j'
    if link_from is not None:                # a prepared Pod tree (may hold links)
        shutil.copytree(link_from, xroot, symlinks=True)
    for rel, data in exec_files.items():
        put(xroot, rows['execution']['data_plan']['output_root'] + '/' + rel, data)
    jout = rows['judge']['data_plan']['output_root']
    put(jroot, f'{jout}/report.json', json.dumps(report).encode())
    rec, started = run_with_pods(lambda: ev.case(case, rows, ctx), [FakePod(xroot, transport=transport),
                                                                    FakePod(jroot)])
    return rec, started


def _d41_failed_report():
    old = json.loads((BASE / f'{d4._RUN}/trials/development/verifier/artifact/{CASE}/judge/outputs/report.json')
                     .read_bytes())
    return dict(old, cases=[dict(old['cases'][0], valid=False, **{f'score_tail_{t}': 0.0 for t in (10, 25, 50, 100)})])


def test_d41_case_nan_output_is_decoded_candidate_failure(ev, tmp_path):
    files = {'prediction_states.npz': b'PK', 'execution_summary.json': NAN_JSON}
    rec, started = _case_with_fake_pods(ev, CASE, tmp_path, files, _d41_failed_report())
    assert 'error' not in rec, rec.get('error')
    assert rec['execution']['status'] == 'candidate_failed'
    assert rec['execution']['capture_failures'] == {CASE: 'capture/execution_summary.json: non-finite number'}
    assert rec['judge_config'] == {'/stage/failures.json': rec['execution']['capture_failures']}
    assert len(started) == 2 and rec['judge']['ok'] is True
    assert (rec['status'], rec['valid'], rec['score_percent'], rec['ok']) == ('task_failed', False, 0.0, True)
    # the judge got an empty upstream capture, never the rejected file
    up = [m for m in started[1]['mounts'] if m.target == '/stage/execution']
    assert not up or not any(p.is_file() for s in up[0].sources for p in Path(s.path).rglob('*')
                             if p.name != cs.MOUNTPOINT)


def test_d41_case_missing_output_and_transport(ev, tmp_path):
    rec, started = _case_with_fake_pods(ev, CASE, tmp_path / 'm', {'prediction_states.npz': b'PK'},
                                        _d41_failed_report())
    assert rec['execution']['capture_failures'] == {CASE: 'missing capture execution_summary.json'}
    assert rec['status'] == 'task_failed' and rec['ok'] is True and len(started) == 2
    files = {'prediction_states.npz': b'PK', 'execution_summary.json': b'{}'}
    rec, started = _case_with_fake_pods(ev, CASE, tmp_path / 't', files, _d41_failed_report(), transport=True)
    assert rec['execution']['status'] == 'infrastructure_error' and len(started) == 1
    assert rec['ok'] is False and 'execution infrastructure failure' in rec['error']


D51 = pytest.importorskip('caesrbench.agentpod.tasks.d5')


@pytest.mark.skipif(not (D51.BASE / 'd51/publication').is_dir(), reason='C2 D5.1 tree not present')
def test_d51_case_invalid_outputs_are_decoded_candidate_failures(tmp_path):
    ev = D51.d51_evaluation()
    case = '000'

    def report():
        r = {'case': case, 'metric_version': 'c2-observable-v1:D5.1', 'valid': False, 'score_percent': 0.0,
             'invalid_reasons': ['execution_failure']}
        r.update({f'score_tail_{t}': 0.0 for t in (10, 25, 50, 100)})
        return r
    for i, (files, text) in enumerate([
            ({'response_states.json': NAN_JSON, 'execution_summary.json': b'{}'},
             'output/response_states.json: non-finite number'),
            ({'execution_summary.json': b'{}'}, 'missing capture response_states.json'),
            ({'response_states.json': b'[' * 100000 + b']' * 100000, 'execution_summary.json': b'{}'}, None)]):
        rec, started = _case_with_fake_pods(ev, case, tmp_path / str(i), files, report())
        assert 'error' not in rec, rec.get('error')
        assert rec['execution']['status'] == 'candidate_failed' and len(started) == 2
        assert set(rec['execution']['capture_failures']) == {case}
        if text is not None:
            assert rec['execution']['capture_failures'][case] == text
        assert rec['judge_config'] == {'/stage/outcome.json': {'status': 'candidate_failed'}}
        assert (rec['status'], rec['valid'], rec['score_percent'], rec['ok']) == ('task_failed', False, 0.0, True)
    import dataclasses
    small = dataclasses.replace(ev, output_max_bytes=1024)          # oversize without writing 1 GiB
    rec, started = _case_with_fake_pods(small, case, tmp_path / 'big', {'response_states.json': b'[' + b'0,' * 1000
                                                                        + b'0]', 'execution_summary.json': b'{}'},
                                        report())
    assert rec['execution']['capture_failures'] == {case: 'Capture size exceeded'}, rec['execution']
    assert (rec['status'], rec['ok'], len(started)) == ('task_failed', True, 2)


def test_source_refused_records():
    """environment.SourceRefused on a candidate's declared output (synthetic records as run_stages
    writes them) -> candidate failure with the old texts; a plain transport error -> infrastructure."""
    names = ['a.json', 'b.npz']

    def ov(error):
        return {'stages': {'execution': {'run': {'exit_code': 0, 'timed_out': False, 'seconds': 1.0},
                                         'cleanup': True}}, 'outputs': {}, 'error': error}
    for kind in ('link', 'special', 'not_file', 'not_dir'):
        err = str(SourceRefused('/work/capture/b.npz', kind))
        rec = cs.execution_record(CASE, ov(f'SourceRefused: {err}'), names, 'capture')
        assert rec['capture_failures'] == {CASE: 'Nonregular capture'}, (kind, rec)
    rec = cs.execution_record(CASE, ov('SourceRefused: download of /work/capture/b.npz refused: WB_MISSING'),
                              names, 'capture')
    assert rec['capture_failures'] == {CASE: 'missing capture b.npz'}
    for err in ('KubeError: download of /work/capture/b.npz failed: no valid tar stream (x)',
                'KubeError: download of /work/capture/b.npz failed (rc=137): connection reset',
                'RuntimeError: trusted solver capture copy-out failed: SourceRefused: download of x refused: WB_LINK'):
        assert cs.execution_record(CASE, ov(err), names, 'capture')['status'] == 'infrastructure_error', err


def test_symlinked_declared_output_is_candidate_failure_end_to_end(ev, tmp_path):
    """D4.1 case(): the declared execution_summary.json is a symlink -> SourceRefused -> decoded
    candidate failure ("Nonregular capture"); the judge ran on an empty upstream."""
    xroot = tmp_path / 'probe'
    loaded = ev.load()
    root = ec.plan_rows(loaded['invocations'], [CASE])[CASE]['execution']['data_plan']['output_root']
    put(xroot, f'{root}/real.json', b'{}')
    os.symlink('real.json', xroot / root.lstrip('/') / 'execution_summary.json')
    files = {'prediction_states.npz': b'PK'}
    rec, started = _case_with_fake_pods(ev, CASE, tmp_path / 'c', files, _d41_failed_report(), link_from=xroot)
    assert rec['execution']['capture_failures'] == {CASE: 'Nonregular capture'}, rec['execution']
    assert (rec['status'], rec['ok'], len(started)) == ('task_failed', True, 2)


# --------------------------------------------------------------------------- per-case parallelism
# A synthetic 5-case corpus; the case function is faked (no Pods). The same harness drives every C2
# evaluation class (imported by the D5/D6 test files): each class's own evaluate() prelude is stubbed,
# its case loop is the real one.
import asyncio  # noqa: E402
import contextlib  # noqa: E402
from unittest import mock  # noqa: E402

PAR_CASES = ['c1', 'c2', 'c3', 'c4', 'c5']
PAR_SOURCES = {'invocations': 'inv.json', 'runtime': 'rt', 'package': 'pkg', 'static_input': 'inv.json'}
PAR_DELAY = {'c1': 0.05, 'c2': 0.01, 'c3': 0.04, 'c4': 0.0, 'c5': 0.02}   # completion order != corpus order


class ParLog:
    """Records the fake case calls: start/end order, cases in flight, gauge use."""

    def __init__(self, fail=()):
        self.events, self.now, self.peak, self.fail = [], 0, 0, set(fail)
        self.aggregated = None

    async def run(self, case: str, ctx: dict | None) -> dict:
        self.now += 1
        self.peak = max(self.peak, self.now)
        self.events.append(('start', case))
        try:
            with cs.holding(ctx or {}, 1, 1):
                await asyncio.sleep(PAR_DELAY.get(case, 0.01))
            if case in self.fail:
                raise RuntimeError(f'synthetic failure of {case}')
            report = {'case': case, 'score_percent': 10.0 * (PAR_CASES.index(case) + 1)}
            if ctx is not None:
                ctx.setdefault('reports', {})[case] = (report, {'score_percent': report['score_percent']})
            return {'case': case, 'ok': True, 'score_percent': report['score_percent'], 'status': 'evaluated',
                    'valid': True, 'report_sha256': f'sha-{case}'}
        finally:
            self.now -= 1
            self.events.append(('end', case))

    def aggregate(self, task_id, reports):
        self.aggregated = list(reports)
        return {'score': sum(r['score_percent'] for r, _ in reports.values())}


@contextlib.contextmanager
def par_patches():
    """Corpus order / plan rows / runtime verification of the synthetic corpus (evaluate_c2 module)."""
    with mock.patch.object(ec, 'corpus_order', lambda binding, inv: list(inv['order'])), \
            mock.patch.object(ec, 'plan_rows', lambda inv, cases: {c: {'execution': {}, 'judge': {}} for c in cases}), \
            mock.patch.object(ec, 'verify_runtime', lambda *a, **k: {'stub': True}):
        yield


def par_loaded(extra: dict | None = None) -> dict:
    return {'static_input': {'binding': {}, 'profile': {}}, 'invocations': {'order': PAR_CASES},
            'binding_sha256': 'b', 'v2': {'cases': {c: {} for c in PAR_CASES}}, **(extra or {})}


def par_base(tmp_path: Path) -> Path:
    base = tmp_path / 'src'
    base.mkdir(parents=True, exist_ok=True)
    (base / 'inv.json').write_text('{}')
    (base / 'sub').mkdir(exist_ok=True)
    (base / 'sub' / 'main.py').write_text('print(1)\n')
    return base


def check_parallel_runs(run, tmp_path: Path, *, aggregate_full: bool = True):
    """``run(run_dir, parallel, log)`` -> overview. Parallelism 1 vs 3 over the 5 synthetic cases."""
    log1 = ParLog()
    ov1 = run(tmp_path / 'p1', 1, log1)
    assert ov1.get('error') is None, ov1.get('traceback') or ov1.get('error')
    # parallelism 1: strictly one case after the other, in corpus order
    assert log1.events == [(e, c) for c in PAR_CASES for e in ('start', 'end')]
    assert log1.peak == 1 and list(ov1['results']) == PAR_CASES
    assert ov1['parallel']['parallel_cases'] == 1 and ov1['parallel']['cases_in_flight_peak'] == 1
    assert list(ov1['parallel']['case_times']) == PAR_CASES
    assert ov1['parallel']['peak_alive']['pods'] <= 1 and ov1['parallel']['peak_alive']['gpus'] <= 1
    assert ov1['host_process']['peak_rss_kib'] > 0
    on_disk = json.loads((tmp_path / 'p1' / 'run.json').read_text())
    assert on_disk['parallel']['parallel_cases'] == 1
    # parallelism 3: same per-case results and aggregate, corpus order, <= 3 in flight
    log3 = ParLog()
    ov3 = run(tmp_path / 'p3', 3, log3)
    assert ov3.get('error') is None, ov3.get('traceback') or ov3.get('error')
    assert 1 < log3.peak <= 3 and ov3['parallel']['cases_in_flight_peak'] == log3.peak
    assert [c for e, c in log3.events if e == 'end'] != PAR_CASES       # really overlapped
    assert list(ov3['results']) == PAR_CASES
    assert ov3['results'] == ov1['results'] and ov3['score'] == ov1['score'] and ov3['ok'] is True
    assert 1 < ov3['parallel']['peak_alive']['pods'] <= 3
    if aggregate_full:
        assert log1.aggregated == PAR_CASES and log3.aggregated == PAR_CASES
    # a failing case does not cancel the others
    logf = ParLog(fail={'c2'})
    ovf = run(tmp_path / 'pf', 3, logf)
    assert list(ovf['results']) == PAR_CASES and ovf['ok'] is False
    assert ovf['results']['c2']['ok'] is False and 'synthetic failure' in ovf['results']['c2']['error']
    assert all(ovf['results'][c] == ov1['results'][c] for c in PAR_CASES if c != 'c2')
    return ov1, ov3


def check_parallel_refused(evaluate, tmp_path: Path, monkeypatch):
    """Invalid ``$CAESRBENCH_C2_PARALLEL_CASES`` -> ValueError before anything is created."""
    for bad in ('0', '-1', 'two', '', '1.5'):
        monkeypatch.setenv(cs.PARALLEL_ENV, bad)
        with pytest.raises(ValueError, match=cs.PARALLEL_ENV):
            asyncio.run(evaluate(tmp_path / 'refused'))
        assert not (tmp_path / 'refused').exists()
    monkeypatch.delenv(cs.PARALLEL_ENV)
    for bad in (0, True, 2.0):
        with pytest.raises(ValueError):
            asyncio.run(evaluate(tmp_path / 'refused', parallel_cases=bad))


def test_resolve_parallel(monkeypatch):
    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)
    assert cs.resolve_parallel() == 1 and cs.resolve_parallel(4) == 4
    monkeypatch.setenv(cs.PARALLEL_ENV, ' 3 ')
    assert cs.resolve_parallel() == 3 and cs.resolve_parallel(2) == 2
    for bad in ('0', 'x', ''):
        monkeypatch.setenv(cs.PARALLEL_ENV, bad)
        with pytest.raises(ValueError):
            cs.resolve_parallel()


class _ParChain(cs.InvocationsEvaluation):
    def load(self):
        return par_loaded()

    def prevalidate(self, submission_dir, dest):
        Path(dest).mkdir(parents=True)
        return {'files': {}}

    def launchers(self, profile, host):
        return {'mounts': {}, 'record': {}}


def _chain(tmp_path, log=None):
    ev = _ParChain(task_id='T', base=par_base(tmp_path), sources=PAR_SOURCES,
                   runtime_manifest_sha256='x', runtime_mounts={}, submission_paths={}, entrypoints={},
                   decode=lambda *a: {}, aggregate=(log.aggregate if log else None))
    return ev


def test_chain_parallel_cases(tmp_path, monkeypatch):
    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)

    def run(run_dir, parallel, log):
        ev = _chain(tmp_path, log)
        with par_patches(), mock.patch.object(_ParChain, 'case', lambda self, c, rows, ctx: log.run(c, ctx)):
            if parallel == 1:        # the default (no keyword, no environment variable)
                return asyncio.run(ev.evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES))
            monkeypatch.setenv(cs.PARALLEL_ENV, str(parallel))
            try:
                return asyncio.run(ev.evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES))
            finally:
                monkeypatch.delenv(cs.PARALLEL_ENV)
    ov1, ov3 = check_parallel_runs(run, tmp_path)
    assert ov1['aggregate'] == ov3['aggregate'] == {'score': 150.0}

    async def evaluate(run_dir, **kw):
        return await _chain(tmp_path).evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES, **kw)
    check_parallel_refused(evaluate, tmp_path, monkeypatch)


def test_run_cases_keyword_and_gauge():
    gauge = cs.PodGauge()
    with gauge.hold(1, 1):
        with gauge.hold(2, 0):
            assert (gauge.pods, gauge.gpus) == (3, 1)
    assert (gauge.pods, gauge.gpus, gauge.peak_pods, gauge.peak_gpus) == (0, 0, 3, 1)
    log = ParLog()
    res, evidence = asyncio.run(cs.run_cases(PAR_CASES, lambda c: log.run(c, None), 2))
    assert list(res) == PAR_CASES and evidence['cases_in_flight_peak'] == 2 == log.peak
