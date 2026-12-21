"""D5.5 task file: model-free, no cluster. Reads the frozen package and the old run."""
import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest

from caesrbench.agentpod.tasks import d5_5
from caesrbench.agentpod.tasks.c2_d5 import decode_d5

pytestmark = pytest.mark.skipif(not (d5_5.REC / 'static-config.json').is_file() or not d5_5.OLD_ART.is_dir(),
                                reason='D5.5 sources not available')
ACCEPTED = d5_5.JF / 'provider/prepared/accepted/artifact'
CASE = 'ordinary_left'


@pytest.fixture(scope='module')
def spec():
    from caesrbench.agentpod.tasks.registry import get_task
    return get_task('D5.5')


@pytest.fixture(scope='module')
def loaded(spec):
    return spec.evaluation.load()


def test_spec_env_and_check(spec):
    assert spec.task_id == 'D5.5' and spec.dev_resources.gpu == 1
    for k in ('LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'):
        assert k not in spec.env
    assert spec.env['PATH'].startswith('/public:' + d5_5.RUNTIME_BIN)
    r = spec.check()
    assert r['ok'], r['problems']
    assert set(r['overrides']['/public']) == set(d5_5.OVERRIDE_FILES)


def test_launchers_and_text(spec):
    rt = spec.evaluation.path('runtime')
    bins = d5_5.dev_launchers(rt)
    assert set(bins) == {'python', 'python3', 'd43-exec'}
    text = bins['python3'].decode()
    assert 'LD_LIBRARY_PATH=/opt/python/lib/python3.12/site-packages/nvidia/cublas/lib:' in text
    assert ':/opt/lib:/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu\n' in text
    assert 'PYTHONPATH=/public/sdk:/work:/work/submission:/submission${PYTHONPATH:+:$PYTHONPATH}' in text
    task = (d5_5.OVERRIDES / 'TASK.md').read_text()
    for stale in ('terminal accepts only', 'get_time', 'elapsed 20/40/50-minute', 'Restricted tools',
                  'finish is a compatible alias', 'terminal argv'):
        assert stale not in task
    assert 'run_demo demo_surge 0.05' in task and 'caesrbench-submit' in task
    assert 'd5-time-20261109-v1' in task
    details = (d5_5.OVERRIDES / 'TASK_DETAILS.md').read_text()
    assert '不是通用 shell' not in details and 'development_time_only' not in (d5_5.OVERRIDES / 'SDK.md').read_text()
    budget = json.loads((d5_5.OVERRIDES / 'budget.json').read_text())
    assert budget['agent_time_policy'] == 'single-10m-notice-v1' and budget['reminder_interval_seconds'] is None
    assert budget['harbor_stages']['compile']['active_seconds'] == 1200
    assert os.access(d5_5.OVERRIDES / 'run_demo', os.X_OK)


def test_two_step_plan(loaded):
    from caesrbench.agentpod import evaluate_c2 as ec
    rows = ec.plan_rows(loaded['invocations'], [CASE])[CASE]
    ex, ju = rows['execution'], rows['judge']
    controls = f'{d5_5.REFS_REL}/{CASE}/controls.json'
    assert all(not f['path'].startswith(d5_5.REFS_REL + '/') for f in ex['inputs'])   # never in the Pod
    target = f'/work/references/D5.5/{CASE}/controls.json'
    assert set(ex['execution']['late_files']) == {target}
    assert ex['execution']['late_files'][target][0] == controls
    old = {r['stage_id']: r for r in json.loads((d5_5.OLD_ART / 'invocations.json').read_bytes())['rows']
           if r['case_id'] == CASE}
    for stage, argv in (('compile', ex['compile']['argv']), ('execution', ex['execution']['argv'])):
        diff = [(a, b) for a, b in zip(old[stage]['argv'], argv) if a != b]
        assert len(argv) == len(old[stage]['argv'])
        for a, b in diff:                     # only the recorded alias table
            assert d5_5.alias_path(a, d5_5.ALIASES[stage]) == b
    assert {a for a, _ in [(a, b) for a, b in zip(old['execution']['argv'], ex['execution']['argv']) if a != b]} == {
        '/upstream/sdk/component_run.py', '/upstream/contact.so', '/output/run',
        f'/package/assets/references/D5.5/{CASE}/controls.json'}
    refs = {f['path'].split('/')[3] for f in ju['inputs'] if f['path'].startswith(d5_5.REFS_REL + '/')}
    assert refs == {CASE}
    assert ju['data_plan']['output_root'] == '/work/output'


