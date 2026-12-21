"""D10.4 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

The public simulator package ``/public/sdk`` of the trial form has no parameter vector: the 37
physical quantities of the original world are numeric literals inside ``sdk/model_v3.py`` (rendered
from ``overrides/D10.4.src-build/model_v3.py.tmpl``, whose placeholders ``@P0@`` .. ``@P36@`` are
the positions of the release's 37-entry vector; the template is never delivered). All numbers are
written in one form (``repr`` of the float, a whole number >= 1 as an int, also inside the XML
strings), and a per-wheel quantity whose four values are equal is one literal (:func:`render`), so
nothing in the delivered text marks the formerly adjustable quantities. The release files of the
package that were written in another number form are delivered as normalised copies
(:data:`NORMALISED`, numbers rewritten only), so the whole package is in one form. Not delivered:
``original.json``, the schema/contract/field files, the field checker and its ``src/`` package, the
submission template, ``c4_metric.json`` (:data:`OMIT_FILES`).

The agent copies ``/public/sdk`` to ``/work/submission/sim``, edits it and submits it. The evaluation
runs :data:`RUNNER` (ours) on the private test sequences with the submitted package, the TRUTH
package (the public package with the hidden values rendered into the template on the host, from
the release's private case; no release interpreter is run) and the ORIGINAL package.

Frozen calls of the package (the task text states them): ``model_v3.Vehicle(payload=(mass_kg,
x_m, y_m))``, ``Vehicle.settle()`` (2 s braked settling, time reset), ``Vehicle.step(action)``
(one 1/1500 s physics step; action ``[drive_Nm, steer_rad, brake_fraction]``),
``Vehicle.snapshot()['body_position']`` (nbody, 3) and ``['body_rotation']`` (nbody, 9), and
``Vehicle.model.body(name).id`` for the bodies ``chassis`` and ``wheel_FL/FR/RL/RR``.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

TASK_ID = 'D10.4'
PACKAGE_DIR = 'sdk'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
HERE = Path(__file__).resolve().parent
OVERRIDE_DIR = HERE / 'overrides' / 'D10.4.src'
TEMPLATE = HERE / 'overrides' / 'D10.4.src-build' / 'model_v3.py.tmpl'
PIN_FILE = HERE / 'c4_source_trial.json'
# p: position resolution floor of the scale S = max(3p, 0.05 m). The simulator is deterministic in
# double precision (a rerun of the same source is bit-identical); differences that only reorder
# floating-point arithmetic stay many orders below 1e-4 m, while 0.1 mm is far below any physical
# effect of a changed quantity over seconds of driving (marker excursions are metres).
POSITION_FLOOR_M = 1e-4
# wall time of the ORIGINAL package per test sequence (s; measured 2026-11-13 on the sandbox copy of
# the release runtime, numba compilation included, all six sequences at once: 7.1 s in all, every
# sequence finished within 7.0 s; 7.0 is used for each) and the per-sequence limits for a submission:
# max(60 s, 5 x original)
ORIGINAL_SECONDS = (7.0,) * 6
SEQUENCE_SECONDS_LIMITS = tuple(int(max(60, 5 * x)) for x in ORIGINAL_SECONDS)
# RUNNER starts one child process per sequence, all of them at once, then waits for each at its own
# limit: all six sequences run in parallel (the Pod has 8 CPUs). The whole runner call needs
# max(limits) + 120 s; 300 s leaves room for a slow Pod.
MAX_PARALLEL = len(ORIGINAL_SECONDS)
TOTAL_SECONDS_LIMIT = 300


def sequence_seconds_limits() -> list:
    return list(SEQUENCE_SECONDS_LIMITS)
STEPS_PER_FRAME = 50                   # 30 Hz controls, dt 1/1500 s
MARKER_POINTS = 8
FIELD_COUNT = 37
WHEELS = ('FL', 'FR', 'RL', 'RR')
# release vector order (the release's sdk/model_v3.py FIELDS); used on the host only, to place the
# private case's records into the template
FIELD_KEYS = [('chassis', 'cg_x_m'), ('chassis', 'cg_y_m'), ('chassis', 'mass_kg')]
for _name in ('cold_pressure_pa', 'rebound_damping_Ns_m', 'spring_N_m', 'compression_damping_Ns_m', 'preload_m',
              'friction', 'spin_damping_Nms'):
    FIELD_KEYS += [(w, _name) for w in WHEELS]
FIELD_KEYS += [('chassis', 'drag_linear'), ('chassis', 'drag_quadratic'), ('steering', 'kp'), ('steering', 'kd'),
               ('steering', 'max_torque_Nm'), ('brakes', 'max_torque_Nm')]
assert len(FIELD_KEYS) == FIELD_COUNT

# package files copied from the release tree unchanged; the others are ours: model_v3.py (rendered from
# the template), session_v3.py (no parameter entry) and NORMALISED, copies of release files that differ
# from them only in the way numbers are written (Addendum 5 P: the whole package in one number form)
PACKAGE_FROM_TREE = ('__init__.py', 'vector_kernel.py')
NORMALISED = ('render_client.py', 'terrain_v3.py', 'tire.py')
PACKAGE_OURS = ('model_v3.py', 'session_v3.py') + NORMALISED
PACKAGE_FILES = tuple(sorted(PACKAGE_FROM_TREE + PACKAGE_OURS))
REQUIRED_FILES = ('__init__.py', 'model_v3.py')       # the runner imports sdk.model_v3
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'evidence_manifest.json',
         'manifest.json')
OMIT_FILES = ('original.json', 'schema.json', 'schema_contract.json', 'field_contract.json', 'check_submission.py',
              'submission_template.json', 'sdk/field_api.py', 'sdk/schema_v3.py', 'sdk/field_contract.json',
              'c4_metric.json')
OMIT_DIRS = ('src',)
MANIFEST = 'manifest.json'
# The evaluation needs no public data: the terrain is analytic and every file the simulator reads is
# inside the package, so EVALUATION_PUBLIC_DIRS is not set (the runtime Python comes from release()).


def release(source=None):
    return _release(source)


def _release(source=None):
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.selection(TASK_ID, source).release


def private_dir() -> Path:
    """Host-only directory of the trial's private files (test sequences, reference cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d104'


