"""D11.1 adapter of the C4 source trial ("submit the modified simulator source", 2026-11-13).

The agent gets the public D11.1 simulator rewritten so that it has no parameter entry and no
named tunable quantities (``overrides/D11.1.src/``): every formerly tunable quantity t1, t2, t3
now enters only through the plain number texts of one ``<inertial>`` element in ``model.py``
(eleven numbers, written like the other constant XML attribute texts there); the former
derivation module (``inertia.py``), the field contract and the diagnosis submission are not
delivered. Every Python file of the package is written in the one number form (``repr``); the
release files ``gateway.py`` and ``style.py`` are delivered as copies that differ from the release
only in that (:data:`NORMALISED_RELEASE_FILES`). The agent
copies the package to ``/work/submission/sim/``, edits it until it behaves like the live hidden
target, and submits the package. The shared skeleton (``c4_source_trial``) imports this module
lazily (see its docstring for the interface).

Truth package: the rewritten package with the hidden world's ``<inertial>`` attribute texts
written in (in the same number form as their neighbours), by one exact, anchored text substitution in ``model.py``
(:func:`render_model`); no release interpreter runs. The texts are those the release's
``model.scene_xml(parameters)`` emits for the hidden case (computed once on a sandbox copy of the
release runtime and kept in the private directory, ``truth/d111_inertial.json``, together with the
sha256 of the release's private case file they derive from), so the compiled MuJoCo model and the
trajectories equal the release ``World(parameters)`` bit for bit.

Runner contract (frozen in the task text): the package directory is imported under a synthetic
package name (``d111_sim``; the directory is the package path, so relative imports work and
nothing named ``caesrbench`` is needed); ``world.World(render=False)``; ``World.step(action)``
with eight floats; ``World.model`` / ``World.data`` (MuJoCo); bodies ``tool`` and ``hand`` read
from ``data.xpos`` / ``data.xmat`` after construction and after every action; ``World.close()``.
Public robot data: ``--robot DIR`` (sets ``CAESRBENCH_D111_ROBOT``, which the public ``model.py``
honours) or the package's own lookup (``/public/data/d11_1_inspection_lamp/panda``).
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import tempfile
from pathlib import Path

RUNTIME_PYTHON = '/opt/caesrbench/runtime/bin/python3'
TASK_ID = 'D11.1'
PACKAGE_DIR = 'src/caesrbench/tasks/d11_1_inspection_lamp'
SUBMISSION_REL = 'sim'
SUBMISSION_DIR = '/work/submission/sim'
HERE = Path(__file__).resolve().parent
FORM = HERE / 'overrides' / 'D11.1.src'
OVERRIDE_DIR = FORM
#: Files of the rewritten package (their suffixes are the ones a submission may contain).
PACKAGE_FILES = ('__init__.py', 'client.py', 'contract.py', 'file_client.py', 'gateway.py', 'model.py',
                 'resources.py', 'service.py', 'style.py', 'world.py')
REQUIRED_FILES = ('world.py',)
#: Release package files delivered as copies that differ only in the one number form (Addendum 5 P).
NORMALISED_RELEASE_FILES = ('gateway.py', 'style.py')
#: Public robot data the package (and every evaluation Pod) needs, read-only, at this path.
ROBOT_REL = 'data/d11_1_inspection_lamp/panda'
ROBOT_POD_PATH = '/public/data/d11_1_inspection_lamp/panda'
#: Both evaluation Pods receive the release's robot data read-only at /public/<dir>.
EVALUATION_PUBLIC_DIRS = (ROBOT_REL,)

#: Release public files not delivered in the trial form (the field contract, the diagnosis
#: submission and its checker, the score binding, and the mass-property construction).
OMIT = (
    'field_contract.json',
    'submission_template.json',
    'check_submission.py',
    'c4_metric.json',
    f'{PACKAGE_DIR}/inertia.py',
    f'{PACKAGE_DIR}/field_contract.json',
    f'{PACKAGE_DIR}/field_api.py',
    f'{PACKAGE_DIR}/submission.py',
    'src/caesrbench/tasks/c4_common/field_contract/__init__.py',
    'src/caesrbench/tasks/c4_common/field_contract/__main__.py',
    'src/caesrbench/tasks/c4_common/field_contract/compat.py',
)

#: Marker-position floor p (metres) of S = max(3 p, 0.05 m) (rule:
#: the smallest round p at which the truth under a last-digit / 1e-12 literal perturbation keeps a
#: task score >= 97, with m >= 20 p on every sequence). Contact makes trajectories brittle: such a
#: perturbation already moves the settled rod by ~13 um and gives 14-59 um in the scored windows
#: (truth perturbed: 98.0 at p = 1e-5); the unmodified window errors m are 19-30 mm, so S = 0.05 m
#: on every sequence and the unmodified package scores 4.7619. A tenth candidate sequence (m 7.1 mm,
#: perturbation error 165 um) was dropped: with it the rule would need p = 5e-4 > m / 20.
POSITION_FLOOR_M = 1e-5
#: Per point and frame error clip before averaging (contact-rich task: one dropped rod should not
#: dominate a sequence); metres.
ERROR_CAP_M = 0.05
#: Marker points per frame: 6 on the rod (body ``tool``), 2 on the hand.
MARKER_POINTS = 8

#: The line's private directory relative to the workspace (``c4_d10_cases.workspace()``).
PRIVATE_REL = '.cache/harbor/agentpod/c4-private/src-d111'
SEQUENCES_NAME = 'sequences/d111_sequences.json'
SEQUENCES_SHA256 = '02d44faa9656a0ea002273ad5ed75bf3a4c489c9282b05a17dce112547e90804'
#: Scored frame windows [first, last) per sequence (frame 0 = settled initial state, frame k =
#: after k actions): 25 frames (0.5 s) while the rod is held and moved after the lift. The
#: sequences file (delivered to the Pod) holds only actions; these stay in trusted code.
WINDOWS = ((275, 300), (275, 300), (265, 290), (250, 275), (285, 310), (280, 305), (245, 270),
           (230, 255), (260, 285))
#: Wall time of the unmodified package per sequence, sandbox, single process (s), 2026-11-13, and
#: the per-sequence limit of a submission max(60, 5 x that).
ORIGINAL_SECONDS = (3.32, 3.42, 3.32, 3.37, 3.42, 3.47, 3.47, 3.47, 3.37)
SEQUENCE_SECONDS_LIMITS = tuple(float(max(60, 5 * x)) for x in ORIGINAL_SECONDS)
#: Whole runner call: the sum of the sequence limits plus a start-up allowance.
TOTAL_SECONDS_LIMIT = sum(SEQUENCE_SECONDS_LIMITS) + 120.0

#: The ``<inertial>`` element of the rewritten ``model.py`` (exactly once).
ANCHOR = ("    ET.SubElement(lamp,'inertial',pos='0.04 0 0',mass='0.6',\n"
          "                  diaginertia='5.161e-05 0.009 0.009',quat='1 0 0 0')\n")
ATTRS = ('pos', 'mass', 'diaginertia', 'quat')
SIZES = {'pos': 3, 'mass': 1, 'diaginertia': 3, 'quat': 4}


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def private_dir() -> Path:
    """Host-only directory of the trial's private files (sequences, truth literals); no override."""
    from caesrbench.agentpod.tasks import c4_d10_cases
    return c4_d10_cases.workspace() / PRIVATE_REL


