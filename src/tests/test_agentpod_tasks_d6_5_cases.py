"""Model-free tests of the D6.5 v2 case set: the v1/v2 switch, the v2 store's manifest pin,
the v2 runner's hash pin (host and solver guest), the structure of the public v2 case files (designer parameters
only: no force fields, no shape arrays, no anchors) and the delivery of the v2 overrides to development, both
evaluation Pods and (C1-C6 references) the judge. No cluster; nothing is solved here."""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from unittest import mock

import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d6_5
from caesrbench.agentpod.tasks import d6_5_guest as g

_have = (d6_5.LOOP / d6_5.SOURCES['static_input']).is_file() and d6_5.RUNTIME.is_dir() and d6_5.CASES_V2.is_dir()
needs_tree = pytest.mark.skipif(not _have, reason='C2 loop tree, D6.5 runtime or the v2 store not present')
CASES = [*(f'D{i}' for i in range(1, 7)), *(f'N{i}' for i in range(1, 7)), *(f'C{i}' for i in range(1, 7))]
# leaf keys a v2 case file may carry anywhere (designer parameters, clocks, mesh, cameras, metadata)
FORBIDDEN_KEYS = {'force_N', 'position_m', 'anchor_m', 'weights', 'reaction', 'rest_shape', 'x_m'}
CONTROL_KEYS = {'displacement_program': {'mode', 'fraction'}, 'reaction_release': {'mode', 'remaining'},
                'spring_program': {'mode', 'anchor_fraction', 'stiffness_scale'}, 'free': {'mode'}}
PROGRAM_KEYS = {'displacement': {'kind', 'node_ids', 'steps', 'path_mode', 'map', 'warp', 'shear_direction',
                                 'shear_strength'},
                'reaction_release': {'kind', 'steps'},
                'spring_probe': {'kind', 'steps', 'map', 'bump_height'}}


def test_case_set_switch(monkeypatch):
    monkeypatch.delenv(d6_5.CASE_SET_ENV, raising=False)
    assert d6_5.case_set() == 'v3'
    monkeypatch.setenv(d6_5.CASE_SET_ENV, 'v2')
    assert d6_5.case_set() == 'v2'
    monkeypatch.setenv(d6_5.CASE_SET_ENV, 'v1')
    assert d6_5.case_set() == 'v1'
    assert d6_5.case_set('v2') == 'v2'
    with pytest.raises(ValueError):
        d6_5.case_set('v4')


def test_runner_pins_agree():
    assert cs.sha256_file(d6_5.RUNNER_V2) == d6_5.RUNNER_V2_SHA256 == g.RUNNER_V2_SHA256
    assert g.G.RUNNER == d6_5.RUNNER_V1_SHA256 != d6_5.RUNNER_V2_SHA256
    d6_5.check_runner_v2()


def test_runner_check_refuses_other_bytes(tmp_path):
    p = tmp_path / 'runner.py'
    p.write_bytes(d6_5.RUNNER_V2.read_bytes() + b'\n')
    with pytest.raises(ValueError):
        d6_5.check_runner_v2(p)


@needs_tree
def test_manifest_pin_and_tamper(tmp_path):
    info = d6_5.verify_cases_v2()
    assert info['manifest_sha256'] == d6_5.CASES_V2_MANIFEST_SHA256
    copy = tmp_path / 'v2'
    shutil.copytree(d6_5.CASES_V2, copy)
    d6_5.verify_cases_v2(copy)
    p = copy / 'public/cases/N1/inputs.json'
    p.write_bytes(p.read_bytes() + b' ')
    with pytest.raises(ValueError):
        d6_5.verify_cases_v2(copy)
    (copy / 'extra.txt').write_text('x')
    with pytest.raises(ValueError):
        d6_5.verify_cases_v2(copy, expected='0' * 64)


def _walk(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, path + (k,))
    elif isinstance(value, list) and value and not isinstance(value[0], (dict, list)):
        yield path, value
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _walk(v, path + (i,))
    else:
        yield path, value


