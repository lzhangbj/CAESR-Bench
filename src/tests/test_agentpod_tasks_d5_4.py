"""D5.4 task file: model-free, no cluster, never loads the component library.
Reads the C2 package and the old run read-only; a fake library directory stands in for the
hand-over where only its manifest matters."""
import ast
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from caesrbench.agentpod.tasks import d5_4

pytestmark = pytest.mark.skipif(not (d5_4.PUB / 'binding.json').is_file() or not d5_4.OLD_ART.is_dir(),
                                reason='D5.4 sources not available')
CASE = 'ordinary_pitch_0p97'
ACCEPTED = d5_4.OLD_RUN / 'accepted/artifact'
BASE_PUBLIC = d5_4.PUB / 'public/public'


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture(scope='module')
def fake_lib(tmp_path_factory):
    d = tmp_path_factory.mktemp('d54lib')
    files = {'libd54support.so': b'\x7fELF fake', 'd54support.py': b'# fake\n', 'selftest.json': b'{}\n'}
    for n, b in files.items():
        (d / n).write_bytes(b)
    (d / 'MANIFEST.json').write_text(json.dumps({'files': {n: _sha(b) for n, b in files.items()}}))
    return d


@pytest.fixture(scope='module')
def spec(fake_lib):
    return d5_4.d54(lib_dir=fake_lib, cases='v1')         # the frozen package's cases (still selectable)


@pytest.fixture(scope='module')
def loaded(spec):
    return spec.evaluation.load()


def test_registered_and_env(spec):
    from caesrbench.agentpod.tasks import d5
    assert 'D5.4' in d5.TASKS
    assert spec.task_id == 'D5.4' and spec.dev_resources.gpu == 0
    assert spec.reject_skipped is True
    for k in ('LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'):
        assert k not in spec.env
    assert spec.env['PATH'].startswith('/public:' + d5_4.RUNTIME_BIN)
    assert '--selftest' in spec.warmup_argv[-1] and 'mujoco' in spec.warmup_argv[-1]


def test_check_ok(spec):
    r = spec.check()
    assert r['ok'], r['problems']
    assert set(r['overrides']['/public']) == set(d5_4.TEXT_OVERRIDES + d5_4.CODE_OVERRIDES + d5_4.DEV_ONLY_OVERRIDES
                                                  + d5_4.HIDE_OVERRIDES)


def test_no_mujoco_in_agent_runtime():
    files = d5_4.runtime_files(d5_4.PUB / 'runtime/learner/rootfs', d5_4.LEARNER_MANIFEST)
    assert d5_4.mujoco_entries(files) == []
    support = d5_4.runtime_files(d5_4.PUB / 'runtime/support/dependencies', d5_4.SUPPORT_MANIFEST)
    assert d5_4.mujoco_entries(support)           # stock MuJoCo exists only in the judge's dependencies


def test_library_manifest_strict(fake_lib, tmp_path):
    assert set(d5_4.verify_library(fake_lib)['files']) == set(d5_4.LIB_REQUIRED)
    d = tmp_path / 'lib'
    shutil.copytree(fake_lib, d)
    (d / 'libd54support.unstripped.so').write_bytes(b'x')
    with pytest.raises(ValueError, match='differs from its manifest'):
        d5_4.verify_library(d)
    (d / 'libd54support.unstripped.so').unlink()
    (d / 'selftest.json').write_text('{"changed": 1}')
    with pytest.raises(ValueError, match='selftest.json'):
        d5_4.verify_library(d)


