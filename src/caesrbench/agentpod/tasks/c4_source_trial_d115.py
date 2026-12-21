"""D11.5 adapter of the trial "submit the modified simulator source" (:mod:`c4_source_trial`).

The trial ``/public`` of D11.5 (``overrides/D11.5.src/``) has no parameter entry: the release's
``parameters.py``, ``contract.py``, the field contract and its checker, the submission template
and the diagnosis adapters are not delivered (:data:`OMIT`). In the rewritten ``model.py`` every
formerly tunable quantity of the specimen is a plain number of the scene: the body mass is a short
literal from which, with the shell construction (panels and two inner cylinders, all short
literals), the ``inertial`` element is computed, and the sliding friction is in the shell geom's
attribute string, written like every other number of the scene. The published initial state
(the arm settled 0.5 s at HOME) is a literal ``INITIAL`` table in ``model.py``: the release computes it by a 500-step settle
on the ORIGINAL model before writing the three quantities into the compiled model, so the hidden
world starts from exactly that state; a literal state keeps this for every edited copy without a
second set of quantities in the source.

Bit identity (sandbox, M1/M2): the rewritten package reproduces the release ``World()`` and the
release ``World(<hidden values>)`` exactly (the compiled mass/inertia/friction are the floats the
release writes into the compiled model: computed exactly in the public package, ``repr`` strings in
the truth package; ``mj_setConst`` after the override equals the compiler's own constants). Every
float of the delivered package (also inside strings) is written as ``repr`` of its value;
``gateway.py`` is a release file delivered as such a normalised copy.

Truth package: the rewritten package with the hidden literals put in by anchored text
substitution (:func:`render_model`). The literals come from a private file of the trial
(``<private_dir>/truth/literals.json``: ``repr`` strings recorded once on the sandbox from the
release's own ``World(<hidden values>)``; it records the sha256 of the release's private case
file, which is checked here). No release interpreter is run on the host.

Runner (frozen calls, stated in the task text): the package directory is imported as the package
``sim`` (``sys.path`` gets its parent through a synthetic spec; relative imports work);
``sim.world.World(render=False)``; ``World.step(action)`` with eight numbers; ``World.model`` /
``World.data`` (MuJoCo) with a body named ``specimen``; ``World.close()``. The robot assets are
read by the package from ``/public/data/d11_5_rigid_object`` (or a ``data/d11_5_rigid_object``
directory in a parent of the package): the skeleton places it in both evaluation Pods
(:data:`EVALUATION_PUBLIC_DIRS`).
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
from pathlib import Path

TASK_ID = 'D11.5'
PACKAGE_DIR = 'src/caesrbench/tasks/d11_5_rigid_object'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
ASSETS_DIR = 'data/d11_5_rigid_object'       # relative to /public; needed in every evaluation Pod
#: The package reads the robot meshes from /public/<ASSETS_DIR>: the skeleton places these public
#: data directories of the release (about 57 MB) read-only in both evaluation Pods.
EVALUATION_PUBLIC_DIRS = [ASSETS_DIR]
HERE = Path(__file__).resolve().parent
FORM = HERE / 'overrides' / 'D11.5.src'
OVERRIDE_DIR = FORM
PIN_FILE = HERE / 'c4_source_trial.json'
MANIFEST = 'manifest.json'

PACKAGE_FROM_TREE = ('__init__.py', 'client.py')
#: Release package files delivered as tracked copies that differ from the release ONLY in the way
#: numbers are written (``c4_source_trial.normalize_literals`` of the release file; Addendum 5 P).
PACKAGE_NORMALISED = ('gateway.py',)
PACKAGE_OURS = ('file_client.py', 'gateway.py', 'model.py', 'resources.py', 'service.py', 'style.py', 'world.py')
PACKAGE_FILES = tuple(sorted(PACKAGE_FROM_TREE + PACKAGE_OURS))
REQUIRED_FILES = ('__init__.py', 'model.py', 'world.py')
#: ``score_binding`` of the delivered interface.json, instruction_config.json and manifest.json: the
#: release's entry names the official scoring policy, which does not apply in the trial.
TRIAL_SCORE_BINDING = {'trial': 'The scoring of this trial is described in TASK.md.'}
TEXTS = ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json', 'interface.json', MANIFEST)
OMIT = (
    'c4_metric.json',
    'field_contract.json',
    'submission_template.json',
    'check_submission.py',
    f'{PACKAGE_DIR}/parameters.py',
    f'{PACKAGE_DIR}/contract.py',
    f'{PACKAGE_DIR}/field_contract.json',
    f'{PACKAGE_DIR}/field_api.py',
    f'{PACKAGE_DIR}/submission.py',
    'src/caesrbench/tasks/c4_common/field_contract/__init__.py',
    'src/caesrbench/tasks/c4_common/field_contract/__main__.py',
    'src/caesrbench/tasks/c4_common/field_contract/compat.py',
)

#: p of S = max(3 p, 0.05 m), metres. See :data:`POSITION_FLOOR_NOTE`.
POSITION_FLOOR_M = 5e-6
POSITION_FLOOR_NOTE = ('The state is double precision and bit-reproducible (second process, 1 vs 4 BLAS/OMP '
                       'threads); a 1e-12 relative change of one literal moves the box corners by at most '
                       '1e-8 m (mean over the scored window) on every test sequence, while the hidden changes '
                       'move them by 0.49-41 mm. p = 5e-6 m keeps m >= 60 p on every sequence (smallest m '
                       '0.487 mm >= 0.3 mm), so S = 0.05 m everywhere and the unmodified package scores '
                       '100/21 on every sequence.')
#: Scored windows are cut short where contact makes the motion sensitive (no cap needed).
ERROR_CAP_M = None
MARKER_POINTS = 8
#: Box corners in the specimen frame (half sizes .06, .03, .0175 m).
MARKERS = [[sx * .06, sy * .03, sz * .0175] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]

#: Wall seconds of the ORIGINAL package per test sequence (sandbox, one process, runner child
#: including import and model compilation): 1.82-1.97 s each, 22.7 s for all 12. The per-sequence
#: limit is max(60, 5 x that) = 60 s (adapter code; enforced by the RUNNER).
SEQUENCE_SECONDS_LIMIT = 60.0
#: The RUNNER runs the sequences one after another: 12 x 60 s plus the skeleton's 120 s margin.
TOTAL_SECONDS_LIMIT = 12 * 60 + 120
PROGRAM_SECONDS_LIMIT = TOTAL_SECONDS_LIMIT
#: ``model.py`` holds the published initial state as a literal table (``INITIAL``: about 30 state
#: values of a settled double-precision simulation, written as ``repr`` of the floats). Every entry
#: of that table is long by nature, none of them is a quantity of the official form, so the length
#: of a literal marks nothing in this file; the formerly adjustable quantities are short literals or
#: computed from short literals. Allowed by the 04:46 UTC review, Addendum 3 C.2; the skeleton
#: applies the relaxation only inside that one assignment (review 05:47 UTC).
LITERAL_DIGITS_EXEMPT = {f'{PACKAGE_DIR}/model.py': 'INITIAL'}
#: The sequence file delivered to the Pods holds only the action programs ({"version",
#: "sequences": [{"actions": [...]}]}); their lengths are fixed by the scripted programs, not
#: by any world's behaviour. The scored windows (truth-derived) live in a second private file
#: read only on the trusted side by :func:`scored_windows`.
SEQUENCES_SHA256 = '2cb95c3b7909ccc2e5d0f1a979fe5991a79d520d365dec7f87a73aa0d31a53d7'
WINDOWS_SHA256 = 'ea9ea332307e23b2bbf52594de46659e8470180f9e42151f882b317caa8269a1'

# Anchors of the quantity sites in the rewritten model.py (each occurs once). The specimen's
# inertial element is computed in model.py from its construction (shell panels plus two cylinders
# taking the rest of the body mass; this reproduces exactly the floats the release writes into the
# compiled model); the truth package replaces that whole block by one inertial element with the
# hidden values as literal strings.
ANCHOR_INERTIAL = (
    "    # Six solid aluminium panels of the box shell; two equal solid steel cylinders inside it make\n"
    "    # up the rest of the body's mass.\n"
    "    L,W,H,th=0.12,0.06,0.035,0.002\n"
    "    parts=[]\n"
    "    for s,c in [((L,W,th),(0,0,(H-th)/2)),((L,W,th),(0,0,-(H-th)/2)),\n"
    "                ((th,W,H-2*th),((L-th)/2,0,0)),((th,W,H-2*th),(-(L-th)/2,0,0)),\n"
    "                ((L-2*th,th,H-2*th),(0,(W-th)/2,0)),((L-2*th,th,H-2*th),(0,-(W-th)/2,0))]:\n"
    "        s=np.array(s);c=np.array(c);m=2700.0*np.prod(s)\n"
    "        parts.append((m,np.diag(m/12*(np.sum(s*s)-s*s))+m*(c@c*np.eye(3)-np.outer(c,c))))\n"
    "    m=(0.6166848-sum(m for m,_ in parts))/2;rc=np.sqrt(m/(7850*np.pi*0.027))\n"
    "    for c in (np.array([-0.035,0,0]),np.array([0.035,0,0])):\n"
    "        parts.append((m,np.diag([m*(3*rc**2+0.027**2)/12]*2+[m*rc**2/2])+m*(c@c*np.eye(3)-np.outer(c,c))))\n"
    "    ET.SubElement(body,'inertial',pos='0 0 0',mass=repr(float(sum(m for m,_ in parts))),\n"
    "                  diaginertia=' '.join(repr(float(v)) for v in np.diag(sum(I for _,I in parts))))\n")
ANCHOR_FRICTION = "True,friction='0.3 0.001 0.0001',condim='4'"


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def release(source=None):
    from caesrbench.agentpod.tasks.c4_release import release as _rel
    return _rel(TASK_ID)


def private_dir() -> Path:
    """Host-only directory of the trial's private files (sequences, truth literals, cache)."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / '.cache/harbor/agentpod/c4-private/src-d115'


