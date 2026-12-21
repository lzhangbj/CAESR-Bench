"""D11.4 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

Trial form of ``/public`` (AGENT Pod only; the standing target Pod is unchanged): the release's
public tree without :data:`OMIT` (parameter entry, field contract and its library, submission
template and checker), with the files of ``overrides/D11.4.src/`` laid over it (rewritten
``model.py``/``world.py``/``contract.py``/``service.py``, the trial texts, ``interface.json`` and the
generated ``manifest.json``), the network ``file_client.py`` (of ``overrides/D11.4/``, numbers in one
form) and :data:`NORMALISED` (release files with only their numbers rewritten in one form). In the
rewritten ``model.py`` the formerly tunable quantities are plain numeric literals inside ``rhs``,
written like every other constant of the model; nothing names or groups them.

The agent copies ``/public/src/caesrbench/tasks/d11_4_surface_craft_v2`` to ``/work/submission/sim``,
edits and submits it. :data:`RUNNER` loads a package directory as the package ``d114_sim``
(``importlib.util.spec_from_file_location`` on ``DIR/__init__.py`` with
``submodule_search_locations=[DIR]``: relative imports work, nothing has to be on ``sys.path``) and
uses only the frozen calls ``model.Boat()``, ``Boat.step([shaft, rudder])`` (one 0.05 s control
interval) and ``Boat.state[0:6]`` (centre-of-mass world position, roll, pitch, yaw). It records
the :data:`MARKERS` (body-frame hull points) once before the first action and after every action,
with its own rotation (identical for every package). The truth package is the rewritten source with
the private values substituted as literals (text substitution on the host; nothing is executed).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

TASK_ID = 'D11.4'
MODULE = 'd11_4_surface_craft_v2'
PACKAGE_DIR = f'src/caesrbench/tasks/{MODULE}'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D11.4.src'
TRIAL = OVERRIDE_DIR
# the network client of overrides/D11.4/, copied here with its numbers in the one form (Addendum 3 C)
NETWORK_CLIENT = OVERRIDE_DIR / PACKAGE_DIR / 'file_client.py'
PIN_FILE = HERE / 'c4_source_trial.json'
MANIFEST = 'manifest.json'
RUNTIME_NOTE = ('Python 3.12.14 with the pinned numerical packages (commands python and python3), Blender 4.5.3 '
                'LTS at /opt/blender/blender and g++ are preinstalled and read-only. One H100 GPU is available. '
                'The live target is reached through the task\'s FileClient; it is already running when the '
                'session starts. The command public-check checks your simulator package directory '
                '/work/submission/sim (structure and Python syntax; nothing is run); it gives no correctness '
                'feedback.')

# files of the trial package (= the release package without OMIT); all Python
PACKAGE_FILES = ('__init__.py', 'client.py', 'contract.py', 'file_client.py', 'gateway.py', 'model.py',
                 'renderer.py', 'renderer_worker.py', 'resources.py', 'scene.py', 'service.py', 'world.py')
REQUIRED_FILES = ('__init__.py', 'model.py')          # the runner imports d114_sim.model
# release files of the package delivered as copies that differ only in the way numbers are written
# (Addendum 5 P: the whole package in one number form; values and the 6000 s constants unchanged)
NORMALISED = ('gateway.py', 'resources.py', 'scene.py')
PACKAGE_OURS = ('model.py', 'world.py', 'contract.py', 'service.py') + NORMALISED
SCORE_BINDING = {'trial': 'The scoring of this trial is described in TASK.md.'}
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'interface.json', MANIFEST)

# Public files of the release NOT delivered in the trial form.
OMIT = [
    'check_submission.py', 'field_contract.json', 'submission_template.json',
    'c4_metric.json',              # names only the official scoring policy, which does not apply here
    f'{PACKAGE_DIR}/parameters.py', f'{PACKAGE_DIR}/field_api.py', f'{PACKAGE_DIR}/submission.py',
    f'{PACKAGE_DIR}/field_contract.json',
    'src/caesrbench/tasks/c4_common/field_contract/__init__.py',
    'src/caesrbench/tasks/c4_common/field_contract/__main__.py',
    'src/caesrbench/tasks/c4_common/field_contract/compat.py',
]

# Marker points (body frame, metres from the centre of mass): bow, stern, port, starboard.
MARKERS = ((0.30, 0.0, 0.0), (-0.30, 0.0, 0.0), (0.0, 0.10, 0.0), (0.0, -0.10, 0.0))
MARKER_POINTS = len(MARKERS)

# p: position resolution floor. The model is a float64 RK4 ODE whose output is bit-reproducible
# (across processes and thread counts); a 1e-12 relative change of a hidden literal moves the
# markers by <= 3e-13 m. 10 um is ~1e8 times that and below 0.05 x m on every test sequence
# (m, the unmodified source's error, is 7-46 mm), so 3p never sets the scale.
POSITION_FLOOR_M = 1e-5
ERROR_CAP_M = None            # no contact, not chaotic: no cap

# Wall time of the ORIGINAL package per test sequence (s; sandbox copy of the release runtime, one
# process, child interpreter start included, 2026-11-13), in sequence-file order, and the
# per-sequence limits for a submission: max(60 s, 5 x original) (addendum 1).
ORIGINAL_SECONDS = (1.29, 1.28, 1.30, 1.14, 1.40, 1.51)
SEQUENCE_SECONDS_LIMITS = tuple(int(max(60, 5 * x)) for x in ORIGINAL_SECONDS)
# the whole runner call: RUNNER runs the sequences one after another, each up to its limit, plus
# the 120 s margin of the skeleton (c4_source_trial.TOTAL_MARGIN_SECONDS)
TOTAL_SECONDS_LIMIT = sum(SEQUENCE_SECONDS_LIMITS) + 120


def sequence_seconds_limits() -> list:
    return list(SEQUENCE_SECONDS_LIMITS)


def release():
    from caesrbench.agentpod.tasks.c4_release import release as _release
    return _release(TASK_ID)


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d114'


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'sequences.json'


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
    """All frames after the initial one (frame 0 is the shared initial state)."""
    return [[1, f] for f in expected_frames()]


# --------------------------------------------------------------------------- public form
def trial_files(manifest: bool = True) -> dict:
    """``{relpath: host file}`` laid over the release's public tree (``manifest``: with the
    tracked ``manifest.json``)."""
    out = {n: OVERRIDE_DIR / n for n in TEXTS if manifest or n != MANIFEST}
    for n in PACKAGE_OURS:
        out[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    out[f'{PACKAGE_DIR}/file_client.py'] = NETWORK_CLIENT
    for rel, p in out.items():
        if not Path(p).is_file() or Path(p).is_symlink():
            raise ValueError(f'{TASK_ID} trial override {rel} missing')
    return out


def public_form(host_dir=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public`` (AGENT Pod);
    the overrides include the tracked ``manifest.json`` (see :func:`generated_texts`)."""
    return trial_files(), list(OMIT)


