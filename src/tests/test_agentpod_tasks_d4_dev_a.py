"""D4.1-D4.3 development TaskSpecs: model-free, no cluster. Skips without the C2 sources."""
from __future__ import annotations

import json
import re
import os
import shutil
from pathlib import Path

import pytest

from caesrbench.agentpod import evaluate_c2
from caesrbench.agentpod.instruction import instruction_for
from caesrbench.agentpod.tasks import d4, d4_dev_a
from caesrbench.agentpod.tasks.d6 import RUNTIME_BIN

TASKS = ('D4.1', 'D4.2', 'D4.3')
REPLACED = ('Use get_time; retries never reset the clock.',
            'elapsed 20/40/50-minute notices',
            'Use inspect_task, run_demo, check_submission, check_output, get_time and explicit submit.',
            'controller submit tool/action',
            'Background processes are terminated after tool calls',
            '/tmp is command-local',
            'All processes are killed after a terminal call returns',
            'read_file, write_file, inspect_image, public_check',
            '`public_check`',
            'network-disabled cluster guest')


# budget.json "metric" also states the metric scale (tasks/c2_scales.py; D4.3 tau_m and its
# interpretation sentence, D4.4 tau and its mapping sentence); nothing else of "metric" changes.
SCALE_BUDGET_KEYS = {'D4.3': ('tau_m', 'interpretation'), 'D4.4': ('tau', 'mapping')}


def _have(task_id):
    try:
        ev = d4.EVALUATIONS[task_id]()
        return ev.path('static_input').is_file() and ev.path('old_accepted').is_dir()
    except (OSError, KeyError, ValueError):
        return False


pytestmark = pytest.mark.skipif(not all(_have(t) for t in TASKS), reason='D4 sources not on this host')


@pytest.fixture(scope='module')
def specs():
    return {t: d4.TASKS[t]() for t in TASKS}


@pytest.mark.parametrize('task', TASKS)
def test_builds(specs, task):
    s = specs[task]
    want = ['/opt/python', '/opt/lib', '/opt/share', '/public'] + (['/stage/native'] if task == 'D4.3' else [])
    assert s.task_id == task and [m.target for m in s.materials] == want
    assert (s.dev_resources.cpu, s.dev_resources.memory, s.dev_resources.workspace, s.dev_resources.gpu) == \
        ('16', '32768Mi', '65536Mi', 1)
    assert s.dev_seconds == 3600 and s.evaluation is not None
    assert d4.d41().task_id == 'D4.1'
    assert s.check()['ok']


@pytest.mark.parametrize('task', TASKS)
def test_env_has_no_runtime_library_settings(specs, task):
    s = specs[task]
    for k in ('LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'):
        assert k not in s.env and k not in s.dev_resources.container_env
    path = s.env['PATH'].split(':')
    assert path.index(RUNTIME_BIN) < path.index('/usr/bin') and path.index('/public') < path.index('/usr/bin')


@pytest.mark.parametrize('task', TASKS)
def test_launcher_bytes(specs, task, tmp_path):
    [m] = specs[task].prepare_materials(tmp_path)
    assert m.target == RUNTIME_BIN
    b = tmp_path / 'runtime-bin'
    # the command-entry tasks also get the entry-check script of their submit hook
    assert sorted(os.listdir(b)) == ['ordinary-exec', 'python', 'python3'] + ([] if task == 'D4.3' else ['wb-entry-check.py'])
    want = evaluate_c2.launcher_script(task, d4.EVALUATIONS[task]().path('runtime') / 'rootfs', 16)
    assert (b / 'ordinary-exec').read_text() == want
    assert 'export PYTHONPATH=/public:/public/sdk:/opt/vendor' in want and 'NUM_THREADS=16' in want
    for n in ('python3', 'python'):
        assert (b / n).read_bytes() == \
            b'#!/bin/sh\nexec /opt/caesrbench/runtime/bin/ordinary-exec /opt/python/bin/python "$@"\n'
        assert os.access(b / n, os.X_OK)


