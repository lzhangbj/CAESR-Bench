"""Trial "submit the modified simulator source".

Switch: ``$CAESRBENCH_C4_SOURCE_TRIAL=1`` (set for every child by ``c4_official --source-trial``;
default off: everything as before, bit for bit), only for :data:`TASKS`. With the switch on, the
task's ``/public`` is the trial form of its adapter (the simulator source without a parameter
entry, list of quantities or field contract), the agent submits a modified copy of the public
simulator package at ``/work/submission/<SUBMISSION_REL>``, and :class:`SourceTrialEvaluation`
scores the behaviour of that package on private test action sequences.

Adapter interface (one module ``c4_source_trial_<short>.py`` per task, <short> = d101 .. d115,
imported lazily by :func:`adapter`; a missing module is an error for that task only):

Required:

* ``RUNTIME_PYTHON`` (the in-Pod interpreter launcher of the submit-time syntax check);
* ``TASK_ID``; ``PACKAGE_DIR`` (the package inside ``/public`` the agent copies); ``SUBMISSION_REL``
  (relative to ``/work/submission``, e.g. ``sim``) and ``SUBMISSION_DIR`` (``/work/submission/sim``);
  ``PACKAGE_FILES`` (file names of the original package; their suffixes are the allowed ones) and
  ``REQUIRED_FILES`` (must exist in a submission); ``OVERRIDE_DIR`` (holds the trial ``TASK.md``);
* ``release()`` -> :class:`c4_release.Release` (its ``python_tree`` is the evaluation runtime);
* ``public_form() -> (overrides {relpath: host file}, omit [relpaths])``: the trial ``/public`` of
  the AGENT Pod (overrides laid over the release's public tree; ``omit`` not delivered); the
  override set includes the public hash manifest (``MANIFEST``, default ``manifest.json``) listing
  exactly the delivered files;
* ``RUNNER``: the text of the in-Pod runner (plain Python; standard library + the runtime's
  numerical stack), called as ``python3 -I -B runner.py --package DIR --sequences FILE --out OUT``
  for the submission, the truth package and the original package alike;
* ``sequences_bytes()`` (the private test sequences, checked against the pin in
  ``c4_source_trial.json``; the format is the adapter's own). THESE BYTES GO INTO THE PROGRAM POD
  as the runner's ``--sequences`` file, so they hold ONLY actions and initial settings (payloads,
  start states, seeds of the known setup): nothing derived from the truth, no scored windows, limits,
  expected frames, onsets, references or results. An adapter that needs per-sequence metadata keeps
  it in adapter code or in a SECOND private file that never leaves the host. ``--check`` refuses
  delivered bytes that parse as JSON with any key (at any depth) matching :data:`FORBIDDEN_SEQUENCE_KEYS`;
* ``expected_frames()`` -> list of the number of frames per sequence (trusted side);
* ``truth_package(host_dir)`` / ``original_package(host_dir)`` -> package directory (host side; the
  truth by text/number substitution, no release interpreter);
* ``private_dir()`` (host-only directory: sequences, reference cache, temporary trusted packages);
* ``POSITION_FLOOR_M`` (p), ``MARKER_POINTS`` (points per frame);
* ``sequence_seconds_limits()`` -> per-sequence wall-time limits (s) for a submission, ``max(60 s,
  5 x the original simulator's wall time for that sequence)``, enforced by the RUNNER (each sequence
  in a child process; over its limit: status ``timeout``, score 0, reason recorded) and
  ``TOTAL_SECONDS_LIMIT`` (the whole runner call in the Pod; enforced by the host).

Optional: ``scored_windows()`` -> per sequence ``[first, last)`` (frame indices; frames outside are run
but not scored) or None (all frames); ``ERROR_CAP_M`` (each point-and-frame position error is
clipped at this value before averaging, for e and m alike); ``resources()`` (``spec.Resources`` of
both evaluation Pods; default :data:`DEFAULT_RESOURCES`, CPU only); ``MANIFEST``; ``RUNTIME_NOTE`` (default: the skeleton's note, for D11 with the family's sentence on the
live target); ``EVALUATION_PUBLIC_DIRS`` (directories relative to the release's public tree that both
evaluation Pods receive read-only at the same ``/public/<dir>`` paths, from the release tree with its
verified hashes, never from the submission; default none);
``BUILD`` = ``{'argv': [...]`` (or ``'cmd': '<shell text>'``)``, 'seconds': N}``: run inside the Pod in
the package directory before the runner, identically for the submission, the truth and the original
package (each in its Pod); a failed or timed-out build of the submission scores 0 on every sequence
(status ``build_failed``, reason recorded); a failed build of a reference package is an
infrastructure error (no score). Nothing is built or run at submit time.

RUNNER OUTPUT LAYOUT (fixed; read as untrusted data by :func:`read_output`): the directory OUT holds

* ``OUT/result.json`` (UTF-8 JSON, at most 65536 bytes, no NaN/Infinity):
  ``{"sequences": [{"index": k, "status": "ok" | <other text>, "error": <text or null>,
  "file": "seq_<k>.f64" (when ok)}, ...]}``; ``k`` is the 0-based position of the sequence in the
  adapter's sequence file; a sequence that is not listed, or whose status is not ``ok``, scores 0;
  other keys are ignored;
* for each ``ok`` sequence ``OUT/seq_<k>.f64``: the raw little-endian IEEE float64 array of shape
  ``(frames, points, 3)`` in C order (frame-major, then point, then x/y/z in metres, world frame),
  exactly ``frames x points x 24`` bytes, where ``frames`` is ``expected_frames()[k]`` and ``points``
  ``MARKER_POINTS`` (both from the trusted side; any other size, or a non-finite value, fails the
  sequence); every frame is recorded, also those outside the scored window;
* nothing else is read (at most 64 entries are copied out). The frame window is NOT recorded in the
  output: it comes from the adapter's trusted ``scored_windows()``.

Score: per sequence ``e`` = mean over all marker points and the scored frames
of the Euclidean position error (m, clipped at ``ERROR_CAP_M`` when defined) between the
submission's and the truth's runs; ``m`` = the same for
the original package; ``S = max(3 p, 0.05 m)``; sequence score ``100 / (1 + e / S)``; before scoring, every sequence must
have ``m >= MIN_M_OVER_P x p`` = 20 p (else the evaluation is refused as a configuration error naming
the sequence, its m and the threshold; no score). An adapter chooses p as the smallest round value for
which the truth package under a last-digit perturbation still scores >= 97; with m >= 20 p the
unmodified package scores between 4.76 and about 13 on every sequence; a sequence that
fails, diverges, is non-finite, misshaped or over its time limit scores 0; task score = mean.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import math
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import time
import traceback
import uuid
from array import array
from dataclasses import dataclass
from pathlib import Path

ENV = 'CAESRBENCH_C4_SOURCE_TRIAL'
TASKS = tuple(f'D{f}.{n}' for f in (10, 11) for n in range(1, 6))
ADAPTER_MODULES = {t: 'caesrbench.agentpod.tasks.c4_source_trial_d' + t[1:].replace('.', '') for t in TASKS}
PIN_FILE = Path(__file__).resolve().with_name('c4_source_trial.json')
MODULE_PATH = 'src/caesrbench/agentpod/tasks/c4_source_trial.py'
MAX_FILES = 64
MAX_TOTAL_BYTES = 8 << 20
RESULT_JSON_MAX = 65536
FORMULA_VERSION = 'c4-source-trial-score/1'
FORMULA = ('e = mean over marker points and frames of |x_submission - x_truth| (m); m = the same for the '
           'original source; S = max(3 p, 0.05 m); sequence score = 100 / (1 + e / S); a failed, '
           'diverged, non-finite, misshaped or timed-out sequence scores 0; task score = mean over sequences')
EVIDENCE_NAME = 'source_trial.json'
POD_START_TIMEOUT = 1800
ACCEPTED = 'simulator package accepted (structure and Python syntax only; no correctness feedback)'


class SourceTrialError(ValueError):
    pass


def setting() -> bool:
    raw = os.environ.get(ENV)
    if raw in (None, '', '0'):
        return False
    if raw != '1':
        raise SourceTrialError(f'{ENV}={raw!r}: must be 1 (on) or unset/0 (off)')
    return True


def enabled(task_id: str) -> bool:
    """True when the switch is on and ``task_id`` takes part in the trial."""
    return setting() and task_id in TASKS


def adapter(task_id: str):
    if task_id not in TASKS:
        raise SourceTrialError(f'{task_id} is not part of the source trial {TASKS}')
    name = ADAPTER_MODULES[task_id]
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name:
            raise SourceTrialError(f'{task_id}: the source-trial adapter {name} does not exist yet') from exc
        raise


def pins() -> dict:
    return json.loads(PIN_FILE.read_text())


# --------------------------------------------------------------------------- submission check
def package_files(root) -> dict:
    """``{relative path: host path}`` of a host package directory; raises ``SourceTrialError`` on a
    link, special file, ``..`` or too many entries. ``__pycache__`` directories are ignored."""
    root = Path(root)
    try:
        st = os.lstat(root)
    except FileNotFoundError:
        raise SourceTrialError('is missing or not a directory (a link is not accepted)') from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise SourceTrialError('is missing or not a directory (a link is not accepted)')
    out, entries = {}, 0
    for d, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if x != '__pycache__')
        for n in sorted(dirs + names):
            p = Path(d) / n
            entries += 1
            if entries > 4 * MAX_FILES:
                raise SourceTrialError(f'more than {MAX_FILES} files')
            m = os.lstat(p).st_mode
            if stat.S_ISLNK(m):
                raise SourceTrialError(f'{p.relative_to(root).as_posix()} is a link (not accepted)')
            if stat.S_ISDIR(m):
                continue
            if not stat.S_ISREG(m):
                raise SourceTrialError(f'{p.relative_to(root).as_posix()} is not a regular file')
            if n.endswith(('.pyc', '.pyo')):
                continue
            out[p.relative_to(root).as_posix()] = p
    return out


def check_package(root, ad) -> tuple[bool, str, dict]:
    """Host-side structure check of a submitted package (nothing is executed): only regular files
    and directories, at most :data:`MAX_FILES` files and :data:`MAX_TOTAL_BYTES` bytes, suffixes of
    the original package only, and the package's required files present. The Python syntax is
    checked in the agent container at submit time (``TaskSpec.submission_python``)."""
    where = ad.SUBMISSION_DIR
    try:
        files = package_files(root)
    except (SourceTrialError, OSError) as exc:
        return False, f'{where}: {exc}', {}
    if len(files) > MAX_FILES:
        return False, f'{where}: {len(files)} files, at most {MAX_FILES}', {}
    total = sum(p.stat().st_size for p in files.values())
    if total > MAX_TOTAL_BYTES:
        return False, f'{where}: {total} bytes, at most {MAX_TOTAL_BYTES}', {}
    allowed = sorted({Path(n).suffix for n in ad.PACKAGE_FILES})
    bad = sorted(n for n in files if Path(n).suffix not in allowed)
    if bad:
        return False, f'{where}: files with suffixes other than {allowed}: {bad[:5]}', {}
    missing = [n for n in ad.REQUIRED_FILES if n not in files]
    if missing:
        return False, f'{where}: required files missing: {missing}', {}
    for n, p in files.items():
        if n.endswith('.py'):
            try:
                p.read_bytes().decode('utf-8')
            except UnicodeDecodeError:
                return False, f'{where}/{n} is not UTF-8 text', {}
    return True, ACCEPTED, files


def validate(task_id: str, path, evidence_dir=None) -> tuple[bool, str]:
    """``TaskSpec.validate`` of the trial form: ``path`` is the host copy of /work/submission."""
    ad = adapter(task_id)
    ok, reason, _ = check_package(Path(path) / ad.SUBMISSION_REL, ad)
    return ok, reason


def tree_digest(files: dict) -> str:
    h = hashlib.sha256()
    for n in sorted(files):
        h.update(n.encode() + b'\0' + hashlib.sha256(Path(files[n]).read_bytes()).hexdigest().encode() + b'\n')
    return h.hexdigest()


def submission_python(ad) -> dict:
    return {'interpreter': ad.RUNTIME_PYTHON, 'files': [f'{ad.SUBMISSION_REL}/**/*.py'], 'mandatory': True}


PUBLIC_CHECK = r'''#!/bin/sh
# public-check of the source trial: the package directory as caesrbench-submit checks it.
# Nothing in it is imported or run.
d=@DIR@
if [ -L "$d" ] || [ ! -d "$d" ]; then echo "$d is missing or not a directory (a link is not accepted)"; exit 1; fi
bad=$(find "$d" \( -type l -o ! -type f ! -type d \) -print | head -n 5)
if [ -n "$bad" ]; then echo "links or special files are not accepted: $bad"; exit 1; fi
n=$(find "$d" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' | wc -l)
if [ "$n" -gt @MAXFILES@ ]; then echo "$n files, at most @MAXFILES@"; exit 1; fi
b=$(find "$d" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -printf '%s\n' | awk '{s+=$1} END {print s+0}')
if [ "$b" -gt @MAXBYTES@ ]; then echo "$b bytes, at most @MAXBYTES@"; exit 1; fi
other=$(find "$d" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' @SUFFIXES@ -print | head -n 5)
if [ -n "$other" ]; then echo "only @SUFFIXTEXT@ files are accepted: $other"; exit 1; fi
for f in @REQUIRED@; do [ -f "$d/$f" ] || { echo "required file missing: $d/$f"; exit 1; }; done
/opt/caesrbench/runtime/bin/python3 -I -B -S /opt/caesrbench/runtime/bin/wb_syntax_check.py "$d" '["**/*.py"]' @MAXFILES@ 4194304 --human
rc=$?
echo 'structure and syntax only; no correctness feedback'
exit $rc
'''


def public_check_text(ad) -> str:
    suffixes = sorted({Path(n).suffix for n in ad.PACKAGE_FILES})
    expr = ' '.join(f"! -name '*{s}'" for s in suffixes)
    return (PUBLIC_CHECK.replace('@DIR@', shlex.quote(ad.SUBMISSION_DIR)).replace('@MAXFILES@', str(MAX_FILES))
            .replace('@MAXBYTES@', str(MAX_TOTAL_BYTES)).replace('@SUFFIXES@', expr)
            .replace('@SUFFIXTEXT@', ', '.join(suffixes)).replace('@REQUIRED@', ' '.join(ad.REQUIRED_FILES)))


# --------------------------------------------------------------------------- delivery check
FORBIDDEN_TEXT = ('field_contract', 'schema_contract', 'schema.json', 'original.json', 'diagnosis.json',
                  'check_submission', 'original_parameters', 'validate_parameters', 'submission_template',
                  'FIELDS')


def delivered(public_root, overrides: dict, omit) -> dict:
    """``{relative path: host file}`` of the trial ``/public`` exactly as delivered."""
    root = Path(public_root)
    omit = set(omit)
    out = {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*'))
           if p.is_file() and not p.is_symlink() and p.relative_to(root).as_posix() not in omit}
    out.update({str(k): Path(v) for k, v in overrides.items()})
    return out


def check_delivery(task_id: str, public_root, overrides: dict, omit, manifest_name: str = 'manifest.json') -> int:
    """Refuse a trial ``/public`` that would still name the removed contract/vector files, that would
    state the number of changed quantities, or whose hash manifest does not list exactly the
    delivered files with their hashes. Returns the number of delivered files."""
    from caesrbench.agentpod.tasks import c4_delivery_check
    files = delivered(public_root, overrides, omit)
    for rel in omit:
        if rel in overrides:
            raise SourceTrialError(f'{task_id}: {rel} is both omitted and overridden')
    hits = []
    for rel, path in files.items():
        if path.suffix.lower() not in c4_delivery_check.TEXT_SUFFIXES or rel == manifest_name:
            continue
        for k, line in enumerate(path.read_text(errors='ignore').splitlines(), 1):
            if any(w in line for w in FORBIDDEN_TEXT) or c4_delivery_check.D10_COUNT.search(line):
                hits.append((rel, k, line.strip()[:120]))
    if hits:
        raise SourceTrialError(f'{task_id}: the trial /public would still state {len(hits)} removed item(s), '
                               f'first: {hits[:3]}')
    man = json.loads(Path(files[manifest_name]).read_text())
    listed = man.get('files') if isinstance(man, dict) else None
    want = {rel: hashlib.sha256(p.read_bytes()).hexdigest() for rel, p in files.items() if rel != manifest_name}
    if listed != want:
        diff = sorted(set(listed or {}) ^ set(want)) or sorted(k for k in want if listed.get(k) != want[k])
        raise SourceTrialError(f'{task_id}: {manifest_name} does not list exactly the delivered files: {diff[:5]}')
    return len(files)


def manifest_for(public_root, overrides: dict, omit, base_manifest: dict, manifest_name='manifest.json') -> dict:
    """The trial hash manifest: ``base_manifest`` (the release's) with ``files`` replaced by the
    delivered files' hashes (used to generate the tracked override)."""
    files = delivered(public_root, overrides, omit)
    out = dict(base_manifest)
    out['files'] = {rel: hashlib.sha256(p.read_bytes()).hexdigest() for rel, p in sorted(files.items())
                    if rel != manifest_name}
    return out


def filtered_public(public_root, omit, dest, release_manifest: dict) -> tuple[Path, dict]:
    """Copy of the release's public tree without ``omit`` under ``dest`` (fresh); every copied file
    is checked against the release manifest. Returns ``(dest, {relpath: sha256})``."""
    root, dest = Path(public_root), Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    omit, kept = set(omit), {}
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink() or not p.is_file() or rel in omit:
            continue
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest / rel)
        digest = hashlib.sha256((dest / rel).read_bytes()).hexdigest()
        want = release_manifest.get(rel)
        if want is not None and want != digest:
            raise SourceTrialError(f'{rel}: copy differs from the release manifest')
        kept[rel] = digest
    return dest, kept


