"""D10.1 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

Trial form of /public: the simulator package ``src/caesrbench/tasks/d10_1_workbench`` has no
parameter entry and no list of tunable quantities. Every quantity of the former 33-entry parameter
dictionary is an ordinary numeric literal in ``model.py`` (the gripper force-limit scale also in
``runtime.py``). Both files are rendered from templates in ``overrides/D10.1.src-build/`` (never
delivered) whose placeholders mark those literals:

    @@v:NAME:BASE@@          value                     (default: BASE as written)
    @@n:NAME:BASE@@          negated value             (default: -BASE)
    @@s:NAME:BASE:TOTAL@@    BASE*(value/TOTAL)        (default: BASE; mass/gain/damping scaling)
    @@x:NAME:VAR:TOTAL@@     ';VAR=VAR*(value/TOTAL)'  (default: nothing)

Rendered without values they give the delivered (original) package, with the hidden values the
TRUTH package. Each substituted literal is the ``repr`` of the very float the former parameter code
computed, so both are bit-identical to the release simulator built through its parameter entry
(verified on a sandbox copy of the release runtime: full integration state on the three public
records, max difference 0). ``client.py`` and ``replay.py`` lose their ``parameters`` arguments.
Every float literal of the delivered package, also inside strings, is the ``repr`` of its value;
``blender_render.py`` and ``render_backend.py`` differ from the release files only in that
(:data:`PACKAGE_NORMALIZED`).
Not delivered (:data:`OMIT_FILES`): the field contract (both copies), ``original_parameters.json``,
``original.xml``, the submission template and checker, ``c4_metric.json``, ``identities.py``,
``field_api.py``, ``submission*.py``, ``cli.py`` and ``c4_common/field_contract``.

Frozen package calls (INTERFACE.md "Calls the evaluation uses"): ``runtime.World(timestep=,
configuration=)``, ``World.reset(arm_q, warmup=, initial_joints=, initial_bodies=)``,
``World.step(row, 0.02)``, ``World.model`` / ``World.data`` (mujoco). The runner computes the
marker points from ``data.qpos`` with ``mj_kinematics`` on a separate MjData.

Evaluation Pods: ``model.py`` reads the robot, gripper and visual assets (meshes about 36 MB, a
texture) from ``/public/artifacts/d10_1_workbench/robot_assets_ur10e`` when they are not found above
the package directory; :data:`EVALUATION_PUBLIC_DIRS` makes the skeleton deliver that release
directory read-only into both evaluation Pods.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

TASK_ID = 'D10.1'
PACKAGE_DIR = 'src/caesrbench/tasks/d10_1_workbench'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D10.1.src'
BUILD_DIR = HERE / 'overrides' / 'D10.1.src-build'
V2_DIR = HERE / 'overrides' / 'D10.1.v2'
TEMPLATES = {'model.py': BUILD_DIR / 'model.py.in', 'runtime.py': BUILD_DIR / 'runtime.py.in'}
# Release public directories the evaluation Pods need at /public/<dir> (read-only).
EVALUATION_PUBLIC_DIRS = ['artifacts/d10_1_workbench/robot_assets_ur10e']

# p: position resolution floor of S = max(3p, 0.05 m). The simulator is deterministic (reruns and
# 1 vs 4 BLAS/OpenMP threads are bit-identical); a 1e-12 relative change of one hidden value moves
# the markers by at most 2e-8 m (mean over a scored window), so 1 um is 50x that noise and far below
# any visible effect (marker excursions are centimetres to decimetres; m is 0.1-2 mm).
POSITION_FLOOR_M = 1e-6
MARKER_POINTS = 12
# Marker points: (body, local offset in metres) on the manipulated bodies.
MARKERS = (
    ('drawer', (0.0, -0.35, 0.085)),          # drawer handle
    ('lid', (0.0, -0.21, 0.05)),              # lid lift handle
    ('latch_left', (0.0, -0.012, 0.025)),     # latch grips
    ('latch_right', (0.0, -0.012, 0.025)),
    ('tray', (0.0, 0.0, 0.052)),              # tray handle
    ('staging_block', (0.0, 0.0, 0.0)),
    ('pliers', (0.08, 0.01, 0.0)),
    ('pliers_other', (0.08, -0.01, 0.0)),
    ('bearing_0', (0.0, 0.0, 0.0)),
    ('socket_0', (0.0, 0.0, 0.0)),
    ('grip_left_pad', (0.0, 0.0, 0.0)),        # gripper finger pads
    ('grip_right_pad', (0.0, 0.0, 0.0)),
)
assert len(MARKERS) == MARKER_POINTS
# Wall time of the ORIGINAL package per test sequence (s; sandbox copy of the release runtime, one
# process at a time, measured 2026-11-13) and the per-sequence limits max(60 s, 5 x original).
ORIGINAL_SECONDS = (6.0, 6.9, 6.6, 8.1, 8.2, 10.6, 6.3, 5.4, 6.0, 6.5, 4.3)   # total 74.5 s
SEQUENCE_SECONDS_LIMITS = tuple(int(max(60, 5 * x)) for x in ORIGINAL_SECONDS)
# The runner keeps at most MAX_PARALLEL sequence children running at once (its --jobs default; the
# skeleton calls it without --jobs; the evaluation Pod has 8 CPUs; the runner has no warm-up of its
# own). 11 sequences of 60 s each, 4 at a time, need 3 x 60 s plus the skeleton's 120 s margin
# (c4_source_trial.runner_seconds_needed: 300 s); 420 s leaves room for interpreter startup.
MAX_PARALLEL = 4
TOTAL_SECONDS_LIMIT = 420
SEQUENCES_SHA256 = '5f401d616e98f3eb265dbb3b3ebaf6dcf92699570875cb1367cc9fdf6e691385'
SEQUENCES_NAME = 'sequences/d101_sequences_v2.json'
# Scored frame windows [first, last) per sequence (trusted side; never delivered to a Pod). All are
# derived from the authored COMMANDS only, never from a simulated run: the drawer sequences start a
# fixed number of control rows before the commanded gripper release, the tray sequences at the
# commanded drive-cap change, grasp or set-down; the others are scored over all rows.
SCORED_WINDOWS = ((115, 215), (145, 245), (150, 250), (125, 235), (105, 210), (165, 265), (130, 220),
                  (0, 170), (100, 220), (0, 225), (0, 125))

PACKAGE_FROM_TREE = ('__init__.py',)
# Release files whose only change is the one number form (c4_source_trial.normalize_literals of the
# release file; a test proves it); tracked in OVERRIDE_DIR like the rewritten ones.
PACKAGE_NORMALIZED = ('blender_render.py', 'render_backend.py')
PACKAGE_REWRITTEN = ('client.py', 'replay.py', *PACKAGE_NORMALIZED)
PACKAGE_OURS = (*TEMPLATES, *PACKAGE_REWRITTEN)
PACKAGE_FILES = tuple(sorted(PACKAGE_FROM_TREE + PACKAGE_OURS))
REQUIRED_FILES = ('__init__.py', 'model.py', 'runtime.py')
MANIFEST = 'manifest.json'
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'evidence_manifest.json', MANIFEST)
# Public source replaced for the agent container: the v2 form's agent_time.py (time notices of the
# SDK Client), kept in OVERRIDE_DIR with its float literals in the one form of the trial.
V2_SOURCES = ('src/caesrbench/runtime/agent_time.py',)
OMIT_FILES = (
    'field_contract.json', 'original_parameters.json', 'original.xml', 'submission_template.json',
    'check_submission.py', 'c4_metric.json',
    f'{PACKAGE_DIR}/field_contract.json', f'{PACKAGE_DIR}/field_api.py', f'{PACKAGE_DIR}/identities.py',
    f'{PACKAGE_DIR}/submission.py', f'{PACKAGE_DIR}/submission_io.py', f'{PACKAGE_DIR}/cli.py',
)
OMIT_DIRS = ('src/caesrbench/tasks/c4_common/field_contract',)

_PLACEHOLDER = re.compile(r'@@([vnsx]):([a-z_]+):([^@\n]*)@@')


def release(source=None):
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.selection(TASK_ID, source).release


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d101'


# --------------------------------------------------------------------------- source rendering
def parameter_names(text: str | None = None) -> set:
    if text is None:
        text = ''.join(p.read_text() for p in TEMPLATES.values())
    return {m.group(2) for m in _PLACEHOLDER.finditer(text)}


def render(text: str, values: dict | None = None) -> str:
    """Render one template; ``values`` maps former parameter names to their values."""
    values = dict(values or {})

    def one(m):
        kind, name, args = m.group(1), m.group(2), m.group(3).split(':')
        changed = name in values
        if changed:
            v = values[name]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float('inf'), float('-inf')):
                raise ValueError('a value is not a finite number')
            v = float(v)
        if kind == 'v':
            (base,) = args
            return repr(v) if changed else base
        if kind == 'n':
            (base,) = args
            return repr(-v) if changed else '-' + base
        if kind == 's':
            base, total = args
            return repr(float(base) * (v / float(total))) if changed else base
        var, total = args
        return f';{var}={var}*{v / float(total)!r}' if changed else ''

    out = _PLACEHOLDER.sub(one, text)
    if '@@' in out:
        raise ValueError('unrendered placeholder')
    return out


def write_package(dest, values: dict | None = None, *, public_root=None, source=None) -> Path:
    """The complete simulator package rendered with ``values`` in a fresh directory ``dest``."""
    if set(values or {}) - parameter_names():
        raise ValueError('values given for quantities the templates do not contain')  # never name them
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    tree = Path(public_root if public_root is not None else release(source).public) / PACKAGE_DIR
    for n in PACKAGE_FROM_TREE:
        shutil.copyfile(tree / n, dest / n)
    for n in PACKAGE_REWRITTEN:
        shutil.copyfile(OVERRIDE_DIR / PACKAGE_DIR / n, dest / n)
    for n, template in TEMPLATES.items():
        (dest / n).write_text(render(template.read_text(), values))
    return dest


def hidden_values(case_file) -> dict:
    """``{name: value}`` of the private case (never print)."""
    data = json.loads(Path(case_file).read_text())
    (case,) = data['cases']
    out = {}
    for r in case['truth']['records']:
        if r['element'] != 'parameters' or r['change_type'] != 'parameter_change':
            raise ValueError('a private record is not a former model parameter')
        field = r['field'][:-3] if r['field'].endswith('[0]') else r['field']
        out[field] = float(r['estimate'])
    return out


def truth_package(host_dir, source=None) -> Path:
    """The TRUTH package (hidden values as literals) in ``host_dir`` (trusted side only)."""
    rel = release(source)
    return write_package(host_dir, hidden_values(rel.private_cases), public_root=rel.public)


def original_package(host_dir, source=None) -> Path:
    """The unmodified trial package (identical to the delivered one)."""
    out = write_package(host_dir, None, source=source)
    for n in PACKAGE_OURS:
        if (out / n).read_bytes() != (OVERRIDE_DIR / PACKAGE_DIR / n).read_bytes():
            raise ValueError(f'rendered original {n} differs from the delivered one')
    return out


# --------------------------------------------------------------------------- public form
def _omit(public: Path) -> list:
    omit = list(OMIT_FILES)
    for d in OMIT_DIRS:
        omit += sorted(p.relative_to(public).as_posix() for p in (public / d).rglob('*') if p.is_file())
    return omit


def _overrides(names=TEXTS) -> dict:
    overrides = {n: OVERRIDE_DIR / n for n in names}
    for n in PACKAGE_OURS:
        overrides[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    for n in V2_SOURCES:
        overrides[n] = OVERRIDE_DIR / n
    return overrides


def public_form(host_dir=None, source=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public``."""
    overrides = _overrides()
    for rel, p in overrides.items():
        if not Path(p).is_file() or Path(p).is_symlink():
            raise ValueError(f'{TASK_ID} trial override {rel} missing')
    return overrides, _omit(release(source).public)