@pytest.mark.parametrize('task', TASKS)
def test_overrides_and_instruction(specs, task):
    s = specs[task]
    public = [m for m in s.materials if m.target == '/public'][0]
    assert sorted(public.overrides) == sorted(d4_dev_a.OVERRIDE_FILES[task])
    for rel, src in public.overrides.items():
        assert Path(src).is_file() and Path(src).parent == d4_dev_a.OVERRIDES / task
    assert s.instruction_paths == [d4_dev_a.OVERRIDES / task / 'TASK.md']
    text = instruction_for(s, 3600, 600)
    assert 'Run `caesrbench-time` to see the deadline; nothing resets the clock.' in text
    assert 'Submit explicitly with `caesrbench-submit` after checks.' in text
    for n in d4_dev_a.OVERRIDE_FILES[task]:
        if n.endswith('.md'):
            body = (d4_dev_a.OVERRIDES / task / n).read_text()
            for r in REPLACED:
                assert r not in body, (n, r)
    base_dir = d4.LOOP / d4.PUBLIC[task]
    budget = json.loads((d4_dev_a.OVERRIDES / task / 'budget.json').read_text())
    base = json.loads((base_dir / 'budget.json').read_text())
    # stages.development.seconds 6000 -> "given by the instruction" (no program reads it)
    if base.get('stages') != budget.get('stages'):
        assert budget['stages'] == {**base['stages'], 'development': {**base['stages']['development'],
                                                                     'seconds': 'given by the instruction'}}
    scale = SCALE_BUDGET_KEYS.get(task, ())
    if scale:
        assert {k for k in base['metric'] if base['metric'][k] != budget['metric'].get(k)} == set(scale)
    assert {k for k in base if base[k] != budget.get(k)} - {'stages'} - ({'metric'} if scale else set()) == \
        {'agent_time_policy', 'reminder_interval_seconds'}
    assert budget['agent_time_policy'] == 'single-10m-notice-v1' and budget['reminder_interval_seconds'] is None
    assert set(budget) == set(base)


def test_d43_native_and_resources(specs):
    s = specs['D4.3']
    native = [m for m in s.materials if m.target == '/stage/native'][0]
    man = native._manifest_dict()
    assert len(man) == 58 and 'uipc/__init__.py' in man and native.sources[0].kind == 'tree'
    # the same files (and hashes) the evaluation execution stage gets at /stage/native
    ev = d4.EVALUATIONS['D4.3']()
    inv = json.loads(ev.path('invocations').read_bytes())
    row = next(r for r in inv['rows'] if r['stage_id'] == 'execution')
    shas = {f['path']: f['sha256'] for f in row['inputs']}
    exe = {i['guest_path'][len('/stage/native/'):]: shas[i['path']] for i in row['data_plan']['inputs']
           if i['guest_path'].startswith('/stage/native/')}
    assert exe == man
    body = (d4_dev_a.OVERRIDES / 'D4.3' / 'TASK_DETAILS.md').read_text()
    assert '16 CPUs, 32 GiB RAM, one GPU, and 64 GiB workspace' in body and '/stage/native' in body


@pytest.mark.parametrize('task', TASKS)
def test_validate(specs, task, tmp_path):
    s = specs[task]
    good = tmp_path / 'good'
    shutil.copytree(s.evaluation.path('old_accepted') / 'artifact', good)
    ok, reason = s.validate(good)
    assert ok, reason
    link = tmp_path / 'link'
    shutil.copytree(good, link)
    (link / 'extra.py').symlink_to(link / 'summary.md')
    ok, reason = s.validate(link)
    assert not ok and 'Linked' in reason
    nosum = tmp_path / 'nosum'
    shutil.copytree(good, nosum)
    os.chmod(nosum / 'summary.md', 0o644)
    (nosum / 'summary.md').unlink()
    ok, reason = s.validate(nosum)
    assert not ok and 'summary.md' in reason


# ---------------------------------------------------------------- D4.1 (reference numerics withheld)
D41_HIDDEN_JSON = {'numerical.json': None,                       # None: every entry
                   'evaluation.json': ('reference_integrator', 'reference_dt_s'),
                   'scene.json': ('secondary_integrator',)}
D41_TEXTS = ('TASK.md', 'TASK_DETAILS.md', 'SDK.md', 'LAWS.md')


def _sha(p):
    from caesrbench.agentpod.evaluate_common import sha256_file
    return sha256_file(Path(p))


def _ref_statements(text, integrator, dt):
    """Lines that state the reference integrator or the reference step (key context: the integrator
    name together with the step value, or the integrator name next to 'reference')."""
    out = []
    for line in text.splitlines():
        low = line.lower()
        if integrator.lower() in low and (dt in line or 'reference' in low or 'dt=' in low):
            out.append(line)
        elif 'reference' in low and re.search(r'(?<![\d.])' + re.escape(dt) + r'(?![\d])', line):
            out.append(line)
    return out