# --------------------------------------------------------------------------- source rendering
# Per-wheel positions of the template (wheel order FL, FR, RL, RR); the template writes each group
# as ``(@Pa@,@Pb@,@Pc@,@Pd@)[i]``. Rendered as ONE literal when the four values are equal (as in the
# original world, so the delivered source writes these like every other constant) and as the indexed
# tuple only when they differ (possible in the truth package, which is never delivered).
WHEEL_GROUPS = tuple(tuple(range(k, k + 4)) for k in range(3, 31, 4))
# a group used inside the f-string of the XML model: ``{(...)[i]}``
XML_GROUPS = ((27, 28, 29, 30),)


def _literal(v: float) -> str:
    """The one way the template's numbers are written: a whole number of magnitude >= 1 as an int
    (like the source's other round constants, e.g. ``18000``), otherwise ``repr`` of the float."""
    if v != v or v in (float('inf'), float('-inf')):
        raise ValueError('non-finite value')
    lit = str(int(v)) if v.is_integer() and 1 <= abs(v) < 1e15 else repr(v)
    return lit


def render(values) -> str:
    """``model_v3.py`` with ``values`` (37 numbers, release vector order) as literals."""
    values = [float(v) for v in values]
    if len(values) != FIELD_COUNT:
        raise ValueError('need 37 values')
    text = TEMPLATE.read_text()

    def code(v):
        lit = _literal(v)
        return f'({lit})' if lit.startswith('-') else lit

    def once(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f'template: {old!r} must occur exactly once')
        text = text.replace(old, new)
    for g in WHEEL_GROUPS:
        vals = [values[k] for k in g]
        tup = '(' + ','.join(f'@P{k}@' for k in g) + ')[i]'
        if g in XML_GROUPS:
            once('{' + tup + '}', _literal(vals[0]) if len(set(vals)) == 1
                 else '{(' + ','.join(_literal(v) for v in vals) + ')[i]}')
        else:
            once(tup, code(vals[0]) if len(set(vals)) == 1 else '(' + ','.join(code(v) for v in vals) + ')[i]')
    for i in reversed(range(FIELD_COUNT)):                 # @P36@ before @P3@
        if f'@P{i}@' in text:
            text = text.replace(f'@P{i}@', code(values[i]))
    if '@P' in text:
        raise ValueError('unrendered placeholder')
    return text


def original_values(source=None) -> list:
    """The release's public original vector (``original.json`` of the release tree, host only)."""
    data = json.loads((_release(source).public / 'original.json').read_text())
    if not isinstance(data, list) or len(data) != FIELD_COUNT:
        raise ValueError('original.json: expected 37 numbers')
    return [float(v) for v in data]


def truth_values(source=None) -> list:
    """The hidden vector: the originals with the private case's records put in (host only)."""
    rel = _release(source)
    case = json.loads((rel.root / 'private' / f'{TASK_ID}.json').read_text())
    cases = case['cases']
    if len(cases) != 1:
        raise ValueError('expected one private case')
    values = original_values(source)
    for r in cases[0]['truth']['records']:
        key = (r['element'], r['field'])
        if key not in FIELD_KEYS:
            raise ValueError('a private record names no quantity of the template')
        values[FIELD_KEYS.index(key)] = float(r['estimate'])
    return values


