"""D10.5 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

The public simulator package ``/public/caesrbench/tasks/d10_5_softgripper_v5`` of the trial form has
no parameter entry: the 18 formerly tunable quantities are numeric literals inside the modelling
code, rendered from the templates ``overrides/D10.5.src-build/{model.py,rollout.cpp}.tmpl`` (never
delivered; placeholders ``@element.field@``): the per-finger rod rigidity and retardation and the
finger/object friction in the MJCF built by ``model.py``, the supply and per-branch valve/orifice
quantities in the C++ stepping loop ``rollout.cpp``. A per-finger quantity with equal values on the
three fingers is one literal like any other number of the expressions (the original package); only
when the values differ (truth) does it become a conditional on the finger index
(``a if i == 0 else b if i == 1 else c`` / ``f==0?a:...``). A multiplier equal to 1 is not written.
Every float literal of the delivered Python and C++ files, also inside strings, is in one form
(``repr`` of the value); ``experiments.py``, ``hardware.py``, ``objects.py`` and ``render.py`` differ
from the release files only in that (:data:`PACKAGE_NORMALIZED`). ``World.step`` (the unused Python reference stepping) and
``World(values=...)``, ``parameters()``, ``ORIGINAL``, ``Client.edit`` and the ``--parameters``
option are removed. Not delivered (:func:`public_form`): ``schema.json``, both
``field_contract.json``, ``schema.py``, ``field_api.py``, ``submission_template.json``,
``check_submission.py``, ``c4_metric.json`` and the field checker package ``caesrbench/tasks/c4_common``.

The agent copies the package to ``/work/submission/sim``, edits it and submits it. The evaluation
runs :data:`RUNNER` (ours) on the private test sequences with the submitted package, the TRUTH
package (the templates rendered on the host with the hidden values of the release's private case;
no release interpreter is run) and the ORIGINAL package.

Frozen calls (the task text states them): ``model.World(fingers=3, fixture='object', dt=0.0001,
object_kind=K, object_mass=M, object_yaw=Y)`` (K in teapot/figurine), ``World.n``,
``World.model.joint('object_free')`` / ``World.model.jnt_qposadr``, and
``native.rollout(world, controls, stride)`` (controls: one row per 0.0001 s step, ``[pump, fill_0..2,
vent_0..2, stage_x, stage_z]``) returning a dict whose ``'qpos'`` is (rows, nq) and ``'tips'`` is
(rows, 3, n, 3), one row every ``stride`` steps including the initial state. The compiled loop is
built by ``native.library()`` with ``g++`` into ``$TMPDIR/d105-softgripper-native/`` (the evaluation
Pods need g++, as the agent's Pod does). :data:`BUILD` runs exactly that compilation through the
package's own ``native.library()`` in the package directory with ``TMPDIR=<package>/.wbtmp``; the
runner gives its children the same ``TMPDIR``, so they load the built library from the (copied)
package directory instead of compiling again; a compile error of a submission is ``build_failed``.
"""
from __future__ import annotations

import hashlib
import json
import re
import shlex
import shutil
from pathlib import Path

TASK_ID = 'D10.5'
PACKAGE_DIR = 'caesrbench/tasks/d10_5_softgripper_v5'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D10.5.src'
BUILD_DIR = HERE / 'overrides' / 'D10.5.src-build'
TEMPLATES = {'model.py': BUILD_DIR / 'model.py.tmpl', 'rollout.cpp': BUILD_DIR / 'rollout.cpp.tmpl'}