def test_d41_hidden_values_and_delivery(tmp_path):
    from caesrbench.agentpod import evaluate_c2 as ec
    from caesrbench.agentpod.tasks import c2_stages as cs
    base = d4.LOOP / d4.PUBLIC['D4.1']
    over = d4_dev_a.OVERRIDES / 'D4.1'
    assert set(D41_HIDDEN_JSON) | set(D41_TEXTS) | {'sdk.py'} <= set(d4_dev_a.OVERRIDE_FILES['D4.1'])
    ref = json.loads((base / 'evaluation.json').read_text())
    integrator, dt = ref['reference_integrator'], repr(ref['reference_dt_s'])
    # JSON: withheld keys carry "<withheld>", nothing else differs
    for name, keys in D41_HIDDEN_JSON.items():
        b, o = json.loads((base / name).read_text()), json.loads((over / name).read_text())
        keys = tuple(b) if keys is None else keys
        assert set(b) == set(o) and all(o[k] == '<withheld>' and b[k] != '<withheld>' for k in keys)
        scale = {'tau_mm', 'point_score'} if name == 'evaluation.json' else set()   # metric scale
        assert {k for k in b if b[k] != o[k]} - scale == set(keys)
    # texts: the original tree states the reference numerics, the overrides do not
    hits_base = sum(len(_ref_statements((base / n).read_text(), integrator, dt)) for n in (*D41_TEXTS, 'scene.json'))
    assert hits_base >= 3
    for n in d4_dev_a.OVERRIDE_FILES['D4.1']:
        assert _ref_statements((over / n).read_text(), integrator, dt) == [], n
    for n in D41_TEXTS:
        body = (over / n).read_text()
        assert 'The following quantities are intentionally withheld' in body and '"<withheld>"' in body, n
        assert 'numerical_support.json' in body
    # the tool keeps its settings: sdk.serve reads numerical_support.json (unchanged, not overridden)
    sdk_b, sdk_o = (base / 'sdk.py').read_text(), (over / 'sdk.py').read_text()
    assert "public/'numerical.json'" in sdk_b and "public/'numerical.json'" not in sdk_o
    assert "public/'numerical_support.json'" in sdk_o
    assert 'numerical_support.json' not in d4_dev_a.OVERRIDE_FILES['D4.1']
    assert 'generic_solver.py' not in d4_dev_a.OVERRIDE_FILES['D4.1']
    # development /public and evaluation execution /public get the same override files
    spec = d4.TASKS['D4.1']()
    public = [m for m in spec.materials if m.target == '/public'][0]
    ev = spec.evaluation
    assert {k: Path(v) for k, v in public.overrides.items()} == \
        {k: Path(v) for k, v in ev.public_overrides.items()}
    assert isinstance(ev, d4.PublicOverrideEvaluation)
    loaded = ev.load()
    case = 'test_stem_bend_r2_01'
    rows = ec.plan_rows(loaded['invocations'], [case])[case]
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    mats, rec = ev.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                   nested={'/stage/submission': (sub, ())})
    [pub] = [m for m in mats if m.target == '/public']
    staged = Path(pub.mount(tmp_path / 'host').sources[-1].path)     # delivered after the frozen static files
    for n in d4_dev_a.OVERRIDE_FILES['D4.1']:
        assert _sha(staged / n) == _sha(over / n), n
        assert rec['public_overrides'][n]['override_sha256'] == _sha(over / n)
        assert rec['public_overrides'][n]['base_sha256'] == _sha(tmp_path / 'ex/static/public' / n), n
    for n in ('numerical_support.json', 'generic_solver.py'):     # not overridden: the frozen bytes
        assert n not in pub.overrides
        assert _sha(tmp_path / 'ex/static/public' / n) == _sha(base / n)
    # the recorded rows are not modified; the judge row keeps the frozen package
    assert all(not f['path'].startswith('/') for r in rows.values() for f in r['inputs'])
    files = cs.static_files(rows['judge'])
    assert all(not src.startswith('/') for src, _ in files.values())
    up = tmp_path / 'up'
    up.mkdir()
    (up / 'prediction_states.npz').write_bytes(b'x')
    ev.stage_materials(rows['judge'], tmp_path / 'ju', tmp_path / 'store',
                       configs={'/stage/failures.json': {}}, nested={f'/stage/captures/{case}': up})
    pkg = ev.path('package')
    for gp, (src, sha) in files.items():
        assert _sha(pkg / src) == sha
    judge_tree = tmp_path / 'ju/stage-tree'
    judged = {p.relative_to(judge_tree).as_posix(): p for p in judge_tree.rglob('*') if p.is_file()}
    for rel, p in judged.items():
        if rel.startswith('package/public/') and rel[len('package/public/'):] in d4_dev_a.OVERRIDE_FILES['D4.1']:
            assert _sha(p) == _sha(pkg / 'public' / rel[len('package/public/'):]), rel