def test_plan_first_case(spec, loaded, tmp_path, fake_lib):
    ev = spec.evaluation
    cases = ev.cases_for(loaded)
    assert cases == [CASE]
    import caesrbench.agentpod.evaluate_c2 as ec
    rows = ec.plan_rows(loaded['invocations'], cases)[CASE]
    rec = loaded['v2']
    assert rec['binding']['dropped_drifted_files'] == ['src/caesrbench/harbor/d54_judge_transport.py']
    assert set(rec['runtime']['absent_allowed']) <= {'assets/runtimes/D5.4/runtime_manifest.json',
                                                     'assets/runtimes/D5.4-host/runtime_manifest.json'}
    ex = rows['execution']
    assert ex['argv'] == ['/opt/python/bin/python', '/public/runner.py', '--case', f'/public/demos/{CASE}/task.json',
                          '--solution', '/submission/solution.py', '--output', '/work/output/prediction.npz']
    assert set(p for p in ex['public_files'] if p.startswith('demos/')) == {f'demos/{CASE}/task.json',
                                                                           f'demos/{CASE}/controls.npz'}
    dropped = rec['cases'][CASE]['execution_inputs']['dropped']
    assert dropped['private_model'] > 0 and dropped['service_sources'] > 0 and dropped['other_case_demos'] > 0
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'solution.py').write_text('def rollout(task, support):\n    raise SystemExit(1)\n')
    ctx = {'run_dir': tmp_path / 'run', 'submission': sub, 'profile': loaded['static_input']['profile']}
    st, info = ev.execution_stage(CASE, ex, ctx)
    assert st.resources.cpu == '1' and st.resources.memory == '2048Mi' and st.resources.gpu == 0
    assert st.seconds == 1200 and st.outputs == ['output/prediction.npz'] and st.output_root == '/work'
    cmd = st.argv[-1]
    assert '--socket' not in cmd and 'PYTHONPATH=/public:/submission' in cmd and 'OPENBLAS_NUM_THREADS=1' in cmd
    assert '--selftest' in st.warmup_argv[-1]
    targets = {m.target: m for m in st.materials}
    assert set(targets) == {'/opt/python', '/opt/lib', '/public', d5_4.LIB_TARGET, '/submission'}
    assert targets['/submission'].aliases == ('/work/submission',)
    assert set(targets['/public'].overrides) == set(d5_4.execution_overrides(ex['public_files']))
    assert {'sdk.py', 'runner.py', 'model.json', 'TASK_DETAILS.md'} <= set(targets['/public'].overrides)
    srcs = [str(s.path) for m in st.materials for s in m.sources]
    assert not any('D5.4-model' in s or 'dependencies' in s or 'scoring' in s for s in srcs)
    staged = {p.relative_to(ctx['run_dir'] / 'cases' / CASE / 'execution/public').as_posix()
              for p in (ctx['run_dir'] / 'cases' / CASE / 'execution/public').rglob('*') if p.is_file()}
    assert staged == set(ex['public_files'])
    ju = rows['judge']
    assert ju['argv'][-1] == '/work/output/report.json'
    assert not any(f['path'] == 'src/caesrbench/harbor/d54_judge_transport.py' for f in ju['inputs'])
    assert any(i['source'] == 'stage' and i['guest_path'] == '/upstream' for i in ju['data_plan']['inputs'])
    cf = loaded['judge_candidate_failed'][CASE]
    assert cf['argv'][-1] == '--candidate-failed' and not any(i['source'] == 'stage' for i in cf['data_plan']['inputs'])
    jm = {m.target for m in ev.runtime_materials('judge')}
    assert jm == {'/opt/python', '/opt/lib', d5_4.DEPS_TARGET}


def test_negative_selftest_override(spec, loaded, tmp_path, monkeypatch):
    bad = tmp_path / 'selftest.json'
    bad.write_text('{"bad": true}')
    monkeypatch.setenv(d5_4.NEGATIVE_SELFTEST_ENV, str(bad))
    import caesrbench.agentpod.evaluate_c2 as ec
    rows = ec.plan_rows(loaded['invocations'], [CASE])[CASE]
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'solution.py').write_text('x = 1\n')
    st, info = spec.evaluation.execution_stage(CASE, rows['execution'], {
        'run_dir': tmp_path / 'run', 'submission': sub, 'profile': loaded['static_input']['profile']})
    lib = next(m for m in st.materials if m.target == d5_4.LIB_TARGET)
    assert lib.overrides == {'selftest.json': bad.resolve()} and info['selftest_override'] == str(bad.resolve())


def _public_names(path: Path) -> dict:
    tree = ast.parse(path.read_text())
    out = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith('_'):
            out[node.name] = [a.arg for a in node.args.args]
        elif isinstance(node, ast.ClassDef):
            out[node.name] = {n.name: [a.arg for a in n.args.args] for n in node.body
                              if isinstance(n, ast.FunctionDef) and (not n.name.startswith('_') or n.name == '__init__')}
    return out


