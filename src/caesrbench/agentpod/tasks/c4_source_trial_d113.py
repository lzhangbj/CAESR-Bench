"""D11.3 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

Trial form of the public package ``src/caesrbench/tasks/d11_3_bottle_task`` (``overrides/D11.3.src``):
no ``parameters.py``, no ticket, field contract, precision table or ``--parameters`` option. The
model is self-contained in the package directory: ``scene.xml`` with its nine meshes, ``model.json``
(unchanged bytes) and ``contact_native.cpp`` are moved there from ``data/d11_3_bottle_task``, so a
copy at ``/work/submission/sim`` runs from any directory. The formerly adjustable quantities are plain
literals among the other constants: the shell modulus in the stiffness construction of ``physics.py``
(``D=180000000.0*...``; the membrane coefficient ``1000.0`` is the release's ``1000*(modulus/180e6)``
at the original value and carries the truth's ratio in the truth package), the finger/wall friction
in the 64 wall geoms of ``scene.xml`` (as the XML already stated; the Python overwrite is gone), and
the thread friction as a literal of the C++ force law ``contact_native.cpp`` (``-.18*std::abs(flank)``,
next to the law's other hard-coded constants; the release passed it in as the only scalar argument
``mu``; the first comment line now points at ``physics.py`` instead of the undelivered ``contact.py``) and of the equivalent Python law in ``physics.py``. Every Python file of the package is in
the one number form (``repr``); ``camera_rig.py``, ``gateway.py`` and ``render_server.py`` are the
release files with only their numbers rewritten. ``contact_native.cpp`` is compiled by the package
itself on first use (``native_build.py``: ``g++ -O3 -std=c++17 -ffp-contract=off -shared -fPIC``
against the runtime's ``libmujoco.so.3.3.2``, into ``$CAESRBENCH_D113_CACHE`` or
``<cwd>/.cache/d113-native``, keyed by the source hash), so no ``BUILD`` step is used: an edited
``.cpp`` is rebuilt automatically (about 2 s), and the runner's warm-up child
(:data:`RUNNER_WARMUP_SECONDS`) triggers the build before the timed sequences.

Truth package: the trial package with the hidden values substituted by anchored text replacement
(:func:`render`); the floats are written with ``repr`` so the arithmetic is that of the release's
``World(parameters)`` (verified bit for bit on the sandbox).

Scoring: pointwise marker scoring on quasi-static windows only. Stiff
finger and thread contact make sliding/twisting phases chaotic at the 1e-5..1e-3 m level (a 1e-12
relative change of a literal moves the markers as much as a 1 % value error), so every test sequence
is a squeeze that is held and scored only after it has settled. All three changed literals act on
these windows (the thread literal through the settled cap/neck load); no sliding, twisting or
pulling motion is scored.

Frozen calls (stated in the task text): the package imported from an arbitrary directory under a
synthetic name (relative imports); ``world.World(render=False)``; ``World.step(action)`` (46 joint
targets, 0.05 s); ``World.model``/``World.data`` (MuJoCo); bodies ``bottle``, ``cap`` and the shell
segments ``wall_<ring>_<sector>``, read from ``data.xpos``/``data.xmat``; ``World.close()``.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
from pathlib import Path

TASK_ID = 'D11.3'
PACKAGE_DIR = 'src/caesrbench/tasks/d11_3_bottle_task'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D11.3.src'
PIN_FILE = HERE / 'c4_source_trial.json'
MANIFEST = 'manifest.json'
DATA_DIR = 'data/d11_3_bottle_task'
PRIVATE_REL = '.cache/harbor/agentpod/c4-private/src-d113'
MESHES = tuple(f'40_10_link_{n}.stl' for n in ('f1', 'f2', 'f3', 'f4', 'f5', 'g_r', 't1_r', 't3', 't4'))
#: release data files moved (unchanged) into the package directory
MOVED = ('scene.xml', 'model.json') + MESHES
#: package files of the release copied unchanged
PACKAGE_KEPT = ('client.py', 'png.py', 'renderer.py')
#: package files of the trial form (``OVERRIDE_DIR/PACKAGE_DIR``)
PACKAGE_OURS = ('__init__.py', 'contract.py', 'file_client.py', 'native.py', 'native_build.py', 'physics.py',
                'resources.py', 'service.py', 'world.py', 'contact_native.cpp',
                'camera_rig.py', 'gateway.py', 'render_server.py')
#: release package files whose tracked copies differ from the release only in how numbers are written
NUMBER_FORM_ONLY = ('camera_rig.py', 'gateway.py', 'render_server.py')
PACKAGE_FILES = tuple(sorted(PACKAGE_KEPT + PACKAGE_OURS + MOVED))
REQUIRED_FILES = ('__init__.py', 'world.py')
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'interface.json', MANIFEST)
OMIT = (('field_contract.json', 'submission_template.json', 'check_submission.py', 'c4_metric.json',
         f'{PACKAGE_DIR}/parameters.py', f'{PACKAGE_DIR}/field_contract.json', f'{PACKAGE_DIR}/field_api.py',
         f'{PACKAGE_DIR}/submission.py',
         'src/caesrbench/tasks/c4_common/field_contract/__init__.py',
         'src/caesrbench/tasks/c4_common/field_contract/__main__.py',
         'src/caesrbench/tasks/c4_common/field_contract/compat.py')
        + tuple(f'{DATA_DIR}/{n}' for n in MOVED + ('contact_native.cpp',)))
PRIVATE_KEYS = ('modulus', 'body_friction', 'thread_friction')
NOMINAL = (180e6, .55, .18)

#: anchors of the literals in the trial package: file -> [(anchor, template)]
ANCHORS = {
    'physics.py': [('D=180000000.0*0.00085**3/(12*(1-0.46**2))', 'D={E}*0.00085**3/(12*(1-0.46**2))'),
                   ('np.ones((16,16))/16)*1000.0\n', 'np.ones((16,16))/16)*{M}\n'),
                   ('friction=-0.18*abs(flank)', 'friction=-{T}*abs(flank)')],
    'contact_native.cpp': [('friction=-.18*std::abs(flank)', 'friction=-{T}*std::abs(flank)')],
}
WALL_FRICTION = re.compile(r'(<geom name="wall_\d+_\d+" [^>]*friction=")\.55( \.001 \.0001")')
WALL_GEOMS = 64

# --------------------------------------------------------------------------- scoring constants
#: p of S = max(3 p, 0.05 m) = 10 um: the smallest round value for which the TRUTH package with one
#: literal changed by 1e-12 relative still scores >= 97 as a task score (sandbox, 2026-11-13: 97.8 /
#: 97.1 / 97.2 for the three changed literals); every sequence has m >= 20 p (m = 0.57-4.6 mm).
POSITION_FLOOR_M = 1e-5
ERROR_CAP_M = None
#: marker points: (body, offset in the body frame, m)
MARKERS = (('bottle', (0.0, 0.0, 0.0)), ('bottle', (0.045, 0.0, 0.17)), ('bottle', (0.0, 0.045, 0.17)),
           ('cap', (0.0, 0.0, 0.0)), ('cap', (0.03, 0.0, 0.01)), ('cap', (0.0, 0.03, 0.01)),
           ('wall_2_10', (0.0, 0.0, 0.0)), ('wall_1_10', (0.0, 0.0, 0.0)),
           ('wall_3_11', (0.0, 0.0, 0.0)), ('wall_3_6', (0.0, 0.0, 0.0)))
MARKER_POINTS = len(MARKERS)
#: Test sequences (6; 6.0 s each = 120 actions): settled squeezes of the bottle by the lower hand at
#: different finger/thumb combinations and force levels (two with the cap hand also gripping),
#: ramped in during the first 1.0-1.2 s and then held; only the last second (frames 100..120),
#: after everything has settled, is scored. Wall time of the ORIGINAL package per sequence (s,
#: sandbox copy of the release runtime, single-threaded processes, 4 at once; 2026-11-13).
ORIGINAL_SECONDS = (17.7, 18.1, 17.8, 16.5, 20.1, 17.7)
SEQUENCES_SHA256 = '0df9708865f570101b6892ba53382ffbc2ca4273ed095c77b1e8d61b3f20df03'
#: scored windows [first, last) (frame 0 = initial state; trusted side only, not in the sequence file)
WINDOWS = ((100, 121),) * 6
#: the runner's untimed warm-up child (it compiles the native force law): at most this many seconds
RUNNER_WARMUP_SECONDS = 300
#: whole runner call: >= runner_seconds_needed(limits, MAX_PARALLEL, RUNNER_WARMUP_SECONDS) = 604 s
TOTAL_SECONDS_LIMIT = 900
#: the runner runs this many sequence children at once (its JOBS)
MAX_PARALLEL = 4


def sequence_seconds_limits() -> list:
    return [float(max(60, math.ceil(5 * x))) for x in ORIGINAL_SECONDS]


def scored_windows() -> list:
    return [list(w) for w in WINDOWS]


def release():
    from caesrbench.agentpod.tasks.c4_release import release as _rel
    return _rel(TASK_ID)


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache); no override."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / PRIVATE_REL


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --------------------------------------------------------------------------- public form
def public_form(host_dir=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public``."""
    pub = release().public
    overrides = {n: OVERRIDE_DIR / n for n in TEXTS}
    for n in PACKAGE_OURS:
        overrides[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    for n in MOVED:
        overrides[f'{PACKAGE_DIR}/{n}'] = pub / DATA_DIR / n
    for rel, p in overrides.items():
        if not Path(p).is_file() or Path(p).is_symlink():
            raise ValueError(f'{TASK_ID} trial override {rel} missing')
    return overrides, list(OMIT)


def generated_texts() -> dict:
    """``interface.json`` (the release's without the ticket and the change statement) and the hash
    manifest listing exactly the delivered files; a test compares the tracked files with this."""
    from caesrbench.agentpod.tasks import c4_source_trial as st
    rel = release()
    itf = json.loads((rel.public / 'interface.json').read_text())
    for k in ('ticket', 'target_change'):
        itf.pop(k, None)
    # the release's entry binds the official field scoring policy, which does not apply in the trial
    if 'score_binding' in itf:
        itf['score_binding'] = 'The scoring of this trial is described in TASK.md (section 5).'
    out = {'interface.json': json.dumps(itf, indent=2, ensure_ascii=False) + '\n'}
    base = json.loads((rel.public / MANIFEST).read_text())
    for k in ('field_protocol', 'field_contract_sha256'):
        base.pop(k, None)
    overrides, omit = public_form()
    tmp = {k: v for k, v in overrides.items() if k not in (MANIFEST, 'interface.json')}
    man = st.manifest_for(rel.public, tmp, list(omit) + [MANIFEST, 'interface.json'], base, MANIFEST)
    man['files']['interface.json'] = hashlib.sha256(out['interface.json'].encode()).hexdigest()
    man['files'] = dict(sorted(man['files'].items()))
    out[MANIFEST] = json.dumps(man, indent=2) + '\n'
    return out


def write_generated() -> list:
    texts = generated_texts()
    for n, t in texts.items():
        (OVERRIDE_DIR / n).write_text(t)
    return sorted(texts)


# --------------------------------------------------------------------------- packages
def render(files: dict, modulus: float, body_friction: float, thread_friction: float) -> dict:
    """``{name: text}`` of ``physics.py``, ``contact_native.cpp`` and ``scene.xml`` with the three
    literals set (``files``: the trial texts of these three files)."""
    vals = [float(modulus), float(body_friction), float(thread_friction)]
    if not all(math.isfinite(v) and v > 0 for v in vals):
        raise ValueError('finite positive values required')
    E, B, T = (repr(v) for v in vals)
    # membrane term: the release computes (kron * 1000) * (modulus / 180e6); its entries are 0 and
    # 1/16, so kron * (1000 * (modulus / 180e6)) is the same float array (power-of-two scaling)
    M = repr(1000 * (vals[0] / 180e6))
    out = {}
    for name, pairs in ANCHORS.items():
        text = files[name]
        for anchor, tmpl in pairs:
            if text.count(anchor) != 1:
                raise ValueError(f'{name}: anchor occurs {text.count(anchor)} times, not once')
            text = text.replace(anchor, tmpl.format(E=E, T=T, M=M))
        out[name] = text
    xml, n = WALL_FRICTION.subn(lambda m: m.group(1) + B + m.group(2), files['scene.xml'])
    if n != WALL_GEOMS:
        raise ValueError(f'scene.xml: {n} wall friction sites, not {WALL_GEOMS}')
    out['scene.xml'] = xml
    return out


def _assemble(dest, public_root=None) -> Path:
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(dest)
    dest.mkdir(parents=True)
    pub = Path(public_root) if public_root is not None else release().public
    for n in PACKAGE_KEPT:
        shutil.copyfile(pub / PACKAGE_DIR / n, dest / n)
    for n in MOVED:
        shutil.copyfile(pub / DATA_DIR / n, dest / n)
    for n in PACKAGE_OURS:
        shutil.copyfile(OVERRIDE_DIR / PACKAGE_DIR / n, dest / n)
    for p in dest.iterdir():
        p.chmod(0o644)
    return dest


def original_package(host_dir, public_root=None) -> Path:
    """The unmodified trial package (what the agent finds at ``/public/<PACKAGE_DIR>``)."""
    return _assemble(host_dir, public_root)


def private_values(path=None) -> tuple:
    """The hidden case's values (host only; never printed)."""
    data = json.loads(Path(path or release().private_cases).read_text())
    cases = data['cases']
    if len(cases) != 1 or set(cases[0]['parameters']) != set(PRIVATE_KEYS):
        raise ValueError('one private case with the three expected keys required')
    return tuple(float(cases[0]['parameters'][k]) for k in PRIVATE_KEYS)


def variant_package(host_dir, values, public_root=None) -> Path:
    """The trial package with ``values`` = (modulus, wall friction, thread friction) as literals."""
    dest = _assemble(host_dir, public_root)
    texts = render({n: (dest / n).read_text() for n in ('physics.py', 'contact_native.cpp', 'scene.xml')}, *values)
    for n, t in texts.items():
        (dest / n).write_text(t)
    return dest


def truth_package(host_dir, private_file=None, public_root=None) -> Path:
    """The TRUTH package: the trial package with the hidden values as literals."""
    return variant_package(host_dir, private_values(private_file), public_root)


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'd113_sequences.json'


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    want = SEQUENCES_SHA256
    try:
        want = json.loads(PIN_FILE.read_text())['tasks'][TASK_ID]['sequences_sha256']
    except (OSError, KeyError, ValueError):
        pass
    if hashlib.sha256(data).hexdigest() != want:
        raise ValueError(f'{TASK_ID} test sequences differ from their pin')
    return data


def expected_frames() -> list:
    return [len(s['actions']) + 1 for s in json.loads(sequences_bytes())['sequences']]


def resources():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources(cpu='8', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                     memory_mounts={'/dev/shm': 256}, materials_size='2Gi')


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D11.3 (ours; standard library + the runtime's numpy).

    python3 -I -B runner.py --package DIR --sequences FILE --out DIR

Imports the package in DIR under the synthetic name ``d113_sim`` (DIR is the package path; relative
imports work; nothing named caesrbench is needed). First an untimed warm-up child builds
world.World(render=False) once (the package compiles its native force law on first use; a failure
here is only logged). Then every sequence {"actions": [[46 numbers], ...]} runs in its own child
process (at most JOBS at once, each with its own wall-time limit LIMITS[k]): World(render=False),
the marker positions once before the first action and after every World.step(action).
Markers: fixed points (body frame offsets) of the bodies in MARKERS, from data.xpos/data.xmat.
Writes OUT/seq_<k>.f64 (little-endian float64, frames x points x 3) and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, os, subprocess, sys, time

LIMITS = @LIMITS@
MARKERS = @MARKERS@
JOBS = @JOBS@
WARMUP_SECONDS = @WARMUP@


def load(pkg):
    spec = importlib.util.spec_from_file_location('d113_sim', os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules['d113_sim'] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module('d113_sim.world')


def child(pkg, seq, out):
    import numpy as np
    wm = load(pkg)
    w = wm.World(render=False)
    try:
        ids = [int(w.model.body(b).id) for b, _ in MARKERS]
        offs = np.array([o for _, o in MARKERS], dtype=float)

        def markers():
            pos = np.asarray(w.data.xpos, dtype=float)[ids]
            rot = np.asarray(w.data.xmat, dtype=float)[ids].reshape(-1, 3, 3)
            return pos + np.einsum('kij,kj->ki', rot, offs)

        frames = [markers()]
        if seq is not None:
            for a in seq['actions']:
                w.step([float(x) for x in a])
                frames.append(markers())
    finally:
        try:
            w.close()
        except Exception:
            pass
    if out is None:
        return (0, 0)
    arr = np.ascontiguousarray(np.asarray(frames, dtype='<f8'))
    if arr.ndim != 3 or arr.shape[1:] != (len(MARKERS), 3) or not np.isfinite(arr).all():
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
    pkg = os.path.abspath(a.package)
    if a.child is not None:
        if a.child < 0:
            child(pkg, None, None)
            print('WB_TRIAL_CHILD {"warmup": true}')
            return 0
        shape = child(pkg, seqs[a.child], os.path.join(a.out, 'seq_%d.f64' % a.child))
        print('WB_TRIAL_CHILD ' + json.dumps({'frames': shape[0], 'points': shape[1]}))
        return 0
    os.makedirs(a.out, exist_ok=True)
    base = [sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', pkg, '--sequences',
            os.path.abspath(a.sequences), '--out', os.path.abspath(a.out), '--child']
    t0 = time.monotonic()
    warm = subprocess.Popen(base + ['-1'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        warm.wait(timeout=WARMUP_SECONDS)
    except subprocess.TimeoutExpired:
        os.killpg(warm.pid, 9)
        warm.wait()
    warmup = {'exit': warm.returncode, 'seconds': round(time.monotonic() - t0, 3)}
    pending, running, rows = list(range(len(seqs))), [], {}

    def finish(k, p, log, t, status, err, rc):
        seconds = round(time.monotonic() - t, 3)
        log.close()
        name = os.path.join(a.out, 'seq_%d.log' % k)
        tail = open(name, 'rb').read()[-4000:].decode('utf-8', 'replace')
        os.remove(name)
        info = None
        for line in tail.splitlines():
            if line.startswith('WB_TRIAL_CHILD '):
                info = json.loads(line[len('WB_TRIAL_CHILD '):])
        if status == 'ok' and (rc != 0 or info is None):
            status, err = 'failed', (tail.strip().splitlines() or ['exit %s' % rc])[-1][:500]
        if status != 'ok':
            try:
                os.remove(os.path.join(a.out, 'seq_%d.f64' % k))
            except OSError:
                pass
        rows[k] = {'index': k, 'status': status, 'error': err, 'seconds': seconds,
                   'file': 'seq_%d.f64' % k if status == 'ok' else None}

    while pending or running:
        while pending and len(running) < JOBS:
            k = pending.pop(0)
            log = open(os.path.join(a.out, 'seq_%d.log' % k), 'wb')
            p = subprocess.Popen(base + [str(k)], stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            running.append((k, p, log, time.monotonic()))
        time.sleep(0.05)
        for item in list(running):
            k, p, log, t = item
            rc = p.poll()
            if rc is not None:
                running.remove(item)
                finish(k, p, log, t, 'ok', None, rc)
            elif time.monotonic() - t > LIMITS[k]:
                os.killpg(p.pid, 9)
                p.wait()
                running.remove(item)
                finish(k, p, log, t, 'timeout', 'exceeded its wall-time limit of %d s' % LIMITS[k], None)
    with open(os.path.join(a.out, 'result.json'), 'w') as f:
        json.dump({'runner': 'c4-source-trial-d113/1', 'warmup': warmup,
                   'sequences': [rows[k] for k in sorted(rows)]}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@MARKERS@', repr([[b, list(o)] for b, o in MARKERS])).replace(
    '@LIMITS@', repr(sequence_seconds_limits())).replace('@JOBS@', str(MAX_PARALLEL)).replace(
    '@WARMUP@', str(RUNNER_WARMUP_SECONDS))