# --------------------------------------------------------------------------- task assembly (D10 and D11)
RUNTIME_NOTE = ('Python 3.12.14 with the pinned numerical packages (commands python and python3), Blender 4.5.3 '
                'LTS at /opt/blender/blender and g++ are preinstalled and read-only. One H100 GPU is available. '
                'The command public-check checks your simulator package directory /work/submission/sim '
                '(structure and Python syntax; nothing is run); it gives no correctness feedback.')


def checker_text() -> str:
    from caesrbench.agentpod import submit_checks
    return submit_checks.CHECKER_PATH.read_text()


def trial_launchers(ad, base: dict) -> dict:
    """The family's launchers with the trial ``public-check`` and the syntax checker beside them."""
    out = dict(base)
    out['public-check'] = public_check_text(ad)
    out['wb_syntax_check.py'] = checker_text()
    return out


@dataclass
class TrialParts:
    """What ``d10_task``/``d11_task`` change in the trial form (everything else stays the family's)."""
    task_id: str
    ad: object
    overrides: dict
    omit: list
    default_note: str | None = None        # the family's note when the adapter sets no RUNTIME_NOTE

    def public_material(self, host_dir, forbidden=()):
        """``/public`` of the AGENT Pod: a filtered copy of the release's public tree (without
        ``omit``; every file checked against the release manifest) under ``host_dir/public-trial``,
        with the adapter's overrides laid over it."""
        from caesrbench.agentpod.tasks.spec import Material
        rel = self.ad.release()
        man = rel.manifest(rel.rel(rel.public))
        dest, kept = filtered_public(rel.public, self.omit, Path(host_dir) / 'public-trial', man)
        mat = Material.dir(dest, '/public', kind='dir', manifest=kept, overrides=self.overrides)
        for p in [Path(x) for x in self.overrides.values()]:
            for bad in forbidden:
                if Path(os.path.abspath(p)).is_relative_to(bad):
                    raise AssertionError(f'/public override {p} is under {bad}')
        problems = mat.check()
        if problems:
            raise SourceTrialError(f'{self.task_id}: trial /public: {problems[:3]}')
        return mat

    def validate(self, path, evidence_dir=None):
        return validate(self.task_id, path, evidence_dir)

    @property
    def instruction_path(self) -> Path:
        return Path(self.ad.OVERRIDE_DIR) / 'TASK.md'

    @property
    def runtime_note(self) -> str:
        return getattr(self.ad, 'RUNTIME_NOTE', None) or self.default_note or RUNTIME_NOTE

    def spec_changes(self) -> dict:
        """TaskSpec keyword arguments of the trial form."""
        return dict(validate=self.validate, submission_python=submission_python(self.ad), reject_skipped=True,
                    evaluation=SourceTrialEvaluation(self.task_id), instruction_path=self.instruction_path,
                    runtime_note=self.runtime_note)