def test_case_builds_two_step_stage(spec, loaded, tmp_path, monkeypatch):
    """The execution Pod: steps compile -> execution, late file only on execution, no controls in
    the materials, /package gets public straight from the package."""
    from caesrbench.agentpod import evaluate_c2 as ec
    ev = spec.evaluation
    seen = {}

    async def fake_run_stages(stages, run_dir, **kw):
        seen['stages'], seen['kw'] = stages, kw
        raise RuntimeError('stop here')
    monkeypatch.setattr(d5_5, 'run_stages', fake_run_stages)
    sub = tmp_path / 'sub'
    shutil.copytree(ACCEPTED, sub)
    ctx = {'run_dir': tmp_path / 'run', 'order_id': 't', 'kube': None, 'cleanups': [], 'store': tmp_path / 'store',
           'submission': sub, 'profile': loaded['static_input']['profile'], 'substitutes': loaded['substitutes']}
    rows = ec.plan_rows(loaded['invocations'], [CASE])[CASE]
    rec = asyncio.run(ev.case(CASE, rows, ctx))
    assert 'stop here' in rec['error']
    (st,) = seen['stages']
    assert seen['kw']['shared_seconds'] == 1200 and st.resources.gpu == 1
    assert [s.name for s in st.steps] == ['compile', 'execution']
    assert st.steps[0].late_files == {} and set(st.steps[1].late_files) == {f'/work/references/D5.5/{CASE}/controls.json'}
    assert 'WB_PLUGIN_SHA256=' in st.steps[0].argv[2] and 'WB_PLUGIN_SHA256_AFTER=' in st.steps[1].argv[2]
    assert 'ordinary-exec' not in st.steps[0].argv[2]
    pkg = [m for m in st.materials if getattr(m, 'target', None) == '/package']
    assert len(pkg) == 1 and not any(s.into == d5_5.PUBLIC_REL for s in pkg[0].sources)
    staged = [p for s in pkg[0].sources if not s.into for p in Path(s.path).rglob('*') if p.is_file()]
    assert all('references' not in str(p) for p in staged)
    assert any(getattr(m, 'target', None) == '/submission' for m in st.materials)
    _check_public_at_execution(spec, st, rec, tmp_path)


def _view(m, host):
    """``{relative path: sha256 or ('same', source file)}`` of one material as delivered: base sources in
    order (files listed, not hashed: the caller compares source paths), then the staged overrides (hashed)."""
    from caesrbench.agentpod.evaluate_common import sha256_file
    out = {}
    for s in m.sources:
        for p in Path(s.path).rglob('*'):
            if p.is_file() and not p.is_symlink():
                out['/'.join(x for x in (s.into, p.relative_to(s.path).as_posix()) if x)] = ('file', str(p))
    for rel, src in m.overrides.items():
        out[rel] = sha256_file(src)
    return out