def test_sdk_interface_unchanged():
    old, new = _public_names(BASE_PUBLIC / 'sdk.py'), _public_names(d5_4.OVERRIDES / 'sdk.py')
    assert old.pop('connector_internal') and old == new           # the tow law helper is withheld
    src = (d5_4.OVERRIDES / 'sdk.py').read_text()
    for name in ('actuator_torque', 'load_task'):   # helpers byte-identical
        seg = lambda s: ast.get_source_segment(s, next(n for n in ast.parse(s).body
                                                         if isinstance(n, ast.FunctionDef) and n.name == name))
        assert seg(src) == seg((BASE_PUBLIC / 'sdk.py').read_text())
    run_old, run_new = (BASE_PUBLIC / 'runner.py').read_text(), (d5_4.OVERRIDES / 'runner.py').read_text()
    assert run_old.replace("p.add_argument('--socket',required=True)", '') == \
        run_new.replace("p.add_argument('--socket',default=None,help='ignored: the component runs in-process')", '') \
        .replace('\nThe component support is the in-process library (sdk.SupportClient); --socket is accepted and ignored.', '')


def test_no_mujoco_or_socket_in_delivered_public():
    names = {p.name for p in BASE_PUBLIC.glob('*.py')} | {p.name for p in d5_4.OVERRIDES.glob('*.py')}
    for n in sorted(names):
        p = d5_4.OVERRIDES / n if (d5_4.OVERRIDES / n).is_file() else BASE_PUBLIC / n
        mods = set()
        for node in ast.walk(ast.parse(p.read_text())):
            if isinstance(node, ast.Import):
                mods |= {a.name.split('.')[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split('.')[0])
        assert not mods & {'mujoco', 'socket', 'socketserver', 'subprocess'}, (n, mods)
    rd = (d5_4.OVERRIDES / 'run_demo').read_text()
    assert 'socket' not in rd and 'score' not in rd.replace('no score', '')


def test_text_overrides():
    new_sentence = ('The component is a prebuilt library loaded into your process. Reading, patching or bypassing its '
                    'memory or code is not allowed; use only the four operations.')
    for n in ('TASK.md', 'PROMPT.md', 'SDK.md'):
        t = (d5_4.OVERRIDES / n).read_text()
        assert new_sentence in t, n
    details = (d5_4.OVERRIDES / 'TASK_DETAILS.md').read_text()
    assert '## Support library API' in details
    assert 'The component is a prebuilt library loaded into your process.' in details
    for n in ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'contract.json'):
        t = (d5_4.OVERRIDES / n).read_text()
        for stale in ('Unix-socket', 'support.sock', '500000', '500,000', 'get_time;', 'Use get_time',
                      'numerical feedback is retained', 'numerical feedback is preserved', 'developer scores',
                      '20/40/50-minute', 'run_development', 'read_public', 'Socket API', '--socket'):
            if n == 'contract.json' and stale == '500000':
                continue            # resource tables (inner_limits.max_support_calls) are not edited
            assert stale not in t, (n, stale)
    task = (d5_4.OVERRIDES / 'TASK.md').read_text()
    for s in ('caesrbench-submit', 'caesrbench-time', 'run_demo DEMO_ID',
              'one reminder line appears about 10 minutes before it',
              'explicit submission counts, and the last accepted one is the artifact that is evaluated'):
        assert s in task
    # no ending before the last 10 minutes; texts must not invite stopping early
    for n in ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'contract.json'):
        t = (d5_4.OVERRIDES / n).read_text()
        for bad in ('need not exhaust the budget', 'submit early', 'ends the session', 'ends development'):
            assert bad not in t, (n, bad)
    b = json.loads((d5_4.OVERRIDES / 'budget.json').read_text())
    base = json.loads((BASE_PUBLIC / 'budget.json').read_text())
    assert b['agent_time_policy'] == 'single-10m-notice-v1' and b['reminder_interval_seconds'] is None
    assert {k: v for k, v in b.items() if k not in ('agent_time_policy', 'reminder_interval_seconds')} == \
        {k: v for k, v in base.items() if k not in ('agent_time_policy', 'reminder_interval_seconds')}
    c = json.loads((d5_4.OVERRIDES / 'contract.json').read_text())
    cb = json.loads((BASE_PUBLIC / 'contract.json').read_text())
    assert c['submission'] == cb['submission'] and c['stages'] == cb['stages']
    # only the metric's scales sentence differs (per-group scales, tasks/c2_scales.py)
    assert {k for k in cb['metric'] if c['metric'][k] != cb['metric'][k]} == {'scales'} and \
        set(c['metric']) == set(cb['metric'])
    assert c['feedback_policy']['public_numeric_feedback'] is False