def task_parts(task_id: str) -> TrialParts:
    """The trial form of ``task_id`` (switch on): adapter, ``/public`` overrides and omissions, the
    delivery check (refuses before any Pod)."""
    ad = adapter(task_id)
    overrides, omit = ad.public_form()
    check_delivery(task_id, ad.release().public, overrides, omit, getattr(ad, 'MANIFEST', 'manifest.json'))
    return TrialParts(task_id, ad, dict(overrides), list(omit))


def trial_note(task_id: str) -> str:
    return (f'source trial (submit the modified simulator source): /public from the adapter '
            f'{ADAPTER_MODULES[task_id]}; evaluation in fresh offline Pods (c4_source_trial).')


# --------------------------------------------------------------------------- outputs and score
def _finite_json(data: bytes):
    def bad(x):
        raise ValueError(f'non-finite constant {x}')
    return json.loads(data.decode('utf-8'), parse_constant=bad)


def read_output(out_dir, expected_frames: list, points: int) -> list:
    """Parse a runner output directory copied out of a Pod (untrusted data): ``[{status, error,
    frames, points, values (flat list of floats) or None}]``, one per expected sequence. Nothing is
    executed; only ``result.json`` (bounded) and the named raw float64 files are read; a file whose
    size is not exactly frames x points x 3 x 8 bytes, or with a non-finite value, fails its sequence."""
    out_dir = Path(out_dir)
    rows = [{'index': k, 'status': 'missing', 'error': 'no result', 'frames': None, 'points': None, 'values': None}
            for k in range(len(expected_frames))]
    res = out_dir / 'result.json'
    try:
        if res.is_symlink() or not res.is_file() or res.stat().st_size > RESULT_JSON_MAX:
            raise ValueError('result.json missing, a link or too large')
        data = _finite_json(res.read_bytes())
        listed = data['sequences']
        if not isinstance(listed, list):
            raise ValueError('sequences is not a list')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        for r in rows:
            r['error'] = f'unreadable runner result: {exc}'[:300]
        return rows
    for item in listed[:len(rows)]:
        if not isinstance(item, dict) or not isinstance(item.get('index'), int) or isinstance(item.get('index'), bool) \
                or not 0 <= item['index'] < len(rows):
            continue
        k = item['index']
        row = rows[k]
        row['status'] = str(item.get('status'))[:40]
        row['error'] = None if item.get('error') is None else str(item.get('error'))[:500]
        if row['status'] != 'ok':
            continue
        frames, pts = expected_frames[k], points
        name = f'seq_{k}.f64'
        p = out_dir / name
        try:
            if item.get('file') != name or p.is_symlink() or not p.is_file():
                raise ValueError('trajectory file missing or a link')
            size = p.stat().st_size
            if size != frames * pts * 3 * 8:
                raise ValueError(f'trajectory has {size} bytes, expected {frames} x {pts} x 3 float64')
            values = array('d')
            values.frombytes(p.read_bytes())
            if sys.byteorder == 'big':
                values.byteswap()
            if not all(math.isfinite(v) for v in values):
                raise ValueError('non-finite marker position')
            row.update(frames=frames, points=pts, values=values)
        except (OSError, ValueError) as exc:
            row.update(status='invalid_output', error=str(exc)[:300], values=None)
    return rows


def mean_error(a, b, points: int, window=None, cap: float | None = None) -> float:
    """Mean Euclidean distance between two flat ``(frames*points*3)`` arrays over the frames of
    ``window`` (``[first, last)``, None: all), each distance clipped at ``cap`` when given."""
    if len(a) != len(b) or not points or len(a) % (3 * points) or not len(a):
        raise ValueError('arrays differ in shape')
    frames = len(a) // (3 * points)
    first, last = (0, frames) if window is None else window
    if not 0 <= first < last <= frames:
        raise ValueError(f'scored window {window} outside 0..{frames}')
    total = 0.0
    for i in range(first * points * 3, last * points * 3, 3):
        d = math.sqrt((a[i] - b[i]) ** 2 + (a[i + 1] - b[i + 1]) ** 2 + (a[i + 2] - b[i + 2]) ** 2)
        total += d if cap is None else min(d, cap)
    return total / ((last - first) * points)