def _check_public_at_execution(spec, st, rec, tmp_path):
    """the execution Pod shows the public tree at /package/tasks/D5.5/public AND /public
    (one material, alias), with exactly the development /public files: same base directory, same override
    bytes (run_demo included); the /package material keeps only a mount-point placeholder there."""
    from caesrbench.agentpod.tasks.c2_stages import MOUNTPOINT
    (pub,) = [m for m in st.materials if getattr(m, 'target', None) == d5_5.PUBLIC_TARGET]
    assert pub.aliases == ('/public',) and pub.name == 'public'
    assert not [m for m in st.materials if '/public' in (m.target, *m.aliases) and m is not pub]
    (dev,) = [m for m in spec.materials if m.target == '/public']
    assert [Path(s.path) for s in pub.sources] == [Path(s.path) for s in dev.sources]
    assert pub.overrides == dev.overrides == d5_5.public_overrides() and 'run_demo' in pub.overrides
    a, b = _view(dev, None), _view(pub, None)
    assert a == b and len(a) == 4472
    for gone in ('GPU_PLUGIN_INTERFACE.md', 'LAWS.md', 'REFERENCE_CONFIG.md', 'SDK.md', 'SOURCES.md',
                 'TASK_DETAILS.md', 'budget.json', 'run_demo'):
        assert b[gone] == a[gone] and isinstance(b[gone], str)
    (pkg,) = [m for m in st.materials if m.target == '/package']
    assert not any(k.startswith(d5_5.PUBLIC_REL + '/') for k in pkg.overrides)
    holders = [Path(s.path) / d5_5.PUBLIC_REL for s in pkg.sources if not s.into]
    assert [sorted(p.name for p in h.iterdir()) for h in holders if h.is_dir()] == [[MOUNTPOINT]]
    assert rec['execution_materials']['public']['aliases'] == ['/public']
    assert set(rec['execution_materials']['public']['overrides']) == set(d5_5.OVERRIDE_FILES)
    # the probe and trusted argv still name the /package path, which stays valid
    assert '/package/tasks/D5.5/public/inputs/scene.json' in d5_5.PARAM_PROBE
    assert spec.evaluation.notes['public_at_execution'].startswith(d5_5.PUBLIC_AT_EXECUTION + ": '/public' (same bytes")


def test_judge_materials_unchanged(spec, loaded, tmp_path):
    """the judge Pod keeps the frozen package -- public tree inside /package, no /public
    alias, no public overrides."""
    from caesrbench.agentpod import evaluate_c2 as ec
    from caesrbench.agentpod.tasks.c2_stages import resolve_template
    ev = spec.evaluation
    ju = ec.plan_rows(loaded['invocations'], [CASE])[CASE]['judge']
    configs = {c['guest_path']: resolve_template(c['template'], {'execution': {'status': 'completed'}})
               for c in ju['data_plan']['configs']}
    up = tmp_path / 'up'
    up.mkdir()
    ctx = {'store': tmp_path / 'store', 'substitutes': loaded['substitutes']}
    mats, rec = ev.d55_materials(ju, tmp_path / 'judge', ctx, CASE, configs=configs, nested={'/upstream': up})
    targets = [t for m in mats for t in (m.target, *m.aliases)]
    assert '/public' not in targets and d5_5.PUBLIC_TARGET not in targets and 'public' not in rec
    (pkg,) = [m for m in mats if m.target == '/package']
    assert any(s.into == d5_5.PUBLIC_REL for s in pkg.sources) and not pkg.overrides


def test_decoder_on_old_report():
    corpus = json.loads((d5_5.REC / d5_5.PACKAGE_REL / 'tasks/D5.5/corpus.json').read_bytes())
    report = json.loads((d5_5.OLD_ART / CASE / 'judge/outputs/report.json').read_bytes())
    out = decode_d5(corpus)('D5.5', report, CASE, {'status': 'completed', 'capture_failures': {}})
    assert out['status'] == 'evaluated' and out['valid'] is True
    assert out['score_percent'] == pytest.approx(51.02595767842474, abs=0)