@needs_tree
def test_public_v2_case_files_carry_designer_parameters_only():
    root = d6_5.CASES_V2 / 'public/cases'
    assert sorted(p.name for p in root.iterdir()) == sorted(CASES)
    for case in CASES:
        d = json.loads((root / case / 'inputs.json').read_bytes())
        assert d['control_schema'] == d6_5.V2_CONTROL_SCHEMA
        for path, _ in _walk(d):
            assert not (set(map(str, path)) & FORBIDDEN_KEYS), (case, path)
        for i, row in enumerate(d['controls']):
            assert row['frame'] == i and set(row) == {'frame', 'stage', 'control'}
            mode = row['control']['mode']
            assert set(row['control']) == CONTROL_KEYS[mode], (case, i)
        for name, prog in d['control_programs'].items():
            assert set(prog) <= PROGRAM_KEYS[prog['kind']], (case, name)
            if 'map' in prog:
                m = prog['map']
                assert len(m) == 3 and m[2] == [0.0, 0.0, 1.0] and m[0][2] == m[1][2] == 0.0
            if 'node_ids' in prog:
                assert all(isinstance(n, int) for n in prog['node_ids'])
        # long numeric arrays exist only for the fixed mesh, the spring matrix, frame clocks and node ids
        for path, value in _walk(d):
            if isinstance(value, list) and len(value) >= 50:
                assert path[0] in ('mesh', 'spring_stiffness_N_per_m', 'rgb_frame_to_state_frame',
                                   'evaluation_frames', 'prediction_frames') or path[-1] == 'node_ids', (case, path)
        # the fixed mesh is the flat initial mesh (designer), identical to v1
        v1 = json.loads((d6_5.LOOP / 'r4/D6/D6.5/inputs/package/harbor_public/D6.5/cases' / case / 'inputs.json').read_bytes())
        assert d['mesh'] == v1['mesh'] and d['evaluation_frames'] == v1['evaluation_frames']
        assert d['phase_by_frame'] == v1['phase_by_frame'] and len(d['controls']) == len(v1['controls'])
        assert [r['stage'] for r in d['controls']] == [r['stage'] for r in v1['controls']]


@needs_tree
def test_development_public_overrides(monkeypatch):
    monkeypatch.setenv(d6_5.CASE_SET_ENV, 'v2')
    pub = next(m for m in d6_5.d65().materials if m.target == '/public')
    assert pub.overrides[d6_5.RUNNER_REL] == d6_5.RUNNER_V2
    assert {f'cases/{c}/inputs.json' for c in CASES} <= set(pub.overrides)
    assert pub.overrides[d6_5.SOLVER_REL] == d6_5.SOLVER_OVERRIDE
    assert pub.overrides[d6_5.V2_MANIFEST_REL] == d6_5.OVERRIDES / 'cases-v2/inputs.json'   # frozen v2 manifest
    # v2 delivers exactly what it delivered before v3 existed (manifest and metric_config frozen copies)
    assert cs.sha256_file(pub.overrides[d6_5.V2_MANIFEST_REL]) == 'c4533821dd9397d1681f40008d453cfe0db7b429d945decd04a82e3884a4d8f2'
    assert json.loads(pub.overrides['metric_config.json'].read_bytes())['scale_mm'] == 13.553230725753995
    monkeypatch.setenv(d6_5.CASE_SET_ENV, 'v1')
    pub1 = next(m for m in d6_5.d65().materials if m.target == '/public')
    assert d6_5.RUNNER_REL not in pub1.overrides
    assert not any(k.startswith('cases/') for k in pub1.overrides)
    assert d6_5.V2_MANIFEST_REL not in pub1.overrides