def release():
    from caesrbench.agentpod.tasks.c4_release import release as _release
    return _release(TASK_ID)


# --------------------------------------------------------------------------- public form
def form_files() -> dict:
    """``{relpath: host file}`` of every regular file of ``overrides/D11.1.src`` (no links)."""
    out = {}
    for p in sorted(FORM.rglob('*')):
        if p.is_symlink():
            raise ValueError(f'link in the trial form: {p}')
        if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc':
            out[p.relative_to(FORM).as_posix()] = p
    return out


def build_manifest(frozen_manifest: dict, public_root) -> dict:
    """The delivered ``manifest.json``: hashes of exactly the delivered files (release public tree
    minus :data:`OMIT`, with the form files laid over it); release-only keys about the field
    contract and the score binding are dropped."""
    root = Path(public_root)
    files = {p.relative_to(root).as_posix(): _sha256(p) for p in sorted(root.rglob('*'))
             if p.is_file() and not p.is_symlink() and p.relative_to(root).as_posix() not in OMIT}
    for rel, path in form_files().items():
        files[rel] = _sha256(path)
    files.pop('manifest.json', None)
    out = {k: v for k, v in frozen_manifest.items()
           if k not in ('field_protocol', 'field_contract_sha256', 'score_binding')}
    out['files'] = dict(sorted(files.items()))
    return out