# p: position resolution floor of S = max(3p, 0.05 m). The simulator is deterministic in double
# precision (reruns, 1 vs 4 BLAS/OpenMP threads: bit identical; markers are read from double state).
# On the test sequences a 1e-12 relative change of a literal moves the markers by at most ~1e-10 m,
# while the smallest effect of a changed quantity is ~3e-5 m and m is 0.7-1 mm: 1e-6 m sits four
# orders above the arithmetic noise and leaves S = 0.05 m in force. The test sequences keep the
# fingers clear of the object: finger-object contact (the grasp) is chaotic in this model (a 1e-12
# relative change grows to mm..cm marker errors within 0.2 s of contact; measured 2026-11-13).
POSITION_FLOOR_M = 1e-6
DT = 1e-4
STRIDE = 400                           # one marker frame every 0.04 s (the RGB interval)
FINGERS = 3
# markers: per finger the tip site of the last and of the 6th link, and 4 points of the object body
OBJECT_OFFSETS = ((0., 0., 0.), (.03, 0., 0.), (0., .03, 0.), (0., 0., .03))
MARKER_POINTS = 2 * FINGERS + len(OBJECT_OFFSETS)
# Wall time of the ORIGINAL package per test sequence (sandbox, single process, seconds) and the
# per-sequence limit for any package: max(60 s, 5 x that time).
ORIGINAL_SECONDS = (8.4, 8.8, 9.2, 5.7, 5.9, 4.9)
SEQUENCE_SECONDS_LIMITS = tuple(max(60, round(5 * t)) for t in ORIGINAL_SECONDS)
SEQUENCE_SECONDS_LIMIT = max(SEQUENCE_SECONDS_LIMITS)
# The runner starts every sequence's child at once (6 sequences: MAX_PARALLEL = 6 on the Pod's 8 CPUs);
# the whole call needs max(limits) + 120 s = 180 s (c4_source_trial.runner_seconds_needed; the
# compilation is the separate BUILD step, so the runner declares no warm-up); 600 s leaves room for
# interpreter startup.
MAX_PARALLEL = 6
TOTAL_SECONDS_LIMIT = 600
PROGRAM_SECONDS_LIMIT = TOTAL_SECONDS_LIMIT
ERROR_CAP_M = None
SEQUENCES_SHA256 = '49ba9dc93a23a2654534187ca486c34231af57b6e8a94870b2eb9eebfa470fa2'
BUILD_TMP = '.wbtmp'
EVALUATION_PUBLIC_DIRS = ()            # the package needs no public data directory at run time
_BUILD_PY = ("import importlib, importlib.util, os, sys\n"
             "d = os.getcwd()\n"
             "s = importlib.util.spec_from_file_location('d105sim', os.path.join(d, '__init__.py'), "
             "submodule_search_locations=[d])\n"
             "m = importlib.util.module_from_spec(s); sys.modules['d105sim'] = m; s.loader.exec_module(m)\n"
             "print('built', importlib.import_module('d105sim.native').library()._name)\n")
# run in the package directory inside the Pod before the runner (c4_source_trial BUILD)
BUILD = {'cmd': (f'mkdir -p {BUILD_TMP} && TMPDIR="$PWD/{BUILD_TMP}" {RUNTIME_PYTHON} -I -B -c '
                 + shlex.quote(_BUILD_PY)),
         'seconds': 300}

ELEMENT_FIELDS = [('supply', 'pump_gain'), ('supply', 'shutoff_gauge_pa')]
for _i in range(FINGERS):
    ELEMENT_FIELDS += [(f'finger_{_i}', 'bending_rigidity'), (f'finger_{_i}', 'retardation_s'),
                       (f'branch_{_i}', 'inlet_area_m2'), (f'branch_{_i}', 'outlet_area_m2'),
                       (f'branch_{_i}', 'valve_lag_s')]
ELEMENT_FIELDS += [('object', 'finger_friction')]
KEYS = [f'{e}.{f}' for e, f in ELEMENT_FIELDS]
assert len(KEYS) == 18