def test_execution_record_routing():
    sha = 'a' * 64

    def ov(compile_rc, exec_rc=0, after=sha, frames=True, exec_ran=True):
        steps = [{'name': 'compile', 'ran': True, 'exit_code': compile_rc, 'stdout_tail': f'x\nWB_PLUGIN_SHA256={sha}\n'},
                 {'name': 'execution', 'ran': exec_ran, 'exit_code': exec_rc,
                  'stdout_tail': f'WB_PLUGIN_SHA256_AFTER={after}\n'}]
        outs = {'run/states/0000.npz': {'bytes': 1, 'sha256': sha}} if frames else {}
        return {'stages': {'execution': {'run': {'exit_code': 0}, 'cleanup': True, 'steps': steps, 'outputs': outs}},
                'outputs': {'execution': '/x'}}
    r = d5_5.d55_execution_record(CASE, ov(0))
    assert (r['status'], r['compile_status'], r['plugin_integrity']) == ('completed', 'completed', True)
    assert r['outputs'] == {'states/0000.npz': {'bytes': 1, 'sha256': sha}}
    assert d5_5.d55_execution_record(CASE, ov(0, after='b' * 64))['status'] == 'infrastructure_suspect'
    r = d5_5.d55_execution_record(CASE, ov(1, exec_ran=False))
    assert (r['status'], r['compile_status']) == ('candidate_failed', 'candidate_failed')
    assert d5_5.d55_execution_record(CASE, ov(127, exec_ran=False))['status'] == 'infrastructure_error'
    r = d5_5.d55_execution_record(CASE, ov(0, exec_rc=1, frames=False))
    assert r['status'] == 'candidate_failed' and r['capture_failures'] == {CASE: 'Submission execution failed'}


def test_validate(spec, tmp_path):
    good = tmp_path / 'good'
    shutil.copytree(ACCEPTED, good)
    ok, why = spec.validate(good)
    assert ok, why
    missing = tmp_path / 'missing'
    shutil.copytree(ACCEPTED, missing)
    (missing / 'contact.cpp').unlink()
    assert not spec.validate(missing)[0]
    link = tmp_path / 'link'
    shutil.copytree(ACCEPTED, link)
    os.symlink('fluid.py', link / 'extra.py')
    assert not spec.validate(link)[0]


# --------------------------------------------------------------------------- two-step execution stage
# The two-step execution stage through the real run_stages with a fake offline Pod whose
# filesystem is a host directory (downloads through the real safe_extract).
SHA = 'c' * 64


class _Res:
    def __init__(self, stdout='', return_code=0):
        self.stdout, self.stderr, self.return_code = stdout, '', return_code


class _Pod:
    def __init__(self, root, compile_rc=0, transport=False):
        self.root, self.compile_rc, self.transport = Path(root), compile_rc, transport
        self.pod_name, self.pod_uid, self.pvc_uids = 'p', 'u', {}
        self.max_transfer_bytes = 1 << 30

    async def exec(self, command, cwd=None, env=None, timeout_sec=None):
        import shlex
        if command.startswith('[ -e'):
            have = [a[6] for a in (shlex.split(p) for p in command.split('; '))
                    if a[:2] == ['[', '-e'] and (self.root / a[2].lstrip('/')).exists()]
            return _Res('\n'.join(have))
        if 'WB_PLUGIN_SHA256_AFTER=' in command:
            return _Res(f'WB_PLUGIN_SHA256_AFTER={SHA}\n')
        if 'WB_PLUGIN_SHA256=' in command:
            return _Res(f'WB_PLUGIN_SHA256={SHA}\n', self.compile_rc)
        return _Res()

    async def kill_all(self):
        return 0

    async def download_dir(self, src, dst):
        import io
        import tarfile
        from caesrbench.agentpod.environment import safe_extract
        from caesrbench.agentpod.backend_common import KubeError
        if self.transport:
            raise KubeError(f'download of {src} failed (rc=137): connection reset')
        from caesrbench.agentpod.environment import SourceRefused
        if (self.root / src.lstrip('/')).is_symlink():      # as environment._download_sync since d9e25f6c
            raise SourceRefused(src, 'link')
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w') as tf:
            tf.add(self.root / src.lstrip('/'), arcname='.')
        buf.seek(0)
        Path(dst).mkdir(parents=True, exist_ok=True)          # as AgentPodEnvironment.download_dir
        return safe_extract(buf, Path(dst), max_bytes=self.max_transfer_bytes)