def public_form(host_dir=None) -> tuple[dict, list]:
    """The trial form of ``/public``: ``(overrides {relpath: host file}, omitted relpaths)``.
    ``host_dir`` is unused (every form file is committed)."""
    files = form_files()
    for need in (f'{PACKAGE_DIR}/model.py', f'{PACKAGE_DIR}/world.py', f'{PACKAGE_DIR}/file_client.py',
                 'TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'interface.json', 'manifest.json',
                 'instruction_config.json'):
        if need not in files:
            raise ValueError(f'trial form lacks {need}')
    bad = sorted(set(files) & set(OMIT))
    if bad:
        raise ValueError(f'trial form both delivers and omits {bad}')
    return files, list(OMIT)


# --------------------------------------------------------------------------- packages
def _number_text(token: str) -> str:
    """``token`` (checked to be the ``%.14g`` text of a finite float, as ``model.vec`` writes) in the
    one number form of the delivered strings: ``repr`` of the value when it has a decimal point,
    else unchanged (integers and exponent forms such as ``5e-05`` already are). Same value."""
    value = float(token)
    if not math.isfinite(value):
        raise ValueError('finite values required')
    if f'{value:.14g}' != token:
        raise ValueError(f'{token!r} is not a %.14g text')
    return repr(value) if '.' in token else token


def render_model(text: str, inertial: dict) -> str:
    """``model.py`` text with the ``<inertial>`` attribute texts ``inertial`` (``pos``,
    ``diaginertia``, ``quat``: space-separated ``%.14g`` texts as ``model.vec`` writes them;
    ``mass``: the ``str()`` of the float) written in as the element's attribute texts; the scene
    XML then carries exactly these texts."""
    if text.count(ANCHOR) != 1:
        raise ValueError(f'model.py <inertial> anchor occurs {text.count(ANCHOR)} times, not once')
    if set(inertial) != set(ATTRS):
        raise ValueError('pos, mass, diaginertia and quat required')
    parts = {k: str(inertial[k]).split(' ') for k in ATTRS}
    for k in ATTRS:
        if len(parts[k]) != SIZES[k]:
            raise ValueError(f'{k}: {SIZES[k]} numbers required')
    mass = float(parts['mass'][0])
    if not (math.isfinite(mass) and mass > 0) or repr(mass) != parts['mass'][0]:
        raise ValueError('mass must be the repr of a positive finite float')
    lit = {k: ' '.join(_number_text(t) for t in parts[k]) for k in ('pos', 'diaginertia', 'quat')}
    new = (f"    ET.SubElement(lamp,'inertial',pos='{lit['pos']}',mass='{parts['mass'][0]}',\n"
           f"                  diaginertia='{lit['diaginertia']}',quat='{lit['quat']}')\n")
    return text.replace(ANCHOR, new)


def _assemble(public_root, dest) -> Path:
    """The rewritten package (release package files minus omitted, plus form files) at ``dest``."""
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(dest)
    dest.mkdir(parents=True)
    src = Path(public_root) / PACKAGE_DIR
    for p in sorted(src.iterdir()):
        rel = f'{PACKAGE_DIR}/{p.name}'
        if p.is_file() and not p.is_symlink() and rel not in OMIT and p.suffix != '.pyc':
            shutil.copyfile(p, dest / p.name)
    for rel, p in form_files().items():
        if rel.startswith(PACKAGE_DIR + '/') and '/' not in rel[len(PACKAGE_DIR) + 1:]:
            shutil.copyfile(p, dest / Path(rel).name)
    names = sorted(p.name for p in dest.iterdir())
    if names != sorted(PACKAGE_FILES):
        raise ValueError(f'assembled package files {names} differ from PACKAGE_FILES')
    for p in dest.iterdir():
        p.chmod(0o644)
    return dest


def _public_root() -> Path:
    return release().public


def original_package(host_dir=None, *, public_root=None) -> Path:
    """The unmodified rewritten package (what the agent finds at ``/public/<PACKAGE_DIR>``)."""
    base = Path(host_dir) if host_dir is not None else Path(tempfile.mkdtemp(prefix='d111-original-'))
    return _assemble(public_root or _public_root(), base / 'original')