def test_validate(spec, tmp_path):
    good = tmp_path / 'good'
    shutil.copytree(ACCEPTED, good)
    ok, reason = spec.validate(good)
    assert ok, reason
    bad = tmp_path / 'bad'
    bad.mkdir()
    (bad / 'NOTES.md').write_text('no solution')
    ok, reason = spec.validate(bad)
    assert not ok
    (bad / 'solution.py').write_text('def rollout(:\n')
    ok, reason = spec.validate(bad)
    assert not ok


# --------------------------------------------------------------------------- per-case parallelism
def test_d54_parallel_cases(tmp_path, monkeypatch):
    import asyncio
    from unittest import mock

    from test_agentpod_tasks_d4 import (PAR_CASES, PAR_SOURCES, check_parallel_refused, check_parallel_runs, par_base,
                                        par_loaded, par_patches)
    from caesrbench.agentpod.tasks import c2_stages as cs

    class Par(d5_4.D54Evaluation):
        def load(self):
            return par_loaded({'judge_candidate_failed': {}})

        def prevalidate(self, submission_dir, dest):
            Path(dest).mkdir(parents=True)
            return {}

    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)
    monkeypatch.delenv(d5_4.NEGATIVE_SELFTEST_ENV, raising=False)
    sources = dict(PAR_SOURCES, rootfs='rt', deps='rt', library='rt')

    def make(log=None):
        return Par(task_id='D5.4', base=par_base(tmp_path), sources=sources, runtime_manifest_sha256='x',
                   runtime_mounts={}, submission_paths={}, entrypoints={}, decode=lambda *a: {},
                   aggregate=log.aggregate if log else None)

    @contextlib.contextmanager
    def stubs():
        with par_patches(), mock.patch.object(d5_4, 'runtime_files', lambda *a: {}), \
                mock.patch.object(d5_4, 'mujoco_entries', lambda files: []), \
                mock.patch.object(d5_4, 'verify_tree', lambda *a: {}), \
                mock.patch.object(d5_4, 'verify_library', lambda *a: {}):
            yield

    def run(run_dir, parallel, log):
        with stubs(), mock.patch.object(Par, 'case', lambda self, c, rows, ctx: log.run(c, ctx)):
            return asyncio.run(make(log).evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES,
                                                  parallel_cases=parallel))
    check_parallel_runs(run, tmp_path)

    async def evaluate(run_dir, **kw):
        return await make().evaluate(tmp_path / 'src/sub', run_dir, cases=PAR_CASES, **kw)
    check_parallel_refused(evaluate, tmp_path, monkeypatch)


import contextlib  # noqa: E402


def test_placeholder_model_hides_interactions():
    """interaction laws and parameters are "<withheld>"; components (shapes, poses, joints, hitch
    points) stay."""
    W = '<withheld>'
    import json
    base = json.loads((BASE_PUBLIC / 'model.json').read_text())
    new = json.loads((d5_4.OVERRIDES / 'model.json').read_text())
    hidden = ('friction', 'condim', 'solref', 'solimp', 'solmix', 'margin', 'gap', 'priority')
    assert len(new['collision_geometry']) == len(base['collision_geometry'])
    for g, b in zip(new['collision_geometry'], base['collision_geometry']):
        assert all(g[k] == W for k in hidden)
        assert {k: v for k, v in g.items() if k not in hidden} == {k: v for k, v in b.items() if k not in hidden}
    assert all(new['connector'][k] == W for k in ('stiffness_n_m', 'damping_ns_m', 'rest_length_m', 'law'))
    assert new['connector']['dog_hitch_local_m'] == base['connector']['dog_hitch_local_m']
    for k in ('bodies', 'joints', 'controller', 'hitch_body_ids', 'gravity', 'timestep_s', 'qpos0'):
        assert new[k] == base[k], k
    for k in ('cone', 'native_reference_version', 'native_options', 'solver', 'iterations', 'tolerance'):
        assert new[k] == W, k
    assert new['collision_exclusions'] == base['collision_exclusions']          # component definition
    assert new['connector']['rigid_tow_arm_mass_kg'] == base['connector']['rigid_tow_arm_mass_kg']
    assert new['integrator'].startswith('semi-implicit') and 'fast' not in new['integrator']
    assert new['controller_clock']['tether_update'] == W and new['controller_clock']['contact_update'] == W
    assert new['connector']['mass'] == W and new['connector']['visual'] == W
    assert 'null' not in json.dumps(new)
    for n in ('TASK.md', 'PROMPT.md', 'TASK_DETAILS.md'):
        assert 'the string "<withheld>" stands in their place' in (d5_4.OVERRIDES / n).read_text(), n
    assert W in (d5_4.OVERRIDES / 'SDK.md').read_text()
    for n in ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'contract.json', 'observations.json', 'inputs.json',
              'sdk.py', 'solution_template.py', 'model.json', 'CORPUS.md', 'demos/T2_replant/task.json'):
        t = (d5_4.OVERRIDES / n).read_text()
        assert 'MuJoCo' not in t and '3.3.7' not in t and 'connector_internal' not in t, n
        assert 'native' not in t.replace('native_reference_version', '').replace('native_options', '') \
            .replace('native_observation_metadata', ''), n