def _two_step_overview(tmp_path, states, **pod_kw):
    from unittest import mock
    from caesrbench.agentpod import evaluate_common as ecm
    from caesrbench.agentpod import nodes
    from caesrbench.agentpod.tasks.spec import Resources
    ev = d5_5.d55_evaluation()
    root = tmp_path / 'pod'
    for n, data in states.items():
        p = root / 'work/output/run/states' / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    (root / 'work/output').mkdir(parents=True, exist_ok=True)
    st = ecm.Stage('execution', steps=[ecm.Step('compile', ['bash', '-c', 'x; echo WB_PLUGIN_SHA256=1'], 10),
                                       ecm.Step('execution', ['bash', '-c', 'y; echo WB_PLUGIN_SHA256_AFTER=1'], 10)],
                   resources=Resources(), outputs=['run/states/'], output_root=d5_5.OUTPUT_ROOT, allow_failure=True,
                   output_max_bytes=ev.output_max_bytes, output_suffixes=ev.output_suffixes, output_max_entries=1000)
    pod = _Pod(root, **pod_kw)

    async def start(**kw):
        return pod

    async def stop(e, kube, rid):
        return {'all_gone': True}
    with mock.patch.object(ecm, 'start_offline_pod', start), mock.patch.object(ecm, 'stop_pod', stop), \
            mock.patch.object(nodes, 'exclusion_details', return_value={}):
        return asyncio.run(ecm.run_stages([st], tmp_path / 'run', shared_seconds=20, order_id='t', kube=None))


def test_two_step_output_failures(tmp_path):
    good = {'0000.npz': b'PK'}
    r = d5_5.d55_execution_record(CASE, _two_step_overview(tmp_path / 'ok', good))
    assert (r['status'], r['plugin_integrity']) == ('completed', True), r
    # compile step fails -> candidate (execution step skipped)
    r = d5_5.d55_execution_record(CASE, _two_step_overview(tmp_path / 'c', {}, compile_rc=1))
    assert (r['status'], r['compile_status'], r['capture_failures']) == (
        'candidate_failed', 'candidate_failed', {CASE: 'Submission compilation failed'})
    # exit 0 with a NaN JSON output: refused type (states/ takes .npz only) -> candidate
    r = d5_5.d55_execution_record(CASE, _two_step_overview(tmp_path / 'n', dict(good, **{'s.json': b'{"x": NaN}'})))
    assert r['status'] == 'candidate_failed' and r['output_check']['side'] == 'candidate', r
    assert r['capture_failures'] == {CASE: 'run/states/s.json: file type not allowed'}
    # exit 0 without any output -> candidate
    r = d5_5.d55_execution_record(CASE, _two_step_overview(tmp_path / 'm', {}))
    assert r['status'] == 'candidate_failed' and r['capture_failures'] == {CASE: 'Capture directory missing'}, r
    # transport error during copy-out -> infrastructure
    r = d5_5.d55_execution_record(CASE, _two_step_overview(tmp_path / 't', good, transport=True))
    assert r['status'] == 'infrastructure_error' and r['output_check']['side'] == 'infrastructure', r
    # warmup failed / Pod never ran -> infrastructure
    assert d5_5.d55_execution_record(CASE, {'stages': {'execution': {'cleanup': True, 'reason': 'warmup_failed'}},
                                            'error': 'WarmupFailed: x'})['status'] == 'infrastructure_error'



def test_two_step_symlinked_states_is_candidate_failure(tmp_path):
    real = tmp_path / 'l/pod/work/output/run/elsewhere'
    real.mkdir(parents=True)
    (real / '0000.npz').write_bytes(b'PK')
    os.symlink('elsewhere', tmp_path / 'l/pod/work/output/run/states')
    r = d5_5.d55_execution_record(CASE, _two_step_overview(tmp_path / 'l', {}))
    assert r['status'] == 'candidate_failed' and r['capture_failures'] == {CASE: 'Nonregular capture'}, r


