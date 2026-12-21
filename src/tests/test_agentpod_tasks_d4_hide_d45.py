"""D4.5 withheld dissipation (variant A).

Model-free, no cluster; reads the C2 tree. The true values are read from the frozen base file at
test time and never written anywhere (no literal value in this file)."""
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d4, d4_dev_b

PUBLIC = d4.LOOP / d4.PUBLIC['D4.5']
OVR = d4_dev_b.OVERRIDES_ROOT / 'D4.5'
pytestmark = pytest.mark.skipif(not PUBLIC.is_dir(), reason='C2 tree not present')
CASE = 'core_regular_01'
TEXTS = ('TASK.md', 'TASK_DETAILS.md', 'TASK_CONTRACT.md')


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture(scope='module')
def ev():
    return d4.EVALUATIONS['D4.5']()


@pytest.fixture(scope='module')
def rows(ev):
    return ec.plan_rows(ev.load()['invocations'], [CASE])[CASE]


def _true_values():
    return json.loads((PUBLIC / 'assembly.json').read_bytes())['joint_damping']


def _key_context_hits(text: str, values) -> int:
    """Hits of the true damping list after its key, and of each distinct true value after a damping-like key."""
    num = lambda v: r'(?<![\d.])(?:' + '|'.join(re.escape(t) for t in {repr(float(v)), '%g' % v}) + r')(?![\d])'
    lst = r'"?joint_damping"?\s*[:=]\s*\[\s*' + r'\s*,\s*'.join(num(v) for v in values) + r'\s*\]'
    n = len(re.findall(lst, text))
    for v in sorted(set(values)):
        n += len(re.findall(r'(?i)damp\w*"?\s*[:=]\s*\[?\s*' + num(v), text))
    return n


def test_assembly_override_only_withholds_damping():
    base = json.loads((PUBLIC / 'assembly.json').read_bytes())
    new = json.loads((OVR / 'assembly.json').read_bytes())
    assert list(base) == list(new)
    assert new['joint_damping'] == '<withheld>'
    assert {k: v for k, v in base.items() if k != 'joint_damping'} == {k: v for k, v in new.items()
                                                                       if k != 'joint_damping'}
    assert new['mass_properties'] == 'unknown' and new['contacts'] is False


def test_dev_and_execution_get_the_same_override_bytes(ev, rows, tmp_path):
    spec = d4.TASKS['D4.5']()
    dev = next(m for m in spec.materials if m.target == '/public')
    assert 'assembly.json' in dev.overrides and set(dev.overrides) == set(d4_dev_b.OVERRIDE_FILES['D4.5'])
    assert isinstance(ev, d4.PublicOverrideEvaluation)
    assert {k: _sha(v) for k, v in ev.public_overrides.items()} == {k: _sha(v) for k, v in dev.overrides.items()}
    ex = rows['execution']
    acc = cs.accepted_paths(ex)
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'main.py').write_text('')
    mats, rec = ev.stage_materials(ex, tmp_path / 'ex', tmp_path / 'store', configs={},
                                   nested={acc[0]: (sub, acc[1:])})
    pub = [m for m in mats if m.target == '/public']
    assert len(pub) == 1
    assert {k: _sha(v) for k, v in pub[0].overrides.items()} == {k: _sha(v) for k, v in dev.overrides.items()}
    r = rec['public_overrides']['assembly.json']
    assert r['base_sha256'] == _sha(ev.path('package') / 'public/assembly.json') != r['override_sha256']
    assert r['override_sha256'] == _sha(OVR / 'assembly.json')
    # the materialised mount carries the override bytes after the frozen base
    mount = pub[0].mount(tmp_path / 'host')
    staged = mount.sources[-1].path / 'assembly.json'
    assert staged.read_bytes() == (OVR / 'assembly.json').read_bytes()


def test_judge_keeps_frozen_package(ev, rows, tmp_path):
    ju = rows['judge']
    up_path, _, _, _ = cs.stage_input(ju)
    configs = {c['guest_path']: cs.resolve_template(c['template'], cs.stage_receipts(
        {'status': 'completed', 'capture_failures': {}})) for c in ju['data_plan']['configs']}
    cap = tmp_path / 'cap'
    cap.mkdir()
    mats, rec = ev.stage_materials(ju, tmp_path / 'ju', tmp_path / 'store', configs=configs, nested={up_path: cap})
    assert all(not m.overrides for m in mats) and 'public_overrides' not in rec
    for gp, (src, sha) in cs.static_files(ju).items():
        assert _sha(ev.path('package') / src) == sha


def test_no_true_value_in_delivered_files():
    values = _true_values()
    assert isinstance(values, list) and values                       # positive control: the base has them
    assert _key_context_hits((PUBLIC / 'assembly.json').read_text(), values) > 0
    for n in d4_dev_b.OVERRIDE_FILES['D4.5']:
        assert _key_context_hits((OVR / n).read_text(encoding='utf-8'), values) == 0, n
    for p in OVR.rglob('*'):
        if p.is_file():
            assert _key_context_hits(p.read_text(encoding='utf-8'), values) == 0, p


def test_texts_withhold_form_and_keep_the_rest():
    for n in TEXTS:
        t = (OVR / n).read_text(encoding='utf-8')
        assert 'its form and coefficients are not given' in t, n
        assert '"<withheld>"' in t and 'joint_damping' in t, n
        assert '黏性阻尼' not in t and '干摩擦' not in t and 'viscous' not in t.lower(), n
        assert 'dry friction' not in t.lower(), n
    for n in ('TASK_DETAILS.md', 'TASK_CONTRACT.md'):
        t = (OVR / n).read_text(encoding='utf-8')
        for keep in ('关节、安装关系、重力及力矩作用方式已知', '无接触切换、弹性变形、未知控制器或关节限位',
                     '理想电机只施加力矩', '各刚体质量、质心及惯性张量'):
            assert keep in t, (n, keep)
    t = (OVR / 'TASK.md').read_text(encoding='utf-8')
    assert 'no contact switching, no elastic deformation, no unknown controller, no joint limits' in t


def test_public_kinematics_tools_work_with_withheld_assembly():
    """sdk.trajectory (used by output_contract's initial-pose check) never reads the damping."""
    spec = importlib.util.spec_from_file_location('d45_public_sdk', PUBLIC / 'sdk.py')
    sdk = importlib.util.module_from_spec(spec)
    dont = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(sdk)
    finally:
        sys.dont_write_bytecode = dont
    import numpy as np
    case = json.loads((PUBLIC / 'demos/demo_04_gimbal/input.json').read_bytes())
    q = np.array([sdk.initial_coordinates(case)])
    a = sdk.trajectory(q, json.loads((PUBLIC / 'assembly.json').read_bytes()))
    b = sdk.trajectory(q, json.loads((OVR / 'assembly.json').read_bytes()))
    assert all(np.array_equal(a[k], b[k]) for k in ('xpos', 'xquat'))
    for name in ('sdk.py', 'output_contract.py', 'c2_tools.py', 'evaluation_support.py', 'c2_metric.py',
                 'observable_metric.py', 'tail_metrics.py'):
        assert 'damp' not in (PUBLIC / name).read_text().lower(), name
