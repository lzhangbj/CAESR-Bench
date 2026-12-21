"""D4.4 / D4.5 development TaskSpecs. Model-free, no cluster; reads the C2 tree."""
import json
import os
import shutil
from pathlib import Path

import pytest

from caesrbench.agentpod.tasks import d4, d4_dev_b

LOOP = d4.LOOP
ACCEPTED = {'D4.4': LOOP / 'r25/D4/d44/launch-work2/prepared/run/accepted/artifact',
            'D4.5': LOOP / 'r24/D4/launch-work/prepared/run/accepted/artifact'}
TASK_IDS = ('D4.4', 'D4.5')
pytestmark = pytest.mark.skipif(not all(p.is_dir() for p in ACCEPTED.values()), reason='C2 tree not present')
REPLACED = ('get_time', '20/40/50-minute', 'controller submit tool', 'c2-public-test', 'inspect_image',
            'timeout_seconds', 'inspect_task', 'Background processes are terminated', '100 活跃分钟',
            '最多 30 分钟', '禁网', 'Eight CPU cores')


@pytest.fixture(scope='module', params=TASK_IDS)
def spec(request):
    return d4.TASKS[request.param]()


# budget.json "metric" also states the metric scale (tasks/c2_scales.py; D4.3 tau_m and its
# interpretation sentence, D4.4 tau and its mapping sentence); nothing else of "metric" changes.
SCALE_BUDGET_KEYS = {'D4.3': ('tau_m', 'interpretation'), 'D4.4': ('tau', 'mapping')}


def test_registered_and_check(spec):
    assert d4.TASKS[spec.task_id] in (d4.d44, d4.d45)
    res = spec.check()
    assert res['ok'], res['problems']
    assert set(res['overrides']['/public']) == set(d4_dev_b.OVERRIDE_FILES[spec.task_id])


def test_env_has_no_runtime_vars(spec):
    for k in ('LD_LIBRARY_PATH', 'PYTHONPATH', 'PYTHONHOME'):
        assert k not in spec.env
    assert spec.env['PATH'].split(':')[:3] == ['/work/venv/bin', '/public', d4_dev_b.RUNTIME_BIN]
    r = spec.dev_resources
    assert (r.cpu, r.memory, r.workspace, r.gpu) == ('16', '32768Mi', '65536Mi', 1)
    assert spec.dev_seconds == 3600


def test_launchers(spec, tmp_path):
    from caesrbench.agentpod import evaluate_c2
    mats = spec.prepare_materials(tmp_path)
    assert [m.target for m in mats] == [d4_dev_b.RUNTIME_BIN] + (['/opt/driver'] if d4_dev_b.DRIVER_ALIAS.get(
        spec.task_id) else [])
    bindir = tmp_path / 'runtime-bin'
    assert sorted(os.listdir(bindir)) == ['ordinary-exec', 'python', 'python3', 'wb-entry-check.py']   # c2-s16 hook
    rootfs = spec.evaluation.path('runtime') / 'rootfs'
    assert (bindir / 'ordinary-exec').read_text() == evaluate_c2.launcher_script(spec.task_id, rootfs, 16)
    for n in ('python', 'python3'):
        assert (bindir / n).read_bytes() == b'#!/bin/sh\nexec /opt/caesrbench/runtime/bin/ordinary-exec ' \
                                            b'/opt/python/bin/python "$@"\n'
        assert os.access(bindir / n, os.X_OK)
    text = (bindir / 'ordinary-exec').read_text()
    assert 'export PATH=/public:/opt/caesrbench/runtime/bin:/usr/bin:' in text
    if spec.task_id == 'D4.4':
        assert 'LD_LIBRARY_PATH=/opt/driver:/opt/cuda/lib64:/opt/lib:' in text and 'OMP_NUM_THREADS=1 ' in text
    else:
        assert 'PYTHONPATH=/public:/public/sdk:/opt/vendor' in text and 'OMP_NUM_THREADS=16 ' in text
    assert 'gvisor_exec' not in text


def test_runtime_mounts_without_trusted(spec):
    targets = [m.target for m in spec.materials]
    assert '/trusted' not in targets and '/public' in targets
    if spec.task_id == 'D4.4':
        assert targets[:4] == ['/opt/python', '/opt/lib', '/opt/cuda', '/opt/packages']


def test_overrides_and_instruction(spec):
    pub = next(m for m in spec.materials if m.target == '/public')
    for rel, src in pub.overrides.items():
        assert Path(src).is_file()
        text = Path(src).read_text()
        if rel.endswith('.md'):
            hits = [s for s in REPLACED if s in text]
            assert not hits, (rel, hits)
    assert spec.instruction_paths == [d4_dev_b.OVERRIDES_ROOT / spec.task_id / 'TASK.md']
    text = spec.instruction_paths[0].read_text()
    assert 'caesrbench-time' in text and 'caesrbench-submit' in text
    assert 'one reminder line appears about 10 minutes before it' in text