def score_rows(sub: list, truth: list, original: list, floor_m: float, windows=None, cap: float | None = None) -> dict:
    """Per-sequence ``e, m, S, score`` and the task score (see the module docstring). ``truth`` and
    ``original`` must be complete (raises otherwise: no score without the references). ``windows``:
    per sequence ``[first, last)`` or None; ``cap``: the adapter's ``ERROR_CAP_M``."""
    if not (len(sub) == len(truth) == len(original)) or not truth:
        raise SourceTrialError('sequence count differs')
    windows = list(windows) if windows is not None else [None] * len(truth)
    if len(windows) != len(truth):
        raise SourceTrialError('one scored window per sequence is required')
    seqs = []
    for k, (s, t, o, w) in enumerate(zip(sub, truth, original, windows)):
        if t['values'] is None or o['values'] is None:
            raise SourceTrialError(f'reference run of sequence {k} did not complete: {t["status"]}/{o["status"]}')
        w = None if w is None else (int(w[0]), int(w[1]))
        m = mean_error(o['values'], t['values'], t['points'], w, cap)
        scale = max(3 * floor_m, 0.05 * m)
        row = {'sequence': k, 'status': s['status'], 'error': s['error'], 'frames': t['frames'],
               'points': t['points'], 'window': None if w is None else list(w), 'm': m, 'S': scale, 'e': None,
               'score': 0.0}
        if s['values'] is not None:
            e = mean_error(s['values'], t['values'], t['points'], w, cap)
            row.update(e=e, score=100.0 / (1.0 + e / scale))
        seqs.append(row)
    return {'sequences': seqs, 'score': sum(r['score'] for r in seqs) / len(seqs), 'error_cap_m': cap}


# every sequence needs m >= MIN_M_OVER_P x p
MIN_M_OVER_P = 20


class ReferenceCheckError(SourceTrialError):
    """A test sequence on which the unmodified package is too close to the truth (configuration error)."""


def reference_m(ad, t_rows: list, o_rows: list) -> list:
    """m per sequence: the unmodified package against the truth, scored window and cap as in scoring."""
    windows = sequence_windows(ad) or [None] * len(t_rows)
    cap = getattr(ad, 'ERROR_CAP_M', None)
    out = []
    for k, (t, o, w) in enumerate(zip(t_rows, o_rows, windows)):
        if t['values'] is None or o['values'] is None:
            raise SourceTrialError(f'reference run of sequence {k} did not complete: {t["status"]}/{o["status"]}')
        out.append(mean_error(o['values'], t['values'], t['points'], None if w is None else (int(w[0]), int(w[1])), cap))
    return out


def check_reference(ad, t_rows: list, o_rows: list) -> dict:
    """Refuse (``ReferenceCheckError``, no score) when ``m < MIN_M_OVER_P x p`` on any sequence: such
    a sequence does not really test the changes (with m >= 20 p the unmodified package scores between
    100/21 = 4.76 and about 13 on it). Returns ``{threshold_m, m}``."""
    ms = reference_m(ad, t_rows, o_rows)
    threshold = MIN_M_OVER_P * ad.POSITION_FLOOR_M
    low = [(k, m) for k, m in enumerate(ms) if not m >= threshold]
    if low:
        raise ReferenceCheckError('reference_check (configuration error): '
                                  + '; '.join(f'sequence {k}: m = {m:.6g} m < {threshold:.6g} m ({MIN_M_OVER_P} p)' for k, m in low))
    return {'threshold_m': threshold, 'm': ms}


def reference_key(ad, seq_sha: str, truth: Path, original: Path) -> tuple:
    """``(key_obj, key, cache dir)`` of the reference results."""
    key_obj = {'task': ad.TASK_ID, 'sequences_sha256': seq_sha, 'truth_sha256': tree_digest(package_files(truth)),
               'original_sha256': tree_digest(package_files(original)),
               'runner_sha256': hashlib.sha256(ad.RUNNER.encode()).hexdigest()}
    key = hashlib.sha256(json.dumps(key_obj, sort_keys=True).encode()).hexdigest()
    return key_obj, key, Path(ad.private_dir()) / 'reference-cache' / key


def sequence_windows(ad):
    return ad.scored_windows() if hasattr(ad, 'scored_windows') else None


def program_seconds(ad) -> int:
    return int(ad.TOTAL_SECONDS_LIMIT)


def eval_resources(ad):
    return ad.resources() if hasattr(ad, 'resources') else DEFAULT_RESOURCES()


def DEFAULT_RESOURCES():
    from caesrbench.agentpod.tasks.spec import Resources
    return Resources(cpu='8', memory='16Gi', workspace='8Gi', ephemeral_storage='4Gi', gpu=0,
                     memory_mounts={'/dev/shm': 256}, materials_size='2Gi')


# --------------------------------------------------------------------------- evaluation
LAUNCHER = '''#!/bin/sh
export PYTHONHOME=/opt/python
export LD_LIBRARY_PATH=/opt/python/lib
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export NUMBA_CACHE_DIR=/work/.cache/numba PYTHONDONTWRITEBYTECODE=1
exec /opt/python/bin/python3.12 "$@"
'''
POD_ENV = {'PATH': '/opt/caesrbench/runtime/bin:/usr/local/bin:/usr/bin:/bin', 'HOME': '/work/home',
           'TMPDIR': '/work/tmp', 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
           'NUMBA_CACHE_DIR': '/work/.cache/numba'}


def _utc() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _write(path: Path, obj) -> None:
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True, default=str) + '\n')


def evaluation_public_materials(ad, rel) -> list:
    """Read-only ``/public/<dir>`` materials of the evaluation Pods (``EVALUATION_PUBLIC_DIRS``): each
    a directory of the release's public tree, checked against the release's verified hashes."""
    from caesrbench.agentpod.tasks.spec import Material
    out = []
    for d in getattr(ad, 'EVALUATION_PUBLIC_DIRS', None) or ():
        parts = str(d).strip('/').split('/')
        if not d or str(d).startswith('/') or any(x in ('', '.', '..') for x in parts):
            raise SourceTrialError(f'EVALUATION_PUBLIC_DIRS: bad path {d!r}')
        src = Path(rel.public).joinpath(*parts)
        if src.is_symlink() or not src.is_dir() or not Path(os.path.abspath(src)).is_relative_to(rel.public):
            raise SourceTrialError(f'EVALUATION_PUBLIC_DIRS: {d} is not a directory of the release public tree')
        m = Material.dir(src, '/public/' + '/'.join(parts), kind='dir', manifest=rel.manifest(rel.rel(src)))
        problems = m.check()
        if problems:
            raise SourceTrialError(f'EVALUATION_PUBLIC_DIRS: {problems[:3]}')
        out.append(m)
    return out