def variant_package(host_dir, inertial: dict, *, name='variant', public_root=None) -> Path:
    """The rewritten package with the ``<inertial>`` texts ``inertial`` as literals."""
    dest = _assemble(public_root or _public_root(), Path(host_dir) / name)
    model = dest / 'model.py'
    model.write_text(render_model(model.read_text(), inertial))
    return dest


def truth_inertial(path=None, *, private_cases=None) -> dict:
    """The hidden world's ``<inertial>`` texts (private; never printed), checked against the sha256
    of the release's private case file they were derived from."""
    path = Path(path) if path is not None else private_dir() / 'truth' / 'd111_inertial.json'
    data = json.loads(path.read_text())
    cases = Path(private_cases) if private_cases is not None else release().private_cases
    if data.get('private_cases_sha256') != _sha256(cases):
        raise ValueError('truth inertial texts do not derive from the release private case file')
    return {k: data['truth'][k] for k in ATTRS}


def truth_package(host_dir, *, truth_file=None, private_cases=None, public_root=None) -> Path:
    """The TRUTH source: the rewritten package with the hidden values as literals."""
    return variant_package(host_dir, truth_inertial(truth_file, private_cases=private_cases),
                           name='truth', public_root=public_root)


# --------------------------------------------------------------------------- sequences
def sequences_file() -> Path:
    """Private host path of the test sequences, checked against :data:`SEQUENCES_SHA256`."""
    path = private_dir() / SEQUENCES_NAME
    if _sha256(path) != SEQUENCES_SHA256:
        raise ValueError(f'{path}: sha256 differs from SEQUENCES_SHA256')
    return path


def sequences_bytes() -> bytes:
    data = sequences_file().read_bytes()
    if hashlib.sha256(data).hexdigest() != SEQUENCES_SHA256:
        raise ValueError('sequences changed while reading')
    return data


def _sequences() -> list:
    return json.loads(sequences_bytes())['sequences']


def expected_frames() -> list:
    """Frames per sequence: the state after construction plus one per action."""
    return [len(s['actions']) + 1 for s in _sequences()]


def scored_windows() -> list:
    """Per sequence ``[first, last)`` frame window that is scored (frames outside are run)."""
    return [list(w) for w in WINDOWS]


def sequence_seconds_limits() -> list:
    """Per-sequence wall-time limit (s) of a submission: max(60, 5 x the original's sandbox time)."""
    return list(SEQUENCE_SECONDS_LIMITS)