def test_budget_override_only_policy(spec):
    pub = next(m for m in spec.materials if m.target == '/public')
    base = json.loads((pub.sources[0].path / 'budget.json').read_bytes())
    new = json.loads(Path(pub.overrides['budget.json']).read_bytes())
    # stages.development.seconds 6000 -> "given by the instruction" (no program reads it)
    if base.get('stages') != new.get('stages'):
        assert new['stages'] == {**base['stages'], 'development': {**base['stages']['development'],
                                                                     'seconds': 'given by the instruction'}}
    hidden = {'reference'} if spec.task_id == 'D4.4' else set()      # D4.4 hides its reference
    scale = SCALE_BUDGET_KEYS.get(spec.task_id, ())                     # D4 metric scales
    if scale:
        assert {k for k in base['metric'] if base['metric'][k] != new['metric'].get(k)} == set(scale)
    assert {k for k in base if base[k] != new[k]} - {'stages'} - ({'metric'} if scale else set()) == \
        {'agent_time_policy', 'reminder_interval_seconds', *hidden}
    assert new['agent_time_policy'] == 'single-10m-notice-v1' and new['reminder_interval_seconds'] is None
    assert all(new[k] == '<withheld>' for k in hidden)


def test_validate_old_artifact_and_symlink(spec, tmp_path):
    good = tmp_path / 'good'
    shutil.copytree(ACCEPTED[spec.task_id], good, symlinks=True)
    ok, reason = spec.validate(good)
    assert ok, reason
    bad = tmp_path / 'bad'
    shutil.copytree(ACCEPTED[spec.task_id], bad, symlinks=True)
    os.symlink('main.py', bad / 'link.py')
    ok, reason = spec.validate(bad)
    assert not ok


# --------------------------------------------------------------------------- D4.4: hidden reference
# The reference solution's description is "<withheld>". The true values are never written here: the search
# patterns are derived at test time from the ORIGINAL public files of the C2 tree.
D44_WITHHELD = {
    'numerical.json': ('status', 'particle_count', 'radius_m', 'dt_s', 'reference_method',
                       'pressure_tolerance_percent', 'pressure_max_iterations', 'pressure_relaxation',
                       'pressure_warm_start', 'divergence_tolerance_percent', 'initialization', 'controls',
                       'viscosity', 'qualification', 'computational_height_m'),
    'scene.json': ('reference_dt_s',),
    'budget.json': ('reference',)}
D44_TARGET = "The target is the liquid's response in the demonstrations."
D44_STALE = ('GPU reference precision', 'Reference samples each carry', 'Reference computation covers',
             'disclosed fixed numerical process', 'disclosed numerical conventions', 'numerical convention,',
             'fixed numerical target')


def _d44_base(name):
    return json.loads((d4.LOOP / d4.PUBLIC['D4.4'] / name).read_bytes())


def _d44_new(name):
    return json.loads((d4_dev_b.OVERRIDES_ROOT / 'D4.4' / name).read_bytes())


def test_d44_withheld_json_fields():
    for name, keys in D44_WITHHELD.items():
        base, new = _d44_base(name), _d44_new(name)
        assert list(base) == list(new), name
        for k in keys:
            assert new[k] == '<withheld>' and base[k] != '<withheld>', (name, k)
    base, new = _d44_base('numerical.json'), _d44_new('numerical.json')
    assert {k for k in base if base[k] != new[k]} == set(D44_WITHHELD['numerical.json'])
    assert {k: new[k] for k in ('output_hz', 'duration_s', 'half_width_m', 'physical_upper_bound')} == \
           {k: base[k] for k in ('output_hz', 'duration_s', 'half_width_m', 'physical_upper_bound')}
    base, new = _d44_base('scene.json'), _d44_new('scene.json')
    assert {k for k in base if base[k] != new[k]} == {'reference_dt_s', 'reference', 'boundary'}
    assert new['reference'] == D44_TARGET
    assert new['boundary'] == base['boundary'].replace('sampled ', '') != base['boundary']
    base, new = _d44_base('contract.json'), _d44_new('contract.json')
    # 'tools' and 'common_operations' carry the new-harness wording (pinned by
    # test_agentpod_tasks_c2_stale.py); this change touches only 'responsibilities'.
    # 'metric' and 'tail_metric' carry the D4 metric scales (pinned by test_agentpod_tasks_c2_scales_d4.py).
    assert {k for k in base if base[k] != new[k]} - {'tools', 'common_operations', 'metric', 'tail_metric'} == \
        {'responsibilities'}
    assert new['responsibilities']['agent'] == base['responsibilities']['agent']
    assert new['responsibilities']['provided'] == base['responsibilities']['provided'].replace(
        'numerical convention, ', '') != base['responsibilities']['provided']