# --------------------------------------------------------------------------- public form
def form_files() -> dict:
    """``{relpath: host file}`` of every regular file of ``overrides/D11.5.src`` (no links)."""
    out = {}
    for p in sorted(FORM.rglob('*')):
        if p.is_symlink():
            raise ValueError(f'link in the trial form: {p}')
        if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc':
            out[p.relative_to(FORM).as_posix()] = p
    return out


def public_form(host_dir=None, source=None) -> tuple[dict, list]:
    """``(overrides {relpath: host file}, omit [relpaths])`` of the trial ``/public``."""
    files = form_files()
    for need in TEXTS + tuple(f'{PACKAGE_DIR}/{n}' for n in PACKAGE_OURS):
        if need not in files:
            raise ValueError(f'{TASK_ID} trial form lacks {need}')
    bad = sorted(set(files) & set(OMIT))
    if bad:
        raise ValueError(f'{TASK_ID} trial form both delivers and omits {bad}')
    return files, list(OMIT)


def build_manifest(frozen_manifest: dict) -> dict:
    """The delivered ``manifest.json``: the release ``files`` map without :data:`OMIT`, with the
    sha256 of every form file; the field-contract keys are removed and ``score_binding`` is
    :data:`TRIAL_SCORE_BINDING`."""
    out = {k: v for k, v in frozen_manifest.items() if k not in ('field_protocol', 'field_contract_sha256')}
    if 'score_binding' in out:
        out['score_binding'] = dict(TRIAL_SCORE_BINDING)
    files = {k: v for k, v in frozen_manifest['files'].items() if k not in OMIT}
    for rel, path in form_files().items():
        if rel != MANIFEST:
            files[rel] = _sha256(path)
    out['files'] = dict(sorted(files.items()))
    return out