def _execute(ev, case, tmp_path):
    from caesrbench.agentpod import evaluate_common as ecm
    from caesrbench.agentpod import nodes
    loaded = ev.load()
    row = ec.plan_rows(loaded['invocations'], [case])[case]['execution']
    sub = tmp_path / 'sub'
    sub.mkdir(exist_ok=True)
    (sub / 'material.py').write_text('')
    started = []

    class Env:
        def __init__(self, name):
            self.pod_name, self.pod_uid, self.pvc_uids, self.pod_spec = name, 'uid-' + name, {}, {}

        async def exec(self, cmd, timeout_sec=None):
            raise RuntimeError('stop here')

    async def start(**kw):
        started.append(kw)
        return Env(kw['name'])

    async def stop(e, kube, rid):
        return {'all_gone': True, 'confirmed_gone_by_uid': {f'pod/{e.pod_name}={e.pod_uid}': True}}
    ips = iter(['192.0.2.5', '192.0.2.6', '192.0.2.5'])

    async def ip(kube, env):
        return next(ips), 'node'
    ctx = {'profile': loaded['static_input']['profile'], 'store': tmp_path / 'store', 'submission': sub,
           'order_id': 't', 'kube': mock.Mock()}
    with mock.patch.object(ecm, 'start_offline_pod', start), mock.patch.object(d6_5, 'stop_pod', stop), \
            mock.patch.object(ecm, 'pod_ip', ip), mock.patch.object(nodes, 'exclusion_details', return_value={}):
        out = asyncio.run(ev.execute(case, row, ctx, tmp_path / f'x-{ev.case_set}'))
    return out, started


@needs_tree
def test_v2_overrides_reach_both_evaluation_pods(tmp_path):
    ev = d6_5.d65_evaluation(cases='v2')
    assert ev.case_set == 'v2'
    out, started = _execute(ev, 'C3', tmp_path)
    assert len(started) == 2
    for kw in started:
        m = next(m for m in kw['mounts'] if m.target == '/public')
        last = Path(m.sources[-1].path)
        assert cs.sha256_file(last / d6_5.RUNNER_REL) == d6_5.RUNNER_V2_SHA256
        assert cs.sha256_file(last / 'cases/C3/inputs.json') == cs.sha256_file(
            d6_5.CASES_V2 / 'public/cases/C3/inputs.json')
        assert json.loads((last / 'cases/C3/inputs.json').read_bytes())['control_schema'] == d6_5.V2_CONTROL_SCHEMA
    assert out['solver_materials']['v2_overrides'] == out['material_materials']['v2_overrides']


@needs_tree
def test_v1_evaluation_has_no_v2_overrides(tmp_path):
    ev = d6_5.d65_evaluation(cases='v1')
    assert ev.case_set == 'v1'
    out, started = _execute(ev, 'C3', tmp_path)
    for kw in started:
        m = next(m for m in kw['mounts'] if m.target == '/public')
        last = Path(m.sources[-1].path)
        assert sorted(p.relative_to(last).as_posix() for p in last.rglob('*') if p.is_file()) == [d6_5.SOLVER_REL]
    assert 'v2_overrides' not in out['solver_materials']


@needs_tree
def test_judge_overrides_only_for_new_references():
    for c in ('C1', 'C2', 'C3', 'C4', 'C5', 'C6'):
        o = d6_5.v2_judge_overrides(c)
        assert list(o) == [d6_5.V2_PRIVATE_PREFIX + f'{c}.npz'] and next(iter(o.values())).is_file()
    for c in ('N1', 'N6', 'D1'):
        assert d6_5.v2_judge_overrides(c) == {}


@needs_tree
def test_compare_dropped_for_v2(tmp_path):
    assert d6_5.d65_evaluation(cases='v2').compare('N1', tmp_path / 'r.json', {}) == d6_5.COMPARISON_DROPPED


def test_guest_accepts_only_named_runner(tmp_path):
    """The solver guest's identity check: the runner file must equal the runner the host config names, and the
    named runner must be the frozen one or the pinned v2 one."""
    class R:
        __file__ = str(tmp_path / 'runner.py')
    (tmp_path / 'runner.py').write_bytes(d6_5.RUNNER_V2.read_bytes())

    class A:
        __file__ = str(Path(g.G.__file__).parent.parent / 'tasks/d6_5_permanent/adapter.py')
    for cfg_extra, ok in (({'runner_sha256': d6_5.RUNNER_V2_SHA256}, True), ({}, False),
                          ({'runner_sha256': '0' * 64}, False)):
        cfg = {'seconds': 1, 'peer_ip': '127.0.0.1', 'port': 0, 'inputs': 'x', 'out': str(tmp_path / 'o'), **cfg_extra}
        with mock.patch.object(g, '_sha', side_effect=lambda p: (cs.sha256_file(p) if str(p).endswith('runner.py')
                                                                  else g.G.ADAPTER)), \
                mock.patch.object(g, 'helper_identity', return_value={}), \
                mock.patch.object(g, 'make_listener', side_effect=RuntimeError('listener reached')):
            code, rec = g.run_solver(cfg, runner=R, adapter=A)
        assert rec['status'] == 'setup_error'
        assert ('listener reached' in rec['error']) == ok, (cfg_extra, rec['error'])