def test_library_r3_layout_ships_no_manifest(fake_lib, tmp_path):
    """lib_dir = {MANIFEST.json, lib/}; only lib/ (the three files) is delivered."""
    d = tmp_path / 'r3'
    (d / 'lib').mkdir(parents=True)
    for n in d5_4.LIB_REQUIRED:
        shutil.copyfile(fake_lib / n, d / 'lib' / n)
    shutil.copyfile(fake_lib / 'MANIFEST.json', d / 'MANIFEST.json')
    info = d5_4.verify_library(d)
    assert info['manifest_shipped'] is False and info['shipped_dir'] == str(d / 'lib')
    mat = d5_4.library_material(d)
    assert [s.path for s in mat.sources] == [d / 'lib'] and mat.check() == []
    (d / 'extra').write_text('x')
    with pytest.raises(ValueError, match='only MANIFEST.json'):
        d5_4.verify_library(d)
    (d / 'extra').unlink()
    (d / 'lib' / 'MANIFEST.json').write_text('{}')
    with pytest.raises(ValueError, match='differs from its manifest'):
        d5_4.verify_library(d)


# --------------------------------------------------------------------------- case set v2
V2 = pytest.mark.skipif(not (d5_4.CASES_V2 / 'MANIFEST.json').is_file(), reason='private D5.4 case set v2 absent')


def test_case_source_default_and_env(monkeypatch):
    monkeypatch.delenv(d5_4.CASES_ENV, raising=False)
    assert d5_4.case_source() == 'v2' and d5_4.D54Evaluation.cases == 'v2'
    monkeypatch.setenv(d5_4.CASES_ENV, 'v1')
    assert d5_4.case_source() == 'v1'
    monkeypatch.setenv(d5_4.CASES_ENV, 'v3')
    with pytest.raises(ValueError):
        d5_4.case_source()
    assert d5_4.CASES_V2_MANIFEST_SHA and len(d5_4.CASES_V2_MANIFEST_SHA) == 64