PACKAGE_FROM_TREE = ('__init__.py', 'pneumatics.py')
# Release files whose only change is the one number form (c4_source_trial.normalize_literals of the
# release file; a test proves it), tracked in OVERRIDE_DIR like the static rewrites.
PACKAGE_NORMALIZED = ('experiments.py', 'hardware.py', 'objects.py', 'render.py')
PACKAGE_OURS = ('native.py', 'sdk.py', *PACKAGE_NORMALIZED)   # static files in OVERRIDE_DIR
PACKAGE_RENDERED = ('model.py', 'rollout.cpp')    # rendered from TEMPLATES (also delivered from OVERRIDE_DIR)
PACKAGE_FILES = tuple(sorted(PACKAGE_FROM_TREE + PACKAGE_OURS + PACKAGE_RENDERED))
REQUIRED_FILES = ('__init__.py', 'model.py', 'native.py', 'rollout.cpp')
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'evidence_manifest.json',
         'package_manifest.json')
MANIFEST = 'package_manifest.json'
OMIT_FILES = ('schema.json', 'field_contract.json', 'submission_template.json', 'check_submission.py', 'c4_metric.json',
              f'{PACKAGE_DIR}/schema.py', f'{PACKAGE_DIR}/field_api.py', f'{PACKAGE_DIR}/field_contract.json')
OMIT_DIRS = ('caesrbench/tasks/c4_common',)


def release(source=None):
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.selection(TASK_ID, source).release


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d105'


# --------------------------------------------------------------------------- source rendering
def literal(v) -> str:
    """Python and C++ literal of a finite positive float (``repr``: shortest round trip)."""
    v = float(v)
    if not (v == v and v not in (float('inf'), float('-inf'))) or v <= 0:
        raise ValueError('values must be finite and positive')
    return repr(v)


# Per-finger groups of the templates: ``(@e_0.f@ if i == 0 else @e_1.f@ if i == 1 else @e_2.f@)`` (Python)
# and ``(f==0?@e_0.f@:f==1?@e_1.f@:@e_2.f@)`` (C++). Equal values render as ONE literal (no per-finger
# expression of equal numbers marks them); different values keep the conditional on the finger index.
_GROUP = {'model.py': (re.compile(r'\(@(\w+)_0\.(\w+)@ if i == 0 else @\1_1\.\2@ if i == 1 else @\1_2\.\2@\)'), 2,
                       lambda a, b, c: f'({a} if i == 0 else {b} if i == 1 else {c})'),
          'rollout.cpp': (re.compile(r'\(f==0\?@(\w+)_0\.(\w+)@:f==1\?@\1_1\.\2@:@\1_2\.\2@\)'), 3,
                          lambda a, b, c: f'(f==0?{a}:f==1?{b}:{c})')}
# ``@*key@``: a multiplier, written ``*<value>`` (nothing when the value is 1: multiplying by 1 is exact).
_FACTOR = re.compile(r'@\*([a-z0-9_]+\.[a-z0-9_]+)@')


def render(name: str, values: dict, template: Path | None = None) -> str:
    """``model.py`` / ``rollout.cpp`` with ``values`` ({'element.field': number}, all 18) as literals."""
    if set(values) != set(KEYS):
        raise ValueError('need exactly the 18 quantities')
    text = Path(template or TEMPLATES[name]).read_text()
    pattern, count, cond = _GROUP[name]

    def group(m):
        lits = [literal(values[f'{m.group(1)}_{i}.{m.group(2)}']) for i in range(FINGERS)]
        return lits[0] if len(set(lits)) == 1 else cond(*lits)
    text, n = pattern.subn(group, text)
    if n != count:
        raise ValueError(f'{name}: expected {count} per-finger groups, found {n}')

    def factor(m):
        v = literal(values[m.group(1)])
        return '' if float(v) == 1.0 else '*' + v
    text, n = _FACTOR.subn(factor, text)
    if n != (1 if name == 'rollout.cpp' else 0):
        raise ValueError(f'{name}: unexpected multiplier placeholders ({n})')
    for k in KEYS:
        text = text.replace(f'@{k}@', literal(values[k]))
    if '@' in text:
        raise ValueError('unrendered placeholder')
    return text