def generated_texts(public_root=None) -> dict:
    """``{'manifest.json': text}``: the release manifest's version keys (without the field-contract
    keys) and ``files`` = exactly the delivered files. A test compares the tracked file with this."""
    from caesrbench.agentpod.tasks import c4_source_trial as st
    public_root = Path(public_root) if public_root is not None else release().public
    base = json.loads((public_root / MANIFEST).read_text())
    for k in ('field_protocol', 'field_contract_sha256'):
        base.pop(k, None)
    base['trial'] = 'submit the modified simulator source'
    # the official score binding does not apply to the trial (interface.json and
    # instruction_config.json carry the same sentence)
    base['score_binding'] = dict(SCORE_BINDING)
    overrides = trial_files(manifest=False)
    man = st.manifest_for(public_root, overrides, OMIT, base, MANIFEST)
    return {MANIFEST: json.dumps(man, indent=2, sort_keys=True) + '\n'}


def write_generated(public_root=None) -> list:
    texts = generated_texts(public_root)
    for n, t in texts.items():
        (OVERRIDE_DIR / n).write_text(t)
    return sorted(texts)


# --------------------------------------------------------------------------- packages
# The three snippets of the rewritten model.py that hold the hidden quantities (with the original
# values) and their truth form. Each must occur exactly once.
_SNIPPETS = (
    ('thrust_coefficient', 'thrust=0.0001*shaft*abs(shaft)', lambda v: f'thrust={float(v)!r}*shaft*abs(shaft)'),
    # original form -gain*4.*speed: (-g)*4. == -(g*4.) exactly, so the product is the literal (the
    # delivered -4*speed, an int like the neighbouring force coefficients, is the same float product)
    ('force_gain', 'force_rudder=-4*speed*', lambda v: f'force_rudder=-{float(v) * 4.0!r}*speed*'),
    ('linear_yaw_damping', '-0.5*r-0.12*r*abs(r)', lambda v: f'-{float(v)!r}*r-0.12*r*abs(r)'),
)


def render_model(text: str, values: dict) -> str:
    """``model.py`` text with the quantities in ``values`` (name -> float) substituted."""
    for name, old, new in _SNIPPETS:
        if text.count(old) != 1:
            raise ValueError(f'model snippet {old!r} occurs {text.count(old)} times')
        if name in values:
            v = float(values[name])
            if not (0 < v < float('inf')):
                raise ValueError('positive finite values required')
            text = text.replace(old, new(v))
    return text