def _d44_true_value_patterns():
    import re
    num, scene, budget = _d44_base('numerical.json'), _d44_base('scene.json'), _d44_base('budget.json')
    pats = []
    for src, keys in ((num, D44_WITHHELD['numerical.json']), (scene, ('reference_dt_s', 'reference')),
                      (budget, ('reference',))):
        for k in keys:      # key context: "key": <true value>
            pats.append((f'{k}=true', re.compile(r'"%s"\s*:\s*%s' % (re.escape(k), re.escape(json.dumps(src[k]))))))
    for i, s in enumerate((num['reference_method'], num['initialization'], num['qualification'], num['status'],
                           scene['reference'], budget['reference'])):
        pats.append((f'text{i}', re.compile(re.escape(s))))
    runtime_words = set(re.findall(r'[A-Za-z]+', d4_dev_b.RUNTIME_NOTE['D4.4']))
    for w in set(re.findall(r'\b[A-Za-z]{5,}\b', num['reference_method'])) - runtime_words:
        pats.append(('method-word', re.compile(r'\b%s\b' % re.escape(w), re.I)))
    r = float(num['radius_m'])
    for t in {repr(r), f'{r * 1000:g}mm', f'{2 * r:g}m', f'{2 * r:g}'}:
        pats.append(('radius', re.compile(r'(?<![\d.])%s(?![\d])' % re.escape(t))))
    pats.append(('count', re.compile(r'(?<![\d.])%d(?![\d])' % int(num['particle_count']))))
    pats.append(('viscosity', re.compile(r'(?<![\d.])%s(?![\d])' % re.escape(repr(float(num['viscosity']))))))
    return pats


def test_d44_no_true_hidden_value_delivered():
    pats = _d44_true_value_patterns()
    texts = {rel: (d4_dev_b.OVERRIDES_ROOT / 'D4.4' / rel).read_text() for rel in d4_dev_b.OVERRIDE_FILES['D4.4']}
    texts['<runtime_note>'] = d4_dev_b.RUNTIME_NOTE['D4.4']
    hits = [(rel, pid) for rel, text in texts.items() for pid, p in pats if p.search(text)]
    assert not hits, hits
    stale = [(rel, s) for rel, text in texts.items() for s in D44_STALE if s in text]
    assert not stale, stale
    # the same search finds the values in the original public tree (the search is not vacuous)
    base = d4.LOOP / d4.PUBLIC['D4.4']
    found = {pid for rel in d4_dev_b.OVERRIDE_FILES['D4.4'] for pid, p in pats if p.search((base / rel).read_text())}
    assert {f'{k}=true' for k in D44_WITHHELD['numerical.json']} <= found and 'method-word' in found
    assert {'radius', 'count', 'viscosity', 'reference_dt_s=true', 'reference=true'} <= found
    for rel in ('TASK.md', 'TASK_DETAILS.md'):
        text = texts[rel]
        assert D44_TARGET in text and 'The following quantities are intentionally withheld:' in text
        assert text.count('"<withheld>"') == 1


def test_d44_execution_pod_gets_same_public_overrides(tmp_path):
    from caesrbench.agentpod import evaluate_c2 as ec
    from caesrbench.agentpod.evaluate_common import sha256_file
    from caesrbench.agentpod.tasks import c2_stages as cs
    ev = d4.d44_evaluation()
    assert isinstance(ev, d4.PublicOverrideEvaluation)
    loaded = ev.load()
    case = 'core_left_01'
    rows = ec.plan_rows(loaded['invocations'], [case])[case]
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    acc = cs.accepted_paths(rows['execution'])
    mats, rec = ev.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                   nested={acc[0]: (sub, acc[1:])})
    (pub,) = [m for m in mats if m.target == '/public']
    dev = next(m for m in d4.TASKS['D4.4']().materials if m.target == '/public')
    assert pub.overrides == dev.overrides and set(pub.overrides) == set(d4_dev_b.OVERRIDE_FILES['D4.4'])
    package_public = ev.path('package') / 'public'
    for rel, r in rec['public_overrides'].items():
        assert r['override_sha256'] == sha256_file(d4_dev_b.OVERRIDES_ROOT / 'D4.4' / rel)
        assert r['base_sha256'] == sha256_file(package_public / rel) == sha256_file(dev.sources[0].path / rel)
    mount = pub.mount(tmp_path / 'host')
    assert len(mount.sources) == 2
    for rel in pub.overrides:
        assert (mount.sources[1].path / rel).read_bytes() == (d4_dev_b.OVERRIDES_ROOT / 'D4.4' / rel).read_bytes()
    # the frozen static store is untouched (hard links of the package files)
    for rel in pub.overrides:
        assert sha256_file(tmp_path / 'ex/static/public' / rel) == sha256_file(package_public / rel)
    # judge: frozen package, no override
    ju = rows['judge']
    up_path, _, _, up_file = cs.stage_input(ju)
    configs = {c['guest_path']: cs.resolve_template(c['template'], cs.stage_receipts(
        {'status': 'completed', 'capture_failures': {}})) for c in ju['data_plan']['configs']}
    cap = tmp_path / 'cap'
    cap.mkdir()
    if up_file:
        (cap / up_file).write_bytes(b'x')
    jm, jrec = ev.stage_materials(ju, tmp_path / 'ju', tmp_path / 'store', configs=configs,
                                  nested={} if up_file else {up_path: cap},
                                  files_in={up_path: cap / up_file} if up_file else None)
    assert not any(m.overrides for m in jm) and 'public_overrides' not in jrec