def original_values(source=None) -> dict:
    """The release's public original values (its ``schema.json``, host only)."""
    data = json.loads((release(source).public / 'schema.json').read_text())
    out = {f"{f['element']}.{f['field']}": float(f['original']) for f in data['fields']}
    if set(out) != set(KEYS):
        raise ValueError('schema.json: unexpected quantities')
    return out


def truth_values(source=None) -> dict:
    """The hidden values: the originals with the private case's records put in (host only)."""
    rel = release(source)
    case = json.loads((rel.root / 'private' / f'{TASK_ID}.json').read_text())
    cases = case['cases']
    if len(cases) != 1:
        raise ValueError('expected one private case')
    values = original_values(source)
    for r in cases[0]['truth']['records']:
        key = f"{r['element']}.{r['field']}"
        if key not in values:
            raise ValueError('a private record names no quantity of the templates')
        values[key] = float(r['estimate'])
    return values


def build_package(host_dir, values: dict, tree: Path) -> Path:
    """Package directory ``host_dir`` (fresh): unchanged files from ``tree`` (the release's package
    directory), our static rewrites, and the two templates rendered with ``values``."""
    host_dir = Path(host_dir)
    if host_dir.exists():
        shutil.rmtree(host_dir)
    host_dir.mkdir(parents=True)
    for n in PACKAGE_FROM_TREE:
        shutil.copyfile(Path(tree) / n, host_dir / n)
    for n in PACKAGE_OURS:
        shutil.copyfile(OVERRIDE_DIR / PACKAGE_DIR / n, host_dir / n)
    for n in PACKAGE_RENDERED:
        (host_dir / n).write_text(render(n, values))
    return host_dir


def truth_package(host_dir, source=None) -> Path:
    """The TRUTH package under ``host_dir`` (trusted side only)."""
    return build_package(host_dir, truth_values(source), release(source).public / PACKAGE_DIR)


def original_package(host_dir, source=None) -> Path:
    """The unmodified trial package (identical to the delivered ``/public`` package)."""
    out = build_package(host_dir, original_values(source), release(source).public / PACKAGE_DIR)
    for n in PACKAGE_RENDERED:
        if (out / n).read_bytes() != (OVERRIDE_DIR / PACKAGE_DIR / n).read_bytes():
            raise ValueError(f'rendered original {n} differs from the delivered one')
    return out


# --------------------------------------------------------------------------- public form
def delivered_files(source=None, with_manifest: bool = True) -> dict:
    """``{relpath: host file}`` of the trial ``/public`` exactly as delivered."""
    overrides, omit = public_form(source=source)
    public = release(source).public
    out = {p.relative_to(public).as_posix(): p for p in sorted(public.rglob('*'))
           if p.is_file() and not p.is_symlink() and p.relative_to(public).as_posix() not in set(omit)}
    out.update(overrides)
    if not with_manifest:
        out.pop(MANIFEST, None)
    return out


def manifest(source=None) -> dict:
    """The trial ``package_manifest.json``: the release's, without the field-contract keys, with
    ``files`` = sha256 of every delivered file (the tracked override is generated from this)."""
    base = json.loads((release(source).public / MANIFEST).read_text())
    for k in ('field_protocol', 'field_contract_sha256'):
        base.pop(k, None)
    base['files'] = {rel: hashlib.sha256(Path(p).read_bytes()).hexdigest()
                     for rel, p in sorted(delivered_files(source, with_manifest=False).items())}
    base['trial'] = 'submit the modified simulator source'
    return base


def write_manifest(source=None) -> Path:
    path = OVERRIDE_DIR / MANIFEST
    path.write_text(json.dumps(manifest(source), indent=2, sort_keys=True) + '\n')
    return path