# --------------------------------------------------------------------------- packages
def _lit(x) -> str:
    v = float(x)
    if not math.isfinite(v) or isinstance(x, bool):
        raise ValueError('finite values required')
    return repr(v)


def render_model(text: str, mass, inertia, friction) -> str:
    """``model.py`` text with the specimen's mass, diagonal inertia (3) and sliding friction set."""
    for a in (ANCHOR_INERTIAL, ANCHOR_FRICTION):
        if text.count(a) != 1:
            raise ValueError('model.py anchor missing or repeated')
    inertia = [_lit(v) for v in inertia]
    if len(inertia) != 3:
        raise ValueError('three inertia values required')
    text = text.replace(ANCHOR_INERTIAL, f"    ET.SubElement(body,'inertial',pos='0 0 0',mass='{_lit(mass)}',"
                                         f"diaginertia='{' '.join(inertia)}')\n")
    return text.replace(ANCHOR_FRICTION, f"True,friction='{_lit(friction)} 0.001 0.0001',condim='4'")


def assemble(public_root, dest) -> Path:
    """The unmodified rewritten package at ``dest`` (release package files + form files)."""
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    tree = Path(public_root) / PACKAGE_DIR
    for n in PACKAGE_FROM_TREE:
        shutil.copyfile(tree / n, dest / n)
    for n in PACKAGE_OURS:
        shutil.copyfile(FORM / PACKAGE_DIR / n, dest / n)
    for p in dest.iterdir():
        p.chmod(0o644)
    return dest