@dataclass
class SourceTrialEvaluation:
    """Evaluation of a submitted simulator package (see the module docstring). ``source``: the D10
    case source (passed to the adapter's release lookup)."""
    task_id: str
    source: str | None = None

    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None) -> dict:
        tid = self.task_id
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        out: dict = {'ok': False, 'cleanup_all_gone': True, 'score': None, 'task_id': tid, 'pods': 0,
                     'error': None, 'start_utc': _utc(), 'order_id': order_id, 'trial': 'submit source',
                     'submission_source': str(Path(submission_dir).resolve())}
        self.created, self.cleanups = {'pods': {}, 'pvcs': {}}, []
        work = None
        try:
            if cases not in (None, [], [tid]):
                raise ValueError(f'{tid}: --cases is not supported in the source trial')
            ad = adapter(tid)
            self.ad = ad
            rel = ad.release()
            out['release_sha256'] = getattr(rel, 'release_sha256', None)
            out['case_source'] = self.source
            # 1. the submitted package: bounded host copy, structure re-checked (never executed here)
            ok, reason, files = check_package(Path(submission_dir) / ad.SUBMISSION_REL, ad)
            if not ok:
                raise SourceTrialError(f'invalid_submission: {reason}')
            sub = run_dir / 'submission' / ad.SUBMISSION_REL
            sub.mkdir(parents=True)
            for n, p in files.items():
                (sub / n).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, sub / n)
            sub_files = package_files(sub)
            out['submission_files'] = {n: hashlib.sha256(p.read_bytes()).hexdigest() for n, p in sorted(sub_files.items())}
            out['submission_sha256'] = tree_digest(sub_files)
            # 2. sequences and references (trusted packages built in the private directory, removed after)
            seq_bytes = ad.sequences_bytes()
            frames = ad.expected_frames()
            seq_sha = hashlib.sha256(seq_bytes).hexdigest()
            out['sequences_sha256'] = seq_sha
            work = Path(tempfile.mkdtemp(prefix=f'eval-{tid}-', dir=self._private_work(ad)))
            truth = ad.truth_package(work / 'truth')
            original = ad.original_package(work / 'original')
            key_obj, key, cache = reference_key(ad, seq_sha, truth, original)
            runner_sha = key_obj['runner_sha256']
            out['reference'] = {'cache_key': key, 'runner_sha256': runner_sha,
                                'original_sha256': key_obj['original_sha256']}
            self.kube, self.order_id, self.run_dir = kube, order_id, run_dir
            self.rid = uuid.uuid4().hex[:6]
            (run_dir / 'pods').mkdir(mode=0o700, exist_ok=True)
            jobs = [self._run_pod('prg', {'sim': sub}, seq_bytes, run_dir / 'pods' / 'program', trusted=False)]
            cached = (cache / 'complete.json').is_file()
            out['reference']['cached'] = cached
            if not cached:
                jobs.append(self._run_pod('ref', {'truth': truth, 'original': original}, seq_bytes,
                                          run_dir / 'pods' / 'reference', trusted=True))
            results = await asyncio.gather(*jobs, return_exceptions=True)
            prog = results[0]
            if isinstance(prog, BaseException):
                raise RuntimeError(f'program Pod: {type(prog).__name__}: {prog}')
            out['program'] = prog['record']
            if not cached:
                ref = results[1]
                if isinstance(ref, BaseException):
                    raise RuntimeError(f'reference Pod: {type(ref).__name__}: {ref}')
                out['reference']['pod'] = ref['record']
                check_reference(ad, read_output(ref['outputs']['truth'], frames, ad.MARKER_POINTS),
                                read_output(ref['outputs']['original'], frames, ad.MARKER_POINTS))
                self._store_reference(cache, ref['outputs'], key_obj)
            t_rows = read_output(cache / 'truth', frames, ad.MARKER_POINTS)
            o_rows = read_output(cache / 'original', frames, ad.MARKER_POINTS)
            out['reference']['check'] = check_reference(ad, t_rows, o_rows)     # raises below the line
            if prog['record'].get('build_failed'):
                s_rows = [{'status': 'build_failed', 'error': prog['record']['build_failed'], 'values': None}
                          for _ in frames]
            elif prog['outputs'].get('sim') is None:
                s_rows = [{'status': 'no_output', 'error': prog['record'].get('copy_error') or 'runner gave no output',
                           'values': None} for _ in frames]
            else:
                s_rows = read_output(prog['outputs']['sim'], frames, ad.MARKER_POINTS)
            cap = getattr(ad, 'ERROR_CAP_M', None)
            scored = score_rows(s_rows, t_rows, o_rows, ad.POSITION_FLOOR_M, sequence_windows(ad), cap)
            evidence = {'task_id': tid, 'formula_version': FORMULA_VERSION, 'formula': FORMULA,
                        'p_m': ad.POSITION_FLOOR_M, 'sequences_sha256': seq_sha, 'sequences': scored['sequences'],
                        'score': scored['score'], 'submission_sha256': out['submission_sha256'],
                        'submission_files': out['submission_files'], 'reference_cache_key': key,
                        'sequence_seconds_limits': list(ad.sequence_seconds_limits()),
                        'total_seconds_limit': ad.TOTAL_SECONDS_LIMIT, 'error_cap_m': cap,
                        'runner_sha256': runner_sha}
            _write(run_dir / EVIDENCE_NAME, evidence)
            out['source_trial'] = {'formula_version': FORMULA_VERSION, 'sequences_sha256': seq_sha,
                                   'p_m': ad.POSITION_FLOOR_M, 'evidence': EVIDENCE_NAME, 'error_cap_m': cap,
                                   'sequences': [{k: r[k] for k in ('sequence', 'status', 'window', 'e', 'm', 'S',
                                                                    'score')}
                                                 for r in scored['sequences']]}
            out.update(ok=True, score=float(scored['score']))
        except Exception as exc:  # noqa: BLE001 - recorded, never a score
            out['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            out['traceback'] = traceback.format_exc()[-4000:]
            out.update(ok=False, score=None)
        finally:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
        from caesrbench.agentpod.evaluate_common import all_created_confirmed
        out['pods'] = len(self.created['pods'])
        if self.created['pods'] or self.cleanups:
            out['cleanup_all_gone'] = (all(c.get('all_gone') for c in self.cleanups)
                                       and all_created_confirmed(self.created, self.cleanups))
        out['uids'] = self.created
        out['end_utc'] = _utc()
        out['wall_seconds'] = round(time.monotonic() - t0, 3)
        _write(run_dir / 'evaluation.json', out)
        return out

    @staticmethod
    def _private_work(ad) -> Path:
        d = Path(ad.private_dir()) / 'work'
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        return d

    @staticmethod
    def _store_reference(cache: Path, outputs: dict, key_obj: dict) -> None:
        cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix='.tmp-', dir=cache.parent))
        for name in ('truth', 'original'):
            if outputs.get(name) is None:
                raise RuntimeError(f'reference run of the {name} package gave no output')
            shutil.copytree(outputs[name], tmp / name, symlinks=True)
        _write(tmp / 'complete.json', dict(key_obj, utc=_utc()))
        if cache.exists():
            shutil.rmtree(tmp)
            return
        os.replace(tmp, cache)

    def _materials(self, host: Path) -> list:
        from caesrbench.agentpod.tasks.spec import Material
        rel = self.ad.release()
        bin_ = host / 'bin'
        bin_.mkdir(parents=True, exist_ok=True)
        (bin_ / 'python3').write_text(LAUNCHER)
        (bin_ / 'python3').chmod(0o755)
        mats = [Material.dir(rel.python_tree, '/opt/python', kind='tree', manifest=rel.manifest(rel.rel(rel.python_tree))),
                *evaluation_public_materials(self.ad, rel),
                Material.dir(bin_, '/opt/caesrbench/runtime/bin')]
        forbidden = [rel.root / 'private', rel.root / 'controller', Path(self.ad.private_dir())]
        for m in mats[:-1]:             # the release materials; the launcher is generated here, under ``host``
            for s in m.sources:
                p = Path(os.path.abspath(s.path))
                if any(p.is_relative_to(b) for b in forbidden):
                    raise AssertionError(f'evaluation Pod material {m.target} from {p}')
        return mats

    async def _run_pod(self, role: str, packages: dict, seq_bytes: bytes, pods_dir: Path, *, trusted: bool) -> dict:
        """One fresh offline Pod: upload runner, sequences and ``packages`` ({name: host dir}), run the
        runner on each under the time limit, copy out each output directory (bounded, untrusted for
        the program Pod), kill, delete and confirm by UID."""
        from caesrbench.agentpod import podspec
        from caesrbench.agentpod.evaluate_common import (Phases, copy_out, load_slot_extension_sec, run_limited,
                                                         start_offline_pod, stop_pod)
        from caesrbench.agentpod.backend import get_backend
        kube = self.kube = self.kube or get_backend()
        ad = self.ad
        pods_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
        ph = Phases(pods_dir)
        run_id = f'{self.order_id}-{self.rid}-{role}'
        label = f'{run_id}-l'
        name = f'{podspec.NAME_PREFIX}{run_id}'
        rec: dict = {'role': role, 'trusted': trusted, 'name': name, 'runs': {}}
        outputs: dict = {n: None for n in packages}
        uids: dict = {}
        holder: dict = {}
        penv = None
        res = eval_resources(ad)
        limit = program_seconds(ad)
        try:
            mats = self._materials(pods_dir / 'host')
            mounts = [m.mount(pods_dir / 'host') for m in mats]
            with ph.phase('pod_start'):
                try:
                    penv = await start_offline_pod(
                        name=name, order_id=self.order_id, run_id=label, mounts=mounts,
                        materials_size=res.materials_size, kube=kube, ph=ph, uids=uids,
                        start_timeout_sec=POD_START_TIMEOUT,
                        # + its package upload (upload_dir above 64 MiB waits for a load slot)
                        active_deadline_seconds=int(POD_START_TIMEOUT + 2 * limit + 3600) + load_slot_extension_sec(1),
                        env_holder=holder, env=dict(POD_ENV), **res.pod_kwargs())
                finally:
                    if penv is None:
                        penv = holder.get('env')
            rec['uid'] = penv.pod_uid
            r = await penv.exec('id -u; mkdir -p /work/home /work/tmp /work/.cache/numba /work/out /work/pkg', timeout_sec=60)
            rec['ids'] = (r.stdout or '').split()[:1]
            from caesrbench.agentpod.backend import expected_agent_uid
            want_uid = expected_agent_uid(kube)
            if rec['ids'] != [str(want_uid)]:
                raise RuntimeError(f'evaluation Pod main container is not uid {want_uid}')
            await penv.put_file_bytes('/work/trial/runner.py', ad.RUNNER.encode())
            await penv.put_file_bytes('/work/trial/sequences.json', seq_bytes)
            for pkg, src in packages.items():
                with ph.phase(f'upload:{pkg}'):
                    rec.setdefault('delivered', {})[pkg] = await self._deliver(penv, Path(src), f'/work/pkg/{pkg}')
            build = getattr(ad, 'BUILD', None)
            for pkg in packages:
                if build:
                    with ph.phase(f'build:{pkg}'):
                        b = await run_limited(penv, build.get('argv') or build['cmd'], seconds=int(build.get('seconds', 600)),
                                              cwd=f'/work/pkg/{pkg}', log_dir=pods_dir / 'logs', log_name=f'build-{pkg}')
                    rec.setdefault('builds', {})[pkg] = {k: b[k] for k in ('exit_code', 'seconds', 'timed_out')}
                    if b['exit_code'] != 0 or b['timed_out']:
                        why = (f'build failed (exit {b["exit_code"]}{", timed out" if b["timed_out"] else ""}): '
                               + (b.get('stderr_tail') or '').strip()[-300:])
                        if trusted:
                            raise RuntimeError(f'reference build of the {pkg} package: {why}')
                        rec['build_failed'] = why
                        continue
                argv = ['/opt/caesrbench/runtime/bin/python3', '-I', '-B', '/work/trial/runner.py', '--package',
                        f'/work/pkg/{pkg}', '--sequences', '/work/trial/sequences.json', '--out', f'/work/out/{pkg}']
                with ph.phase(f'run:{pkg}'):
                    run = await run_limited(penv, argv, seconds=limit + 60, cwd='/work/tmp',
                                            log_dir=pods_dir / 'logs', log_name=pkg)
                rec['runs'][pkg] = {k: run[k] for k in ('exit_code', 'seconds', 'timed_out',
                                                        'leftover_processes_after_kill')}
                dest = pods_dir / 'outputs'
                try:
                    with ph.phase(f'copy:{pkg}'):
                        await copy_out(penv, '/work/out', [f'{pkg}/'], dest,
                                       max_bytes=16 << 20, max_entries=64)
                    outputs[pkg] = dest / pkg
                except Exception as exc:  # noqa: BLE001 - an untrusted output that cannot be copied scores 0
                    rec['copy_error'] = f'{type(exc).__name__}: {exc}'[:300]
                    if trusted:
                        raise
        finally:
            stop = {'all_gone': True, 'note': 'no Pod was created', 'confirmed_gone_by_uid': {}}
            if penv is not None:
                try:
                    await penv.kill_all()
                except Exception:  # noqa: BLE001 - deleting the Pod ends them anyway
                    pass
                stop = await stop_pod(penv, kube, label)
            stop['role'] = role
            self.cleanups.append(stop)
            self.created['pods'].update(uids.get('pods') or {})
            self.created['pvcs'].update(uids.get('pvcs') or {})
            rec['cleanup'] = {'all_gone': stop.get('all_gone'), 'confirmed': stop.get('confirmed_gone_by_uid')}
            _write(pods_dir / 'pod_record.json', rec)
        return {'record': rec, 'outputs': outputs}

    @staticmethod
    async def _deliver(penv, src: Path, target: str) -> dict:
        files = package_files(src)
        await penv.upload_dir(src, target)
        want = {n: hashlib.sha256(p.read_bytes()).hexdigest() for n, p in files.items()}
        r = await penv.exec(f'cd {shlex.quote(target)} && find . -type f -exec sha256sum {{}} +', timeout_sec=300)
        got = {}
        for line in (r.stdout or '').splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and len(parts[0]) == 64:
                got[parts[1].strip().removeprefix('./')] = parts[0]
        if got != want:
            raise RuntimeError(f'delivered package differs ({len(got)} vs {len(want)} files)')
        return {'files': len(want), 'sha256_checked': True}