def generated_texts(source=None) -> dict:
    """``{name: text}`` of the generated trial files: the rendered ``model.py``/``runtime.py``,
    ``evidence_manifest.json``, ``instruction_config.json`` (the v2 keys, text keys from the trial
    TASK.md/INTERFACE.md, no contract hash) and ``manifest.json`` (exactly the delivered files).
    Written by :func:`write_generated`; a test compares the tracked files with this."""
    from caesrbench.agentpod.tasks import c4_source_trial as st
    rel = release(source)
    out = {f'{PACKAGE_DIR}/{n}': render(t.read_text()) for n, t in TEMPLATES.items()}
    ev = json.loads((rel.public / 'evidence_manifest.json').read_text())
    ev['instruction_index']['sources'] = [s for s in ev['instruction_index']['sources']
                                          if s['path'] not in ('original_parameters.json', 'original.xml')]
    out['evidence_manifest.json'] = json.dumps(ev, indent=2) + '\n'
    v2 = json.loads((V2_DIR / 'instruction_config.json').read_text())
    task, itf = (OVERRIDE_DIR / 'TASK.md').read_text(), (OVERRIDE_DIR / 'INTERFACE.md').read_text()

    def section(text, head, nxt):
        a = text.index(head) + len(head)
        return text[a:text.index(nxt, a)].strip()
    c = dict(v2)
    c['title'] = task.splitlines()[0][2:]
    c['supplied'] = section(task, '## 2. Provided information', 'Use evidence_manifest.json')
    c['boundaries'] = section(task, '## 3. Physical boundaries', '## 4.')
    c['interface_sections'] = [
        {'title': 'Controls, calibration and replay',
         'text': section(itf, '## Controls, calibration and replay', '## Original-world SDK')},
        {'title': 'Calls the evaluation uses (keep them)',
         'text': section(itf, '## Calls the evaluation uses (keep them)', '## Checking the package')}]
    c['quickstart'] = ("import sys\nsys.path.insert(0, '/work/submission')\n"
                       "from sim.replay import replay_record\nresult = replay_record('/public/records/01')")
    c['evidence_sources'] = [x for x in c['evidence_sources'] if x not in ('original_parameters.json', 'original.xml')]
    c.pop('contract_sha256', None)
    c['submission_path'] = SUBMISSION_DIR + '/'
    c['trial'] = 'submit the modified simulator source'
    out['instruction_config.json'] = json.dumps(c, indent=2, ensure_ascii=False) + '\n'
    base = json.loads((V2_DIR / MANIFEST).read_text())
    for k in ('field_protocol', 'field_contract_sha256', 'sha256'):
        base.pop(k, None)
    base['task_contract'] = 'd101-source-trial-v1'      # the release names the former parameter count
    tmp = {k: v for k, v in _overrides([n for n in TEXTS if n != MANIFEST]).items() if k not in out}
    man = st.manifest_for(rel.public, tmp, _omit(rel.public) + sorted(out), base, MANIFEST)
    for n, t in out.items():
        man['files'][n] = hashlib.sha256(t.encode()).hexdigest()
    man['files'] = dict(sorted(man['files'].items()))
    out[MANIFEST] = json.dumps(man, indent=2) + '\n'
    return out