def truth_literals(private_root=None, private_case=None) -> dict:
    """``{'mass', 'inertia': [3], 'friction'}`` (repr strings) of the hidden world, from the trial's
    private literal file; its recorded sha256 must match the release's private case file."""
    root = Path(private_root) if private_root is not None else private_dir()
    data = json.loads((root / 'truth' / 'literals.json').read_text())
    case = Path(private_case) if private_case is not None else release().private_cases
    if _sha256(case) != data['private_sha256']:
        raise ValueError(f'{TASK_ID}: the private case file differs from the one the truth literals were taken from')
    return data['hidden']


def variant_package(dest, mass, inertia, friction, *, public_root=None) -> Path:
    out = assemble(public_root or release().public, dest)
    (out / 'model.py').write_text(render_model((out / 'model.py').read_text(), mass, inertia, friction))
    return out


def truth_package(host_dir, source=None, *, public_root=None, private_root=None, private_case=None) -> Path:
    """The TRUTH package (trusted side only) under ``host_dir``."""
    t = truth_literals(private_root, private_case)
    return variant_package(host_dir, t['mass'], t['inertia'], t['friction'], public_root=public_root)


def original_package(host_dir, source=None, *, public_root=None) -> Path:
    """The unmodified rewritten package (identical to the delivered ``/public/<PACKAGE_DIR>``)."""
    return assemble(public_root or release().public, host_dir)


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    return private_dir() / 'sequences' / 'D11.5_test_sequences.json'


def sequences_sha256() -> str:
    return SEQUENCES_SHA256


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != SEQUENCES_SHA256:
        raise ValueError(f'{TASK_ID} test sequences differ from SEQUENCES_SHA256')
    return data


def _sequences() -> list:
    return json.loads(sequences_bytes())['sequences']


def expected_frames() -> list:
    """Frames per test sequence: actions + 1 (frame 0 is the state after construction, frame k
    the state after the k-th action); every frame is recorded."""
    return [len(s['actions']) + 1 for s in _sequences()]


def windows_file() -> Path:
    return private_dir() / 'sequences' / 'D11.5_trusted_windows.json'