# --------------------------------------------------------------------------- command line
FORBIDDEN_SEQUENCE_KEYS = re.compile(r'window|score|truth|onset|expected|reference|limit', re.I)


def sequence_key_problems(data: bytes) -> list:
    """Keys of the delivered sequences file (when it is JSON) that name truth-side metadata."""
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return []
    bad, stack = [], [('', obj)]
    while stack:
        where, o = stack.pop()
        if isinstance(o, dict):
            for k, v in o.items():
                if FORBIDDEN_SEQUENCE_KEYS.search(str(k)):
                    bad.append(f'{where}/{k}')
                stack.append((f'{where}/{k}', v))
        elif isinstance(o, list):
            stack.extend((f'{where}[{i}]', v) for i, v in enumerate(o))
    return sorted(bad)


LITERAL_DIGITS_LIMIT = 9
TOTAL_MARGIN_SECONDS = 120
# A decimal number inside a string literal: has a point; not part of a name, a dotted version, or a
# format specification (``%.3f``, ``{x:.3}``), which are left alone.
STRING_NUMBER = re.compile(r'(?<![\w.%:{])(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?(?![\w.])')


def _text_tokens(text: str):
    """Tokens of ``text`` with a flag "this is literal string text": ``STRING`` tokens and, from
    Python 3.12 on (where an f-string is tokenized into parts), the literal parts of f-strings
    (``FSTRING_MIDDLE``) outside replacement fields; a format specification (``{x:.3}``) is not
    literal text. Before 3.12 a whole f-string is one ``STRING`` token, and ``STRING_NUMBER``
    leaves its format specifications alone."""
    import io
    import tokenize
    middle = getattr(tokenize, 'FSTRING_MIDDLE', None)
    start, end = getattr(tokenize, 'FSTRING_START', None), getattr(tokenize, 'FSTRING_END', None)
    depth = []                                   # one brace depth per open f-string
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if middle is not None:
            if tok.type == start:
                depth.append(0)
            elif tok.type == end and depth:
                depth.pop()
            elif tok.type == tokenize.OP and depth and tok.string in '{}':
                depth[-1] += 1 if tok.string == '{' else -1
            elif tok.type == middle:
                yield tok, bool(depth) and depth[-1] == 0
                continue
        yield tok, tok.type == tokenize.STRING


def _significant_digits(canon: str) -> int:
    return len(canon.split('e')[0].replace('.', '').replace('-', '').strip('0'))