def write_generated(source=None) -> list:
    texts = generated_texts(source)
    for n, t in texts.items():
        (OVERRIDE_DIR / n).parent.mkdir(parents=True, exist_ok=True)
        (OVERRIDE_DIR / n).write_text(t)
    return sorted(texts)


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / SEQUENCES_NAME


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != SEQUENCES_SHA256:
        raise ValueError(f'{TASK_ID} test sequences differ from their pin')
    return data


def _sequences() -> list:
    return json.loads(sequences_bytes())['sequences']


def expected_frames() -> list:
    """Frames per test sequence: one after each control row."""
    return [len(s['commands']) for s in _sequences()]


def scored_windows() -> list:
    """Per sequence ``[first, last)`` (:data:`SCORED_WINDOWS`, command-derived)."""
    frames = expected_frames()
    if len(frames) != len(SCORED_WINDOWS) or any(not 0 <= a < b <= f for (a, b), f in zip(SCORED_WINDOWS, frames)):
        raise ValueError(f'{TASK_ID}: scored windows do not fit the sequences')
    return [list(w) for w in SCORED_WINDOWS]


def sequence_seconds_limits() -> list:
    return list(SEQUENCE_SECONDS_LIMITS)


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D10.1 (ours; standard library + numpy + mujoco).

    python3 -I -B runner.py --package DIR --sequences FILE --out DIR [--jobs N]