def test_d41_override_public_inputs_refuses_unknown(tmp_path):
    from caesrbench.agentpod.tasks.spec import Material
    pub = tmp_path / 'public'
    pub.mkdir()
    (pub / 'numerical.json').write_text('{}')
    mats = [Material.dir(pub, '/public', name='public')]
    extra = tmp_path / 'x.json'
    extra.write_text('{}')
    with pytest.raises(ValueError, match='replaces no staged'):
        d4.override_public_material(mats, {'no_such_file.json': extra})
    link = tmp_path / 'l.json'
    link.symlink_to(extra)
    with pytest.raises(ValueError, match='regular file'):
        d4.override_public_material(mats, {'numerical.json': link})
    new, rec = d4.override_public_material(mats, {'numerical.json': extra})
    assert new[0].overrides == {'numerical.json': extra} and set(rec) == {'numerical.json'}
    assert not mats[0].overrides


# --------------------------------------------------------------------------- D4.3 (reference method withheld)
D43_NEW = ('scene.json', 'contact_example.py', 'contact_support.py')
# Key context of the reference's own method and settings (names only; no values in the repository).
D43_KEYS = ('Backward Euler', 'velocity_tol', 'max_iter', 'semi_implicit', 'line_search', 'line search', 'tol_rate',
            'cfg["dt"]', 'StrainLimitingBaraffWitkinShell', 'BaraffWitkin', 'ElasticModuli2D', 'DiscreteShellBending',
            'SoftPositionConstraint', 'strain_rate', 'shell thickness', 'physical damping')


def _d43_rows():
    from caesrbench.agentpod import evaluate_c2 as ec
    ev = d4.EVALUATIONS['D4.3']()
    loaded = ev.load()
    return ev, ec.plan_rows(loaded['invocations'], ['core_common_01'])['core_common_01']


def test_d43_withheld_values_absent_by_key_context():
    base_dir, ovr = d4.LOOP / d4.PUBLIC['D4.3'], d4_dev_a.OVERRIDES / 'D4.3'
    assert set(D43_NEW) <= set(d4_dev_a.OVERRIDE_FILES['D4.3'])
    base, new = (json.loads((d / 'scene.json').read_bytes()) for d in (base_dir, ovr))
    assert new['time_convention'] == '<withheld>' and base['time_convention'] != '<withheld>'
    assert {k: v for k, v in new.items() if k != 'time_convention'} == \
        {k: v for k, v in base.items() if k != 'time_convention'} and list(new) == list(base)
    # the attachment spring constants are a given input structure (kept)
    assert new['attachment_stiffness_N_m'] == base['attachment_stiffness_N_m']
    # fragments of the base value, taken from the frozen tree at test time
    frags = [f.strip() for f in base['time_convention'].replace(';', ',').split(',') if len(f.strip()) > 4]
    assert frags
    texts = {n: (ovr / n).read_text() for n in d4_dev_a.OVERRIDE_FILES['D4.3']}
    for n, t in texts.items():
        for f in frags:
            assert f not in t, (n, 'time_convention fragment')
        for k in D43_KEYS:
            assert k not in t, (n, k)
    # the same key search finds them in the frozen public tree
    old = '\n'.join((base_dir / n).read_text() for n in D43_NEW)
    assert sum(k in old for k in D43_KEYS) >= 10 and all(f in old for f in frags)


def test_d43_contact_files_neutral():
    import ast
    base_dir, ovr = d4.LOOP / d4.PUBLIC['D4.3'], d4_dev_a.OVERRIDES / 'D4.3'

    def contact(p):
        tree = ast.parse(p.read_text())
        node = next(n.value for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == 'CONTACT')
        return {k.arg: ast.literal_eval(k.value) for k in node.keywords}
    assert contact(ovr / 'contact_support.py') == contact(base_dir / 'contact_support.py')   # contact settings given
    sup = (ovr / 'contact_support.py').read_text()
    assert 'the radius\n    used by the contact tool' in sup and 'shell thickness' not in sup
    ex = (ovr / 'contact_example.py').read_text()
    tree = ast.parse(ex)
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == 'uipc.constitution'
                for a in n.names}
    assert imported == {'Empty'}
    for k in ('cfg["newton"]', 'cfg["linear_system"]', 'cfg["line_search"]', 'cfg["dt"]', 'config=cfg,'):
        assert k not in ex, k
    for n in ('TASK.md', 'TASK_DETAILS.md'):
        t = (ovr / n).read_text()
        assert t.count('The following quantities are intentionally withheld:') == 1
        assert 'attachment_stiffness_N_m' in t and '(scene.json time_convention), the string "<withheld>"' in t