def numeric_literal_problems(path, digits_limit: int = LITERAL_DIGITS_LIMIT) -> list:
    """``[(line, token, why)]``: float literals of a delivered Python file that are not written in the
    one form (``repr`` of the value) or that carry more significant digits than ``digits_limit``.

    The way a number is written must not tell an agent which numbers were the adjustable quantities
    of the official form: one form for every float literal of a file,
    and no long literal (write a derived constant as an expression of round literals). Integer,
    hexadecimal and complex literals are not looked at. Reads the file; runs nothing."""
    import io
    import tokenize
    out = []
    for tok, is_text in _text_tokens(Path(path).read_text()):
        if is_text:
            # numbers written inside strings (XML attributes of an embedded model, ...) follow the same rule
            for k, part in enumerate(tok.string.split('\n')):
                for m in STRING_NUMBER.finditer(part):
                    canon = repr(float(m.group(0)))
                    if m.group(0) != canon:
                        out.append((tok.start[0] + k, m.group(0), f'in a string: not the one form (write {canon})'))
                    elif _significant_digits(canon) > digits_limit:
                        out.append((tok.start[0] + k, m.group(0), f'in a string: more than {digits_limit} significant digits'))
            continue
        if tok.type != tokenize.NUMBER:
            continue
        s = tok.string.replace('_', '').lower()
        if s[:2] in ('0x', '0o', '0b') or s.endswith('j') or not any(c in s for c in '.e'):
            continue
        canon = repr(float(s))
        if tok.string != canon:
            out.append((tok.start[0], tok.string, f'not the one form (write {canon})'))
        elif _significant_digits(canon) > digits_limit:
            out.append((tok.start[0], tok.string, f'more than {digits_limit} significant digits'))
    return out


def normalize_literals(path) -> int:
    """Rewrite, in place, every float literal of a Python file in the one form (``repr`` of the value).
    The values do not change: the file's syntax tree before and after must be identical, otherwise
    nothing is written. Returns the number of literals rewritten. Long literals stay (rewrite those
    by hand as expressions of round literals). Decimal numbers inside string literals (an embedded
    XML model) are rewritten the same way; there the proof of "same program" is that the strings are
    equal once their numbers are read as values, so rerun the bit-identical trajectory comparison."""
    import ast
    import io
    import tokenize
    path = Path(path)
    text = path.read_text()
    lines = text.splitlines(keepends=True)
    edits = []
    for tok, is_text in _text_tokens(text):
        if is_text:
            for k, part in enumerate(tok.string.split('\n')):
                off = tok.start[1] if k == 0 else 0
                for m in STRING_NUMBER.finditer(part):
                    canon = repr(float(m.group(0)))
                    if m.group(0) != canon:
                        edits.append((tok.start[0] - 1 + k, off + m.start(), off + m.end(), canon, True))
            continue
        if tok.type != tokenize.NUMBER:
            continue
        s = tok.string.replace('_', '').lower()
        if s[:2] in ('0x', '0o', '0b') or s.endswith('j') or not any(c in s for c in '.e'):
            continue
        canon = repr(float(s))
        if tok.string != canon and tok.start[0] == tok.end[0]:
            edits.append((tok.start[0] - 1, tok.start[1], tok.end[1], canon, False))
    for row, c0, c1, canon, in_string in sorted(edits, reverse=True):
        line = lines[row]
        before = line[:c0]
        # ``x if c else.5`` / ``1.if`` style: a canonical literal must not fuse with a neighbouring name
        pad_l = ' ' if not in_string and (before[-1:].isalnum() or before[-1:] == '_') else ''
        pad_r = ' ' if not in_string and (line[c1:c1 + 1].isalnum() or line[c1:c1 + 1] == '_') else ''
        lines[row] = before + pad_l + canon + pad_r + line[c1:]
    out = ''.join(lines)
    if edits:
        # Same program: identical syntax trees once the numbers inside strings are read as values.
        def shape(src):
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
                    v = node.value if isinstance(node.value, str) else node.value.decode('latin-1')
                    node.value = STRING_NUMBER.sub(lambda m: repr(float(m.group(0))), v)
            return ast.dump(tree)
        if shape(out) != shape(text):
            raise SourceTrialError(f'{path}: rewriting the literals would change the program')
        path.write_text(out)
    return len(edits)


def _exempt_lines(path, name: str) -> range:
    """Lines of the top-level assignment to ``name`` in a Python file (empty range: no such statement)."""
    import ast
    for node in ast.parse(Path(path).read_text()).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return range(node.lineno, node.end_lineno + 1)
    return range(0)


def delivered_literal_problems(ad, overrides: dict, public_root=None, omit=()) -> list:
    """``numeric_literal_problems`` over every Python file the adapter lays over ``/public`` and, when
    ``public_root`` is given, over every Python file of the simulator package (``PACKAGE_DIR``) that is
    delivered unchanged from the release: the package the agent edits is written in one way
    throughout, so the form of a file does not show which files held adjustable quantities (a release
    file that fails is delivered as a normalised tracked copy instead).

    ``LITERAL_DIGITS_EXEMPT = {relative path: NAME}`` of the adapter allows long literals (up to 17
    digits) inside the one top-level assignment ``NAME`` of that file, for a published table whose
    entries are long by nature; nothing else of the task is relaxed."""
    limit = int(getattr(ad, 'LITERAL_DIGITS_LIMIT', LITERAL_DIGITS_LIMIT))
    exempt = dict(getattr(ad, 'LITERAL_DIGITS_EXEMPT', {}) or {})
    files = {str(rel): Path(path) for rel, path in overrides.items()}
    if public_root is not None:
        prefix = str(ad.PACKAGE_DIR).strip('/') + '/'
        files.update({rel: path for rel, path in delivered(public_root, overrides, omit).items()
                      if rel.startswith(prefix) and rel not in files})
    out = []
    for rel, path in sorted(files.items()):
        if not rel.endswith('.py'):
            continue
        hits = numeric_literal_problems(path, limit)
        if rel in exempt and hits:
            lines = _exempt_lines(path, exempt[rel])
            hits = [h for h in hits if not (h[0] in lines and 'significant digits' in h[2])]
        out.extend((rel, *hit) for hit in hits)
    return out


