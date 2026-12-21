"""D10.3 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

Trial form of ``/public``: the physics of the aircraft moves into its own package ``/public/sim``
(``__init__.py``, ``model.py``, ``wind.py``, ``scene.py``, ``wind_record.json``); ``/public/sdk``
keeps only the rendering bridge, its assets and a client that imports ``sim`` from a directory.
``sim/model.py`` has no parameter class, vector, field list or schema: the ten formerly tunable
aircraft quantities (four rotor thrust coefficients, four motor time constants, two drag
coefficients) are unnamed numeric literals inside ``World.step`` and ``aerodynamic_wrench`` like the
other numbers there; a per-rotor quantity whose four values are equal is written as one literal,
like the scalar coefficients beside it. The truth and original packages are rendered on the host by
replacing exactly three source lines (:data:`ANCHORS`) of the delivered ``sim/model.py``; no release
interpreter runs.
Not delivered: :data:`OMIT_FILES` and the ``src/`` field-contract package.

Wind: the wind is part of each test sequence's definition, not of the judged simulator. The
sequence file carries the public wind record (identical to ``/public/wind_record.json``) and each
sequence its ``wind_time_origin``. :data:`RUNNER` copies the package to a scratch directory, writes
that record as ``wind_record.json`` into the copy (replacing whatever the package holds there),
and passes the origin through ``World.reset(initial)``; submission, truth and original therefore
see the same wind realisation in every sequence.

Frozen calls of the package (stated in the task text): ``sim.model.World()`` (no arguments);
``World.reset(initial)`` with ``initial`` = {position, quaternion_wxyz,
velocity_world_angular_body, motor_rad_s, wind_time_origin}; ``World.step(command)`` advances one
1 ms physics step with four rotor target speeds (rad/s); ``World.data.qpos[:7]`` is the aircraft
position and unit quaternion (wxyz). The package reads its wind from ``wind_record.json`` beside
``model.py``.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

TASK_ID = 'D10.3'
PACKAGE_DIR = 'sim'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D10.3.src'
PIN_FILE = HERE / 'c4_source_trial.json'
# p: position resolution floor of S = max(3p, 0.05 m). The simulator is deterministic double
# precision MuJoCo (a rerun of the same source is bit-identical; a 1e-12 relative change of one
# literal moves the markers by far less than 1e-6 m over a sequence), while the hidden changes move
# the markers by decimetres to metres within seconds; 0.1 mm is far below any physical effect and
# far above floating-point reordering noise.
POSITION_FLOOR_M = 1e-4
STEPS_PER_FRAME = 20                   # 50 Hz commands, 1 ms physics steps
MARKER_OFFSETS = ((0.24, 0.24, 0.04), (-0.24, 0.24, 0.04), (-0.24, -0.24, 0.04), (0.24, -0.24, 0.04),
                  (0.0, 0.0, 0.0))      # the four rotor hubs and the body centre (body frame, m)
MARKER_POINTS = len(MARKER_OFFSETS)
# Per sequence: max(60 s, 5 x the original simulator's wall time). Measured 2026-11-13 on a sandbox
# copy of the release runtime, single process, one thread, six 5.0 s sequences: 1.8-1.9 s each
# (10.9 s for all six), so every limit is the 60 s floor.
ORIGINAL_SECONDS = (1.816, 1.717, 1.867, 1.866, 1.816, 1.866)
SEQUENCE_SECONDS_LIMITS = tuple(max(60, int(5 * s + 0.999)) for s in ORIGINAL_SECONDS)
SEQUENCE_SECONDS_LIMIT = max(SEQUENCE_SECONDS_LIMITS)
# RUNNER starts one child per sequence, all at once (the skeleton calls it without --jobs), so the
# whole runner needs the longest sequence limit plus the skeleton's 120 s margin
# (c4_source_trial.runner_seconds_needed; the runner has no warm-up or build step before the sequences).
MAX_PARALLEL = len(SEQUENCE_SECONDS_LIMITS)
TOTAL_SECONDS_LIMIT = max(SEQUENCE_SECONDS_LIMITS) + 120
PROGRAM_SECONDS_LIMIT = TOTAL_SECONDS_LIMIT
FIELD_COUNT = 10
# release vector order (fields.json of the release); used on the host only
FIELD_KEYS = ([(f'rotor_{i}', 'thrust_coefficient') for i in range(1, 5)]
              + [(f'motor_{i}', 'response_time') for i in range(1, 5)]
              + [('aircraft', 'fore_aft_drag'), ('aircraft', 'lateral_drag')])
# the three lines of sim/model.py that hold the ten values, in vector order (4 + 4 + 2 values). A slot
# '{}' holds one value; a slot '{4}' holds four per-rotor values: ONE literal when they are equal (as
# in the original world, so the delivered source writes them like its other constants) and the array
# 'np.array([a,b,c,d])' only when they differ (possible in the truth package, never delivered).
ANCHORS = (('self.data.ctrl[::2]={4}*self.motor**2', 0, 4),
           ('self.motor=u+(self.motor-u)*np.exp(-self.dt/{4})', 4, 8),
           ('forces_body=-DRAG_WEIGHTS[:,None]*np.array([{},{},0.18])*relative_body*np.abs(relative_body)', 8, 10))

PACKAGE_FROM_TREE = {'wind_record.json': 'wind_record.json'}
# scene.py and wind.py are the release's sdk/scene.py and sdk/wind.py with their number literals in the
# one form of the trial (c4_source_trial --normalize-literals); same values, same program.
PACKAGE_OURS = ('__init__.py', 'model.py', 'scene.py', 'wind.py')
PACKAGE_FILES = tuple(sorted(tuple(PACKAGE_FROM_TREE) + PACKAGE_OURS))
REQUIRED_FILES = ('__init__.py', 'model.py')
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'evidence_manifest.json',
         'manifest.json')
SDK_OURS = ('client.py',)
OMIT_FILES = ('original.json', 'fields.json', 'precision_scales.json', 'field_contract.json', 'check_submission.py',
              'submission_template.json', 'c4_metric.json', 'sdk/contract.py', 'sdk/field_api.py',
              'sdk/field_contract.json', 'sdk/model.py', 'sdk/wind.py', 'sdk/scene.py', 'sdk/wind_record.json',
              'sdk/experiments.json')
OMIT_DIRS = ('src',)
MANIFEST = 'manifest.json'


def release(source=None):
    return _release(source)


def _release(source=None):
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.selection(TASK_ID, source).release


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d103'


# --------------------------------------------------------------------------- source rendering
def _literal(v) -> str:
    v = float(v)
    if v != v or v in (float('inf'), float('-inf')) or v <= 0:
        raise ValueError('values must be finite and strictly positive')
    return repr(v)


def _fill(pattern: str, values) -> str:
    """``pattern`` with ``values`` (exactly the anchor's count) written into its slots."""
    out, vals = [], [float(v) for v in values]
    for k, part in enumerate(pattern.split('{4}')):
        if k:
            group, vals = vals[:4], vals[4:]
            if len(group) != 4:
                raise ValueError('anchor arity')
            out.append(_literal(group[0]) if len(set(group)) == 1
                       else 'np.array([' + ','.join(_literal(v) for v in group) + '])')
        n = part.count('{}')
        if len(vals) < n:
            raise ValueError('anchor arity')
        out.append(part.format(*(_literal(v) for v in vals[:n])))
        vals = vals[n:]
    if vals:
        raise ValueError('anchor arity')
    return ''.join(out)


def render(values, text: str | None = None) -> str:
    """``sim/model.py`` with ``values`` (10 numbers, release vector order) as literals, rendered from
    ``text`` (default: the delivered trial ``sim/model.py``) by replacing the three anchor lines."""
    values = [float(v) for v in values]
    if len(values) != FIELD_COUNT:
        raise ValueError(f'need {FIELD_COUNT} values')
    text = (OVERRIDE_DIR / PACKAGE_DIR / 'model.py').read_text() if text is None else text
    original = _original_from_text(text)
    for pattern, a, b in ANCHORS:
        old = _fill(pattern, original[a:b])
        new = _fill(pattern, values[a:b])
        if text.count(old) != 1:
            raise ValueError('anchor line not found exactly once')
        text = text.replace(old, new)
    return text


def _original_from_text(text: str) -> list:
    """The ten values the anchor lines of ``text`` hold (exact parse of their literals)."""
    import re
    num = r'[0-9.eE+-]+'
    out = []
    for pattern, a, b in ANCHORS:
        rx = re.escape(pattern).replace(re.escape('{}'), f'({num})').replace(
            re.escape('{4}'), rf'(np\.array\(\[{num},{num},{num},{num}\]\)|{num})')
        hits = re.findall(rx, text)
        if len(hits) != 1:
            raise ValueError('anchor line not found exactly once')
        vals = []
        kinds = re.findall(r'\{4\}|\{\}', pattern)
        for kind, slot in zip(kinds, hits[0] if isinstance(hits[0], tuple) else (hits[0],)):
            if slot.startswith('np.array('):
                vals += [float(v) for v in slot[len('np.array(['):-len('])')].split(',')]
            else:
                vals += [float(slot)] * (4 if kind == '{4}' else 1)
        if len(vals) != b - a:
            raise ValueError('anchor arity')
        out += vals
    return out


def original_values(source=None) -> list:
    """The release's public original values (``original.json`` of the release tree, host only)."""
    data = json.loads((_release(source).public / 'original.json').read_text())
    values = [*data['thrust'], *data['motor_tau'], *data['drag']]
    if len(values) != FIELD_COUNT:
        raise ValueError('original.json: expected 10 numbers')
    return [float(v) for v in values]


def truth_values(source=None) -> list:
    """The hidden values: the originals with the private case's records put in (host only)."""
    rel = _release(source)
    case = json.loads((rel.root / 'private' / f'{TASK_ID}.json').read_text())
    cases = case['cases']
    if len(cases) != 1:
        raise ValueError('expected one private case')
    return apply_records(original_values(source), cases[0]['truth']['records'])


def apply_records(values, records) -> list:
    values = [float(v) for v in values]
    for r in records:
        key = (r['element'], r['field'])
        if key not in FIELD_KEYS:
            raise ValueError('a private record names no quantity of the source')
        values[FIELD_KEYS.index(key)] = float(r['estimate'])
    return values


def build_package(host_dir, values, tree, model_text: str | None = None) -> Path:
    """Package directory ``host_dir`` with ``values`` rendered into ``sim/model.py``; ``tree`` is the
    release's public directory (source of the unchanged files)."""
    host_dir = Path(host_dir)
    if host_dir.exists():
        shutil.rmtree(host_dir)
    host_dir.mkdir(parents=True)
    tree = Path(tree)
    for n, rel in PACKAGE_FROM_TREE.items():
        shutil.copyfile(tree / rel, host_dir / n)
    for n in PACKAGE_OURS:
        if n != 'model.py':
            (host_dir / n).write_bytes((OVERRIDE_DIR / PACKAGE_DIR / n).read_bytes())
    (host_dir / 'model.py').write_text(render(values, model_text))
    return host_dir


def truth_package(host_dir, source=None) -> Path:
    """The TRUTH package under ``host_dir`` (trusted side only)."""
    return build_package(host_dir, truth_values(source), _release(source).public)


def original_package(host_dir, source=None) -> Path:
    """The unmodified trial package (identical to the delivered ``/public/sim``)."""
    out = build_package(host_dir, original_values(source), _release(source).public)
    if (out / 'model.py').read_bytes() != (OVERRIDE_DIR / PACKAGE_DIR / 'model.py').read_bytes():
        raise ValueError('rendered original model.py differs from the delivered one')
    return out


# --------------------------------------------------------------------------- public form
def public_form(host_dir=None, source=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public``."""
    public = _release(source).public
    overrides = {n: OVERRIDE_DIR / n for n in TEXTS}
    for n in PACKAGE_OURS:
        overrides[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    for n, rel in PACKAGE_FROM_TREE.items():
        overrides[f'{PACKAGE_DIR}/{n}'] = public / rel
    for n in SDK_OURS:
        overrides[f'sdk/{n}'] = OVERRIDE_DIR / 'sdk' / n
    omit = list(OMIT_FILES)
    for d in OMIT_DIRS:
        omit += sorted(p.relative_to(public).as_posix() for p in (public / d).rglob('*') if p.is_file())
    for rel, p in overrides.items():
        if not Path(p).is_file() or Path(p).is_symlink():
            raise ValueError(f'{TASK_ID} trial override {rel} missing')
    return overrides, omit


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'D10.3_test_sequences.json'


def windows_file() -> Path:
    return private_dir() / 'sequences' / 'D10.3_scored_windows.json'


# six sequences, each 5.0 s (250 commands at 50 Hz; a length that does not depend on the truth);
# the Pod file P/sequences/D10.3_test_sequences.json holds only initial settings, commands and the
# wind record. The scored windows (trusted side only, never delivered to a Pod) are in a second
# private file: [first, last) ending at least 0.2 s before the truth world's first contact, or null.
SEQUENCES_SHA256 = '0a6f6e624057d0cfda07ac59df40af8e30ab305ce9df880e235f1c7acc867b86'
WINDOWS_SHA256 = 'c92fa3450d199ff267f793910ae5c5f5427134be56ef4198281eb365e6994115'
SEQUENCE_COUNT = 6
COMMANDS_PER_SEQUENCE = 250


def pins() -> dict:
    """This task's entry of the shared pin file (empty until the skeleton adds it)."""
    try:
        return json.loads(PIN_FILE.read_text())['tasks'].get(TASK_ID) or {}
    except FileNotFoundError:
        return {}


def sequences_sha256() -> str:
    pinned = pins().get('sequences_sha256')
    if pinned not in (None, SEQUENCES_SHA256):
        raise ValueError(f'{TASK_ID}: {PIN_FILE.name} pins other test sequences than this adapter')
    return SEQUENCES_SHA256


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != sequences_sha256():
        raise ValueError(f'{TASK_ID} test sequences differ from their pin in {PIN_FILE.name}')
    return data


def expected_frames() -> list:
    """Frames per test sequence (commands + 1: the reset state and the state after each command)."""
    seqs = json.loads(sequences_bytes())['sequences']
    return [len(s['commands']) + 1 for s in seqs]


def scored_windows() -> list:
    """Per sequence ``[first, last)`` (frames after the truth world's first contact minus 0.2 s are
    not scored) or None (all frames); trusted side only, from the pinned second private file."""
    data = windows_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != WINDOWS_SHA256:
        raise ValueError(f'{TASK_ID} scored windows differ from their pin')
    wins = json.loads(data)['windows']
    frames = expected_frames()
    if len(wins) != len(frames):
        raise ValueError('one scored window per sequence required')
    out = []
    for w, n in zip(wins, frames):
        if w is not None:
            first, last = int(w[0]), int(w[1])
            if not 0 <= first < last <= n:
                raise ValueError('bad scored window')
            w = [first, last]
        out.append(w)
    return out


def sequence_seconds_limits() -> list:
    return list(SEQUENCE_SECONDS_LIMITS)


def resources():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources(cpu='8', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                     memory_mounts={'/dev/shm': 256}, materials_size='2Gi')


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D10.3 (ours; standard library + the runtime's numpy).

    python3 runner.py --package DIR --sequences FILE --out DIR

DIR is copied to a scratch directory; the sequence file's wind record is written there as
wind_record.json (the wind is part of the sequence definition, identical for every package); the
copy is imported as the package ``sim`` (nothing else of DIR). Each sequence {"initial": {...},
"commands": [[w1, w2, w3, w4], ...] (50 Hz, rad/s)} runs in its own child
process under its own time limit: World(), reset(initial), then per command 20 x step(command) (1 ms
each); marker positions from data.qpos[:7] before the first command and after each command; every
frame is written. Markers: the four rotor hubs (+-0.24, +-0.24, 0.04 m) and the body centre.
Writes OUT/seq_<k>.f64 (little-endian float64, frames x 5 x 3) and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, os, shutil, subprocess, sys, tempfile, time

LIMITS = @LIMITS@
TOTAL = @TOTAL@
STEPS = @STEPS@
OFFSETS = @OFFSETS@


def load(pkg, wind):
    work = tempfile.mkdtemp(prefix='wb-sim-')
    d = os.path.join(work, 'sim')
    shutil.copytree(pkg, d, symlinks=False, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    with open(os.path.join(d, 'wind_record.json'), 'w') as f:
        json.dump(wind, f)
    spec = importlib.util.spec_from_file_location('sim', os.path.join(d, '__init__.py'),
                                                  submodule_search_locations=[d])
    mod = importlib.util.module_from_spec(spec)
    sys.modules['sim'] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module('sim.model')


def child(pkg, wind, seq, out):
    import numpy as np
    model = load(pkg, wind)
    w = model.World()
    w.reset(seq['initial'])
    offsets = np.array(OFFSETS, dtype=float)

    def markers():
        q = np.array(w.data.qpos[:7], dtype=float)
        if q.shape != (7,) or not np.isfinite(q).all():
            raise RuntimeError('non-finite or misshaped aircraft pose')
        a, b, c, d = q[3:] / np.linalg.norm(q[3:])
        rot = np.array([[1 - 2 * (c * c + d * d), 2 * (b * c - a * d), 2 * (b * d + a * c)],
                        [2 * (b * c + a * d), 1 - 2 * (b * b + d * d), 2 * (c * d - a * b)],
                        [2 * (b * d - a * c), 2 * (c * d + a * b), 1 - 2 * (b * b + c * c)]])
        return q[:3] + offsets @ rot.T

    frames = [markers()]
    for u in seq['commands']:
        for _ in range(STEPS):
            w.step(u)
        frames.append(markers())
        if np.abs(frames[-1]).max() > 1e4:
            raise RuntimeError('diverged')
    arr = np.ascontiguousarray(np.asarray(frames, dtype='<f8'))
    if arr.ndim != 3 or arr.shape != (len(seq['commands']) + 1, len(OFFSETS), 3) or not np.isfinite(arr).all():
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
    ap.add_argument('--jobs', type=int, default=0, help='children at a time (0: all)')
    a = ap.parse_args()
    data = json.load(open(a.sequences))
    seqs = data['sequences']
    if a.child is not None:
        shape = child(os.path.abspath(a.package), data['wind_record'], seqs[a.child],
                      os.path.join(a.out, 'seq_%d.f64' % a.child))
        print('WB_TRIAL_CHILD ' + json.dumps({'frames': shape[0], 'points': shape[1]}))
        return 0
    os.makedirs(a.out, exist_ok=True)
    start = time.monotonic()
    jobs = a.jobs if a.jobs > 0 else len(seqs)
    rows = []
    for b in range(0, len(seqs), jobs):
        procs = []
        for k in range(b, min(len(seqs), b + jobs)):
            log = open(os.path.join(a.out, 'seq_%d.log' % k), 'wb')
            p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package,
                                  '--sequences', a.sequences, '--out', a.out, '--child', str(k)],
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            procs.append((k, p, log, time.monotonic()))
        for k, p, log, t0 in procs:
            status, err = 'ok', None
            limit = min(LIMITS[k], TOTAL - (t0 - start))
            try:
                rc = p.wait(timeout=max(1., limit - (time.monotonic() - t0)))
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, 9)
                p.wait()
                rc, status, err = None, 'timeout', 'exceeded %d s' % min(LIMITS[k], TOTAL)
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
        json.dump({'runner': 'c4-source-trial-d103/1', 'sequences': rows}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS))).replace('@TOTAL@', str(TOTAL_SECONDS_LIMIT)) \
   .replace('@STEPS@', str(STEPS_PER_FRAME)).replace('@OFFSETS@', repr(MARKER_OFFSETS))
