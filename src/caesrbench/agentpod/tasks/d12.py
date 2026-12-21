"""D12 task family: development phase of D12.1-D12.5 on the agent-in-Pod harness.

Agent container as D11 (:mod:`d11`: ``/public`` = the release public package with every file of
``tasks/overrides/D12.N/`` at its relative path, ``/opt/python``, ``/opt/blender``,
``/opt/caesrbench/cuda-seed``, generated ``/opt/caesrbench/runtime/{lib,bin}``; same resources,
environment and warm-up). The program lives in ``/work/submission`` (D12.1/D12.4 directory with
``estimator.py``; D12.2 executable directory; D12.3/D12.5 the file ``estimator.zip``).

A standing rehearsal-target Pod (:class:`c4_target_d12.C4RehearsalCompanion`; no hidden case)
runs rehearsal sessions on agent-chosen or original public parameters; the agent opens them with
``target-session`` and runs its program in its own container through the network ``FileClient``
override. ``public-check`` checks packaging only. Acceptance of ``/work/submission`` runs on the
host through the release's own code (``c4_entry.py validate``). Evaluation: :mod:`c4_d12_eval`
(``--submission`` = the accepted artifact directory, the copy of ``/work/submission``).
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from caesrbench.agentpod.tasks import c4_delivery_check, c4_host
from caesrbench.agentpod.tasks.c4_release import release
from caesrbench.agentpod.tasks.d10 import ASSETS, ENV, OVERRIDES, PYTHON_LAUNCHER, RUNTIME_NOTE as D10_RUNTIME_NOTE
from caesrbench.agentpod.tasks.d11 import base_materials, check_material_sources, override_files, resources
from caesrbench.agentpod.tasks.spec import Material, TaskSpec

MODULES = {'D12.1': 'd12_1_balance', 'D12.2': 'd12_2_humanoid', 'D12.3': 'd12_3_quadruped',
           'D12.4': 'd12_4_panel', 'D12.5': 'd12_5_tray_ball'}
FORMS = {'D12.1': 'directory', 'D12.2': 'executable', 'D12.3': 'zip', 'D12.4': 'directory', 'D12.5': 'zip'}
# The public file each task's runner / program / documents import the FileClient from.
CLIENT_PATHS = {t: f'src/caesrbench/tasks/{m}/file_client.py' for t, m in MODULES.items()}
CLIENT_PATHS['D12.4'] = 'src/caesrbench/tasks/d12_common/file_client.py'
CLIENT_MODULES = {t: p[len('src/'):-len('.py')].replace('/', '.') for t, p in CLIENT_PATHS.items()}
# release harbor/tasks/c4_d12.py FACTS[task]['worker'] (checked against the release by tests and at start)
WORKERS = {'D12.1': 'scripts/d12_1_balance/task/target_worker.py', 'D12.2': 'scripts/d12_2_humanoid/target_worker.py',
           'D12.3': 'scripts/d12_3_quadruped/task/target_worker.py', 'D12.4': 'scripts/d12_4_panel/target_worker.py',
           'D12.5': 'scripts/d12_5_tray_ball/task/target_worker.py'}
RESULT_FILES = {'D12.1': 'result.json', 'D12.2': 'diagnosis.json', 'D12.3': 'diagnosis.json',
                'D12.4': 'result.json', 'D12.5': 'diagnosis.json'}
ACCEPTED = 'program packaging accepted (packaging only; no correctness feedback)'
RUNTIME_NOTE = D10_RUNTIME_NOTE.replace(
    'The command public-check checks the format of your submission file; it gives no correctness feedback.',
    'The command public-check checks the packaging of your program; it gives no correctness feedback. '
    'The command target-session opens a rehearsal session on the standing test target.')
assert RUNTIME_NOTE != D10_RUNTIME_NOTE
# The archive tasks (D12.3, D12.5): what caesrbench-submit additionally checks (submission_check hook).
ARCHIVE_NOTE = (' `caesrbench-submit` also checks that every .py file inside estimator.zip compiles (the files '
                'are read from the archive, not run); if one does not, the submission is REJECTED and the '
                'reason names the file and line. ACCEPTED does not mean that your program runs or that your '
                'result is correct. The command archive-syntax-check runs the same check without submitting.')
WARMUP_ARGV = ['/opt/caesrbench/runtime/bin/python3', '/work/.wb-warmup/c4_d10_warmup.py']

# ``public-check``: the documented packaging rules of the program form on /work/submission; the
# ZIP form uses the task's public ``program.validate_archive``. Never imports or runs the program.
PUBLIC_CHECK = r'''#!/bin/sh
exec /opt/caesrbench/runtime/bin/python3 -I -B - "$@" <<'WB_PUBLIC_CHECK'
import json, os, stat, sys
FORM, MODULE, ROOT = %(form)r, %(module)r, '/work/submission'
MIB = 1024 ** 2


def directory():
    # the rules of the release's tasks/d12_common/freeze.py (D12.1, D12.4)
    if os.path.islink(ROOT) or not os.path.isdir(ROOT):
        raise ValueError('Ordinary submission directory required')
    total, files = 0, set()
    for top, dirs, names in os.walk(ROOT):
        for name in sorted(dirs + names):
            p = os.path.join(top, name)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode) or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise ValueError('Submission links/special files forbidden')
            if stat.S_ISREG(st.st_mode):
                if st.st_size > 256 * MIB:
                    raise ValueError('Submission file too large')
                total += st.st_size
                if total > 256 * MIB:
                    raise ValueError('Submission exceeds 256 MiB')
                files.add(os.path.relpath(p, ROOT))
    if 'estimator.py' not in files:
        raise ValueError('estimator.py required')


def executable():
    # the rules of the release's runtime/d122_freeze.py inventory (D12.2)
    if os.path.islink(ROOT) or not os.path.isdir(ROOT):
        raise ValueError('Ordinary directory required')
    total, files = 0, set()
    for top, dirs, names in os.walk(ROOT):
        for name in sorted(dirs + names):
            p = os.path.join(top, name)
            st = os.lstat(p)
            if stat.S_ISDIR(st.st_mode):
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError('No links or special submission files')
            total += st.st_size
            if total > 1024 * MIB or len(files) >= 10000:
                raise ValueError('Submission size limit')
            files.add(os.path.relpath(p, ROOT))
    if 'estimator.py' not in files:
        raise ValueError('estimator.py entrypoint required')


def archive():
    # the task's public program.validate_archive on /work/submission/estimator.zip (D12.3, D12.5)
    import importlib, zipfile
    sys.path[:0] = ['/public/src']
    validate = importlib.import_module('caesrbench.tasks.%%s.program' %% MODULE).validate_archive
    if not os.path.lexists(os.path.join(ROOT, 'estimator.zip')):
        raise ValueError('/work/submission/estimator.zip is missing')
    try:
        validate(os.path.join(ROOT, 'estimator.zip'))
    except zipfile.BadZipFile as exc:
        raise ValueError('Invalid estimator.zip; use the public archive validator') from exc


errors = []
try:
    {'directory': directory, 'executable': executable, 'zip': archive}[FORM]()
except (OSError, ValueError) as exc:
    errors.append(str(exc)[:1000] or type(exc).__name__)
print(json.dumps({'valid': not errors, 'errors': errors}))
print('program packaging only; no correctness feedback')
sys.exit(1 if errors else 0)
WB_PUBLIC_CHECK
'''

# ``target-session open [--parameters JSON] [--seconds N] | status | close``: one JSON object.
TARGET_SESSION = r'''#!/bin/sh
exec /opt/caesrbench/runtime/bin/python3 -I -B - "$@" <<'WB_TARGET_SESSION'
import argparse, json, os, sys, urllib.error, urllib.request


def out(reply):
    print(json.dumps(reply, sort_keys=True))
    sys.exit(0 if isinstance(reply, dict) and reply.get('ok') is True else 1)


def finite(name):
    raise ValueError(name)


p = argparse.ArgumentParser(prog='target-session', description='Rehearsal sessions on the standing test target.')
sub = p.add_subparsers(dest='op', required=True)
o = sub.add_parser('open', help='open a session (one at a time)')
o.add_argument('--parameters', help='JSON object with the three public parameter keys (default: original)')
o.add_argument('--seconds', type=int, help='session limit, 1..1200 (default 1200)')
sub.add_parser('status', help='state of the current session, or the feedback of one that ended')
sub.add_parser('close', help='end the session and print its feedback')
a = p.parse_args()
body = {}
if a.op == 'open':
    body['seconds'] = a.seconds
    body['parameters'] = None
    if a.parameters is not None:
        try:
            body['parameters'] = json.loads(a.parameters, parse_constant=finite)
        except ValueError:
            out({'ok': False, 'error': 'invalid_parameters', 'detail': '--parameters must be JSON with finite numbers'})
try:
    with open(os.environ.get('CAESRBENCH_SIM_ENDPOINT', '/opt/caesrbench/sim/endpoint.json'), 'rb') as f:
        url = json.loads(f.read(65536))['url']
except (OSError, ValueError, KeyError, TypeError):
    out({'ok': False, 'error': 'no_endpoint'})
root = url[:-len('/rpc')] if url.endswith('/rpc') else url
request = urllib.request.Request(root + '/session/' + a.op, data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json'})
try:
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=1500) as r:
        reply = json.loads(r.read())
except urllib.error.HTTPError as exc:
    reply = {'ok': False, 'error': 'http_%%d' %% exc.code}
except (OSError, ValueError) as exc:
    reply = {'ok': False, 'error': 'unreachable', 'detail': type(exc).__name__}
out(reply)
WB_TARGET_SESSION
'''


# Submit-time check of the archive tasks (hook ``submission_check``): every ``.py`` member
# of /work/submission/estimator.zip is read from the archive and compiled in memory (never
# unpacked, never executed, no bytecode written); the first line names member and line number.
# The archive rules themselves (at most 512 regular files, estimator.py at the root) stay with
# the format validation; this check only reads.
ARCHIVE_SYNTAX_CHECK = r'''#!/bin/sh
exec /opt/caesrbench/runtime/bin/python3 -I -B -S - "$@" <<'WB_ARCHIVE_SYNTAX_CHECK'
import os, stat, sys, zipfile

PATH = '/work/submission/estimator.zip'
MAX_MEMBERS, MAX_FILE_BYTES, MAX_TOTAL_BYTES = 20000, 4 << 20, 256 << 20


def stop(message):
    print(message)
    sys.exit(1)


try:
    st = os.lstat(PATH)
except OSError:
    stop('estimator.zip is missing in /work/submission')
if not stat.S_ISREG(st.st_mode):
    stop('estimator.zip is not a regular file')
try:
    archive = zipfile.ZipFile(PATH)
    infos = archive.infolist()
except (zipfile.BadZipFile, OSError, ValueError) as exc:
    stop('estimator.zip is not a readable zip archive (%%s)' %% type(exc).__name__)
if len(infos) > MAX_MEMBERS:
    stop('estimator.zip has more than %%d members' %% MAX_MEMBERS)
errors, checked, total = [], 0, 0
for info in infos:
    name = info.filename
    if info.is_dir() or not name.endswith('.py'):
        continue
    checked += 1
    try:
        with archive.open(info) as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except Exception as exc:  # unreadable member: the format validation reports the archive defect
        errors.append('%%s: %%s: member cannot be read' %% (name, type(exc).__name__))
        continue
    if len(data) > MAX_FILE_BYTES:
        errors.append('%%s: TooLarge: more than %%d bytes' %% (name, MAX_FILE_BYTES))
        continue
    total += len(data)
    if total > MAX_TOTAL_BYTES:
        stop('estimator.zip holds more than %%d bytes of Python source' %% MAX_TOTAL_BYTES)
    try:
        compile(data, name, 'exec', dont_inherit=True)
    except SyntaxError as exc:
        errors.append('%%s:%%s: %%s: %%s' %% (name, exc.lineno, type(exc).__name__, exc.msg))
    except ValueError as exc:
        errors.append('%%s: %%s: %%s' %% (name, type(exc).__name__, exc))
if errors:
    more = '' if len(errors) <= 5 else ' (and %%d more)' %% (len(errors) - 5)
    stop('%%d of %%d Python file(s) in estimator.zip do not compile: %%s%%s'
         %% (len(errors), checked, '; '.join(errors[:5]), more))
print('Python syntax check of estimator.zip passed (%%d file(s))' %% checked)
WB_ARCHIVE_SYNTAX_CHECK
'''

# Submit-time Python checks.
# The evaluation loads estimator.py from the submission with this interpreter (the launcher of the
# read-only runtime; Python 3.12.14, the same tree in the agent container and in the evaluation Pods).
SYNTAX_INTERPRETER = '/opt/caesrbench/runtime/bin/python3'
ARCHIVE_CHECK_PATH = '/opt/caesrbench/runtime/bin/archive-syntax-check'
SUBMISSION_PYTHON = {
    # a small program directory without third-party code: any file of the tree that does not compile rejects
    'D12.1': {'interpreter': SYNTAX_INTERPRETER, 'files': ['**/*.py']},
    'D12.4': {'interpreter': SYNTAX_INTERPRETER, 'files': ['**/*.py']},
    # an executable directory that may carry third-party packages: the entry point and the top level
    # reject, deeper files only warn
    'D12.2': {'interpreter': SYNTAX_INTERPRETER, 'files': ['*.py'], 'warn_files': ['**/*.py']},
}
SUBMISSION_CHECK = {
    # the Python source is inside estimator.zip, where the gate above cannot look
    t: {'argv': [ARCHIVE_CHECK_PATH], 'name': 'archive syntax', 'timeout_sec': 120, 'tail_lines': 5}
    for t in ('D12.3', 'D12.5')
}
DEV_LAUNCHERS = ('python', 'python3', 'public-check', 'target-session')


def dev_launcher_names(task_id: str) -> tuple:
    return DEV_LAUNCHERS + (('archive-syntax-check',) if task_id in SUBMISSION_CHECK else ())


def launchers(task_id: str, names=None) -> dict:
    """``{name: text}`` of ``/opt/caesrbench/runtime/bin`` (default: the development container's)."""
    if task_id not in MODULES:
        raise KeyError(task_id)
    names = dev_launcher_names(task_id) if names is None else names
    texts = {'python': PYTHON_LAUNCHER, 'python3': PYTHON_LAUNCHER,
             'public-check': PUBLIC_CHECK % dict(form=FORMS[task_id], module=MODULES[task_id]),
             'target-session': TARGET_SESSION % {},
             'archive-syntax-check': ARCHIVE_SYNTAX_CHECK % {}}
    return {n: texts[n] for n in names}


def prepare_runtime(host_dir, task_id: str, names=None) -> list:
    """libSM/libICE from the pinned .deb files and the launchers (as ``d11.prepare_runtime``)."""
    from caesrbench.runtime.probes import blender_runtime
    host_dir = Path(host_dir)
    lib, bin_ = host_dir / 'lib', host_dir / 'bin'
    lib.mkdir(parents=True, exist_ok=True)
    bin_.mkdir(parents=True, exist_ok=True)
    for _, digest, soname in blender_runtime.SYSTEM_PACKAGES:
        data = (ASSETS / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'system package digest mismatch: {digest}')
        (lib / soname).write_bytes(blender_runtime.deb_library(data, soname))
        (lib / soname).chmod(0o755)
    for name, text in launchers(task_id, names).items():
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    return [Material.dir(lib, '/opt/caesrbench/runtime/lib'), Material.dir(bin_, '/opt/caesrbench/runtime/bin')]


# --------------------------------------------------------------------------- validation
def validate_d12(task_id: str, path, *, evidence_dir=None) -> tuple[bool, str]:
    """Host acceptance of the copied-out ``/work/submission`` by the release's own collection and
    freeze rules (``c4_entry.py validate``); submitted code is never imported or executed."""
    rel = release(task_id)
    if evidence_dir is None:
        evidence_dir = Path(path).resolve().parent / (Path(path).name + '.validate')
    Path(evidence_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='call-', dir=evidence_dir))
    out = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': task_id,
                                              'dir': str(Path(path).resolve())}, work / 'call', timeout=600)
    return (True, ACCEPTED) if out['ok'] else (False, out['reason'])