Imports the simulator package in DIR under the private name ``d101_trial_sim`` (nothing else of
DIR) and runs each sequence {"timestep", "control_period", "configuration", "reset": {"arm_q",
"warmup_seconds", "initial_joints"?, "initial_bodies"?}, "commands": [[8 numbers], ...]} in its own
child process with its own wall-time limit LIMITS[k] (at most N children at once):
World(timestep=, configuration=), reset(arm_q, warmup=, initial_joints=, initial_bodies=), then per
row step(row, control_period) and the marker positions after it (from data.qpos with
mj_kinematics on a separate MjData; no rendering). Writes OUT/seq_<k>.f64 (little-endian float64,
rows x 12 x 3) and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, os, subprocess, sys, time

LIMITS = @LIMITS@
MARKERS = @MARKERS@


def child(pkg, seq, out):
    import numpy as np
    import mujoco
    spec = importlib.util.spec_from_file_location('d101_trial_sim', os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules['d101_trial_sim'] = mod
    spec.loader.exec_module(mod)
    World = importlib.import_module('d101_trial_sim.runtime').World
    r = seq['reset']
    w = World(timestep=seq['timestep'], configuration=seq['configuration'])
    w.reset(np.array(r['arm_q'], dtype=float), warmup=r.get('warmup_seconds', 0.0),
            initial_joints=r.get('initial_joints'), initial_bodies=r.get('initial_bodies'))
    model = w.model
    probe = mujoco.MjData(model)
    ids = [model.body(name).id for name, _ in MARKERS]
    offsets = np.array([o for _, o in MARKERS], dtype=float)
    rows = np.array(seq['commands'], dtype=float)
    arr = np.empty((len(rows), len(MARKERS), 3), dtype='<f8')
    for k, row in enumerate(rows):
        w.step(row, seq['control_period'])
        probe.qpos[:] = w.data.qpos
        mujoco.mj_kinematics(model, probe)
        for j, b in enumerate(ids):
            arr[k, j] = probe.xpos[b] + probe.xmat[b].reshape(3, 3) @ offsets[j]
    if not np.isfinite(arr).all():
        raise RuntimeError('non-finite marker positions')
    with open(out, 'wb') as f:
        f.write(np.ascontiguousarray(arr).tobytes())
    return arr.shape


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--package', required=True)
    ap.add_argument('--sequences', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--child', type=int)
    ap.add_argument('--jobs', type=int, default=@JOBS@)
    a = ap.parse_args()
    seqs = json.load(open(a.sequences))['sequences']
    if a.child is not None:
        shape = child(os.path.abspath(a.package), seqs[a.child], os.path.join(a.out, 'seq_%d.f64' % a.child))
        print('WB_TRIAL_CHILD ' + json.dumps({'frames': shape[0], 'points': shape[1]}))
        return 0
    os.makedirs(a.out, exist_ok=True)
    env = dict(os.environ, OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
               PYTHONDONTWRITEBYTECODE='1')
    pending, running, rows = list(range(len(seqs))), {}, {}

    def start(k):
        log = open(os.path.join(a.out, 'seq_%d.log' % k), 'wb')
        p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package,
                              '--sequences', a.sequences, '--out', a.out, '--child', str(k)],
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        running[k] = (p, log, time.monotonic())

    def finish(k, status, err):
        p, log, t0 = running.pop(k)
        seconds = round(time.monotonic() - t0, 3)
        log.close()
        path = os.path.join(a.out, 'seq_%d.log' % k)
        tail = open(path, 'rb').read()[-4000:].decode('utf-8', 'replace')
        info = None
        for line in tail.splitlines():
            if line.startswith('WB_TRIAL_CHILD '):
                info = json.loads(line[len('WB_TRIAL_CHILD '):])
        if status == 'ok' and (p.returncode != 0 or info is None):
            status, err = 'failed', (tail.strip().splitlines() or ['exit %s' % p.returncode])[-1][:500]
        rows[k] = {'index': k, 'status': status, 'error': err, 'seconds': seconds,
                   'frames': (info or {}).get('frames'), 'points': (info or {}).get('points'),
                   'file': 'seq_%d.f64' % k if status == 'ok' else None}
        os.remove(path)

    while pending or running:
        while pending and len(running) < max(1, a.jobs):
            start(pending.pop(0))
        time.sleep(0.05)
        for k in list(running):
            p, _, t0 = running[k]
            if p.poll() is not None:
                finish(k, 'ok', None)
            elif time.monotonic() - t0 > LIMITS[k]:
                os.killpg(p.pid, 9)
                p.wait()
                finish(k, 'timeout', 'exceeded its wall-time limit of %d s' % LIMITS[k])
    with open(os.path.join(a.out, 'result.json'), 'w') as f:
        json.dump({'runner': 'c4-source-trial-d101/1', 'sequences': [rows[k] for k in sorted(rows)]}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS))).replace(
    '@MARKERS@', repr([[b, list(o)] for b, o in MARKERS])).replace('@JOBS@', str(MAX_PARALLEL))