def missing_import_problems(public_root, overrides: dict, omit) -> list:
    """``[(file, line, module)]``: imports, in the delivered Python files, of a module of the release's
    public tree that is no longer delivered. Static (``ast``); nothing is imported or run. Absolute
    imports are matched by dotted suffix of the omitted file's path, relative imports by path."""
    import ast
    files = delivered(public_root, overrides, omit)
    gone = {rel for rel in omit if rel.endswith('.py') and rel not in files}
    names = {}
    for rel in gone:
        parts = rel[:-3].split('/')
        if parts[-1] == '__init__':
            parts = parts[:-1]
        for k in range(len(parts)):
            names.setdefault('.'.join(parts[k:]), rel)
    out = []
    for rel, path in sorted(files.items()):
        if not rel.endswith('.py'):
            continue
        try:
            tree = ast.parse(Path(path).read_text(errors='ignore'))
        except SyntaxError:
            continue
        here = rel.split('/')[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                cands = [(a.name, None) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                cands = [(node.module or '', a.name) for a in node.names]
            else:
                continue
            for mod, name in cands:
                level = getattr(node, 'level', 0)
                if level:
                    base = here[:len(here) - (level - 1)] + ([p for p in mod.split('.') if p])
                    tries = ['/'.join(base) + '.py', '/'.join(base + ['__init__']) + '.py']
                    if name:
                        tries += ['/'.join(base + [name]) + '.py', '/'.join(base + [name, '__init__']) + '.py']
                    hit = next((t for t in tries if t in gone), None)
                else:
                    hit = names.get(f'{mod}.{name}' if name else mod) or names.get(mod)
                if hit:
                    out.append((rel, node.lineno, hit))
    return sorted(set(out))


def runner_seconds_needed(limits, parallel: int = 1, warmup: float = 0.0) -> float:
    """Upper bound of the runner's wall time when every sequence runs to its own limit: the sequences
    are started in order, ``parallel`` at a time, each on the worker that is free first; plus the
    runner's own warm-up (``RUNNER_WARMUP_SECONDS`` of the adapter, e.g. a first compilation) and the
    margin for writing ``result.json``."""
    free = [0.0] * max(1, int(parallel))
    for x in map(float, limits):
        k = free.index(min(free))
        free[k] += x
    return max(free) + float(warmup) + TOTAL_MARGIN_SECONDS


REQUIRED_ATTRS = ('RUNTIME_PYTHON', 'TASK_ID', 'PACKAGE_DIR', 'SUBMISSION_REL', 'SUBMISSION_DIR', 'PACKAGE_FILES', 'REQUIRED_FILES',
                  'OVERRIDE_DIR', 'RUNNER', 'POSITION_FLOOR_M', 'MARKER_POINTS', 'TOTAL_SECONDS_LIMIT',
                  'sequence_seconds_limits',
                  'release', 'public_form', 'sequences_bytes', 'expected_frames', 'truth_package',
                  'original_package', 'private_dir')


def interface_problems(ad) -> list:
    """Missing or inconsistent adapter attributes (empty: the interface is complete)."""
    bad = [f'missing {a}' for a in REQUIRED_ATTRS if not hasattr(ad, a)]
    if bad:
        return bad
    if ad.SUBMISSION_DIR != f'/work/submission/{ad.SUBMISSION_REL}':
        bad.append('SUBMISSION_DIR must be /work/submission/<SUBMISSION_REL>')
    if not set(ad.REQUIRED_FILES) <= set(ad.PACKAGE_FILES):
        bad.append('REQUIRED_FILES must be files of PACKAGE_FILES')
    if not (isinstance(ad.MARKER_POINTS, int) and ad.MARKER_POINTS > 0):
        bad.append('MARKER_POINTS must be a positive int')
    try:
        limits, frames = list(ad.sequence_seconds_limits()), list(ad.expected_frames())
        if len(limits) != len(frames) or any(not 60 <= float(x) for x in limits):
            bad.append('sequence_seconds_limits(): one limit (>= 60 s) per sequence')
        # The host kills the whole runner at TOTAL_SECONDS_LIMIT, before result.json exists: the limit
        # must leave room for every sequence at its own limit (MAX_PARALLEL at a time; default 1).
        par = max(1, int(getattr(ad, 'MAX_PARALLEL', 1)))
        need = runner_seconds_needed(limits, par, float(getattr(ad, 'RUNNER_WARMUP_SECONDS', 0)))
        if float(ad.TOTAL_SECONDS_LIMIT) < need:
            bad.append(f'TOTAL_SECONDS_LIMIT {ad.TOTAL_SECONDS_LIMIT} < {need:g} (the sequence limits, '
                       f'{par} at a time, plus {TOTAL_MARGIN_SECONDS} s)')
        keys = sequence_key_problems(ad.sequences_bytes())
        if keys:
            bad.append(f'the sequences file delivered to the program Pod names truth-side metadata: {keys[:5]} '
                       '(keep per-sequence metadata in adapter code or a second private file)')
        win = sequence_windows(ad)
        if win is not None and (len(win) != len(frames) or any(
                w is not None and not 0 <= int(w[0]) < int(w[1]) <= f for w, f in zip(win, frames))):
            bad.append('scored_windows(): one [first, last) within the frames (or None) per sequence')
    except Exception as exc:  # noqa: BLE001 - reported
        bad.append(f'sequence data: {type(exc).__name__}: {exc}'[:300])
    return bad


def _new_order_id() -> str:
    return f'c4-st{uuid.uuid4().hex[:6]}'


def main(argv=None) -> int:
    """Model-free driver for the per-task acceptance (no agent):

        python3 -B -m caesrbench.agentpod.tasks.c4_source_trial --task D10.4 --check
        python3 -B -m caesrbench.agentpod.tasks.c4_source_trial --task D10.4 --write-package truth --out DIR
        python3 -B -m caesrbench.agentpod.tasks.c4_source_trial --task D10.4 --evaluate-dir PKG --out DIR

    ``--evaluate-dir PKG``: PKG is a simulator package directory (what an agent would leave at
    /work/submission/<SUBMISSION_REL>); it is evaluated exactly as a submission (fresh offline
    program Pod, the trusted reference Pod unless cached; Pods deleted and confirmed by UID; order id
    ``c4-st<6 hex>``). Prints the task score and per-sequence status, e, m, S, score. ``--write-package``
    writes the truth or original package (host only; keep it in a private directory)."""
    import argparse
    ap = argparse.ArgumentParser(description=main.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--task', required=True, choices=TASKS)
    ap.add_argument('--check', action='store_true', help='adapter interface and delivery check (no Pods)')
    ap.add_argument('--check-reference', action='store_true',
                    help='host only: the m >= MIN_M_OVER_P x p check on the cached reference results of the current packages')
    ap.add_argument('--normalize-literals', action='store_true',
                    help='rewrite the float literals of the tracked override .py files in the one form (values unchanged)')
    ap.add_argument('--write-package', choices=('truth', 'original'))
    ap.add_argument('--evaluate-dir', type=Path)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--order-id')
    a = ap.parse_args(argv)
    ad = adapter(a.task)
    problems = interface_problems(ad)
    if problems:
        print(f'{a.task}: adapter interface incomplete: {problems}')
        return 2
    if a.normalize_literals:
        root = Path(ad.OVERRIDE_DIR)
        done = {p.relative_to(root).as_posix(): normalize_literals(p) for p in sorted(root.rglob('*.py'))}
        print(json.dumps({'task': a.task, 'rewritten': {k: v for k, v in done.items() if v}}, indent=2))
        return 0
    if a.check:
        parts = task_parts(a.task)
        literals = delivered_literal_problems(ad, parts.overrides, ad.release().public, parts.omit)
        imports = missing_import_problems(ad.release().public, parts.overrides, parts.omit)
        if literals or imports:
            print(json.dumps({'task': a.task, 'interface': 'ok', 'number_literals': len(literals),
                              'first_literals': literals[:8], 'imports_of_omitted_modules': imports[:8]}, indent=2))
            return 2
        print(json.dumps({'task': a.task, 'interface': 'ok', 'delivered_overrides': len(parts.overrides),
                          'omitted': len(parts.omit), 'sequences': len(ad.expected_frames()),
                          'sequences_sha256': hashlib.sha256(ad.sequences_bytes()).hexdigest()}, indent=2))
        return 0
    if a.check_reference:
        work = Path(tempfile.mkdtemp(prefix='check-ref-', dir=SourceTrialEvaluation._private_work(ad)))
        try:
            seq_sha = hashlib.sha256(ad.sequences_bytes()).hexdigest()
            _, key, cache = reference_key(ad, seq_sha, ad.truth_package(work / 'truth'),
                                          ad.original_package(work / 'original'))
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if not (cache / 'complete.json').is_file():
            print(json.dumps({'task': a.task, 'cache_key': key, 'cached': False}))
            return 1
        frames = ad.expected_frames()
        try:
            res = check_reference(ad, read_output(cache / 'truth', frames, ad.MARKER_POINTS),
                                  read_output(cache / 'original', frames, ad.MARKER_POINTS))
        except SourceTrialError as exc:
            print(json.dumps({'task': a.task, 'cache_key': key, 'cached': True, 'ok': False, 'error': str(exc)}))
            return 1
        print(json.dumps({'task': a.task, 'cache_key': key, 'cached': True, 'ok': True, **res}))
        return 0
    if a.out is None:
        ap.error('--out is required')
    if a.write_package:
        fn = ad.truth_package if a.write_package == 'truth' else ad.original_package
        print(fn(a.out))
        return 0
    if a.evaluate_dir is None:
        ap.error('one of --check, --check-reference, --write-package, --evaluate-dir')
    if a.out.exists():
        ap.error(f'{a.out} exists: an evaluation directory is never reused')
    order = a.order_id or _new_order_id()
    if not order.startswith('c4-st'):
        ap.error('--order-id must start with c4-st')
    sub_root = a.out / 'input'
    shutil.copytree(a.evaluate_dir, sub_root / ad.SUBMISSION_REL, symlinks=True)
    res = asyncio.run(SourceTrialEvaluation(a.task).evaluate(sub_root, a.out / 'eval', order_id=order))
    print(json.dumps({'task': a.task, 'order_id': order, 'ok': res['ok'], 'score': res['score'],
                      'error': res.get('error'), 'pods': res.get('pods'), 'cleanup_all_gone': res['cleanup_all_gone'],
                      'uids': res.get('uids'),
                      'reference_cached': (res.get('reference') or {}).get('cached'),
                      'sequences': (res.get('source_trial') or {}).get('sequences')}, indent=2, default=str))
    return 0 if res['ok'] and res['cleanup_all_gone'] else 1


if __name__ == '__main__':
    sys.exit(main())