# --------------------------------------------------------------------------- specs
def d12_task(task_id: str) -> TaskSpec:
    from caesrbench.agentpod.tasks.c4_d12_eval import D12Evaluation
    from caesrbench.agentpod.tasks.c4_target_d12 import C4RehearsalCompanion
    rel = release(task_id)
    overrides = override_files(task_id)
    if CLIENT_PATHS[task_id] not in overrides:
        raise ValueError(f'{task_id}: network FileClient override {CLIENT_PATHS[task_id]} missing')
    # the release's own documents state the accuracy-only rule: never deliver them (see c4_delivery_check)
    c4_delivery_check.require_d12_efficiency_rule(task_id, rel.public, overrides)
    materials = base_materials(rel, overrides=overrides)
    check_material_sources(rel, materials)
    return TaskSpec(
        task_id=task_id,
        materials=materials,
        prepare_materials=lambda host_dir: prepare_runtime(host_dir, task_id),
        env=dict(ENV),
        instruction_path=OVERRIDES / task_id / 'TASK.md',
        runtime_note=RUNTIME_NOTE + (ARCHIVE_NOTE if task_id in SUBMISSION_CHECK else ''),
        dev_resources=resources(),
        warmup_argv=[*WARMUP_ARGV, task_id],
        warmup_files={'c4_d10_warmup.py': Path(__file__).resolve().parent / 'c4_d10_warmup.py'},
        warmup_timeout_sec=1200,
        dev_seconds=3600,
        validate=lambda path, evidence_dir=None: validate_d12(task_id, path, evidence_dir=evidence_dir),
        submission_python=SUBMISSION_PYTHON.get(task_id),
        submission_check=SUBMISSION_CHECK.get(task_id),
        evaluation=D12Evaluation(task_id),
        companions=lambda run_ctx: [C4RehearsalCompanion(task_id, run_ctx)],
        reject_skipped=True,    # as the old harness: links and special files in the program are refused
        notes=(f'c4-d12a: development phase only; materials from the published release {rel.root} (release.json '
               f'sha256 {rel.release_sha256[:12]}); standing rehearsal-target Pod (companion c4-rehearsal-target, '
               'no hidden case) with the unmodified worker and the session front end; host-side packaging '
               'acceptance by the release code. Evaluation (c4_d12_eval.D12Evaluation): five hidden '
               'cases, a fresh target Pod and program Pod per case, classification and judging on the host '
               'by the release code.'),
    )


TASKS = {t: (lambda t=t: d12_task(t)) for t in MODULES}
