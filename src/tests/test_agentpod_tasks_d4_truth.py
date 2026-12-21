"""D4.2 reference frame switch (CAESRBENCH_D42_TRUTH=v1|v2). Model-free, no cluster.
The private v2 store is read only when present on this machine (skipped with the reason otherwise)."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from caesrbench import site_config

import numpy as np
import pytest

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.tasks import c2_stages as cs
from caesrbench.agentpod.tasks import d4

BASE = d4.LOOP / 'r25/D4/d42'
PACKAGE = BASE / 'prepared/publication/package'
TREE = pytest.mark.skipif(not PACKAGE.is_dir(), reason='C2 prepared D4.2 tree not present')
V2_PRESENT = (d4.D42_TRUTH_V2 / 'MANIFEST.json').is_file()
needs_v2 = pytest.mark.skipif(not V2_PRESENT, reason='private D4.2 reference store v2 not present on this machine')
CASES = ['common_0', 'common_1', 'common_2', 'mixed_0', 'mixed_1', 'mixed_2', 'shared_0', 'shared_1', 'shared_2',
         'yaw_0', 'yaw_1', 'yaw_2']


def _sha(p) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_truth_source_switch(monkeypatch):
    monkeypatch.delenv(d4.D42_TRUTH_ENV, raising=False)
    assert d4.d42_truth_source() == 'v2'
    monkeypatch.setenv(d4.D42_TRUTH_ENV, 'v1')
    assert d4.d42_truth_source() == 'v1'
    assert d4.d42_truth_source('v2') == 'v2'
    monkeypatch.setenv(d4.D42_TRUTH_ENV, 'v3')
    with pytest.raises(ValueError):
        d4.d42_truth_source()
    assert len(d4.D42_TRUTH_V2_MANIFEST_SHA256) == 64
    assert d4.D42_TRUTH_FRAME.startswith('c2-d42truth-v2: ') and 'not comparable' in d4.D42_TRUTH_FRAME


@TREE
def test_v1_is_the_old_evaluation_and_v2_only_adds_the_reference(monkeypatch):
    monkeypatch.delenv(d4.D42_TRUTH_ENV, raising=False)
    v1 = d4.d42_evaluation(truth='v1')
    assert type(v1) is d4.PublicOverrideEvaluation and 'truth_frame' not in v1.notes
    monkeypatch.setenv(d4.D42_TRUTH_ENV, 'v1')
    assert type(d4.EVALUATIONS['D4.2']()) is d4.PublicOverrideEvaluation
    monkeypatch.delenv(d4.D42_TRUTH_ENV)
    v2 = d4.EVALUATIONS['D4.2']()
    assert type(v2) is d4.D42TruthEvaluation and isinstance(v2, d4.PublicOverrideEvaluation)
    assert v2.notes == {**v1.notes, 'truth_frame': d4.D42_TRUTH_FRAME, 'public_demos': d4.D42_DEMOS_NOTE}
    assert v2.truth_root == d4.D42_TRUTH_V2 and v2.truth_manifest_sha256 == d4.D42_TRUTH_V2_MANIFEST_SHA256
    assert v2.public_overrides == {**v1.public_overrides,
                                   **{n: d4.d4_dev_a_overrides() / n for n in d4.D42_DEMO_TEXTS}}
    for f in d4.fields(v1):
        a, b = getattr(v1, f.name), getattr(v2, f.name)
        if f.name in ('notes', 'public_overrides'):
            continue
        if callable(a):          # closures made per call: same function, not the same object
            assert a.__qualname__ == b.__qualname__, f.name
        else:
            assert a == b, f.name


@needs_v2
def test_manifest_pin_and_store_verification(tmp_path):
    v2 = d4.load_d42_truth_v2()
    assert v2['manifest_sha256'] == d4.D42_TRUTH_V2_MANIFEST_SHA256
    assert sorted(v2['manifest']['cases']) == CASES and sorted(v2['files']) == sorted(CASES)
    assert v2['manifest']['source_files']['common_0/truth.npz']['sha256'].startswith('5cd1a879')
    copy = tmp_path / 'store'
    shutil.copytree(d4.D42_TRUTH_V2, copy)
    assert d4.load_d42_truth_v2(copy)['manifest_sha256'] == d4.D42_TRUTH_V2_MANIFEST_SHA256
    (copy / 'extra.txt').write_text('x')
    with pytest.raises(ValueError, match='differs from its manifest'):
        d4.load_d42_truth_v2(copy)
    (copy / 'extra.txt').unlink()
    p = copy / 'yaw_2/truth.npz'
    p.chmod(0o644)
    p.write_bytes(p.read_bytes() + b'\0')
    with pytest.raises(ValueError, match='yaw_2'):
        d4.load_d42_truth_v2(copy)
    m = copy / 'MANIFEST.json'
    m.write_bytes(m.read_bytes() + b' ')
    with pytest.raises(ValueError, match='pinned'):
        d4.load_d42_truth_v2(copy)


@needs_v2
@TREE
def test_v2_truth_is_v1_plus_center_exactly():
    center = np.asarray(json.loads((PACKAGE / 'public/structure.json').read_bytes())['center'], dtype=np.float64)
    binding = json.loads((PACKAGE / 'binding.json').read_bytes())
    frozen = {f['path']: f['sha256'] for f in binding['private_files']}
    man = d4.load_d42_truth_v2()['manifest']
    assert man['center_m'] == center.tolist()
    for c in CASES:
        src = PACKAGE / f'private/cases/{c}/truth.npz'
        assert _sha(src) == frozen[f'private/cases/{c}/truth.npz'] == man['source_files'][f'{c}/truth.npz']['sha256']
        with np.load(src, allow_pickle=False) as a, np.load(d4.D42_TRUTH_V2 / c / 'truth.npz', allow_pickle=False) as b:
            assert sorted(a.files) == sorted(b.files)
            assert np.array_equal(b['position_m'], a['position_m'] + center)
            assert b['position_m'].dtype == np.float64 and np.allclose(b['position_m'][0], center, atol=1e-12)
            for k in ('times', 'quaternion_xyzw', 'reservoir_pressure_Pa'):
                assert a[k].dtype == b[k].dtype and np.array_equal(a[k], b[k]), (c, k)


@needs_v2
@TREE
def test_judge_gets_v2_truth_and_execution_only_loses_the_pressure_records(tmp_path):
    v1, v2 = d4.d42_evaluation(truth='v1'), d4.d42_evaluation(truth='v2')
    loaded = v1.load()
    case = 'yaw_0'
    rows = ec.plan_rows(loaded['invocations'], [case])[case]
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'predict.py').write_text('')
    acc = cs.accepted_paths(rows['execution'])
    trees = {}
    for name, ev in (('v1', v1), ('v2', v2)):
        _, xrec = ev.stage_materials(rows['execution'], tmp_path / name / 'ex', tmp_path / name / 'store', configs={},
                                     nested={acc[0]: (sub, acc[1:])})
        assert 'truth_frame' not in xrec
        trees[name, 'ex'] = xrec['materials']
        cap = tmp_path / name / 'cap'
        cap.mkdir()
        (cap / 'prediction.npz').write_bytes(b'x')
        _, jrec = ev.stage_materials(rows['judge'], tmp_path / name / 'ju', tmp_path / name / 'store',
                                     configs={'/stage/failures.json': {}}, nested={f'/stage/captures/{case}': cap})
        trees[name, 'ju'] = jrec['materials']['/stage']
        trees[name, 'rec'] = jrec
    e1, e2 = trees['v1', 'ex'], trees['v2', 'ex']          # part 2: the six pressure records are not staged
    gone = {f'demos/demo_0{i}/pressure.npz' for i in range(1, 7)}
    assert set(e1['/public']) - set(e2['/public']) == gone and set(e2['/public']) <= set(e1['/public'])
    assert {k: v for k, v in e1['/public'].items() if k not in gone} == e2['/public']
    assert {k: v for k, v in e1.items() if k != '/public'} == {k: v for k, v in e2.items() if k != '/public'}
    rel = f'package/private/cases/{case}/truth.npz'
    j1, j2 = dict(trees['v1', 'ju']), dict(trees['v2', 'ju'])
    assert j1.pop(rel)['sha256'] == _sha(PACKAGE / f'private/cases/{case}/truth.npz')
    assert j2.pop(rel)['sha256'] == _sha(d4.D42_TRUTH_V2 / case / 'truth.npz')
    assert j1 == j2
    assert 'truth_frame' not in trees['v1', 'rec']
    tf = trees['v2', 'rec']['truth_frame']
    assert tf['marker'] == d4.D42_TRUTH_FRAME and tf['manifest_sha256'] == d4.D42_TRUTH_V2_MANIFEST_SHA256
    staged = tmp_path / 'v2/ju/stage-tree' / rel
    assert _sha(staged) == tf['served_sha256'] == _sha(d4.D42_TRUTH_V2 / case / 'truth.npz')
    assert rows['judge']['inputs'] == ec.plan_rows(loaded['invocations'], [case])[case]['judge']['inputs']


@needs_v2
@TREE
def test_v2_refuses_a_row_that_is_not_the_frozen_reference(tmp_path):
    ev = d4.d42_evaluation(truth='v2')
    rows = ec.plan_rows(ev.load()['invocations'], ['common_0'])['common_0']
    bad = json.loads(json.dumps(rows['judge']))
    for f in bad['inputs']:
        if f['path'].endswith('truth.npz'):
            f['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='not the frozen reference'):
        ev.v2_judge_row(bad, tmp_path / 'store')
    other = json.loads(json.dumps(rows['judge']))
    other['case_id'] = 'common_1'
    with pytest.raises(ValueError, match='its own truth.npz'):
        ev.v2_judge_row(other, tmp_path / 'store')


# ------------------------------------------------------------------ part 2: demonstrations are videos only (Q25)
import re

from caesrbench.agentpod.tasks import registry

FROZEN_PUBLIC = d4.LOOP / d4.PUBLIC['D4.2']
NUM = re.compile(rb'[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?')
PUBLIC_V2 = pytest.mark.skipif(not d4.D42_PUBLIC_V2.is_dir(), reason='D4.2 public tree v2 not present on this machine')
# Generated by .cache/harbor/agentpod/c2-d42truth/scripts/gen_d42demo.py (old -> new, per override file).
TEXT_EDITS = {
    'TASK_DETAILS.md': [('three reservoir pressure records.', 'calibrated multiview demonstration videos.'),
                        ('synchronized absolute reservoir pressures.',
                         'You derive any motion observations needed from the videos yourself; the effective '
                         'coefficients have to be identified from the videos.'),
                        # the videos, not only the platform motion, are the source
                        ('the platform motion visible in the videos', 'have to be identified from the videos.'),
                        # the enforced per-case execution limit is 1200 s (profile active_seconds)
                        ('Inference is 30 minutes per case', 'Inference is 20 minutes per case')],
    'INPUT_CONTRACT.md': [('and three absolute reservoir pressures to model responses.',
                           'no numeric pressure record is supplied, and the effective coefficients have to be '
                           'identified from the videos.'),
                          ('the platform motion visible in the videos', 'have to be identified from the videos.'),
                          ('Pressure records have 601 samples at 100 Hz.', 'Video frame k corresponds to k/25 seconds'),
                          ('pressure.npz contains times (601,)',
                           'Predicted reservoir_pressure_Pa columns correspond to gas nodes 12,13,14.')],
    'TASK.md': [('Pressure demos use their supplied 100 Hz timestamps.',
                 'Demonstrations are videos; no numeric pressure record is supplied.'),
                ('calibrated RGB and three reservoir pressure observations.',
                 'Structure, topology, reset, controls and calibrated RGB videos.')],
    'contract.json': [('Pressure demos use their supplied 100 Hz timestamps.',
                       'Demonstrations are videos; no numeric pressure record is supplied.'),
                      ('three reservoir pressure observations', 'controls and calibrated RGB videos.')],
    'observations.json': [('pressure.npz', 'Demonstrations are videos; no numeric pressure record is supplied.')],
    'inputs.json': [('pressure.npz', 'Demonstrations are videos; no numeric pressure record is supplied.')],
    'scene.json': [('multiview_video_and_reservoir_pressure', '"public_observations": "multiview_video"')],
}


def _frozen_pressure_series() -> list:
    """Every frozen demonstration pressure column, resampled every k-th sample (k = 1..20, every offset) and
    expressed in Pa, kPa and bar: the series a served file must not contain."""
    out = []
    for p in sorted(FROZEN_PUBLIC.glob('demos/*/pressure.npz')):
        with np.load(p, allow_pickle=False) as z:
            cols = [np.asarray(z['reservoir_pressure_Pa'], float)[:, j] for j in range(3)]
        for c in cols:
            for k in range(1, 21):
                for o in range(k):
                    for s in (1.0, 1e-3, 1e-5):
                        out.append(c[o::k] * s)
    assert len(out) > 1000
    return out


def _numbers(path) -> list:
    data = path.read_bytes()
    vecs = [np.array([float(x) for x in NUM.findall(data)])]
    if path.suffix == '.npz':
        with np.load(path, allow_pickle=False) as z:
            for k in z.files:
                a = np.asarray(z[k], float)
                vecs += [a.ravel(order='C'), a.ravel(order='F')]
    return [v for v in vecs if v.size >= 8]


def _contains_series(vecs, series, run=8) -> bool:
    """True when some served vector holds ``run`` consecutive values of some series (relative 1e-6); constant
    windows are skipped (the reset state repeats a single value and is public in structure.json)."""
    for v in vecs:
        for s in series:
            for start in range(0, len(s) - run + 1, run):
                w = s[start:start + run]
                if np.ptp(w) <= 1e-5 * abs(w).max():      # indistinguishable from a constant at the test tolerance
                    continue
                hits = np.flatnonzero(np.isclose(v[:len(v) - run + 1], w[0], rtol=1e-6, atol=0))
                for h in hits:
                    if np.allclose(v[h:h + run], w, rtol=1e-6, atol=0):
                        return True
                break                       # one non-constant window per series is enough
    return False


def _served(files: dict) -> dict:
    """Every served non-video file (videos are searched by nobody: they carry no numeric record)."""
    return {r: p for r, p in files.items() if not r.endswith('.mp4')}


def _dev_public_files() -> dict:
    spec = registry.get_task('D4.2')
    m = [x for x in spec.materials if x.target == '/public']
    assert len(m) == 1 and len(m[0].sources) == 1
    root = Path(m[0].sources[0].path)
    files = {p.relative_to(root).as_posix(): p for p in root.rglob('*') if p.is_file()}
    files.update({r: Path(p) for r, p in m[0].overrides.items()})
    return files


def _exec_public_files(tmp_path) -> dict:
    ev = d4.d42_evaluation(truth='v2')
    rows = ec.plan_rows(ev.load()['invocations'], ['common_0'])['common_0']
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'predict.py').write_text('')
    acc = cs.accepted_paths(rows['execution'])
    mats, rec = ev.stage_materials(rows['execution'], tmp_path / 'ex', tmp_path / 'store', configs={},
                                   nested={acc[0]: (sub, acc[1:])})
    pub = [m for m in mats if m.target == '/public']
    assert len(pub) == 1
    root = Path(pub[0].sources[0].path)
    files = {p.relative_to(root).as_posix(): p for p in root.rglob('*') if p.is_file()}
    files.update({r: Path(p) for r, p in pub[0].overrides.items()})
    assert rec['public_demos']['marker'] == d4.D42_DEMOS_NOTE and len(rec['public_demos']['dropped']) == 6
    return files


@PUBLIC_V2
@TREE
def test_public_v2_tree_is_the_projection_without_pressure_records():
    root, manifest = d4.d42_public_v2()
    assert root == d4.D42_PUBLIC_V2 and len(manifest) == 52
    assert not any(d4.d42_removed_public(r) for r in manifest)
    assert sorted(p.name for p in FROZEN_PUBLIC.glob('demos/*/pressure.npz')) == ['pressure.npz'] * 6
    assert d4.d42_removed_public('demos/demo_01/pressure.npz') and not d4.d42_removed_public('pressure.npz')


@PUBLIC_V2
@TREE
def test_served_development_and_execution_public_hold_no_pressure_record(tmp_path):
    series = _frozen_pressure_series()
    assert _contains_series(_numbers(sorted(FROZEN_PUBLIC.glob('demos/*/pressure.npz'))[1]), series)  # detector works
    dev, ex = _dev_public_files(), _exec_public_files(tmp_path)
    for name, files in (('development', dev), ('execution', ex)):
        assert not any(r.endswith('pressure.npz') for r in files), name
        assert {f'demos/demo_0{i}/{v}.mp4' for i in range(1, 7) for v in ('top', 'side', 'oblique')} <= set(files)
        for rel, p in sorted(_served(files).items()):
            assert not _contains_series(_numbers(p), series), (name, rel)
    for rel in d4.D42_DEMO_TEXTS + ('TASK.md', 'TASK_DETAILS.md', 'contract.json'):
        assert dev[rel].read_bytes() == ex[rel].read_bytes(), rel          # same bytes in both stages


@TREE
@pytest.mark.parametrize('rel', sorted(TEXT_EDITS))
def test_demo_texts_rewritten(rel):
    text = (d4.d4_dev_a_overrides() / rel).read_text(encoding='utf-8')
    for old, new in TEXT_EDITS[rel]:
        assert old not in text, (rel, old)
        assert new in text, (rel, new)
    for gone in ('pressure.npz', 'Pressure records have', 'Pressure demos', 'reservoir pressure observations',
                 'reservoir pressure records.', 'synchronized absolute reservoir pressures', 'pressure_observation'):
        assert gone not in text, (rel, gone)
    if rel == 'INPUT_CONTRACT.md':
        assert 'Position is absolute world position, not displacement from reset.' in text
    if rel.endswith('.json'):
        json.loads(text)


@TREE
def test_v1_keeps_the_old_execution_public():
    ev = d4.d42_evaluation(truth='v1')
    assert set(ev.public_overrides) == set(d4.D42_EXECUTION_SCALE_TEXTS)
    v2 = d4.d42_evaluation(truth='v2')
    assert set(v2.public_overrides) == set(d4.D42_EXECUTION_SCALE_TEXTS) | set(d4.D42_DEMO_TEXTS)
    assert v2.notes['public_demos'] == d4.D42_DEMOS_NOTE


# ------------------------------------------------------------------ scale check: hold-still is frame-invariant
HOLD = site_config.WORKSPACE / '.cache/harbor/agentpod/c2-d4hide/scale/runs'


def _quat_matrix(q):
    q = q / np.linalg.norm(q, axis=1)[:, None]
    x, y, z, w = q.T
    return np.stack([np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], -1),
                     np.stack([2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], -1),
                     np.stack([2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)], -1)], 1)


def _hold_mount_errors(truth: dict, query: dict, top) -> np.ndarray:
    """stage_code/evaluate.py score_arrays, mount part, for the strict hold-still (truth frame 0 repeated)."""
    pred = {k: np.repeat(v[:1], len(v), 0) for k, v in truth.items() if k != 'times'}
    pts = lambda d: np.einsum('nij,kj->nki', _quat_matrix(d['quaternion_xyzw']), top) + d['position_m'][:, None, :]
    err = np.linalg.norm(pts(pred) - pts(truth), axis=2) * 1000
    t = np.asarray(query['times'], float)
    u = np.zeros((len(t), 6))
    for p in query['pulses']:
        x = (t - p['start_s']) / p['width_s']
        u[:, p['channel']] += np.where((x > 0) & (x < 1), p['amplitude'] * np.sin(np.pi * x) ** 2, 0.)
    ph = (np.max(abs(u), axis=1) > 1e-9)[1:].astype(int)
    rows = np.stack([err[1:][ph == p].mean(0) for p in (0, 1)])
    return rows.mean(0)


@needs_v2
@TREE
@pytest.mark.skipif(not HOLD.is_dir(), reason='stored D4.2 hold-still baseline reports not present')
def test_hold_still_baseline_is_the_same_in_the_v2_frame():
    """The D4.2 mount scale's m comes from the stored hold-still reports (c2_scales m_source); the hold-still
    mount errors are translation invariant, so the v2 frame gives the same unit errors and the same m."""
    from caesrbench.agentpod.tasks import c2_scales
    top = np.array(json.loads((PACKAGE / 'public/structure.json').read_bytes())['top'])
    seen = 0
    for rep in sorted(HOLD.glob('d42-hold-v*/cases/*/report.json')):
        case = rep.parent.name
        stored = json.loads(rep.read_bytes())
        stored = stored['cases'][0] if 'cases' in stored else stored
        q = json.loads((PACKAGE / f'private/cases/{case}/query.json').read_bytes())
        with np.load(PACKAGE / f'private/cases/{case}/truth.npz', allow_pickle=False) as a, \
                np.load(d4.D42_TRUTH_V2 / case / 'truth.npz', allow_pickle=False) as b:
            e1 = _hold_mount_errors({k: np.array(a[k]) for k in a.files}, q, top)
            e2 = _hold_mount_errors({k: np.array(b[k]) for k in b.files}, q, top)
        assert np.allclose(e1, e2, rtol=0, atol=1e-9), case
        assert np.allclose(e1, stored['raw_unit_errors'][:6], rtol=1e-9, atol=1e-9), case
        seen += 1
    assert seen == 12
    g = c2_scales.TABLE['D4.2']['groups']['mount_points']
    assert g['m'] == 26.370898001818645 and g['scale_measured'] == 5.937499999999999      # values unchanged


@TREE
def test_d42_task_details_scoring_line_once_and_execution_minutes():
    """the frozen file states its scoring line twice; the override once. The per-case
    inference time in the text equals the execution stage limit the evaluation enforces (profile active_seconds)."""
    text = (d4.d4_dev_a_overrides() / 'TASK_DETAILS.md').read_text(encoding='utf-8')
    line = 'Current scoring is defined by TAIL_METRIC.md and tail_metric.json; the physical interface below is unchanged.'
    assert text.count(line) == 1 and text.startswith(line + '\n\n# D4.2')
    ev = d4.d42_evaluation(truth='v1')
    from caesrbench.agentpod import evaluate_c2 as ec2
    seconds = ec2.stage_resources(ev.load()['static_input']['profile'], 'execution')['seconds']
    assert f'Inference is {seconds // 60} minutes per case' in text and seconds == 1200