# --------------------------------------------------------------------------- runner
RUNNER = r'''"""D11.1 source-trial runner (trusted code; the same for submission, truth and original).

python3 -I -B runner.py --package DIR --sequences FILE --out OUTDIR [--robot DIR] [--name NAME]

Every sequence runs in its own child process (this file with --child K) under the sequence's own
wall-time limit (LIMITS[k]; the child is killed when it is exceeded: status "timeout").
The child imports the package in DIR under the synthetic package name NAME (default d111_sim;
DIR is the package path, so relative imports work), builds world.World(render=False), records
the marker points after construction and after every World.step(action), and writes
OUTDIR/seq_K.f64 (little-endian float64, shape (frames, 8, 3), C order) and OUTDIR/seq_K.json
(status). The parent writes OUTDIR/result.json: {"sequences": [{"index", "status", "error",
"file", "seconds"}]}. A sequence that raises, returns a non-finite marker position or exceeds
its limit has a status other than "ok".
"""
import argparse, importlib, importlib.util, json, os, signal, subprocess, sys, time, traceback
sys.dont_write_bytecode = True
VERSION = 'd111-source-trial-runner-v1'
LIMITS = @LIMITS@
# Fixed points in the body frames of the rod ("tool") and of the "hand", metres.
MARKERS = (('tool', (-0.24, 0.0, 0.0)), ('tool', (0.26, 0.0, 0.0)), ('tool', (0.0, 0.016, 0.0)),
           ('tool', (0.0, 0.0, 0.016)), ('tool', (0.14, -0.016, 0.0)), ('tool', (-0.13, 0.0, -0.016)),
           ('hand', (0.0, 0.0, 0.1034)), ('hand', (0.0, 0.05, 0.05)))


def load(directory, name):
    directory = os.path.abspath(directory)
    init = os.path.join(directory, '__init__.py')
    if os.path.isfile(init):
        spec = importlib.util.spec_from_file_location(name, init, submodule_search_locations=[directory])
    else:
        spec = importlib.util.spec_from_loader(name, None, is_package=True)
        spec.submodule_search_locations = [directory]
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    if spec.loader is not None:
        spec.loader.exec_module(module)
    return importlib.import_module(name + '.world')


def child(a):
    import numpy as np
    k = a.child
    seq = json.loads(open(a.sequences, 'rb').read())['sequences'][k]
    status = {'index': k, 'status': 'error', 'error': None}
    world = None
    try:
        world_module = load(a.package, a.name)
        world = world_module.World(render=False)
        model, data = world.model, world.data
        ids = [int(model.body(b).id) for b, _ in MARKERS]
        offs = np.array([o for _, o in MARKERS], dtype=np.float64)
        out = np.empty((len(seq['actions']) + 1, len(MARKERS), 3), dtype=np.float64)
        def record(i):
            xpos = np.asarray(data.xpos, dtype=np.float64)
            xmat = np.asarray(data.xmat, dtype=np.float64)
            for j, b in enumerate(ids):
                out[i, j] = xpos[b] + xmat[b].reshape(3, 3) @ offs[j]
            if not np.isfinite(out[i]).all():
                raise FloatingPointError(f'non-finite marker position at frame {i}')
        record(0)
        for i, action in enumerate(seq['actions'], 1):
            world.step([float(x) for x in action])
            record(i)
        tmp = os.path.join(a.out, f'seq_{k}.f64.tmp')
        out.astype('<f8').tofile(tmp)
        os.replace(tmp, os.path.join(a.out, f'seq_{k}.f64'))
        status.update(status='ok')
    except BaseException as exc:  # noqa: BLE001 - any failure scores 0 for this sequence
        status.update(status='error', error=(type(exc).__name__ + ': ' + str(exc))[:400],
                      trace=traceback.format_exc()[-1500:])
    finally:
        if world is not None:
            try:
                world.close()
            except BaseException:  # noqa: BLE001
                pass
    with open(os.path.join(a.out, f'seq_{k}.json'), 'w') as f:
        json.dump(status, f)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--package', required=True); ap.add_argument('--sequences', required=True)
    ap.add_argument('--out', required=True); ap.add_argument('--name', default='d111_sim')
    ap.add_argument('--robot'); ap.add_argument('--child', type=int)
    a = ap.parse_args()
    if a.robot:
        os.environ['CAESRBENCH_D111_ROBOT'] = os.path.abspath(a.robot)
    if a.child is not None:
        return child(a)
    os.makedirs(a.out, exist_ok=True)
    with open(a.sequences, 'rb') as f:
        seqs = json.loads(f.read())['sequences']
    rows = []
    def write():
        tmp = os.path.join(a.out, 'result.json.tmp')
        with open(tmp, 'w') as f:
            json.dump({'version': VERSION, 'sequences': rows}, f)
        os.replace(tmp, os.path.join(a.out, 'result.json'))
    for k, s in enumerate(seqs):
        limit = float(LIMITS[k]) if k < len(LIMITS) else 60.0
        argv = [sys.executable, '-I', '-B', os.path.abspath(__file__), '--package', a.package, '--sequences',
                a.sequences, '--out', a.out, '--name', a.name, '--child', str(k)]
        if a.robot:
            argv += ['--robot', a.robot]
        start = time.monotonic()
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            proc.wait(timeout=limit)
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()
        seconds = time.monotonic() - start
        row = {'index': k, 'id': s.get('id'), 'status': 'error', 'error': None, 'seconds': round(seconds, 3)}
        if timed_out:
            row.update(status='timeout', error=f'over the {limit:g} s limit of this sequence')
        else:
            try:
                with open(os.path.join(a.out, f'seq_{k}.json')) as f:
                    st = json.load(f)
                row.update(status=str(st.get('status')), error=st.get('error'))
            except (OSError, ValueError) as exc:
                row.update(status='error', error=f'no child status (exit {proc.returncode}): {exc}'[:300])
        if row['status'] == 'ok':
            row['file'] = f'seq_{k}.f64'
        else:
            try:
                os.remove(os.path.join(a.out, f'seq_{k}.f64'))
            except OSError:
                pass
        rows.append(row)
        write()
    write()
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''.replace('@LIMITS@', repr(list(SEQUENCE_SECONDS_LIMITS)))