def scored_windows() -> list:
    """Per sequence the scored ``[first, last)`` frames (trusted side only; never delivered to a
    Pod): from one frame before the specimen first moves differently in any reference variant,
    to the end."""
    data = windows_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != WINDOWS_SHA256:
        raise ValueError(f'{TASK_ID} scored windows differ from WINDOWS_SHA256')
    wins = json.loads(data)['windows']
    if len(wins) != len(_sequences()):
        raise ValueError(f'{TASK_ID}: one scored window per sequence required')
    return [[int(w[0]), int(w[1])] for w in wins]


def sequence_seconds_limits() -> list:
    """Per-sequence wall limits ``max(60, 5 x original)`` = 60 s (the RUNNER's ``LIMIT``)."""
    return [SEQUENCE_SECONDS_LIMIT] * len(_sequences())


def resources():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources(cpu='8', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                     memory_mounts={'/dev/shm': 256}, materials_size='2Gi')


# --------------------------------------------------------------------------- the in-Pod runner
RUNNER = r'''"""CaesrBench C4 source-trial runner, D11.5 (ours; standard library + the runtime's numpy/mujoco).

    python3 runner.py --package DIR --sequences FILE --out DIR

Imports the simulator package in DIR as the package ``sim`` (DIR is its package path, so relative
imports work; the package itself finds the robot assets in /public/data/d11_5_rigid_object). For
each sequence {"actions": [[8 numbers], ...]} in its own child process (wall limit LIMIT s): ``sim.world.World(render=False)``, then ``World.step(action)``
per action; frame 0 is the state after construction, frame k the state after the k-th action.
Markers: the eight corners of the body ``specimen`` (+-.06, +-.03, +-.0175 m in its frame), from
``World.data.xpos`` / ``xmat``. Writes every frame as OUT/seq_<k>.f64 (little-endian
float64, frames x 8 x 3) and OUT/result.json. Sequences run one at a time.
"""
import argparse, importlib, importlib.util, json, os, subprocess, sys, time
LIMIT = @LIMIT@
CORNERS = [[sx * .06, sy * .03, sz * .0175] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
def load(pkg):
    spec = importlib.util.spec_from_file_location('sim', os.path.join(pkg, '__init__.py'),
                                                  submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules['sim'] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module('sim.world')
def child(pkg, seq, out):
    import numpy as np
    wm = load(pkg)
    w = wm.World(render=False)
    b = w.model.body('specimen').id
    corners = np.array(CORNERS, dtype=float)
    def markers():
        return np.array(w.data.xpos[b], dtype=float) + corners @ np.array(w.data.xmat[b], dtype=float).reshape(3, 3).T
    frames = [markers()]
    for a in seq['actions']:
        w.step([float(x) for x in a])
        frames.append(markers())
    try:
        w.close()
    except Exception:
        pass
    arr = np.ascontiguousarray(np.asarray(frames, dtype='<f8'))
    if arr.shape != (len(seq['actions']) + 1, 8, 3) or not np.isfinite(arr).all():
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
    rows = []
    for k, s in enumerate(seqs):
        limit = LIMIT
        logp = os.path.join(a.out, 'seq_%d.log' % k)
        t0 = time.monotonic()
        with open(logp, 'wb') as log:
            p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package,
                                  '--sequences', a.sequences, '--out', a.out, '--child', str(k)],
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            status, err = 'ok', None
            try:
                rc = p.wait(timeout=limit)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, 9)
                p.wait()
                rc, status, err = None, 'timeout', 'exceeded %g s' % limit
        seconds = round(time.monotonic() - t0, 3)
        tail = open(logp, 'rb').read()[-4000:].decode('utf-8', 'replace')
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
        rows.append({'index': k, 'status': status, 'error': err, 'seconds': seconds,
                     'frames': (info or {}).get('frames'), 'points': (info or {}).get('points'),
                     'file': 'seq_%d.f64' % k if status == 'ok' else None})
        os.remove(logp)
    with open(os.path.join(a.out, 'result.json'), 'w') as f:
        json.dump({'runner': 'c4-source-trial-d115/1', 'sequences': rows}, f)
    return 0
if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMIT@', repr(SEQUENCE_SECONDS_LIMIT))
