"""D10.2 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

The public simulator package ``/public/caesrbench/tasks/d10_2_sweeper_v5`` of the trial form has no
parameter entry: ``World(sequence)`` and ``model.scene_xml(sequence)`` take no physical values, and
the 41 formerly tunable quantities of the release (its ``original_parameters.json`` order, kept here
in :data:`FIELD_KEYS` on the host only) are numeric literals inside ``model.py`` (XML attributes,
the bristle loop, the per-object branches of ``_shape_parts`` next to the collision geometry, and the
object masses in the release's own ``base + step x index`` form in ``scene_xml``) and ``world.py``
(the servo's lag array and its torque bound; the servo gains are exactly one in the original and
appear only as the absence of a multiplier). Both files are rendered from
``overrides/D10.2.src-build/{model,world}.py.tmpl`` (placeholders ``@P<k>@`` and ``@MASS@``, see
:func:`render`; the templates are never delivered). Every number of every Python file of the delivered
package is written in one form (``repr``): ``blender_render.py`` and ``render_backend.py`` are
delivered as tracked copies of the release files that differ only in the way numbers are written.
Not delivered (:func:`public_form`): ``original_parameters.json``,
``schema.json``, ``field_contract.json``, ``submission_template.json``, ``check_submission.py``,
``c4_metric.json`` (the official scoring policy; it does not apply to the trial), the
package's ``schema.py``, ``field_api.py`` and ``field_contract.json``, and the shared
``caesrbench/tasks/c4_common`` field-contract package. ``cli.py`` loses its ``check`` subcommand and
``--parameters``.

The agent copies the package directory to ``/work/submission/sim``, edits it and submits it. The
evaluation runs :data:`RUNNER` (ours) on the private test sequences with the submission, the TRUTH
package (the templates rendered with the hidden values on the host, from the release's private
case; no release interpreter is run) and the ORIGINAL package.

Frozen calls (the task text states them): ``world.World(sequence)`` with ``sequence`` one of
``'s01'``, ``'s02'``, ``'s03'`` (the three public construction poses; reset and 0.6 s settling inside),
``World.step(action)`` (one 20 ms control interval; ``action`` = 3 speed targets), ``World.model``
/ ``World.data`` (MuJoCo ``MjModel``/``MjData``: ``model.body(name).id``, ``data.xpos``,
``data.xmat``) for the bodies ``brush`` and ``object_A`` .. ``object_J``, and ``World.close()``.

Chaos: after the brush first touches the debris the motion is chaotic. Every sequence runs a uniform
5 s (250 control steps, 251 frames; its length does not depend on the truth), but only a window from
frame 0 to shortly after the first contacts is scored: it ends at the frame where a 1e-12 relative
perturbation of one literal of the truth first moves a marker by more than 1e-6 m. The windows are
kept in a SECOND private file (:func:`trusted_file`, pinned by :data:`TRUSTED_SHA256`) that never
leaves the host; the sequence file sent to the program Pod holds only start poses and actions. Each
point and frame error is clipped at :data:`ERROR_CAP_M`.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
from pathlib import Path

TASK_ID = 'D10.2'
MODULE = 'd10_2_sweeper_v5'
PACKAGE_DIR = f'caesrbench/tasks/{MODULE}'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D10.2.src'
BUILD_DIR = HERE / 'overrides' / 'D10.2.src-build'
TEMPLATES = ('model.py', 'world.py')
# sha256 of the private sequence file (kept here, not in the shared c4_source_trial.json)
SEQUENCES_SHA256 = '01b30731db948156d90f05bb1a8b5e2e61af3bdb1d45436f9026bfd40999ac10'
# sha256 of the second private file (scored windows; host only)
TRUSTED_SHA256 = '7ef00572e3509c2acd34c6a9f79f1b123cffea69fa7e52a28424fdb95175b829'

# p: the simulator state is double precision and deterministic (bit identical reruns, independent of
# BLAS threads); the windows end where a 1e-12 relative perturbation of a literal first moves a marker
# by 1e-6 m, so arithmetic-reordering noise stays below 1e-6 m inside them. The unmodified source's
# mean error m inside these short windows is only 0.07 .. 8 mm, so p must be small for S = 0.05 m to
# hold: 3 p = 3 um is below 0.05 m on every sequence.
POSITION_FLOOR_M = 1e-6
# Per point and frame, the error is clipped at 0.1 m before averaging: debris that is knocked away
# along a different path counts as fully wrong, not as wrong by its whole travel.
ERROR_CAP_M = 0.10
MARKER_POINTS = 12
# the runner starts at most this many sequence children at a time (rendered into RUNNER as PAR)
MAX_PARALLEL = 4
# per-sequence wall-time limit: max(60 s, 5 x the original simulator's single-process wall time,
# measured on the sandbox: 2.3 .. 2.9 s per 5 s sequence, 30.9 s for all 12, so the 60 s floor applies);
# rendered into RUNNER; TOTAL_SECONDS_LIMIT bounds the run and must be at least the limits, MAX_PARALLEL
# at a time, plus 120 s (12 x 60 s, 4 at a time: 300 s)
LIMIT_FLOOR_S = 60
LIMIT_FACTOR = 5
SEQUENCE_SECONDS_LIMITS = (60.0,) * 12
TOTAL_SECONDS_LIMIT = 900
STARTS = ('s01', 's02', 's03')
BODIES = ('brush',) + tuple(f'object_{c}' for c in 'ABCDEFGHIJ')
# release order of the 41 formerly tunable quantities (host only; places the private records)
FIELD_KEYS = ['brush.bending_stiffness', 'brush.bending_damping', 'brush.strand_mass', 'brush.drive_gain',
              'brush.torque_limit', 'brush.motor_loss', 'brush.motor_lag', 'brush.hub_inertia',
              'left_wheel.drive_gain', 'right_wheel.drive_gain', 'chassis.mass']
for _c in 'ABCDEFGHIJ':
    FIELD_KEYS += [f'object_{_c}.mass', f'object_{_c}.floor_friction', f'object_{_c}.brush_friction']
FIELD_COUNT = len(FIELD_KEYS)
assert FIELD_COUNT == 41

# package files: rendered (model.py, world.py), ours (cli.py; the two renderer files are the release's
# with numbers written in the one form, NORMALISED), copied from the release tree unchanged
NORMALISED = ('blender_render.py', 'render_backend.py')
PACKAGE_OURS = ('cli.py',) + NORMALISED
PACKAGE_FROM_TREE = ('__init__.py', 'scene_export.py',
                     'assets/SOURCES.txt', 'assets/laminate_floor_03.png', 'assets/white_plaster_02.png')
PACKAGE_FILES = tuple(sorted(PACKAGE_FROM_TREE + PACKAGE_OURS + TEMPLATES))
REQUIRED_FILES = ('__init__.py', 'model.py', 'world.py')
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'evidence_manifest.json',
         'package_manifest.json')
MANIFEST = 'package_manifest.json'
OMIT_FILES = ('original_parameters.json', 'schema.json', 'field_contract.json', 'submission_template.json',
              'check_submission.py', 'c4_metric.json', f'{PACKAGE_DIR}/schema.py', f'{PACKAGE_DIR}/field_api.py',
              f'{PACKAGE_DIR}/field_contract.json')
OMIT_DIRS = ('caesrbench/tasks/c4_common',)


def _release(source=None):
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.selection(TASK_ID, source).release


release = _release


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d102'


# --------------------------------------------------------------------------- source rendering
# Three kinds of slots are not plain ``@P<k>@`` placeholders:
# - the ten object masses (MASS_SLOTS): ``@MASS@`` in ``scene_xml`` becomes the release's own form
#   ``mass=0.024+0.002*(i%4)`` (the "base + step x index" form the file also uses for fixed geometry)
#   when all ten values equal it exactly, else a per-object tuple of literals (truth packages only);
# - the three servo gains (GAIN_SLOTS): the delivered servo has no multiplier (the original gains are
#   exactly 1.0, and x * 1.0 == x in IEEE arithmetic); a gain that differs from 1.0 is written in as a
#   multiplier at the exact place the release multiplied (GAIN_ANCHORS), only then.
MASS_SLOTS = tuple(range(11, 41, 3))
MASS_FORM = 'mass=0.024+0.002*(i%4)'
GAIN_SLOTS = (8, 9, 3)                                      # left wheel, right wheel, brush
GAIN_ANCHORS = ('            desired = np.clip(', '            desired[2] = np.clip(')
SPECIAL_SLOTS = frozenset(MASS_SLOTS + GAIN_SLOTS)


def literal(v) -> str:
    v = float(v)
    if not math.isfinite(v) or v <= 0:
        raise ValueError('values must be finite and strictly positive')
    return repr(v)


def _mass_text(values) -> str:
    masses = [values[k] for k in MASS_SLOTS]
    if masses == [0.024 + 0.002 * (i % 4) for i in range(len(MASS_SLOTS))]:
        return MASS_FORM
    return 'mass=(' + ', '.join(literal(m) for m in masses) + ')[i]'


def _with_gains(text, values) -> str:
    """The world source with the gain multipliers that differ from 1.0 written in (exactly once each)."""
    left, right, brush = (values[k] for k in GAIN_SLOTS)
    for v in (left, right, brush):
        literal(v)
    edits = []
    if (left, right) != (1.0, 1.0):      # element 2 of this vector is overwritten by the brush line below
        edits.append((GAIN_ANCHORS[0], f'            desired = np.array([{literal(left)}, {literal(right)}, 1.0])*np.clip('))
    if brush != 1.0:
        edits.append((GAIN_ANCHORS[1], f'            desired[2] = {literal(brush)}*np.clip('))
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError(f'gain anchor {old.strip()!r} must occur exactly once')
        text = text.replace(old, new)
    return text


def render(values, build_dir=None) -> dict:
    """``{'model.py': text, 'world.py': text}`` with ``values`` (41 numbers, :data:`FIELD_KEYS`
    order) as ``repr`` literals; masses and gains as described at :data:`MASS_SLOTS`."""
    values = [float(v) for v in values]
    if len(values) != FIELD_COUNT:
        raise ValueError(f'need {FIELD_COUNT} values')
    out = {}
    for name in TEMPLATES:
        text = (Path(build_dir or BUILD_DIR) / f'{name}.tmpl').read_text()
        for i in reversed(range(FIELD_COUNT)):             # @P40@ before @P4@
            if i not in SPECIAL_SLOTS:
                text = text.replace(f'@P{i}@', literal(values[i]))
        if name == 'model.py':
            if text.count('@MASS@') != 1:
                raise ValueError('model template: @MASS@ must occur exactly once')
            text = text.replace('@MASS@', _mass_text(values))
        else:
            text = _with_gains(text, values)
        if '@P' in text or '@MASS@' in text:
            raise ValueError('unrendered placeholder')
        out[name] = text
    return out


def original_values(source=None) -> list:
    data = json.loads((_release(source).public / 'original_parameters.json').read_text())
    if list(data) != FIELD_KEYS:
        raise ValueError('original_parameters.json: unexpected keys or order')
    return [float(data[k]) for k in FIELD_KEYS]


def truth_values(source=None) -> list:
    """The hidden values: the originals with the private case's records put in (host only)."""
    rel = _release(source)
    cases = json.loads((rel.root / 'private' / f'{TASK_ID}.json').read_text())['cases']
    if len(cases) != 1:
        raise ValueError('expected one private case')
    values = original_values(source)
    for r in cases[0]['truth']['records']:
        key = f"{r['element']}.{r['field']}"
        if key not in FIELD_KEYS:
            raise ValueError('a private record names no quantity of the template')
        values[FIELD_KEYS.index(key)] = float(r['estimate'])
    return values