def _package(host_dir, values, source=None) -> Path:
    host_dir = Path(host_dir)
    if host_dir.exists():
        shutil.rmtree(host_dir)
    host_dir.mkdir(parents=True)
    tree = _release(source).public / PACKAGE_DIR
    for n in PACKAGE_FROM_TREE:
        shutil.copyfile(tree / n, host_dir / n)
    for n in PACKAGE_OURS:
        if n != 'model_v3.py':
            (host_dir / n).write_bytes((OVERRIDE_DIR / PACKAGE_DIR / n).read_bytes())
    (host_dir / 'model_v3.py').write_text(render(values))
    return host_dir


def truth_package(host_dir, source=None) -> Path:
    """The TRUTH package under ``host_dir`` (trusted side only)."""
    return _package(host_dir, truth_values(source), source)


def original_package(host_dir, source=None) -> Path:
    """The unmodified trial package (identical to the delivered ``/public/sdk``)."""
    out = _package(host_dir, original_values(source), source)
    if (out / 'model_v3.py').read_bytes() != (OVERRIDE_DIR / PACKAGE_DIR / 'model_v3.py').read_bytes():
        raise ValueError('rendered original model_v3.py differs from the delivered one')
    return out


# --------------------------------------------------------------------------- public form
def public_form(host_dir=None, source=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public``."""
    overrides = {n: OVERRIDE_DIR / n for n in TEXTS}
    for n in PACKAGE_OURS:
        overrides[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    public = _release(source).public
    omit = list(OMIT_FILES)
    for d in OMIT_DIRS:
        omit += sorted(p.relative_to(public).as_posix() for p in (public / d).rglob('*') if p.is_file())
    for rel, p in overrides.items():
        if not Path(p).is_file() or Path(p).is_symlink():
            raise ValueError(f'{TASK_ID} trial override {rel} missing')
    return overrides, omit


def generated_texts(source=None) -> dict:
    """``{name: text}`` of the generated trial files: ``instruction_config.json`` (the v2 override's
    keys, text keys from the trial TASK.md/INTERFACE.md, no contract hash) and ``manifest.json``
    (the release manifest's version keys, ``files`` = exactly the delivered files). Written by
    ``--write-generated``; a test compares the tracked files with this."""
    from caesrbench.agentpod.tasks import c4_source_trial as st
    v2 = json.loads((HERE / 'overrides' / 'D10.4.v2' / 'instruction_config.json').read_text())
    task, itf = (OVERRIDE_DIR / 'TASK.md').read_text(), (OVERRIDE_DIR / 'INTERFACE.md').read_text()

    def section(text, head, nxt):
        a = text.index(head) + len(head)
        return text[a:text.index(nxt, a)].strip()
    c = dict(v2)
    c['title'] = task.splitlines()[0][2:]
    c['supplied'] = section(task, '## 2. Provided information', 'Use evidence_manifest.json')
    c['boundaries'] = section(task, '## 3. Physical boundaries', '## 4.')
    c['interface_sections'] = [{'title': 'Calls the evaluation uses (keep them)',
                                'text': section(itf, '## Calls the evaluation uses (keep them)', '## Checking the package')}]
    c['evidence_sources'] = [x for x in c['evidence_sources'] if x != 'original.json']
    c.pop('contract_sha256', None)
    c['submission_path'] = SUBMISSION_DIR + '/'
    c['trial'] = 'submit the modified simulator source'
    out = {'instruction_config.json': json.dumps(c, indent=2, ensure_ascii=False) + '\n'}
    rel = _release(source)
    base = json.loads((rel.public / MANIFEST).read_text())
    for k in ('field_protocol', 'field_contract_sha256'):
        base.pop(k, None)
    overrides = {n: OVERRIDE_DIR / n for n in TEXTS if n != MANIFEST}
    for n in PACKAGE_OURS:
        overrides[f'{PACKAGE_DIR}/{n}'] = OVERRIDE_DIR / PACKAGE_DIR / n
    omit = list(OMIT_FILES) + sorted(p.relative_to(rel.public).as_posix() for d in OMIT_DIRS
                                     for p in (rel.public / d).rglob('*') if p.is_file())
    # instruction_config.json is generated here too: hash the new text, not the file on disk
    tmp = {k: v for k, v in overrides.items() if k != 'instruction_config.json'}
    man = st.manifest_for(rel.public, tmp, omit + ['instruction_config.json'], base, MANIFEST)
    man['files']['instruction_config.json'] = hashlib.sha256(out['instruction_config.json'].encode()).hexdigest()
    man['files'] = dict(sorted(man['files'].items()))
    out[MANIFEST] = json.dumps(man, indent=2) + '\n'
    return out


def write_generated(source=None) -> list:
    texts = generated_texts(source)
    for n, t in texts.items():
        (OVERRIDE_DIR / n).write_text(t)
    return sorted(texts)


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'D10.4_test_sequences.json'


def pins() -> dict:
    return json.loads(PIN_FILE.read_text())['tasks'][TASK_ID]


SEQUENCES_SHA256 = None        # read through pins() (the tracked JSON); kept as a name of the interface


def sequences_sha256() -> str:
    return pins()['sequences_sha256']


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != sequences_sha256():
        raise ValueError(f'{TASK_ID} test sequences differ from their pin in {PIN_FILE.name}')
    return data


def expected_frames() -> list:
    """Frames per test sequence (controls + 1), from the pinned sequence file."""
    seqs = json.loads(sequences_bytes())['sequences']
    return [len(s['actions']) + 1 for s in seqs]


def resources():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources(cpu='8', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                     memory_mounts={'/dev/shm': 256}, materials_size='2Gi')


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D10.4 (ours; standard library + the runtime's numpy).

    python3 runner.py --package DIR --sequences FILE --out DIR

Imports the simulator package in DIR as the package ``sdk`` (nothing else of DIR), and for each
sequence {"payload": [m, x, y], "actions": [[drive, steer, brake], ...]} (30 Hz) in its own child
process (its own wall-time limit, LIMITS[k]): Vehicle(payload=...), settle(), then per action 50 x step(action)
and the marker positions after each action (and once before the first). Markers: the four underside
chassis corners (+-1.85, +-0.72, -0.20 m in the chassis frame) and the four wheel centres.
Writes OUT/seq_<k>.f64 (little-endian float64, frames x 8 x 3) and OUT/result.json.
"""
import argparse, importlib, importlib.util, json, math, os, subprocess, sys, time

LIMITS = @LIMITS@
STEPS = @STEPS@
CORNERS = ((-1.85, -.72, -.20), (-1.85, .72, -.20), (1.85, -.72, -.20), (1.85, .72, -.20))
WHEELS = ('wheel_FL', 'wheel_FR', 'wheel_RL', 'wheel_RR')


def load(pkg):
    spec = importlib.util.spec_from_file_location('sdk', os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules['sdk'] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module('sdk.model_v3')


def child(pkg, seq, out):
    import numpy as np
    mv = load(pkg)
    v = mv.Vehicle(payload=tuple(float(x) for x in seq['payload']))
    v.settle()
    c = v.model.body('chassis').id
    ids = [v.model.body(n).id for n in WHEELS]
    corners = np.array(CORNERS, dtype=float)

    def markers():
        s = v.snapshot()
        pos = np.asarray(s['body_position'], dtype=float)
        rot = np.asarray(s['body_rotation'], dtype=float)[c].reshape(3, 3)
        return np.concatenate([pos[c] + corners @ rot.T, pos[ids]])

    frames = [markers()]
    for a in seq['actions']:
        for _ in range(STEPS):
            v.step(a)
        frames.append(markers())
    arr = np.ascontiguousarray(np.asarray(frames, dtype='<f8'))
    if arr.ndim != 3 or arr.shape[1:] != (8, 3) or not np.isfinite(arr).all():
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
    procs = []
    for k in range(len(seqs)):
        log = open(os.path.join(a.out, 'seq_%d.log' % k), 'wb')
        p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package,
                              '--sequences', a.sequences, '--out', a.out, '--child', str(k)],
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        procs.append((k, p, log, time.monotonic()))
    rows = []
    for k, p, log, t0 in procs:
        status, err = 'ok', None
        try:
            rc = p.wait(timeout=max(1., LIMITS[k] - (time.monotonic() - t0)))
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, 9)
            p.wait()
            rc, status, err = None, 'timeout', 'exceeded its wall-time limit of %d s' % LIMITS[k]
        seconds = round(time.monotonic() - t0, 3)
        log.close()
        tail = open(os.path.join(a.out, 'seq_%d.log' % k), 'rb').read()[-4000:].decode('utf-8', 'replace')
        info = None
        for line in tail.splitlines():
            if line.startswith('WB_TRIAL_CHILD '):
                info = json.loads(line[len('WB_TRIAL_CHILD '):])
        if status == 'ok' and (rc != 0 or info is None):
            status, err = 'failed', (tail.strip().splitlines() or ['exit %s' % rc])[-1][:500]
        rows.append({'index': k, 'status': status, 'error': err, 'seconds': seconds,
                     'frames': (info or {}).get('frames'), 'points': (info or {}).get('points'),
                     'file': 'seq_%d.f64' % k if status == 'ok' else None})
        os.remove(os.path.join(a.out, 'seq_%d.log' % k))
    with open(os.path.join(a.out, 'result.json'), 'w') as f:
        json.dump({'runner': 'c4-source-trial-d104/1', 'sequences': rows}, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS))).replace('@STEPS@', str(STEPS_PER_FRAME))