def build_package(host_dir, values: dict, *, public_root=None) -> Path:
    """Complete package directory (release package without OMIT, with the trial files) with
    ``values`` substituted into ``model.py``. ``host_dir`` must not exist or be empty."""
    host_dir = Path(host_dir)
    public_root = Path(public_root) if public_root is not None else release().public
    if host_dir.exists() and (host_dir.is_symlink() or not host_dir.is_dir() or any(host_dir.iterdir())):
        raise FileExistsError(f'{host_dir} exists and is not an empty directory')
    shutil.copytree(public_root / PACKAGE_DIR, host_dir, symlinks=True, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for rel in OMIT:
        if rel.startswith(PACKAGE_DIR + '/'):
            (host_dir / rel[len(PACKAGE_DIR) + 1:]).unlink(missing_ok=True)
    for rel, src in trial_files().items():
        if rel.startswith(PACKAGE_DIR + '/'):
            shutil.copyfile(src, host_dir / rel[len(PACKAGE_DIR) + 1:])
    model = host_dir / 'model.py'
    model.write_text(render_model(model.read_text(), values))
    return host_dir


def hidden_values(private_file=None) -> dict:
    """The private target values (host only)."""
    if private_file is None:
        private_file = release().private_cases
    cases = json.loads(Path(private_file).read_text())['cases']
    if len(cases) != 1:
        raise ValueError('one private case expected')
    values = cases[0]['parameters']
    if set(values) != {n for n, _, _ in _SNIPPETS}:
        raise ValueError('unexpected private fields')
    return values


def truth_package(host_dir, *, private_file=None, public_root=None) -> Path:
    """The TRUTH package: the trial source with the hidden values as literals (trusted side only)."""
    return build_package(host_dir, hidden_values(private_file), public_root=public_root)


def original_package(host_dir, *, public_root=None) -> Path:
    """The unmodified trial package (identical to the delivered package)."""
    out = build_package(host_dir, {}, public_root=public_root)
    if (out / 'model.py').read_bytes() != (OVERRIDE_DIR / PACKAGE_DIR / 'model.py').read_bytes():
        raise ValueError('original model.py differs from the delivered one')
    return out


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D11.4 (ours; standard library + the runtime's numpy).

    python3 -I -B runner.py --package DIR --sequences FILE --out OUT

Loads DIR as the package ``d114_sim`` (spec_from_file_location on DIR/__init__.py with
submodule_search_locations=[DIR]); imports only ``d114_sim.model`` and uses only ``model.Boat()``,
``Boat.step([shaft, rudder])`` and ``Boat.state[0:6]`` (centre-of-mass world position; roll, pitch,
yaw). For each sequence {"actions": [[shaft, rudder], ...]} (0.05 s each), one after another, each
in its own child process (OMP/MKL/OPENBLAS threads 1) under its limit LIMITS[k]: the markers once
before the first action and after every action. Writes OUT/seq_<k>.f64 (little-endian float64,
frames x 4 x 3, C order) and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, math, os, subprocess, sys, time

LIMITS = @LIMITS@
MARKERS = @MARKERS@
NAME = 'd114_sim'


def load(pkg):
    spec = importlib.util.spec_from_file_location(NAME, os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    if spec is None:
        raise ImportError('package directory without __init__.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[NAME] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module(NAME + '.model')


def markers(state):
    import numpy as np
    s = np.asarray(state, dtype=np.float64).reshape(-1)
    if s.size < 6 or not np.isfinite(s[:6]).all():
        raise ValueError('state must hold at least six finite values')
    p, q, r = (float(v) for v in s[3:6])
    cp, sp, cq, sq, cr, sr = math.cos(p), math.sin(p), math.cos(q), math.sin(q), math.cos(r), math.sin(r)
    R = np.array([[cr*cq, cr*sq*sp-sr*cp, cr*sq*cp+sr*sp],
                  [sr*cq, sr*sq*sp+cr*cp, sr*sq*cp-cr*sp], [-sq, cq*sp, cq*cp]])
    return np.asarray(MARKERS, dtype=np.float64) @ R.T + s[:3]


def child(pkg, seq, out):
    import numpy as np
    model = load(pkg)
    boat = model.Boat()
    frames = [markers(boat.state)]
    for a in seq['actions']:
        boat.step([float(a[0]), float(a[1])])
        frames.append(markers(boat.state))
    arr = np.ascontiguousarray(np.asarray(frames, dtype='<f8'))
    if arr.shape != (len(seq['actions']) + 1, len(MARKERS), 3) or not np.isfinite(arr).all():
        raise RuntimeError('non-finite or misshaped markers %r' % (arr.shape,))
    with open(out, 'wb') as f:
        f.write(arr.tobytes())
    return arr.shape


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--package', required=True)
    ap.add_argument('--sequences', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--child', type=int)
    a = ap.parse_args()
    seqs = json.load(open(a.sequences))['sequences']
    if a.child is not None:
        shape = child(os.path.abspath(a.package), seqs[a.child], os.path.join(a.out, 'seq_%d.f64' % a.child))
        print('WB_TRIAL_CHILD ' + json.dumps({'frames': shape[0], 'points': shape[1]}))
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
        json.dump({'runner': 'c4-source-trial-d114/1', 'sequences': rows}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS))).replace('@MARKERS@', repr(MARKERS))
