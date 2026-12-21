"""D11.2 adapter of the C4 source trial ("submit the modified simulator source", :mod:`c4_source_trial`).

The agent gets the public D11.2 simulator rewritten so that it has no parameter entry and no
named tunable quantities (``overrides/D11.2.src/``): the quantities that differ in the hidden
world appear only as numeric literals in ``model.py``, like the other numbers there. The agent
copies the package to ``/work/submission/sim/``, edits it until it behaves like the live hidden
target, and submits the package. Every Python file of the package is written in one number form
(``repr`` of the value): release files written otherwise are delivered as tracked copies that
differ from the release only in how numbers are written (:data:`NORMALIZED_RELEASE_FILES`).

Truth package: the rewritten package with the hidden values written in as literals, by exact,
anchored text substitution in ``model.py`` (:func:`render_model`); no release interpreter runs.
Every generated number reproduces the float the release's ``model.build(parameters)`` computes
(bore half-widths ``.014+c``/``.004+c``; the angle in degrees inside the inner-wall shear
expression ``math.cos(math.radians(a))``/``math.tan(math.radians(a))``; the friction value at its
sites), so that the emitted ``%.12g`` scene text and hence the trajectories are bit-identical to
the release ``World(parameters)`` (verified on the sandbox, 2026-11-13).

Runner contract (frozen in the task text): the package directory is imported as the package
``d112_sim`` (its own directory is the package path, so relative imports work and nothing named
``caesrbench`` is needed); ``world.World(render=False)``; ``World.step(action)``;
``World.model``/``World.data`` (MuJoCo), bodies ``peg`` and ``sleeve`` read from
``data.xpos``/``data.xquat`` after construction and after every action; ``World.close()``.
Public robot assets: ``/public/data/d11_2_insertion/panda`` in the evaluation Pods
(:data:`EVALUATION_PUBLIC_DIRS`; the public ``model.py`` finds them there, or through
``$CAESRBENCH_D112_ROBOT``).

Contact makes this model chaotic: a one-ulp difference before the key enters the guide grows to
1e-8..1e-7 m within a few frames of the contact, and to millimetres later. Hence the 8 test
sequences are short (109-139 actions) and each scores only a short frame window around the key
entering the guide (:func:`scored_windows`).
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
from pathlib import Path

TASK_ID = 'D11.2'
MODULE = 'd11_2_insertion'
PACKAGE_DIR = f'src/caesrbench/tasks/{MODULE}'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D11.2.src'
FORM = OVERRIDE_DIR
PIN_FILE = HERE / 'c4_source_trial.json'
MANIFEST = 'manifest.json'
#: Public directories the evaluation Pods need besides the package (the Panda robot assets).
EVALUATION_PUBLIC_DIRS = ['data/d11_2_insertion/panda']
RUNTIME_NOTE = ('Python 3.12.14 with the pinned numerical packages (commands python and python3), Blender 4.5.3 '
                'LTS at /opt/blender/blender and g++ are preinstalled and read-only. One H100 GPU is available. '
                'The live target is reached through the task\'s FileClient; it is already running when the '
                'session starts. The command public-check checks your simulator package directory '
                '/work/submission/sim (structure and Python syntax; nothing is run); it gives no correctness '
                'feedback.')

#: Files of the trial package (= the release package without OMIT); all Python.
PACKAGE_FILES = ('__init__.py', 'cameras.py', 'client.py', 'contract.py', 'control.py', 'file_client.py',
                 'gateway.py', 'geometry.py', 'model.py', 'physics.py', 'png.py', 'render_server.py',
                 'renderer.py', 'resources.py', 'scene.py', 'scene_helpers.py', 'service.py', 'world.py')
REQUIRED_FILES = ('__init__.py', 'world.py')          # the runner imports d112_sim.world
#: Release package files delivered as tracked copies under ``overrides/D11.2.src/`` that differ from
#: the release ONLY in the number form (``c4_source_trial.normalize_literals`` of the release file).
NORMALIZED_RELEASE_FILES = tuple(f'{PACKAGE_DIR}/{n}' for n in (
    'cameras.py', 'control.py', 'gateway.py', 'geometry.py', 'scene.py', 'scene_helpers.py'))
#: The robot's published initial joint command (also in ``interface.json``) holds solved joint
#: angles, long by nature; the long-literal rule is relaxed for that one assignment only.
LITERAL_DIGITS_EXEMPT = {f'{PACKAGE_DIR}/control.py': 'INITIAL_COMMAND'}

#: Release public files not delivered in the trial form (the field contract, the diagnosis
#: submission and its checker, the dedicated parameter entry, and the official scoring policy).
OMIT = (
    'c4_metric.json',
    'field_contract.json',
    'submission_template.json',
    'check_submission.py',
    f'{PACKAGE_DIR}/parameters.py',
    f'{PACKAGE_DIR}/field_contract.json',
    f'{PACKAGE_DIR}/field_api.py',
    f'{PACKAGE_DIR}/submission.py',
    'src/caesrbench/tasks/c4_common/field_contract/__init__.py',
    'src/caesrbench/tasks/c4_common/field_contract/__main__.py',
    'src/caesrbench/tasks/c4_common/field_contract/compat.py',
)

#: Marker points (body frame, metres): 4 on the key ("peg"), 4 on the guide ("sleeve").
MARKERS = {'peg': ((0.0, 0.014, 0.004), (0.0, -0.014, -0.004), (0.12, 0.015, 0.012), (0.12, -0.015, -0.012)),
           'sleeve': ((0.0, 0.025, 0.025), (0.0, -0.025, -0.025), (-0.07, 0.025, -0.025), (-0.07, -0.025, 0.025))}
MARKER_POINTS = sum(len(v) for v in MARKERS.values())

#: Marker-position floor p (metres) of S = max(3 p, 0.05 m). 10 um: the smallest floor at which
#: the truth keeps >= 99.9 on every sequence when its model text is changed in the last printed
#: digit or one drive torque is changed by one ulp before the scored windows (stiff key/guide
#: contact amplifies such differences to 1e-8..1e-7 m within the windows); the original's
#: window errors m are 23-133 um, so 3 p dominates S on most sequences.
POSITION_FLOOR_M = 1e-5
ERROR_CAP_M = None
#: Wall time of the ORIGINAL package per test sequence (s; sandbox copy of the release runtime, one
#: process, child interpreter start included, 2026-11-13) and the per-sequence limits for a
#: submission: max(60 s, 5 x original) (addendum 1).
ORIGINAL_SECONDS = (2.42, 2.52, 3.12, 2.62, 2.37, 2.67, 2.72, 2.47)
#: Scored frames ``[first, last)`` per sequence (trusted-side metadata, not in the sequence file):
#: 5-10 frames of key/guide contact chosen on the sandbox so that the unmodified package's mean
#: error m is >= 20 p there, while the truth under last-digit / one-ulp perturbations keeps a
#: task score >= 97. Frame 0 = state after construction, frame k = after k actions.
WINDOWS = ((122, 132), (131, 136), (147, 152), (132, 137), (114, 119), (140, 145), (148, 153), (106, 111))
SEQUENCE_SECONDS_LIMITS = tuple(int(max(60, 5 * x)) for x in ORIGINAL_SECONDS)
#: The whole runner call (the sequences run one after another, MAX_PARALLEL = 1): the sum of the
#: limits plus 120 s (addendum 3 B).
MAX_PARALLEL = 1
TOTAL_SECONDS_LIMIT = sum(SEQUENCE_SECONDS_LIMITS) + 120


def sequence_seconds_limits() -> list:
    return list(SEQUENCE_SECONDS_LIMITS)


def release():
    from caesrbench.agentpod.tasks.c4_release import release as _release
    return _release(TASK_ID)


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d112'


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'd112_sequences.json'


def pins() -> dict:
    return json.loads(PIN_FILE.read_text())['tasks'][TASK_ID]


def sequences_sha256() -> str:
    return pins()['sequences_sha256']


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != sequences_sha256():
        raise ValueError(f'{TASK_ID} test sequences differ from their pin in {PIN_FILE.name}')
    return data


def _sequences() -> list:
    return json.loads(sequences_bytes())['sequences']


def expected_frames() -> list:
    """Frames per test sequence (actions + 1: the initial state is recorded too)."""
    return [len(s['actions']) + 1 for s in _sequences()]


def scored_windows() -> list:
    """Per sequence the scored frames ``[first, last)`` (:data:`WINDOWS`)."""
    frames = expected_frames()
    if len(frames) != len(WINDOWS):
        raise ValueError('one scored window per sequence')
    out = []
    for (a, b), f in zip(WINDOWS, frames):
        if not 0 <= a < b <= f:
            raise ValueError('scored window outside the sequence')
        out.append([a, b])
    return out


#: Original literals of the rewritten public ``model.py``: (anchor text, kind). Each anchor
#: occurs exactly once (``friction_geom`` twice).
ANCHORS = {
    'slot': "slot=(0.0144,0.0044)",
    'shear': "yz[:,0]=yz[:,0]/math.cos(math.radians(2.5))-x*math.tan(math.radians(2.5))",
    'friction_bushing': "meshgeom(sleeve,f'bushing_{k}_{i}',v,'steel',7800,0.3)",
    'friction_geom': "friction=vec([0.3,0.001,1e-05]),priority='2')",
    'friction_pair': "friction=vec([0.3,0.3,0.001,1e-05,1e-05]))",
}
NOMINAL = (0.0004, 2.5, 0.3)  # the public original (also stated by the release's public parameters.py)
PRIVATE_KEYS = ('fit_clearance_m', 'bore_tilt_deg', 'sliding_friction')


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --------------------------------------------------------------------------- public form
def form_files(manifest: bool = True) -> dict:
    """``{relpath: host file}`` of every regular file of ``overrides/D11.2.src`` (no links)."""
    out = {}
    for p in sorted(FORM.rglob('*')):
        if p.is_symlink():
            raise ValueError(f'link in the trial form: {p}')
        if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc':
            rel = p.relative_to(FORM).as_posix()
            if manifest or rel != MANIFEST:
                out[rel] = p
    return out


def build_manifest(frozen_manifest: dict, public_root=None) -> dict:
    """The delivered ``manifest.json``: the release manifest's version keys (without the field
    keys) and ``files`` = exactly the delivered files with their sha256."""
    from caesrbench.agentpod.tasks import c4_source_trial as st
    public_root = Path(public_root) if public_root is not None else release().public
    base = dict(frozen_manifest)
    for key in ('field_protocol', 'field_contract_sha256', 'score_binding'):
        base.pop(key, None)
    man = st.manifest_for(public_root, form_files(manifest=False), OMIT, base, MANIFEST)
    man['files'] = dict(sorted(man['files'].items()))
    return man


def generated_texts(public_root=None) -> dict:
    public_root = Path(public_root) if public_root is not None else release().public
    frozen = json.loads((public_root / MANIFEST).read_text())
    return {MANIFEST: json.dumps(build_manifest(frozen, public_root), indent=2) + '\n'}


def write_generated(public_root=None) -> list:
    texts = generated_texts(public_root)
    for n, t in texts.items():
        (OVERRIDE_DIR / n).write_text(t)
    return sorted(texts)


def public_form(host_dir=None) -> tuple[dict, list]:
    """The trial form of ``/public``: ``(overrides {relpath: host file}, omitted relpaths)``; the
    overrides include the tracked ``manifest.json`` (see :func:`generated_texts`)."""
    files = form_files()
    for need in (f'{PACKAGE_DIR}/model.py', f'{PACKAGE_DIR}/file_client.py', 'TASK.md', 'interface.json', MANIFEST):
        if need not in files:
            raise ValueError(f'trial form lacks {need}')
    bad = sorted(set(files) & set(OMIT))
    if bad:
        raise ValueError(f'trial form both delivers and omits {bad}')
    return files, list(OMIT)


# --------------------------------------------------------------------------- packages
def render_model(text: str, clearance_m: float, tilt_deg: float, friction: float) -> str:
    """``model.py`` text with the three literals set; floats exactly as ``build`` computes them."""
    for key, anchor in ANCHORS.items():
        want = 2 if key == 'friction_geom' else 1
        if text.count(anchor) != want:
            raise ValueError(f'model.py anchor {key} occurs {text.count(anchor)} times, not {want}')
    if any(isinstance(v, bool) for v in (clearance_m, tilt_deg, friction)):
        raise ValueError('numbers required')
    vals = [float(clearance_m), float(tilt_deg), float(friction)]
    if not all(math.isfinite(v) for v in vals):
        raise ValueError('finite values required')
    a = repr(vals[1])
    f = repr(vals[2])
    repl = {
        'slot': f"slot=({.014 + vals[0]!r},{.004 + vals[0]!r})",
        'shear': f"yz[:,0]=yz[:,0]/math.cos(math.radians({a}))-x*math.tan(math.radians({a}))",
        'friction_bushing': f"meshgeom(sleeve,f'bushing_{{k}}_{{i}}',v,'steel',7800,{f})",
        'friction_geom': f"friction=vec([{f},0.001,1e-05]),priority='2')",
        'friction_pair': f"friction=vec([{f},{f},0.001,1e-05,1e-05]))",
    }
    for key, anchor in ANCHORS.items():
        text = text.replace(anchor, repl[key])
    return text


def _assemble(public_root, dest) -> Path:
    """The rewritten package (release package files minus omitted, plus form files) AT ``dest``
    (replaced when it exists)."""
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    src = Path(public_root) / PACKAGE_DIR
    for p in sorted(src.iterdir()):
        rel = f'{PACKAGE_DIR}/{p.name}'
        if p.is_file() and not p.is_symlink() and rel not in OMIT and p.suffix != '.pyc':
            shutil.copyfile(p, dest / p.name)
    for rel, p in form_files().items():
        if rel.startswith(PACKAGE_DIR + '/') and '/' not in rel[len(PACKAGE_DIR) + 1:]:
            shutil.copyfile(p, dest / Path(rel).name)
    for p in dest.iterdir():
        p.chmod(0o644)
    return dest


def private_values(path=None) -> tuple:
    """The hidden case's values from the release's private case file (never printed)."""
    path = Path(path) if path is not None else release().private_cases
    cases = json.loads(path.read_text())['cases']
    if len(cases) != 1:
        raise ValueError('one private case expected')
    p = cases[0]['parameters']
    if set(p) != set(PRIVATE_KEYS):
        raise ValueError('unexpected private case keys')
    return tuple(float(p[k]) for k in PRIVATE_KEYS)


def variant_package(host_dir, values, *, public_root=None) -> Path:
    """The rewritten package at ``host_dir`` with ``values`` = (clearance m, tilt deg, friction)."""
    dest = _assemble(public_root or release().public, host_dir)
    model = dest / 'model.py'
    model.write_text(render_model(model.read_text(), *values))
    return dest


def truth_package(host_dir, *, private_file=None, public_root=None) -> Path:
    """The TRUTH package at ``host_dir`` (trusted side only): the hidden values as literals."""
    return variant_package(host_dir, private_values(private_file), public_root=public_root)


def original_package(host_dir, *, public_root=None) -> Path:
    """The unmodified trial package at ``host_dir`` (identical to the delivered package)."""
    out = _assemble(public_root or release().public, host_dir)
    if (out / 'model.py').read_bytes() != (FORM / PACKAGE_DIR / 'model.py').read_bytes():
        raise ValueError('original model.py differs from the delivered one')
    return out


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D11.2 (ours; standard library + the runtime's MuJoCo stack).

    python3 -I -B runner.py --package DIR --sequences FILE --out OUT

Loads DIR as the package ``d112_sim`` (spec_from_file_location on DIR/__init__.py with
submodule_search_locations=[DIR]); imports only ``d112_sim.world`` and uses only
``world.World(render=False)``, ``World.step(action)`` (16 numbers), ``World.model.body(name).id``
and ``World.data.xpos`` / ``World.data.xquat`` of the bodies ``peg`` and ``sleeve``, and
``World.close()``. For each sequence {"actions": [[16 numbers], ...]} (1/30 s each), one after
another, each in its own child process (OMP/MKL/OPENBLAS threads 1) under its limit LIMITS[k]: the
markers once after construction and after every action. Writes OUT/seq_<k>.f64 (little-endian
float64, frames x 8 x 3, C order) and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, math, os, subprocess, sys, time
from array import array

LIMITS = @LIMITS@
MARKERS = @MARKERS@
NAME = 'd112_sim'


def load(pkg):
    spec = importlib.util.spec_from_file_location(NAME, os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    if spec is None:
        raise ImportError('package directory without __init__.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[NAME] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module(NAME + '.world')


def rotate(q, v):
    w, x, y, z = q
    return [(1 - 2 * (y * y + z * z)) * v[0] + 2 * (x * y - w * z) * v[1] + 2 * (x * z + w * y) * v[2],
            2 * (x * y + w * z) * v[0] + (1 - 2 * (x * x + z * z)) * v[1] + 2 * (y * z - w * x) * v[2],
            2 * (x * z - w * y) * v[0] + 2 * (y * z + w * x) * v[1] + (1 - 2 * (x * x + y * y)) * v[2]]


def markers(world, ids, out):
    for body, offsets in MARKERS:
        p = [float(v) for v in world.data.xpos[ids[body]]]
        q = [float(v) for v in world.data.xquat[ids[body]]]
        for off in offsets:
            r = rotate(q, off)
            pt = (p[0] + r[0], p[1] + r[1], p[2] + r[2])
            if not all(math.isfinite(c) for c in pt):
                raise FloatingPointError('non-finite marker position')
            out.extend(pt)


def child(pkg, seq, out):
    world_module = load(pkg)
    world = world_module.World(render=False)
    try:
        ids = {b: int(world.model.body(b).id) for b, _ in MARKERS}
        values = array('d')
        markers(world, ids, values)
        for a in seq['actions']:
            world.step([float(x) for x in a])
            markers(world, ids, values)
    finally:
        world.close()
    points = sum(len(o) for _, o in MARKERS)
    frames = len(values) // (3 * points)
    if frames != len(seq['actions']) + 1 or len(values) != frames * points * 3:
        raise RuntimeError('misshaped markers')
    if sys.byteorder == 'big':
        values.byteswap()
    with open(out, 'wb') as f:
        f.write(values.tobytes())
    return frames, points


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--package', required=True)
    ap.add_argument('--sequences', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--child', type=int)
    a = ap.parse_args()
    seqs = json.load(open(a.sequences))['sequences']
    if a.child is not None:
        frames, points = child(os.path.abspath(a.package), seqs[a.child], os.path.join(a.out, 'seq_%d.f64' % a.child))
        print('WB_TRIAL_CHILD ' + json.dumps({'frames': frames, 'points': points}))
        return 0
    os.makedirs(a.out, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(PYTHONDONTWRITEBYTECODE='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    rows = []
    for k in range(len(seqs)):
        logname = os.path.join(a.out, 'seq_%d.log' % k)
        log = open(logname, 'wb')
        t0 = time.monotonic()
        p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package,
                              '--sequences', a.sequences, '--out', a.out, '--child', str(k)],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env,
                             start_new_session=True)
        status, err = 'ok', None
        try:
            rc = p.wait(timeout=LIMITS[k])
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, 9)
            p.wait()
            rc, status, err = None, 'timeout', 'exceeded its wall-time limit of %d s' % LIMITS[k]
        seconds = round(time.monotonic() - t0, 3)
        log.close()
        tail = open(logname, 'rb').read()[-4000:].decode('utf-8', 'replace')
        os.remove(logname)
        info = None
        for line in tail.splitlines():
            if line.startswith('WB_TRIAL_CHILD '):
                info = json.loads(line[len('WB_TRIAL_CHILD '):])
        if status == 'ok' and (rc != 0 or info is None):
            status, err = 'failed', (tail.strip().splitlines() or ['exit %s' % rc])[-1][:500]
        if status != 'ok':
            try:
                os.remove(os.path.join(a.out, 'seq_%d.f64' % k))
            except FileNotFoundError:
                pass
        rows.append({'index': k, 'status': status, 'error': err, 'seconds': seconds,
                     'file': 'seq_%d.f64' % k if status == 'ok' else None})
    with open(os.path.join(a.out, 'result.json'), 'w') as f:
        json.dump({'runner': 'c4-source-trial-d112/1', 'sequences': rows}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS))).replace(
    '@MARKERS@', repr(tuple((b, tuple(o)) for b, o in MARKERS.items())))