def build_package(host_dir, values, tree, override_dir=None, build_dir=None) -> Path:
    """The package (rendered with ``values``) under ``host_dir``; ``tree`` is the release package."""
    host_dir, tree = Path(host_dir), Path(tree)
    if host_dir.exists():
        shutil.rmtree(host_dir)
    for n in PACKAGE_FROM_TREE:
        (host_dir / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tree / n, host_dir / n)
    for n in PACKAGE_OURS:
        shutil.copyfile(Path(override_dir or OVERRIDE_DIR) / PACKAGE_DIR / n, host_dir / n)
    for n, text in render(values, build_dir).items():
        (host_dir / n).write_text(text)
    return host_dir


def truth_package(host_dir, source=None) -> Path:
    """The TRUTH package under ``host_dir`` (trusted side only)."""
    return build_package(host_dir, truth_values(source), _release(source).public / PACKAGE_DIR)


def original_package(host_dir, source=None) -> Path:
    """The unmodified trial package (identical to the delivered package)."""
    out = build_package(host_dir, original_values(source), _release(source).public / PACKAGE_DIR)
    for n in TEMPLATES:
        if (out / n).read_bytes() != (OVERRIDE_DIR / PACKAGE_DIR / n).read_bytes():
            raise ValueError(f'rendered original {n} differs from the delivered one')
    return out