def public_form(host_dir=None, source=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public``."""
    overrides = {n: OVERRIDE_DIR / n for n in TEXTS}
    for n in PACKAGE_OURS + PACKAGE_RENDERED:
        overrides[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    public = release(source).public
    omit = list(OMIT_FILES)
    for d in OMIT_DIRS:
        omit += sorted(p.relative_to(public).as_posix() for p in (public / d).rglob('*') if p.is_file())
    for rel, p in overrides.items():
        if not Path(p).is_file() or Path(p).is_symlink():
            raise ValueError(f'{TASK_ID} trial override {rel} missing')
    return overrides, omit


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'D10.5_test_sequences.json'


def sequences_sha256() -> str:
    return SEQUENCES_SHA256


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != sequences_sha256():
        raise ValueError(f'{TASK_ID} test sequences differ from their pin')
    return data


def frames_of(seq: dict) -> int:
    steps = round(seq['duration_s'] / DT)
    if steps % STRIDE or abs(steps * DT - seq['duration_s']) > 1e-9:
        raise ValueError('duration must be a whole number of frames')
    return steps // STRIDE + 1


def expected_frames() -> list:
    """Frames per test sequence (initial state + one per 0.04 s), from the pinned sequence file."""
    return [frames_of(s) for s in json.loads(sequences_bytes())['sequences']]


def scored_windows() -> list:
    """Scored frame window per test sequence: None (all frames). The sequences keep the fingers clear
    of the object, so no window is needed; the delivered sequence bytes hold only controls and
    initial settings (lengths are scripted, not derived from any world's behaviour)."""
    return [None] * len(SEQUENCE_SECONDS_LIMITS)


def sequence_seconds_limits() -> list:
    return list(SEQUENCE_SECONDS_LIMITS)


def resources():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources(cpu='8', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                     memory_mounts={'/dev/shm': 256}, materials_size='2Gi')


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D10.5 (ours; standard library + the runtime's numpy).

    python3 runner.py --package DIR --sequences FILE --out DIR

DIR is imported as the package ``d105sim`` (spec_from_file_location on DIR/__init__.py with DIR as
its search location; the package's modules use relative imports). For each sequence
{"object": {"kind", "mass", "yaw"}, "duration_s", "channels": 9 x {"t": [...], "v": [...],
"hold": bool}} in its own child process (own time limit; children run in parallel) the runner
builds d105sim.model.World(fingers=3, fixture='object', dt=0.0001, object_kind, object_mass,
object_yaw), expands the controls to one row per 0.0001 s step (piecewise linear, or zero-order
hold), calls d105sim.native.rollout(world, controls, 400) once and takes from its result 'tips'
(rows, 3, n, 3) and 'qpos' (rows, nq) the markers: per finger the tip sites of links n-1 and
n//2-1, and four points of the object body (origin and +3 cm along x, y, z) from the
'object_free' joint's position and quaternion. TMPDIR of the children is DIR/.wbtmp, where the
adapter's BUILD step has compiled the stepping loop (native.library(); compiled on first use if absent). Writes OUT/seq_<k>.f64 (little-endian float64, frames x 10 x 3)
and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, os, subprocess, sys, time

LIMITS = @LIMITS@
TOTAL = @TOTAL@
DT = 1e-4
STRIDE = 400
OFFSETS = ((0., 0., 0.), (.03, 0., 0.), (0., .03, 0.), (0., 0., .03))


def load(pkg):
    spec = importlib.util.spec_from_file_location('d105sim', os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules['d105sim'] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module('d105sim.model'), importlib.import_module('d105sim.native')


def controls(seq):
    import numpy as np
    steps = round(seq['duration_s'] / DT)
    if steps % STRIDE or steps <= 0:
        raise ValueError('duration is not a whole number of frames')
    t = np.arange(steps) * DT
    u = np.zeros((steps, 9))
    chans = seq['channels']
    if len(chans) != 9:
        raise ValueError('need 9 control channels')
    for c, ch in enumerate(chans):
        tk = np.asarray(ch['t'], dtype=float)
        vk = np.asarray(ch['v'], dtype=float)
        if ch.get('hold'):
            u[:, c] = vk[np.clip(np.searchsorted(tk, t, side='right') - 1, 0, len(vk) - 1)]
        else:
            u[:, c] = np.interp(t, tk, vk)
    return u


def quat_rot(q):
    import numpy as np
    w, x, y, z = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    n = np.sqrt(w * w + x * x + y * y + z * z)
    w, x, y, z = w / n, x / n, y / n, z / n
    return np.stack([np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)], -1),
                     np.stack([2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)], -1),
                     np.stack([2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)], -1)], -2)