# --------------------------------------------------------------------------- per-case parallelism
def test_d55_parallel_cases(tmp_path, monkeypatch):
    from unittest import mock

    from test_agentpod_tasks_d4 import PAR_CASES, PAR_SOURCES, check_parallel_runs, par_base, par_loaded, par_patches
    from caesrbench.agentpod.tasks import c2_stages as cs

    class Par(d5_5.D55Evaluation):
        def load(self):
            return par_loaded({'substitutes': {}})

        def prevalidate(self, submission_dir, dest):
            Path(dest).mkdir(parents=True)
            return {}

    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)

    def run(run_dir, parallel, log):
        ev = Par(task_id='D5.5', base=par_base(tmp_path), sources=PAR_SOURCES, runtime_manifest_sha256='x',
                 runtime_mounts={}, submission_paths={}, entrypoints={}, decode=lambda *a: {}, aggregate=log.aggregate)
        with par_patches(), mock.patch.object(d5_5, 'verify_runtime', lambda *a: {}), \
                mock.patch.object(Par, 'case', lambda self, c, rows, ctx: log.run(c, ctx)):
            return asyncio.run(ev.evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES, parallel_cases=parallel))
    check_parallel_runs(run, tmp_path)


# --------------------------------------------------------------------------- submit-time checks
def test_submit_checks(spec, tmp_path):
    """Syntax gate on fluid.py, sdk/*.py and the top level; the build hook runs the evaluation's g++ line
    (d5_stage.compile_d55, flags identical, public tree at /public). The script is only parsed (``sh -n``)."""
    import ast
    import subprocess
    from pathlib import Path
    assert spec.submission_python == {'interpreter': '/opt/python/bin/python',
                                      'files': ['fluid.py', 'sdk/*.py', '*.py'], 'warn_files': ['**/*.py'],
                                      'mandatory': True, 'timeout_sec': 120, 'max_files': 20000,
                                      'max_file_bytes': 4 << 20}
    assert spec.submission_check == [{'argv': ['/bin/sh', '/opt/caesrbench/runtime/bin/wb-build-check'],
                                      'name': 'build', 'timeout_sec': 180, 'tail_lines': 20}]
    stage = Path(d5_5.__file__).resolve().parents[2] / 'harbor/tasks/d5_stage.py'
    fn = next(n for n in ast.walk(ast.parse(stage.read_text())) if isinstance(n, ast.FunctionDef)
              and n.name == 'compile_d55')
    lst = next(n for n in ast.walk(fn) if isinstance(n, ast.List) and n.elts and isinstance(n.elts[0], ast.Constant)
               and n.elts[0].value == 'g++')
    consts = [e.value for e in lst.elts if isinstance(e, ast.Constant)]
    assert consts[1:] == list(d5_5.GXX_FLAGS[:8]) + ['-o']
    assert [ast.unparse(e) for e in lst.elts[9:11]] == ["'-I' + str(public / 'sdk')", "'-I' + str(public / 'include')"]
    assert d5_5.GXX_FLAGS[8:] == ('-I/public/sdk', '-I/public/include')
    s = d5_5.BUILD_CHECK_SCRIPT
    line = ('TMPDIR=$d g++ -std=c++11 -O3 -DNDEBUG -march=native -fopenmp -DUSE_DOUBLE -fPIC -shared -I/public/sdk '
            '-I/public/include /work/submission/contact.cpp -o "$d/contact.so" 2>&1\n')
    assert line in s
    # the same line as the public run_demo (SDK.md), apart from the output path
    assert ('g++ -std=c++11 -O3 -DNDEBUG -march=native -fopenmp -DUSE_DOUBLE -fPIC -shared -I/public/sdk '
            '-I/public/include') in (d5_5.OVERRIDES / 'run_demo').read_text()
    assert "d=$(mktemp -d /tmp/wb-build-check.XXXXXX)" in s and "trap 'rm -rf \"$d\"' EXIT" in s
    assert subprocess.run(['sh', '-n', '-c', s], capture_output=True).returncode == 0
    spec.prepare_materials(tmp_path)
    assert (tmp_path / 'runtime-bin/wb-build-check').read_text() == s