# --------------------------------------------------------------------------- case set v3 (rounded load-2 maps)
ROUNDED = ('D4', 'N2', 'C2', 'C4', 'C6')
_have3 = _have and d6_5.CASES_V3.is_dir()
needs_v3 = pytest.mark.skipif(not _have3, reason='the v3 store is not present')


@needs_v3
def test_v3_store_pin_and_difference_to_v2():
    assert d6_5.verify_cases('v3')['manifest_sha256'] == d6_5.CASES_V3_MANIFEST_SHA256
    assert d6_5.verify_cases('v2')['manifest_sha256'] == d6_5.CASES_V2_MANIFEST_SHA256
    for case in CASES:
        a = (d6_5.CASES_V2 / 'public/cases' / case / 'inputs.json').read_bytes()
        b = (d6_5.CASES_V3 / 'public/cases' / case / 'inputs.json').read_bytes()
        if case not in ROUNDED:
            assert a == b, case
            continue
        da, db = json.loads(a), json.loads(b)
        ma, mb = da['control_programs']['load 2'].pop('map'), db['control_programs']['load 2'].pop('map')
        assert da == db, case
        assert mb == [[round(x, 2) for x in row] for row in ma] and mb != ma, case       # 2 decimals


@needs_v3
def test_v3_programs_have_at_most_three_decimals():
    for case in CASES:
        d = json.loads((d6_5.CASES_V3 / 'public/cases' / case / 'inputs.json').read_bytes())
        for path, value in _walk(d['control_programs']):
            if 'node_ids' in map(str, path):
                continue
            for v in (value if isinstance(value, list) else [value]):
                if isinstance(v, float):
                    assert abs(v * 1000 - round(v * 1000)) < 1e-9, (case, path, v)


@needs_v3
def test_v3_overrides_and_judge_references(monkeypatch):
    monkeypatch.delenv(d6_5.CASE_SET_ENV, raising=False)
    pub = next(m for m in d6_5.d65().materials if m.target == '/public')
    assert pub.overrides['cases/D4/inputs.json'] == d6_5.CASES_V3 / 'public/cases/D4/inputs.json'
    assert pub.overrides[d6_5.V2_MANIFEST_REL] == d6_5.OVERRIDES / 'inputs.json'
    assert pub.overrides[d6_5.RUNNER_REL] == d6_5.RUNNER_V2
    for c in ('N2', 'C1', 'C2', 'C3', 'C4', 'C5', 'C6'):
        o = d6_5.v2_judge_overrides(c, d6_5.CASES_V3)
        assert list(o) == [d6_5.V2_PRIVATE_PREFIX + f'{c}.npz'] and next(iter(o.values())).is_file()
    assert d6_5.v2_judge_overrides('N1', d6_5.CASES_V3) == {}
    ev = d6_5.d65_evaluation()
    assert ev.case_set == 'v3' and ev.compare('N1', Path('x'), {}) == d6_5.COMPARISON_DROPPED


@needs_v3
def test_v3_reaches_both_evaluation_pods(tmp_path):
    out, started = _execute(d6_5.d65_evaluation(cases='v3'), 'C4', tmp_path)
    for kw in started:
        m = next(m for m in kw['mounts'] if m.target == '/public')
        last = Path(m.sources[-1].path)
        assert cs.sha256_file(last / 'cases/C4/inputs.json') == cs.sha256_file(
            d6_5.CASES_V3 / 'public/cases/C4/inputs.json')
        assert cs.sha256_file(last / d6_5.RUNNER_REL) == d6_5.RUNNER_V2_SHA256