def child(pkg, seq, out):
    import numpy as np
    model, native = load(pkg)
    o = seq['object']
    w = model.World(fingers=3, fixture='object', dt=DT, object_kind=o['kind'], object_mass=float(o['mass']),
                    object_yaw=float(o['yaw']))
    u = controls(seq)
    r = native.rollout(w, u, STRIDE)
    tips = np.asarray(r['tips'], dtype=float)
    n = int(w.n)
    adr = int(w.model.jnt_qposadr[w.model.joint('object_free').id])
    q = np.asarray(r['qpos'], dtype=float)[:, adr:adr + 7]
    rot = quat_rot(q[:, 3:7])
    obj = q[:, None, 0:3] + np.einsum('fij,pj->fpi', rot, np.asarray(OFFSETS))
    arr = np.concatenate([tips[:, :, n - 1, :], tips[:, :, n // 2 - 1, :], obj], axis=1)
    arr = np.ascontiguousarray(arr, dtype='<f8')
    want = len(u) // STRIDE + 1
    if arr.ndim != 3 or arr.shape != (want, 10, 3) or not np.isfinite(arr).all():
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
    if len(LIMITS) != len(seqs):
        raise SystemExit('the runner limits do not match the sequence file')
    os.makedirs(a.out, exist_ok=True)
    tmp = os.path.join(os.path.abspath(a.package), '.wbtmp')
    os.makedirs(tmp, exist_ok=True)
    env = dict(os.environ, TMPDIR=tmp, PYTHONDONTWRITEBYTECODE='1')
    procs = []
    start = time.monotonic()
    for k in range(len(seqs)):
        log = open(os.path.join(a.out, 'seq_%d.log' % k), 'wb')
        p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package,
                              '--sequences', a.sequences, '--out', a.out, '--child', str(k)],
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        procs.append((k, p, log, time.monotonic()))
    rows = []
    for k, p, log, t0 in procs:
        status, err = 'ok', None
        left = min(LIMITS[k] - (time.monotonic() - t0), TOTAL - (time.monotonic() - start))
        try:
            rc = p.wait(timeout=max(1., left))
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, 9)
            p.wait()
            rc, status, err = None, 'timeout', 'exceeded %d s' % LIMITS[k]
        seconds = round(time.monotonic() - t0, 3)
        log.close()
        tail = open(os.path.join(a.out, 'seq_%d.log' % k), 'rb').read()[-4000:].decode('utf-8', 'replace')
        info = None
        for line in tail.splitlines():
            if line.startswith('WB_TRIAL_CHILD '):
                info = json.loads(line[len('WB_TRIAL_CHILD '):])
        if status == 'ok' and (rc != 0 or info is None):
            status, err = 'failed', (tail.strip().splitlines() or ['exit %s' % rc])[-1][:500]
        if status != 'ok' and os.path.exists(os.path.join(a.out, 'seq_%d.f64' % k)):
            os.remove(os.path.join(a.out, 'seq_%d.f64' % k))
        rows.append({'index': k, 'status': status, 'error': err, 'seconds': seconds,
                     'frames': (info or {}).get('frames'), 'points': (info or {}).get('points'),
                     'file': 'seq_%d.f64' % k if status == 'ok' else None})
        os.remove(os.path.join(a.out, 'seq_%d.log' % k))
    with open(os.path.join(a.out, 'result.json'), 'w') as f:
        json.dump({'runner': 'c4-source-trial-d105/1', 'sequences': rows}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS))).replace('@TOTAL@', str(TOTAL_SECONDS_LIMIT))