# --------------------------------------------------------------------------- public form
def public_form(host_dir=None, source=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public``."""
    overrides = {n: OVERRIDE_DIR / n for n in TEXTS}
    for n in PACKAGE_OURS + TEMPLATES:
        overrides[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    public = _release(source).public
    omit = list(OMIT_FILES)
    for d in OMIT_DIRS:
        omit += sorted(p.relative_to(public).as_posix() for p in (public / d).rglob('*') if p.is_file())
    for rel, p in overrides.items():
        if not Path(p).is_file() or Path(p).is_symlink():
            raise ValueError(f'{TASK_ID} trial override {rel} missing')
    return overrides, omit


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'D10.2_test_sequences.json'


def sequences_sha256() -> str:
    return SEQUENCES_SHA256


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != sequences_sha256():
        raise ValueError(f'{TASK_ID} test sequences differ from their pin SEQUENCES_SHA256')
    return data


def _sequences() -> list:
    return json.loads(sequences_bytes())['sequences']


def expected_frames() -> list:
    """Frames per test sequence: the state after construction plus one per action."""
    return [len(s['actions']) + 1 for s in _sequences()]


def trusted_file() -> Path:
    return private_dir() / 'sequences' / 'D10.2_trusted.json'


def scored_windows() -> list:
    """Scored ``[first, last)`` frames per test sequence (second private file, host only)."""
    data = trusted_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != TRUSTED_SHA256:
        raise ValueError(f'{TASK_ID} scored windows differ from their pin TRUSTED_SHA256')
    wins = [[int(w[0]), int(w[1])] for w in json.loads(data)['windows']]
    if len(wins) != len(SEQUENCE_SECONDS_LIMITS):
        raise ValueError('one scored window per sequence is required')
    return wins


def sequence_seconds_limits() -> list:
    """Wall-time limit (s) per test sequence: max(60, 5 x the original simulator's time)."""
    if len(_sequences()) != len(SEQUENCE_SECONDS_LIMITS):
        raise ValueError('one limit per sequence is required')
    return list(SEQUENCE_SECONDS_LIMITS)


def limit_for(original_seconds: float) -> float:
    return float(max(LIMIT_FLOOR_S, math.ceil(LIMIT_FACTOR * original_seconds)))


def resources():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources(cpu='8', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                     memory_mounts={'/dev/shm': 256}, materials_size='2Gi')


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D10.2 (ours; standard library + the runtime's numpy).

    python3 runner.py --package DIR --sequences FILE --out DIR

Imports the simulator package in DIR under the name ``wb_trial_sim`` (DIR is the package directory
itself; its relative imports resolve inside DIR; nothing else of DIR is put on sys.path) and, for each
sequence {"start": "s01|s02|s03", "actions": [[left, right, brush], ...]}, in its own child process
(at most @PAR@ at a time; OMP/MKL/OPENBLAS threads 1; wall-time limit LIMITS[k] s from the child's
start; total limit @TOTAL@ s):
world.World(start), frame 0 = the state after construction, frame i = after the i-th
World.step(action); every frame is written. Markers (12): two hub-rim points of the
body "brush" (local +-0.035, 0, 0) and one point of each body object_A .. object_J (local 0.03, 0, 0),
world position = data.xpos[id] + data.xmat[id] @ offset. No rendering.
Writes OUT/seq_<k>.f64 (little-endian float64, frames x 12 x 3) and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, os, subprocess, sys, time

PAR = @PAR@
TOTAL = @TOTAL@
LIMITS = @LIMITS@
BODIES = @BODIES@
OFFSETS = [(.035, 0., 0.), (-.035, 0., 0.)] + [(.03, 0., 0.)] * 10
OWNER = [0, 0] + list(range(1, 11))


def load(pkg):
    spec = importlib.util.spec_from_file_location('wb_trial_sim', os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules['wb_trial_sim'] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module('wb_trial_sim.world')


def child(pkg, seq, out):
    import numpy as np
    wm = load(pkg)
    w = wm.World(str(seq['start']))
    try:
        ids = [w.model.body(n).id for n in BODIES]
        own = [ids[k] for k in OWNER]
        off = np.array(OFFSETS, dtype=float)

        def markers():
            pos = np.asarray(w.data.xpos, dtype=float)[own]
            rot = np.asarray(w.data.xmat, dtype=float)[own].reshape(-1, 3, 3)
            return pos + np.einsum('kij,kj->ki', rot, off)

        frames = [markers()]
        for a in seq['actions']:
            w.step(np.asarray(a, dtype=float))
            frames.append(markers())
    finally:
        try:
            w.close()
        except Exception:
            pass
    arr = np.ascontiguousarray(np.asarray(frames, dtype='<f8'))
    if arr.ndim != 3 or arr.shape != (len(seq['actions']) + 1, 12, 3) or not np.isfinite(arr).all():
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
    env = dict(os.environ, OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    t_start = time.monotonic()
    rows = [None] * len(seqs)
    pending, running = list(range(len(seqs))), []

    def finish(k, p, log, t0, status, err, rc):
        seconds = round(time.monotonic() - t0, 3)
        log.close()
        path = os.path.join(a.out, 'seq_%d.log' % k)
        tail = open(path, 'rb').read()[-4000:].decode('utf-8', 'replace')
        info = None
        for line in tail.splitlines():
            if line.startswith('WB_TRIAL_CHILD '):
                info = json.loads(line[len('WB_TRIAL_CHILD '):])
        if status == 'ok' and (rc != 0 or info is None):
            status, err = 'failed', (tail.strip().splitlines() or ['exit %s' % rc])[-1][:500]
        rows[k] = {'index': k, 'status': status, 'error': err, 'seconds': seconds,
                   'frames': (info or {}).get('frames'), 'points': (info or {}).get('points'),
                   'file': 'seq_%d.f64' % k if status == 'ok' else None}
        os.remove(path)

    while pending or running:
        while pending and len(running) < PAR and time.monotonic() - t_start < TOTAL:
            k = pending.pop(0)
            log = open(os.path.join(a.out, 'seq_%d.log' % k), 'wb')
            p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package,
                                  '--sequences', a.sequences, '--out', a.out, '--child', str(k)],
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env)
            running.append((k, p, log, time.monotonic()))
        if pending and not running:
            for k in pending:
                rows[k] = {'index': k, 'status': 'timeout', 'error': 'total limit %d s reached' % TOTAL,
                           'seconds': 0.0, 'frames': None, 'points': None, 'file': None}
            pending = []
        still = []
        for k, p, log, t0 in running:
            rc = p.poll()
            now = time.monotonic()
            over = now - t0 > float(LIMITS[k])
            over_total = now - t_start > TOTAL
            if rc is None and (over or over_total):
                try:
                    os.killpg(p.pid, 9)
                except OSError:
                    pass
                p.wait()
                finish(k, p, log, t0, 'timeout',
                       'exceeded %s s' % (LIMITS[k] if over else 'the total %d' % TOTAL), None)
            elif rc is None:
                still.append((k, p, log, t0))
            else:
                finish(k, p, log, t0, 'ok', None, rc)
        running = still
        if running:
            time.sleep(0.05)
    with open(os.path.join(a.out, 'result.json'), 'w') as f:
        json.dump({'runner': 'c4-source-trial-d102/1', 'sequences': rows}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@PAR@', str(MAX_PARALLEL)).replace('@TOTAL@', str(TOTAL_SECONDS_LIMIT)).replace('@BODIES@', repr(BODIES))\
    .replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS)))