def test_v2_text_overrides():
    """The v2 texts equal the CURRENT D5.4 overrides except for what names the cases (derived by
    .cache/harbor/agentpod/c2-d54cases/scripts/make_v2_texts.py; re-run it after any change to the two texts)."""
    c1 = json.loads((d5_4.OVERRIDES / 'contract.json').read_text())
    c2 = json.loads((d5_4.V2_OVERRIDES / 'contract.json').read_text())
    changed = {k for k in set(c1) | set(c2) if c1.get(k) != c2.get(k)}
    assert changed == {'corpus_version', 'case_groups', 'case_weights'}
    names = [c for g in c2['case_groups'].values() for c in g]
    assert sorted(names) == [f'c{i:02d}' for i in range(1, 13)] and len(c2['case_groups']['ordinary']) == 6
    for old in ('ordinary_', 'challenge_', '"V1"', '"V2"'):
        assert old not in (d5_4.V2_OVERRIDES / 'contract.json').read_text()
    m1 = (d5_4.OVERRIDES / 'CORPUS.md').read_text().splitlines()
    m2 = (d5_4.V2_OVERRIDES / 'CORPUS.md').read_text().splitlines()
    assert len(m1) == len(m2) and [i for i, (a, b) in enumerate(zip(m1, m2)) if a != b] == [0, 21]
    assert 'V1' not in m2[21]
    assert m2[0] == m1[0].replace('c2-core12-v1', 'c2-core12-v2')
    assert m2[21] == m1[21].replace('V1/V2 mechanisms are expanded into six core challenge controls.',
                                    'the twelve core controls are new evaluation controls; their ids carry no meaning.')
    t1 = (d5_4.OVERRIDES / 'contract.json').read_text().splitlines()
    t2 = (d5_4.V2_OVERRIDES / 'contract.json').read_text().splitlines()
    assert {k: v for k, v in c1.items() if k not in changed} == {k: v for k, v in c2.items() if k not in changed}
    assert t1[:t1.index('  "corpus_version": "c2-core12-v1",')] == t2[:t2.index('  "corpus_version": "c2-core12-v2",')]
    assert set(d5_4.public_overrides(['contract.json', 'sdk.py'], 'v2').values()) == \
        {d5_4.V2_OVERRIDES / 'contract.json', d5_4.OVERRIDES / 'sdk.py'}
    assert d5_4.public_overrides(['contract.json'], 'v1') == {'contract.json': d5_4.OVERRIDES / 'contract.json'}


@V2
def test_v2_manifest_pinned(tmp_path):
    v2 = d5_4.load_cases_v2()
    assert v2['cases'] == [f'c{i:02d}' for i in range(1, 13)]
    with pytest.raises(ValueError, match='pinned'):
        d5_4.load_cases_v2(manifest_sha='0' * 64)


@V2
def test_v2_plan(fake_lib, tmp_path):
    spec = d5_4.d54(lib_dir=fake_lib, cases='v2')
    ev = spec.evaluation
    loaded = ev.load()
    order = ev.cases_for(loaded, [f'c{i:02d}' for i in range(1, 13)])
    assert order == [f'c{i:02d}' for i in range(1, 13)]
    assert loaded['static_input']['binding']['case_ids'] == order
    assert loaded['v2']['case_source']['source'] == 'v2'
    import caesrbench.agentpod.evaluate_c2 as ec
    rows = ec.plan_rows(loaded['invocations'], order)
    v2 = d5_4.load_cases_v2()
    for case in order:
        ex, ju = rows[case]['execution'], rows[case]['judge']
        assert ex['argv'][3] == '/public/demos/case/task.json'
        assert {p for p in ex['public_files'] if p.startswith('demos/')} == {'demos/case/task.json',
                                                                            'demos/case/controls.npz'}
        assert ex['public_files']['demos/case/controls.npz'] == v2['manifest']['files'][f'cases/{case}/controls.npz']
        assert ju['argv'][ju['argv'].index('--case') + 1] == case
        for j in (ju, loaded['judge_candidate_failed'][case]):
            assert not any(f['path'].startswith(d5_4.OLD_REF_PREFIX) for f in j['inputs'])
            guests = {i['guest_path']: i['path'] for i in j['data_plan']['inputs'] if i['source'] == 'static'}
            for gp in ('tasks/D5.4/cases.json', 'tasks/D5.4/references.json', 'tasks/D5.4/corpus.json',
                       f'assets/references/D5.4-v2/{case}/reference.npz'):
                assert guests['/package/' + gp].startswith(str(d5_4.CASES_V2) + '/')
            refs = [g for g in guests if g.startswith('/package/assets/references/')]
            assert refs == [f'/package/assets/references/D5.4-v2/{case}/reference.npz']
    case = order[0]
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'solution.py').write_text('def rollout(task, support):\n    raise SystemExit(1)\n')
    ctx = {'run_dir': tmp_path / 'run', 'submission': sub, 'profile': loaded['static_input']['profile']}
    st, info = ev.execution_stage(case, rows[case]['execution'], ctx)
    pub = ctx['run_dir'] / 'cases' / case / 'execution/public'
    task = json.loads((pub / 'demos/case/task.json').read_text())
    assert task['case_id'] == case and not (pub / 'demos' / case).exists()
    targets = {m.target: m for m in st.materials}
    assert targets['/public'].overrides['contract.json'] == d5_4.V2_OVERRIDES / 'contract.json'
    assert spec.check()['ok']