def test_d43_execution_pod_gets_development_overrides(specs, tmp_path):
    ev, rows = _d43_rows()
    assert isinstance(ev, d4.PublicOverrideEvaluation)
    dev = [m for m in specs['D4.3'].materials if m.target == '/public'][0]
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    from caesrbench.agentpod.tasks import c2_stages as cs
    acc = cs.accepted_paths(rows['execution'])
    mats, rec = ev.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                   nested={acc[0]: (sub, acc[1:])})
    [pub] = [m for m in mats if m.target == '/public']
    assert pub.overrides == dev.overrides and set(pub.overrides) == set(d4_dev_a.OVERRIDE_FILES['D4.3'])
    projection = json.loads(((d4.LOOP / d4.PUBLIC['D4.3']).parent.parent / 'public-projection.json').read_bytes())
    for rel, r in rec['public_overrides'].items():          # every override replaces a frozen file of the execution /public
        assert r['base_sha256'] == projection['files'][rel]['sha256'] != r['override_sha256']
    mount = pub.mount(tmp_path / 'host')
    staged = Path(mount.sources[-1].path)
    for rel, src in pub.overrides.items():
        assert (staged / rel).read_bytes() == Path(src).read_bytes()
    # the judge keeps the frozen package (no overrides on any judge material)
    ju = rows['judge']
    up_path, _, _, up_file = cs.stage_input(ju)
    cap = tmp_path / 'cap'
    cap.mkdir()
    (cap / up_file).write_bytes(b'x')
    configs = {c['guest_path']: cs.resolve_template(c['template'], cs.stage_receipts(
        {'status': 'completed', 'capture_failures': {}})) for c in ju['data_plan']['configs']}
    jmats, jrec = ev.stage_materials(ju, tmp_path / 'ju', tmp_path / 'store', configs=configs, nested={},
                                     files_in={up_path: cap / up_file})
    assert not any(m.overrides for m in jmats) and 'overrides' not in jrec and 'public_overrides' not in jrec
    assert ev.sources['package'] == 'r25/D4/d43b/prepared/publication/package'


# --------------------------------------------------------------------------- D4.2 scales
def test_d42_execution_gets_only_the_scale_texts(tmp_path):
    """D4.2 (not changed for hiding): its execution /public gets exactly the development override files that carry
    the new metric scales, with the development bytes; the judge keeps the frozen package."""
    from caesrbench.agentpod.evaluate_common import sha256_file
    from caesrbench.agentpod.tasks import c2_stages as cs
    ev = d4.EVALUATIONS['D4.2']()
    assert isinstance(ev, d4.PublicOverrideEvaluation)
    assert set(d4.D42_EXECUTION_SCALE_TEXTS) == \
        {'TASK.md', 'TASK_DETAILS.md', 'contract.json', 'TAIL_METRIC.md', 'tail_metric.json'}
    # the v2 default also serves the demonstration texts/index files (videos only)
    expect = set(d4.D42_EXECUTION_SCALE_TEXTS) | set(d4.D42_DEMO_TEXTS)
    assert set(ev.public_overrides) == expect
    dev = next(m for m in d4.TASKS['D4.2']().materials if m.target == '/public')
    assert set(ev.public_overrides) < set(dev.overrides)
    for n, src in ev.public_overrides.items():
        assert Path(src) == Path(dev.overrides[n])
    rows = evaluate_c2.plan_rows(ev.load()['invocations'], ['common_0'])['common_0']
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    mats, rec = ev.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                   nested={'/stage/submission': (sub, ())})
    [pub] = [m for m in mats if m.target == '/public']
    assert set(rec['public_overrides']) == expect
    for n, r in rec['public_overrides'].items():
        assert r['override_sha256'] == sha256_file(d4_dev_a.OVERRIDES / 'D4.2' / n) != r['base_sha256']
        assert r['base_sha256'] == sha256_file(ev.path('package') / 'public' / n)
    staged = Path(pub.mount(tmp_path / 'host').sources[-1].path)
    assert sorted(p.relative_to(staged).as_posix() for p in staged.rglob('*') if p.is_file()) == \
        sorted(expect)
    files = cs.static_files(rows['judge'])          # the judge row is not rewritten
    assert all(not src.startswith('/') for src, _ in files.values())
