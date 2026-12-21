"""D5.2 (cloth/body contact CUDA plugin): development TaskSpec and evaluation chain.

Sources (read-only, ``PKG`` = the current D5.2 publication, release 4e8622dd...): runtime ``PKG/package/assets/runtimes/
shared-cpu`` (manifest sha256 :data:`MANIFEST` = ``harbor/d52_native.py:21``), public files
``PKG/public/public`` (hashes ``PKG/public/public_binding.json``), private files
(hashes ``PKG/manifest/manifest.json``), scoring dependencies ``PKG/scoring-dependencies``.

Evaluation (one chain per run; no old ``invocations.json`` exists, the rows are those of
``harbor/tasks/d5_artifact.py:D5Artifact.stage_plans`` lines 218-248 with the accepted params):

1. host prevalidation: bounded link-free copy + the public static package check; params.json
   (friction, state) read from the checked copy;
2. ``gate`` (once): one fresh Pod, 1 H100, three steps sharing the old 1200 s gate scope:
   ``compile`` (the unchanged ``compile_plugin.py`` argv; ``/output`` -> ``/work/output``),
   ``pin`` (trusted shell: copy compile.json and candidate.so to ``/work/gate-compile``, a
   read-only copy to ``/work/upstream/candidate.so``, print its sha256, reset ``/work/output``
   as ``d52_native_guest.reset_output`` did), ``rollout`` (unchanged ``simulate.py`` argv with
   ``/upstream`` -> ``/work/upstream``, ``/output`` -> ``/work/output``). The HOST decides the
   verdict from the copied-out files only (:func:`gate_verdict`, the rule of
   ``D5Artifact._gate_outcome``, ``d5_artifact.py:281-317``). Invalid gate: every corpus case
   gets the old gate-failure row (``d5_artifact.py:329-341``: ``d5_common.current.zero`` with
   ``'Public demo validity gate failed; probe not executed'``) and no case Pod is started;
3. per case ``execution``: fresh Pod, 1 H100; the host-validated ``candidate.so`` (same bytes
   for every case, sha256 recorded) read-only at ``/upstream``, public at exactly
   ``/package/tasks/D5.2/public`` (the plugin's rpath) and ``/public``, only this case's
   ``controls.json`` (never its reference trajectory, never the submission);
4. per case ``judge``: CPU Pod; ``/package`` holds the private task JSONs, this case's
   reference directory, ``src`` and ``scripts`` (also at ``/opt/vendor/{caesrbench,scripts}``);
   igl/trimesh at ``/opt/python/lib/python3.12/site-packages`` exactly as
   ``d4_3_cloth/cluster_backend.py:735-742`` installed them; decoded with ``c2_d5.decode_d5``.

Dropped from the old backend (recorded in ``notes``): the per-command GPU-context cleanup
checks and the node-exclusion overlay (Pods are deleted and confirmed gone by UID; the shared
builders exclude nodes automatically), the in-guest plugin helper (host copies and read-only
mounts instead).
"""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

LOOP = site_config.C2_LOOP
BASE = LOOP / 'r25/D4/d52'
PKG = BASE / 'pkg/publication'
OLD_RUN = BASE / 'launch-work2/prepared/run'
OLD_VERIFIER = OLD_RUN / 'trials/development/verifier/artifact/global'
MANIFEST = 'e80cc804e949fde21a15fc1bcbc68579ca6fdc5b461ce51072af23f9b8c82ece'
RUNTIME_REL = 'package/assets/runtimes/shared-cpu'
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
PUBLIC_TARGET = '/package/tasks/D5.2/public'
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / 'D5.2'
# the friction coefficients between bodies are withheld ("<withheld>" in sdk/design.py, the
# sentinel WB_WITHHELD = -1.0e30 in contact_tabular via the overridden driver sdk/simulate.py). The contact
# stiffness stays public: libuipc reads a negative table kappa as adaptive-kappa opt-in and substitutes its own
# value (eval-2 evidence). The same override set reaches the development /public and the evaluation public tree
# (gate and case execution Pods).
WITHHELD_FILES = ('sdk/design.py', 'sdk/simulate.py', 'sdk/include/plugin_abi.h')
# METRIC.md, metric.json and CORPUS.md state the per-group metric scales (tasks/c2_scales.py);
# like every override they reach the development /public and the gate and execution Pods, never the judge.
OVERRIDE_FILES = ('TASK.md', 'PROMPT.md', 'DEVELOPMENT.md', 'SDK.md', 'TASK_DETAILS.md', 'budget.json',
                  'PUBLIC_IO_CONTRACT.md', 'COMPLETE_CONTACT_INTERFACE.md', 'contract.json', *WITHHELD_FILES,
                  'METRIC.md', 'metric.json', 'CORPUS.md', 'METRIC_SPEC.md')
# METRIC_SPEC.md (follow-up 2): one sentence at the top marks its 10 mm / 30 mm thresholds as historical pass/fail
# criteria not used for scoring (numbers untouched); TASK_DETAILS.md, CORPUS.md, TASK.md, PROMPT.md likewise.
EVALUATION_OVERRIDE_FILES = OVERRIDE_FILES
GATE_CASE = 'D2_box_diagonal'
GATE_FAILED = 'Public demo validity gate failed; probe not executed'
GATE_SECONDS = 1200                     # d5_time_policy: shared gate scope (compile + rollout)
PIN_SECONDS = 120
EXECUTION_SECONDS = 1200
JUDGE_SECONDS = 600
SITE = 'lib/python3.12/site-packages'
SCORING_MODULES = ('trimesh', 'igl')    # cluster_backend.SCORING_DEPENDENCIES order
RUNTIME_MOUNTS = (('python', '/opt/python', 'opt/python'), ('lib', '/opt/lib', 'opt/lib'),
                  ('share', '/opt/share', 'opt/share'))
GPU_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
GUEST_OPEN_FILES = 1024
# session_worker.py:488-491 (the old guest command environment); RUNTIME_BIN replaces the
# guest /usr/bin launchers, which a plain Pod image does not have.
GUEST_ENV = (('PATH', f'/work/venv/bin:{RUNTIME_BIN}:/usr/bin:/bin'), ('HOME', '/work'), ('TMPDIR', '/tmp'),
             ('PYTHONPATH', '/opt/vendor'), ('PYTHONDONTWRITEBYTECODE', '1'), ('PIP_NO_INDEX', '1'),
             ('PIP_DISABLE_PIP_VERSION_CHECK', '1'), ('LANG', 'C.UTF-8'), ('CUDA_CACHE_DISABLE', '1'))
OUTPUT_ALIAS = {'/output': '/work/output', '/upstream': '/work/upstream'}      # gate Pod only
GATE_OUTPUTS = ('gate-compile/compile.json', 'gate-compile/candidate.so', 'upstream/candidate.so',
                f'output/{GATE_CASE}/trajectory.npz', f'output/{GATE_CASE}/frame_stats.json',
                f'output/{GATE_CASE}/receipt.json')
PLUGIN_MAX_BYTES = 32 << 20             # d52_native.BUILD_CAPTURE_BYTES
CAPTURE_MAX_BYTES = 96 << 20            # d52_native_projection historical_result_download_bytes
REPORT_MAX_BYTES = 16 << 20
PLUGIN_LINE = re.compile(r'^WB_GATE_PLUGIN_SHA256=([0-9a-f]{64})$', re.M)

# Trusted step between compile and rollout (no candidate code runs in it). Mirrors the old
# host copy-out of candidate.so, its read-only re-upload to /upstream (d52_native.py:126-133,
# d52_native_guest.plugin) and the output reset (d52_native_guest.reset_output).
PIN_SCRIPT = r'''set -u
o=/work/output; g=/work/gate-compile; u=/work/upstream
rm -rf "$g" "$u" && mkdir -p "$g" "$u" || exit 2
if [ -f "$o/compile.json" ] && [ ! -L "$o/compile.json" ]; then cp "$o/compile.json" "$g/compile.json" || exit 2; fi
[ -f "$o/candidate.so" ] && [ ! -L "$o/candidate.so" ] || { echo "WB_GATE_NO_PLUGIN"; exit 3; }
/usr/bin/python3 -I -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("exit_code")==0 else 4)' "$g/compile.json" || exit 4
cp "$o/candidate.so" "$g/candidate.so" && cp "$o/candidate.so" "$u/candidate.so" && chmod 0444 "$g/candidate.so" "$g/compile.json" "$u/candidate.so" || exit 5
echo "WB_GATE_PLUGIN_SHA256=$(sha256sum "$u/candidate.so" | cut -d' ' -f1)"
rm -rf "$o" && mkdir "$o" && chmod 0777 "$o" || exit 6
'''


# --------------------------------------------------------------------------- small helpers
def sha256_file(path) -> str:
    from caesrbench.agentpod.tasks.spec import sha256_file as h
    return h(path)


def _write(path: Path, obj) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True, default=str) + '\n')


def _utc() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def alias_path(value: str, table: dict = OUTPUT_ALIAS) -> str:
    for old, new in table.items():
        if value == old or value.startswith(old + '/'):
            return new + value[len(old):]
    return value


def guest_command(argv) -> str:
    """The old guest command: clean environment (session_worker), 1024 open files, no core
    files, cwd /work; ``python`` resolves to the d43 launcher in RUNTIME_BIN."""
    env = ' '.join(f'{k}={shlex.quote(v)}' for k, v in GUEST_ENV)
    return (f'ulimit -n {GUEST_OPEN_FILES} && ulimit -c 0 || exit 91; cd /work || exit 93; '
            f'exec env -i {env} ' + ' '.join(shlex.quote(str(a)) for a in argv))


def private_hashes(pkg: Path = PKG) -> dict:
    """``{package path: sha256}`` of the D5.2 private files (manifest.json)."""
    row = json.loads((pkg / 'manifest/manifest.json').read_bytes())['tasks']['D5.2']
    return {f['path']: f['sha256'] for f in row['private_files']}


def public_hashes(pkg: Path = PKG) -> dict:
    """``{relative path: sha256}`` of the prepared public tree (``public_binding.json``; the
    package's ``public_manifest.json`` predates the d5-time-20261109-v1 text revision)."""
    return dict(json.loads((pkg / 'public/public_binding.json').read_bytes())['public_files'])


def runtime_files(pkg: Path = PKG) -> dict:
    """Runtime manifest ``{rel: sha256}`` after checking the manifest identity."""
    path = pkg / RUNTIME_REL / 'runtime_manifest.json'
    if sha256_file(path) != MANIFEST:
        raise ValueError('D5.2 runtime manifest identity changed')
    files = json.loads(path.read_bytes())['files']
    return {k: (v['sha256'] if isinstance(v, dict) else v) for k, v in files.items()}


def runtime_material(name: str, target: str, rel: str, files: dict, *, extra=()) -> Material:
    manifest = {k[len(rel) + 1:]: v for k, v in files.items() if k.startswith(rel + '/')}
    from caesrbench.agentpod.runtime_layout import Source
    return Material(target, (Source('tree', PKG / RUNTIME_REL / rel), *extra), name=name,
                    manifest=None if extra else manifest)


def verify_tree(root: Path, expected: dict, *, exact: bool = True) -> dict:
    """Every expected file present with its sha256; with ``exact`` no other file; no links."""
    seen, total = set(), 0
    for dirpath, dirs, names in os.walk(root):
        for n in (*dirs, *names):
            if (Path(dirpath) / n).is_symlink():
                raise ValueError(f'link in {dirpath}/{n}')
        for n in names:
            p = Path(dirpath) / n
            r = p.relative_to(root).as_posix()
            if r not in expected:
                if exact:
                    raise ValueError(f'undeclared file {root}/{r}')
                continue
            if sha256_file(p) != expected[r]:
                raise ValueError(f'sha256 mismatch {root}/{r}')
            seen.add(r)
            total += p.stat().st_size
    if set(expected) - seen:
        raise ValueError(f'missing under {root}: {sorted(set(expected) - seen)[:5]}')
    return {'files': len(seen), 'bytes': total}


# --------------------------------------------------------------------------- launchers
# the evaluation (``simulation``) launchers must not put the submission on the
# Python search path (a stray X.py in a submission could shadow a module that the trusted
# compile_plugin.py / simulate.py import: PYTHONPATH precedes the standard library and
# site-packages). ``/work`` goes too: in evaluation nothing trusted is imported from it
# (compile_plugin.py imports the standard library only; simulate.py imports design and
# plugin_session from its own sdk directory = sys.path[0], uipc from an explicit
# sys.path.insert of the public native directory, numpy/scipy from /opt/python site-packages;
# the pin step uses /usr/bin/python3 -I). The development launchers are unchanged.
LAUNCHER_PYTHONPATH_OLD = 'export PYTHONPATH=/public/sdk:/work:/work/submission:/submission\n'
LAUNCHER_PYTHONPATH_NEW = 'export PYTHONPATH=/public/sdk\n'


def evaluation_launcher(data: bytes) -> bytes:
    """The checked transformation of one generated launcher for the evaluation role: exactly
    one ``PYTHONPATH`` line, equal to :data:`LAUNCHER_PYTHONPATH_OLD`, replaced by
    :data:`LAUNCHER_PYTHONPATH_NEW`; raises on any other text."""
    old, new = LAUNCHER_PYTHONPATH_OLD.encode(), LAUNCHER_PYTHONPATH_NEW.encode()
    if data.count(b'PYTHONPATH') != 1 or data.count(old) != 1:
        raise ValueError('D5.2 launcher PYTHONPATH line not as expected')
    out = data.replace(old, new)
    if b'submission' in out or out.count(b'PYTHONPATH') != 1:
        raise ValueError('D5.2 evaluation launcher still names the submission')
    return out


def d43_launchers(role: str, pkg: Path = PKG) -> dict:
    """``{name: bytes}`` of the old guest ``/usr/bin`` launchers (``python``, ``python3``,
    ``d43-exec``), generated by the unchanged setup text of
    ``tasks/d4_3_cloth/cluster_backend.py`` (``prepare_cluster``) against the runtime's
    ``opt/`` in a temporary root. The repository copy must equal the old controller's copy.
    For the evaluation role ``simulation`` each launcher then goes through
    :func:`evaluation_launcher` (no submission path, no ``/work`` on ``PYTHONPATH``)."""
    repo = Path(__file__).resolve().parents[2] / 'tasks/d4_3_cloth/cluster_backend.py'
    old = pkg / 'controller/caesrbench/tasks/d4_3_cloth/cluster_backend.py'
    if sha256_file(repo) != sha256_file(old):
        raise ValueError('cluster_backend.py differs from the old D5.2 controller copy')
    texts = [n.value.value for n in ast.walk(ast.parse(repo.read_text()))
             if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'setup' for t in n.targets)
             and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
             and 'usr/bin/d43-exec' in n.value.value]
    if len(texts) != 1:
        raise ValueError('d43 launcher setup text not found exactly once')
    text = texts[0]
    for old_s in ("r=pathlib.Path('/runtime')", 'sys.argv[1]'):
        if text.count(old_s) != 1:
            raise ValueError(f'd43 launcher setup text changed ({old_s})')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'usr/bin').mkdir(parents=True)
        (root / 'opt').symlink_to(pkg / RUNTIME_REL / 'opt', target_is_directory=True)
        code = text.replace("r=pathlib.Path('/runtime')", f'r=pathlib.Path({str(root)!r})').replace(
            'sys.argv[1]', repr(role))
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(code, 'cluster_backend.prepare_cluster.setup', 'exec'), {'__name__': 'd43_setup'})
        out = {n: (root / 'usr/bin' / n).read_bytes() for n in ('python', 'python3', 'd43-exec')}
    for n, data in out.items():
        if not data.startswith(b'#!/bin/sh\n') or b'export LD_LIBRARY_PATH=' not in data:
            raise ValueError(f'unexpected launcher {n}')
    if role == 'simulation':
        out = {n: evaluation_launcher(data) for n, data in out.items()}
    return out


def write_launchers(bindir: Path, role: str) -> dict:
    bindir.mkdir(parents=True, exist_ok=True)
    rec = {}
    for n, data in d43_launchers(role).items():
        (bindir / n).write_bytes(data)
        (bindir / n).chmod(0o755)
        rec[n] = sha256_file(bindir / n)
    return rec


# --------------------------------------------------------------------------- plan
def plan(params: dict, case: str, shape: str, *, candidate_failed: bool = False) -> dict:
    """The old rows (``d5_artifact.py:222-248``) and their Pod form. ``argv``: unchanged old
    argv; ``pod_argv``: what runs (gate: output/upstream alias)."""
    pub = PUBLIC_TARGET
    common = ('--plugin', '/upstream/candidate.so', '--friction', str(params['friction']), '--state', params['state'])
    rows = {
        'gate_compile': ('python', pub + '/sdk/compile_plugin.py', '/submission/contact.cu', '/output'),
        'gate_rollout': ('python', pub + '/sdk/simulate.py', '--root', '/output', '--case', GATE_CASE, *common),
        'execution': ('python', pub + '/sdk/simulate.py', '--root', '/output', '--case', shape, *common,
                      '--control', f'/package/assets/references/D5.2/{case}/controls.json'),
        'judge': ('/opt/python/bin/python', '/package/src/caesrbench/harbor/tasks/d5_stage.py', 'judge', '--task',
                  'D5.2', '--case', case, '--package', '/package', '--capture', '/upstream', '--output',
                  '/output/report.json', *(('--candidate-failed',) if candidate_failed else ())),
    }
    out, rewrites = {}, {}
    for stage, argv in rows.items():
        table = OUTPUT_ALIAS if stage.startswith('gate_') else {'/output': '/work/output'}
        new = [alias_path(a, table) for a in argv]
        rewrites[stage] = [{'argv': i, 'from': a, 'to': b} for i, (a, b) in enumerate(zip(argv, new)) if a != b]
        out[stage] = {'argv': list(argv), 'pod_argv': new}
    return {'rows': out, 'rewrites': rewrites}


# --------------------------------------------------------------------------- gate verdict (host)
def gate_verdict(overview: dict, out_dir, *, truth_path, metric_module=None) -> dict:
    """``D5Artifact._gate_outcome`` on the copied-out gate files only.

    ``overview``: the ``run_stages`` overview of the one ``gate`` stage; ``out_dir``: its
    copied outputs. Returns ``{valid, status, reason, plugin_sha256, ...}``; ``status`` is
    ``gate_passed``, ``gate_failed`` (candidate) or ``infrastructure_error`` (no verdict:
    the old backend raised a ContractError or had no clean outcome)."""
    rec = (overview.get('stages') or {}).get('gate') or {}
    steps = {s.get('name'): s for s in rec.get('steps') or []}
    res = {'valid': False, 'plugin_sha256': None, 'steps': {n: {k: s.get(k) for k in ('ran', 'exit_code', 'timed_out',
                                                                                     'seconds', 'reason')}
                                                            for n, s in steps.items()}}

    def infra(reason):
        return dict(res, status='infrastructure_error', reason=reason)

    def failed(reason):
        return dict(res, status='gate_failed', reason=reason)
    if rec.get('cleanup') is not True or not steps.get('compile', {}).get('ran'):
        return infra(overview.get('error') or 'gate Pod did not run or was not confirmed gone')
    if 'gate' not in (overview.get('outputs') or {}) or rec.get('outputs') is None:
        # Outputs that fail the copy-out/host check (c2_stages.output_failure, candidate side):
        # a failed compile stays a compile failure; after a pinned plugin and a rollout that ran,
        # the old rule makes the gate invalid (d5_artifact.py:309-317: rollout candidate_failed ->
        # invalid; unreadable/invalid rollout outputs -> invalid). An oversized plugin stays
        # infrastructure as below. Anything else stays infrastructure.
        from caesrbench.agentpod.tasks.c2_stages import output_failure
        fail = output_failure(overview, 'gate')
        res['output_check'] = fail
        so = Path(out_dir) / 'upstream/candidate.so'
        big = so.is_file() and not so.is_symlink() and so.stat().st_size > PLUGIN_MAX_BYTES
        if fail is not None and fail['side'] == 'candidate' and not big:
            if steps.get('compile', {}).get('exit_code') != 0:
                return failed('compile failed (candidate compilation)')
            if steps.get('pin', {}).get('exit_code') == 0 and (steps.get('rollout') or {}).get('ran'):
                if steps['rollout'].get('exit_code') != 0:
                    return failed('gate rollout failed (candidate execution)')
                return failed(f'gate rollout outputs invalid: {fail["text"]}'[:500])
        return infra(overview.get('error') or 'gate outputs not copied or not host-checked')
    out_dir = Path(out_dir)
    from scripts.d5_2 import metric as default_metric
    metric = metric_module or default_metric
    truth = metric.validate_reference(metric.load_trajectory(Path(truth_path)))   # trusted truth first
    compile_step = steps['compile']
    cj = out_dir / 'gate-compile/compile.json'
    report = json.loads(cj.read_bytes()) if cj.is_file() else None
    res['compile'] = {'exit_code': compile_step.get('exit_code'), 'timed_out': compile_step.get('timed_out'),
                      'compile_json_exit_code': (report or {}).get('exit_code'),
                      'elapsed_s': (report or {}).get('elapsed_s')}
    if compile_step.get('exit_code') != 0:
        return failed('compile failed (candidate compilation)')
    if report is None or type(report.get('exit_code')) is not int or report['exit_code'] != 0:
        return infra('D5.2 compiler completion report inconsistent')
    pin = steps.get('pin') or {}
    m = PLUGIN_LINE.findall(pin.get('stdout_tail') or '')
    if pin.get('exit_code') != 0 or len(m) != 1:
        return infra(f'pin step failed (exit {pin.get("exit_code")}): D5.2 gate plugin missing')
    pinned = m[0]
    shas = {n: (sha256_file(out_dir / n) if (out_dir / n).is_file() else None)
            for n in ('gate-compile/candidate.so', 'upstream/candidate.so')}
    res['plugin_sha256'] = pinned
    res['plugin_copies'] = shas
    if any(v != pinned for v in shas.values()):
        return infra('D5.2 fixed plugin identity changed')
    if (out_dir / 'upstream/candidate.so').stat().st_size > PLUGIN_MAX_BYTES:
        return infra('D5.2 plugin exceeds the build capture bound')
    rollout = steps.get('rollout') or {}
    res['rollout'] = {'exit_code': rollout.get('exit_code'), 'timed_out': rollout.get('timed_out')}
    if not rollout.get('ran') or rollout.get('exit_code') != 0:
        return failed('gate rollout failed (candidate execution)')
    folder = out_dir / 'output' / GATE_CASE
    from caesrbench.harbor.tasks.d5_stage import valid_d52_stats
    try:
        metric.score(metric.load_trajectory(folder / 'trajectory.npz', truth), truth, 'c2-observable-v1:D5.2')
        valid = valid_d52_stats(json.loads((folder / 'frame_stats.json').read_text()))
        reason = None if valid else 'frame_stats: not 4800 completed and converged frames'
    except (ValueError, KeyError, OSError, TypeError) as exc:
        valid, reason = False, f'{type(exc).__name__}: {exc}'[:500]
    res['valid'] = bool(valid)
    return dict(res, status='gate_passed', reason=None) if valid else failed(reason)


def gate_failure_reports(case_ids) -> dict:
    """``d5_artifact.decode_handoffs`` lines 333-336: the native zero row of every case."""
    from caesrbench.tasks.d5_common.current import zero
    return {c: dict(zero('D5.2', GATE_FAILED), case=c, probe_status='not_executed') for c in case_ids}


# --------------------------------------------------------------------------- evaluation
@dataclass(frozen=True)
class D52Evaluation:
    pkg: Path = PKG
    default_cases: int | None = None         # cases when none are named: None = every case (corpus order)
    stage_gpu: dict = field(default_factory=lambda: {'gate': 1, 'execution': 1, 'judge': 0})
    notes: dict = field(default_factory=lambda: {
        'plan': 'no old invocations.json: rows from D5Artifact.stage_plans (d5_artifact.py:218-248)',
        'gate': 'one Pod, steps compile/pin/rollout in the 1200 s shared scope; /output and /upstream aliased '
                'to /work/output and /work/upstream in the gate Pod only; host verdict = _gate_outcome rule',
        'gpu_cleanup_checks': 'dropped (old per-command GPU context checks); Pods deleted and confirmed gone by UID',
        'node_exclusion': 'old kubernetes_backend overlay dropped; shared Pod builders exclude nodes',
        'judge_gpu': 'old judge Pod held an H100; CPU-only here (budget.json judge.algorithm_device CPU)',
        'scoring_dependencies': 'igl/trimesh delivered into /opt/python site-packages as cluster_backend did; '
                                'the D5.2 judge code does not import them',
        'submission_path': 'gate: /submission is a separate read-only mount (old: symlink to /stage/submission), '
                           'so compile.json records /submission/contact.cu',
        'launchers': 'python/python3/d43-exec from cluster_backend prepare_cluster setup text, in RUNTIME_BIN; '
                     'evaluation copies without the submission or /work on PYTHONPATH',
        'launcher_pythonpath': {
            'old': LAUNCHER_PYTHONPATH_OLD.strip(), 'new': LAUNCHER_PYTHONPATH_NEW.strip(),
            'applies_to': 'evaluation launchers python, python3, d43-exec (role simulation: gate and execution '
                          'Pods); the judge runs /opt/python/bin/python directly with PYTHONPATH=/opt/vendor; the '
                          'development launchers are unchanged',
            'why': 'a stray .py in a submission must not shadow a module imported by the trusted compile_plugin.py '
                   'or simulate.py; nothing trusted imports from /work in evaluation; extra .py files are not '
                   'refused, they are only not importable'}})

    def p(self, rel: str) -> Path:
        return Path(self.pkg) / rel

    # ------------------------------------------------------------------ host data
    def corpus(self) -> dict:
        want = private_hashes(self.pkg)['tasks/D5.2/corpus.json']
        path = self.p('package/tasks/D5.2/corpus.json')
        if sha256_file(path) != want:
            raise ValueError('D5.2 corpus.json differs from the manifest')
        return json.loads(path.read_bytes())

    def case_ids(self) -> list:
        want = private_hashes(self.pkg)['tasks/D5.2/cases.json']
        path = self.p('package/tasks/D5.2/cases.json')
        if sha256_file(path) != want:
            raise ValueError('D5.2 cases.json differs from the manifest')
        return list(json.loads(path.read_bytes())['cases'])

    def references(self) -> dict:
        want = private_hashes(self.pkg)['tasks/D5.2/references.json']
        path = self.p('package/tasks/D5.2/references.json')
        if sha256_file(path) != want:
            raise ValueError('D5.2 references.json differs from the manifest')
        return json.loads(path.read_bytes())

    def gate_truth(self) -> Path:
        priv = private_hashes(self.pkg)
        refs = json.loads(self.p('package/tasks/D5.2/demo_references.json').read_bytes())
        if sha256_file(self.p('package/tasks/D5.2/demo_references.json')) != priv['tasks/D5.2/demo_references.json']:
            raise ValueError('demo_references.json differs from the manifest')
        rel = refs[GATE_CASE]['trajectory']
        if rel not in priv or sha256_file(self.p('package/' + rel)) != priv[rel]:
            raise ValueError('gate reference not bound')
        return self.p('package/' + rel)

    def check_metric(self) -> None:
        from scripts.d5_2 import metric
        if sha256_file(Path(metric.__file__)) != private_hashes(self.pkg)['scripts/d5_2/metric.py']:
            raise ValueError('Installed gate validator differs from binding')

    def prevalidate(self, submission: Path, dest: Path) -> dict:
        from caesrbench.agentpod.evaluate_c2 import package_check
        from caesrbench.agentpod.evaluate_common import copy_tree_bounded
        contract = json.loads(self.p('public/public/contract.json').read_bytes())
        files = copy_tree_bounded(Path(submission), Path(dest), int(contract['submission']['check_policy']['max_bytes']))
        _, result = package_check(Path(dest), self.p('public/public'),
                                  {'contract': 'contract.json', 'package_check': 'c2_submission.py'})
        params = json.loads((Path(dest) / 'params.json').read_bytes())
        out = {'files': files, 'params': {'friction': params['friction'], 'state': params['state']},
               'package_check': {k: v for k, v in result.items() if k in ('kind', 'bytes')}
               if isinstance(result, dict) else str(result)}
        acc = OLD_RUN / 'accepted/acceptance.json'
        if acc.is_file():
            out['matches_old_accepted'] = {f['path']: f['sha256'] for f in json.loads(acc.read_bytes())['files']} == files
        return out

    def verify_inputs(self) -> dict:
        """Runtime subtrees (exact), public files (exact), package files the stages use."""
        files = runtime_files(self.pkg)
        out = {'runtime': {rel: verify_tree(self.p(f'{RUNTIME_REL}/{rel}'),
                                            {k[len(rel) + 1:]: v for k, v in files.items() if k.startswith(rel + '/')})
                           for _, _, rel in RUNTIME_MOUNTS}}
        out['public'] = verify_tree(self.p('public/public'), public_hashes(self.pkg))
        priv = private_hashes(self.pkg)
        for top in ('src', 'scripts'):
            out[top] = verify_tree(self.p(f'package/{top}'), {k[len(top) + 1:]: v for k, v in priv.items()
                                                              if k.startswith(top + '/')}, exact=False)
        worker = self.p('package/src/caesrbench/harbor/tasks/d5_stage.py')
        repo_worker = Path(__file__).resolve().parents[2] / 'harbor/tasks/d5_stage.py'
        if sha256_file(worker) != sha256_file(repo_worker):
            raise ValueError('package d5_stage.py differs from the installed worker')
        out['worker_sha256'] = sha256_file(worker)
        receipt = json.loads(self.p('scoring-dependencies/scoring-dependencies.json').read_bytes())
        out['scoring'] = {m: verify_tree(self.p(f'scoring-dependencies/{m}'),
                                         {k: v['sha256'] for k, v in receipt['files'][m].items()})
                          for m in SCORING_MODULES}
        return out

    # ------------------------------------------------------------------ materials
    def runtime(self, *, scoring: bool = False) -> list:
        from caesrbench.agentpod.runtime_layout import Source
        files = runtime_files(self.pkg)
        mats = []
        for n, t, rel in RUNTIME_MOUNTS:
            extra = ()
            if scoring and n == 'python':
                extra = tuple(Source('dir', self.p(f'scoring-dependencies/{m}'), into=f'{SITE}/{m}')
                              for m in SCORING_MODULES)
            mats.append(runtime_material(n, t, rel, files, extra=extra))
        return mats

    def public_material(self) -> Material:
        return Material.dir(self.p('public/public'), PUBLIC_TARGET, kind='tree', name='public',
                            aliases=('/public',),
                            overrides={n: OVERRIDES / n for n in EVALUATION_OVERRIDE_FILES})

    def resources(self, stage: str) -> Resources:
        budget = json.loads(self.p('public/public/budget.json').read_bytes())['harbor_stages']
        r = budget['gate_compile' if stage == 'gate' else stage]['resources']
        gpu = int(self.stage_gpu[stage])
        return Resources(cpu=str(r['cpu_limit']), memory=f'{r["memory_limit_mib"]}Mi',
                         workspace=f'{r["workspace_mib"]}Mi', ephemeral_storage='4Gi', gpu=gpu,
                         memory_mounts={'/dev/shm': 256}, container_env=dict(GPU_ENV) if gpu else {})

    # ------------------------------------------------------------------ stages
    def gate_stage(self, params: dict, submission: Path, bindir: Path):
        from caesrbench.agentpod.evaluate_common import Stage, Step
        from caesrbench.agentpod.tasks.c2_d5 import GPU_CHECK
        rows = plan(params, GATE_CASE, GATE_CASE)['rows']
        steps = [Step('compile', guest_command(rows['gate_compile']['pod_argv']), GATE_SECONDS, allow_failure=True),
                 Step('pin', ['bash', '-c', PIN_SCRIPT], PIN_SECONDS),
                 Step('rollout', guest_command(rows['gate_rollout']['pod_argv']), GATE_SECONDS)]
        mats = [*self.runtime(), Material.dir(bindir, RUNTIME_BIN, name='rtbin'), self.public_material(),
                Material.dir(submission, '/submission', name='submission', aliases=('/stage/submission',))]
        return Stage('gate', steps=steps, materials=mats, resources=self.resources('gate'), outputs=list(GATE_OUTPUTS),
                     output_root='/work', allow_failure=True, output_suffixes=('.json', '.npz', '.so'),
                     output_max_bytes=CAPTURE_MAX_BYTES + 2 * PLUGIN_MAX_BYTES,
                     warmup_argv=['bash', '-c', GPU_CHECK + 'true'], warmup_timeout_sec=300)

    def execution_stage(self, params: dict, case: str, shape: str, plugin_dir: Path, controls_dir: Path, bindir: Path):
        from caesrbench.agentpod.evaluate_common import Stage
        from caesrbench.agentpod.tasks.c2_d5 import GPU_CHECK
        row = plan(params, case, shape)['rows']['execution']
        mats = [*self.runtime(), Material.dir(bindir, RUNTIME_BIN, name='rtbin'), self.public_material(),
                Material.dir(plugin_dir, '/upstream', name='upstream'),
                Material.dir(controls_dir, f'/package/assets/references/D5.2/{case}', name='controls')]
        outs = [f'output/{shape}/{n}' for n in ('trajectory.npz', 'frame_stats.json', 'receipt.json')]
        return Stage('execution', argv=guest_command(row['pod_argv']), materials=mats,
                     resources=self.resources('execution'), seconds=EXECUTION_SECONDS, outputs=outs,
                     output_root='/work', allow_failure=True, output_suffixes=('.json', '.npz'),
                     output_max_bytes=CAPTURE_MAX_BYTES, warmup_argv=['bash', '-c', GPU_CHECK + 'true'],
                     warmup_timeout_sec=300)

    def judge_stage(self, params: dict, case: str, shape: str, upstream: Path, tasks_dir: Path, *, candidate_failed: bool):
        from caesrbench.agentpod.evaluate_common import Stage
        row = plan(params, case, shape, candidate_failed=candidate_failed)['rows']['judge']
        mats = [*self.runtime(scoring=True),
                Material.dir(self.p('package/src/caesrbench'), '/package/src/caesrbench', name='src',
                             aliases=('/opt/vendor/caesrbench',)),
                Material.dir(self.p('package/scripts'), '/package/scripts', name='scripts', aliases=('/opt/vendor/scripts',)),
                Material.dir(tasks_dir, '/package/tasks/D5.2', name='tasks'),
                Material.dir(self.p(f'package/assets/references/D5.2/{case}'), f'/package/assets/references/D5.2/{case}',
                             name='reference'),
                Material.dir(upstream, '/upstream', name='upstream')]
        return Stage('judge', argv=guest_command(row['pod_argv']), materials=mats, resources=self.resources('judge'),
                     seconds=JUDGE_SECONDS, outputs=['report.json'], output_root='/work/output',
                     output_suffixes=('.json',), output_max_bytes=REPORT_MAX_BYTES)

    def stage_case_inputs(self, case: str, host: Path) -> tuple[Path, Path]:
        """``controls/controls.json`` (this case only) and the private task JSONs, hash-checked copies."""
        priv = private_hashes(self.pkg)
        controls = host / 'controls'
        controls.mkdir(parents=True)
        rel = f'assets/references/D5.2/{case}/controls.json'
        shutil.copyfile(self.p('package/' + rel), controls / 'controls.json')
        if sha256_file(controls / 'controls.json') != priv[rel]:
            raise ValueError(f'{rel} differs from the manifest')
        ref_dir = self.p(f'package/assets/references/D5.2/{case}')
        verify_tree(ref_dir, {k.rsplit('/', 1)[1]: v for k, v in priv.items()
                              if k.startswith(f'assets/references/D5.2/{case}/')})
        tasks = host / 'tasks'
        if not tasks.exists():
            tasks.mkdir(parents=True)
            for k, v in priv.items():
                if k.startswith('tasks/D5.2/') and k.count('/') == 2:
                    shutil.copyfile(self.p('package/' + k), tasks / k.rsplit('/', 1)[1])
                    if sha256_file(tasks / k.rsplit('/', 1)[1]) != v:
                        raise ValueError(f'{k} differs from the manifest')
        return controls, tasks

    # ------------------------------------------------------------------ the TaskSpec contract
    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None,
                       parallel_cases: int | None = None) -> dict:
        from caesrbench.agentpod.evaluate_common import run_stages
        from caesrbench.agentpod.backend import get_backend
        from caesrbench.agentpod.tasks.c2_d5 import aggregate_d5, decode_d5
        from caesrbench.agentpod.tasks.c2_stages import PodGauge, corpus_ordered_reports, resolve_parallel, run_cases
        parallel = resolve_parallel(parallel_cases)      # refused before anything is created
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        kube = kube or get_backend()
        ov: dict = {'task': 'D5.2', 'order_id': order_id, 'start_utc': _utc(), 'ok': False, 'score': None,
                    'submission': str(submission_dir), 'notes': self.notes, 'parallel': {'parallel_cases': parallel}}
        cleanups: list = []
        gauge = PodGauge()
        try:
            corpus, order, refs = self.corpus(), self.case_ids(), self.references()
            cases = list(cases) if cases else order[:self.default_cases]
            if any(c not in order for c in cases):
                raise ValueError(f'unknown case in {cases}')
            cases = sorted(set(cases), key=order.index)
            ov['cases'] = cases
            try:
                ov['prevalidation'] = self.prevalidate(Path(submission_dir), run_dir / 'inputs/submission')
            except (ValueError, OSError, RecursionError, UnicodeError, KeyError) as exc:
                ov['prevalidation'] = {'ok': False, 'reason': f'{type(exc).__name__}: {exc}'[:2000]}
                ov['error'] = 'submission rejected: ' + ov['prevalidation']['reason']
                return self._finish(ov, run_dir, t0, cleanups)
            ov['prevalidation']['ok'] = True
            params = ov['prevalidation']['params']
            self.check_metric()
            truth = self.gate_truth()
            ov['inputs'] = self.verify_inputs()
            bindir = run_dir / 'host/runtime-bin'
            ov['launchers'] = write_launchers(bindir, 'simulation')
            written = {n: [ln for ln in (bindir / n).read_text().splitlines() if 'PYTHONPATH' in ln]
                       for n in sorted(ov['launchers'])}
            ov['notes'] = dict(self.notes, launcher_pythonpath=dict(self.notes['launcher_pythonpath'],
                                                                    written=written))
            ov['plan'] = plan(params, cases[0], refs[cases[0]]['shape_id'])
            _write(run_dir / 'inputs.json', {k: ov[k] for k in ('prevalidation', 'inputs', 'launchers', 'plan', 'notes')})
            # ---- gate
            gdir = run_dir / 'gate'
            gst = self.gate_stage(params, run_dir / 'inputs/submission', bindir)
            with gauge.hold(1, gst.resources.gpu):          # the gate runs once, before every case
                go = await run_stages([gst], gdir, shared_seconds=GATE_SECONDS, order_id=order_id, kube=kube)
            cleanups.append(go.get('cleanup_all_gone'))
            verdict = gate_verdict(go, Path(go['outputs']['gate']) if 'gate' in (go.get('outputs') or {})
                                   else gdir / 'outputs/gate',
                                   truth_path=truth)
            verdict['warmup'] = ((go.get('stages') or {}).get('gate') or {}).get('warmup')
            verdict['compare_old'] = self.compare_gate(verdict, go)
            ov['gate'] = verdict
            _write(gdir / 'gate-verdict.json', verdict)
            if verdict['status'] == 'infrastructure_error':
                raise RuntimeError('gate infrastructure error: ' + str(verdict['reason']))
            reports: dict = {}
            results: dict = {}
            if verdict['status'] == 'gate_failed':
                for c, report in gate_failure_reports(order).items():
                    rec = {'status': 'candidate_failed', 'capture_failures': {c: GATE_FAILED}}
                    reports[c] = (report, decode_d5(corpus)('D5.2', report, c, rec))
                    results[c] = {'ok': True, 'case': c, 'gate_failed': True, 'decoded': reports[c][1],
                                  'status': reports[c][1]['status'], 'valid': False,
                                  'score_percent': reports[c][1]['score_percent']}
                cases = list(order)
                ov['cases'] = cases
            else:
                plugin_dir = run_dir / 'host/plugin'
                plugin_dir.mkdir(parents=True)
                shutil.copyfile(Path(go['outputs']['gate']) / 'upstream/candidate.so', plugin_dir / 'candidate.so')
                if sha256_file(plugin_dir / 'candidate.so') != verdict['plugin_sha256']:
                    raise RuntimeError('host plugin copy differs from the gate plugin')
                os.chmod(plugin_dir / 'candidate.so', 0o444)
                results, ov['parallel'] = await run_cases(
                    cases, lambda c: self.case(c, refs[c]['shape_id'], params, plugin_dir, bindir, run_dir, order_id,
                                               kube, cleanups, reports, corpus, verdict['plugin_sha256'], gauge=gauge),
                    parallel)
                ctx = {'reports': reports}
                corpus_ordered_reports(ctx, cases)
                reports = ctx['reports']
            ov['parallel']['peak_alive'] = gauge.record()
            ov['results'] = results
            ov['cases_brief'] = {c: {k: r.get(k) for k in ('ok', 'status', 'valid', 'score_percent', 'error',
                                                           'wall_seconds', 'plugin_sha256')} for c, r in results.items()}
            ov['ok'] = bool(results) and all(r.get('ok') for r in results.values())
            scores = [r.get('score_percent') for r in results.values()]
            if cases == order and ov['ok']:
                agg = aggregate_d5(corpus)('D5.2', {c: reports[c] for c in order})
                ov['aggregate'] = agg
                ov['score'] = agg['score']
            else:
                ov['aggregate'] = 'partial'
                ov['score'] = (sum(scores) / len(scores)) if scores and None not in scores else None
        except BaseException as exc:  # noqa: BLE001 - recorded
            ov['ok'] = False      # an error after the cases (e.g. while combining them) must not leave ok true
            ov['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            ov['traceback'] = traceback.format_exc()[-4000:]
        return self._finish(ov, run_dir, t0, cleanups)

    async def case(self, case, shape, params, plugin_dir, bindir, run_dir, order_id, kube, cleanups, reports, corpus,
                   plugin_sha, gauge=None):
        from caesrbench.agentpod.evaluate_common import load_report, run_stages
        from caesrbench.agentpod.tasks.c2_d5 import decode_d5
        from caesrbench.agentpod.tasks.c2_stages import execution_record, holding, tree_bytes
        cdir = run_dir / 'cases' / case
        cdir.mkdir(parents=True)
        t0 = time.monotonic()
        rec: dict = {'case': case, 'ok': False, 'plugin_sha256': plugin_sha}
        try:
            controls, tasks = self.stage_case_inputs(case, cdir / 'host')
            if sha256_file(plugin_dir / 'candidate.so') != plugin_sha:
                raise RuntimeError('plugin changed on the host')
            st = self.execution_stage(params, case, shape, plugin_dir, controls, bindir)
            rec['execution_command'] = st.argv
            with holding({'gauge': gauge}, 1, st.resources.gpu):
                xo = await run_stages([st], cdir / 'execution', order_id=order_id, kube=kube)
            cleanups.append(xo.get('cleanup_all_gone'))
            expected = [f'{shape}/{n}' for n in ('trajectory.npz', 'frame_stats.json', 'receipt.json')]
            erec = execution_record(case, xo, expected, 'output')
            erec['warmup'] = ((xo.get('stages') or {}).get('execution') or {}).get('warmup')
            rec['execution'] = erec
            _write(cdir / 'execution/execution-record.json', erec)
            if erec['status'] not in ('completed', 'candidate_failed'):
                raise RuntimeError(f'execution infrastructure failure: {erec.get("overview_error")}')
            failed = erec['status'] != 'completed'
            if failed:
                upstream = cdir / 'host/empty-upstream'
                upstream.mkdir(parents=True)
            else:
                upstream = Path(xo['outputs']['execution']) / 'output'
            jst = self.judge_stage(params, case, shape, upstream, tasks, candidate_failed=failed)
            rec['judge_command'] = jst.argv
            with holding({'gauge': gauge}, 1, jst.resources.gpu):
                jo = await run_stages([jst], cdir / 'judge', order_id=order_id, kube=kube)
            cleanups.append(jo.get('cleanup_all_gone'))
            jrec = (jo.get('stages') or {}).get('judge') or {}
            rec['judge'] = {k: jrec.get(k) for k in ('ok', 'pod', 'uid', 'cleanup', 'reason', 'outputs')}
            rec['judge']['run'] = {k: (jrec.get('run') or {}).get(k) for k in ('exit_code', 'seconds', 'timed_out',
                                                                               'stderr_tail')}
            if not jo.get('ok'):
                raise RuntimeError(f'judge failed: {jo.get("error")}')
            report_path = Path(jo['outputs']['judge']) / 'report.json'
            report = load_report(report_path, REPORT_MAX_BYTES)
            decoded = decode_d5(corpus)('D5.2', report, case, erec)
            reports[case] = (report, decoded)
            shutil.copyfile(report_path, cdir / 'report.json')
            rec.update(report_sha256=sha256_file(report_path), valid=decoded['valid'], status=decoded['status'],
                       score_percent=decoded['score_percent'], decoded=decoded)
            rec['comparison'] = self.compare_execution(case, erec)
            rec['ok'] = bool(xo.get('cleanup_all_gone')) and bool(jo.get('cleanup_all_gone'))
        except BaseException as exc:  # noqa: BLE001 - recorded, next case continues
            rec['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            rec['traceback'] = traceback.format_exc()[-4000:]
        rec['wall_seconds'] = round(time.monotonic() - t0, 3)
        rec['host_bytes'] = tree_bytes(cdir)
        _write(cdir / 'case.json', rec)
        return rec

    # ------------------------------------------------------------------ comparison with the old run
    def compare_gate(self, verdict: dict, overview: dict) -> dict:
        old = OLD_VERIFIER / 'global/global_gate.json'
        if not old.is_file():
            return {'old': None}
        g = json.loads(old.read_bytes())
        out = {'old_gate_valid': g.get('gate_valid'), 'old_plugin_sha256': g.get('plugin_sha256'),
               'plugin_identical': g.get('plugin_sha256') == verdict.get('plugin_sha256')}
        outs = Path((overview.get('outputs') or {}).get('gate') or '/nonexistent')
        for n in ('trajectory.npz', 'frame_stats.json'):
            a = OLD_VERIFIER / f'global/gate/gate_rollout/outputs/{GATE_CASE}/{n}'
            b = outs / f'output/{GATE_CASE}/{n}'
            out[f'rollout_{n}_identical'] = (sha256_file(a) == sha256_file(b)) if a.is_file() and b.is_file() else None
        return out

    def compare_execution(self, case: str, erec: dict) -> dict:
        old = OLD_VERIFIER / f'cases/{case}/execution/outputs'
        if not old.is_dir():
            return {'old': None}
        new = erec.get('outputs') or {}
        return {n: {'old_sha256': sha256_file(p), 'new_sha256': (new.get(n) or {}).get('sha256'),
                    'identical': sha256_file(p) == (new.get(n) or {}).get('sha256')}
                for p in sorted(old.rglob('*')) if p.is_file() for n in [p.relative_to(old).as_posix()]}

    def _finish(self, ov: dict, run_dir: Path, t0: float, cleanups) -> dict:
        from caesrbench.agentpod.tasks.c2_stages import host_process, tree_bytes
        ov['cleanup_all_gone'] = all(c is True for c in cleanups)
        ov['stage_runs'] = len(cleanups)
        ov['end_utc'] = _utc()
        ov['wall_seconds'] = round(time.monotonic() - t0, 3)
        ov['host_bytes'] = tree_bytes(run_dir)
        ov['host_process'] = host_process()
        _write(run_dir / 'run.json', ov)
        return ov


# --------------------------------------------------------------------------- submit-time build check
# The evaluation gate's compile command (``python /package/tasks/D5.2/public/sdk/compile_plugin.py
# /submission/contact.cu /work/output``) adapted to the development container: the public tree at
# /public, the evaluation's own ``python`` launcher (role ``simulation``: PYTHONPATH /public/sdk only, so a
# stray .py of the submission cannot shadow a module of compile_plugin.py) shipped as
# BUILD_PYTHON, the output in a fresh directory under /tmp that is removed afterwards. /work/submission is
# only read. No Python syntax check: the submission is CUDA source.
BUILD_CHECK = 'wb-build-check'
BUILD_PYTHON = 'wb-build-python'
BUILD_CHECK_SCRIPT = f"""#!/bin/sh
# D5.2 submit-time build check: compile_plugin.py on /work/submission/contact.cu, as the
# evaluation gate does, into a fresh directory under /tmp (removed afterwards); the submission is only read.
set -u
d=$(mktemp -d /tmp/wb-build-check.XXXXXX) || {{ echo "build check: cannot create a build directory under /tmp"; exit 2; }}
trap 'rm -rf "$d"' EXIT
trap 'exit 143' INT TERM
cd "$d" || exit 2
TMPDIR=$d {RUNTIME_BIN}/{BUILD_PYTHON} /public/sdk/compile_plugin.py /work/submission/contact.cu "$d/out" >"$d/log" 2>&1
rc=$?
if [ -f "$d/out/compile.json" ]; then
  /opt/python/bin/python -I -S -c 'import json, sys
r = json.load(open(sys.argv[1]))
for line in (r.get("stderr") or "").splitlines()[-15:]:
    print(line.replace(sys.argv[2], "contact.cu"))' "$d/out/compile.json" /work/submission/contact.cu
else
  tail -n 15 "$d/log"
fi
if [ "$rc" -eq 0 ]; then
  echo "build check: contact.cu builds with the evaluation's compile command (sdk/compile_plugin.py)"
else
  echo "build check: sdk/compile_plugin.py failed (exit $rc)"
fi
exit "$rc"
"""
BUILD_CHECK_ARGV = ['/bin/sh', f'{RUNTIME_BIN}/{BUILD_CHECK}']
SUBMISSION_CHECK = {'argv': BUILD_CHECK_ARGV, 'name': 'build', 'timeout_sec': 180}


# --------------------------------------------------------------------------- development TaskSpec
def validate(path) -> tuple:
    """The task's own static package check (``c2_submission.check`` with the public contract's
    policy) on the host copy; no submitted code runs."""
    from caesrbench.agentpod.evaluate_c2 import package_check
    try:
        _, result = package_check(Path(path), PKG / 'public/public',
                                  {'contract': 'contract.json', 'package_check': 'c2_submission.py'})
    except (ValueError, OSError, RecursionError, UnicodeError, KeyError) as exc:
        return False, str(exc)
    return True, f'D5.2 package accepted ({result.get("kind") if isinstance(result, dict) else "checked"})'


def d52() -> TaskSpec:
    ev = D52Evaluation()
    budget = json.loads((PKG / 'public/public/budget.json').read_bytes())
    dev = budget['harbor_stages']['development']
    res = dev['resources']
    files = runtime_files(PKG)
    materials = [runtime_material(n, t, rel, files) for n, t, rel in RUNTIME_MOUNTS]
    materials.append(Material.dir(PKG / 'public/public', '/public', kind='tree', name='public',
                                  manifest=public_hashes(PKG),
                                  overrides={n: OVERRIDES / n for n in OVERRIDE_FILES}))

    def prepare_materials(host_dir: Path) -> list:
        """The old development guest's /usr/bin launchers (python, python3, d43-exec) at RUNTIME_BIN."""
        if dev['active_seconds'] != 3600 or res['gpu_count'] != 1:
            raise ValueError('D5.2 budget.json development stage changed')
        bindir = Path(host_dir) / 'runtime-bin'
        write_launchers(bindir, 'development')
        (bindir / BUILD_CHECK).write_bytes(BUILD_CHECK_SCRIPT.encode())     # submit-time build check
        (bindir / BUILD_PYTHON).write_bytes(d43_launchers('simulation')['python'])
        (bindir / BUILD_PYTHON).chmod(0o755)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    env = {'PATH': f'/work/venv/bin:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}
    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id='D5.2',
        materials=materials,
        prepare_materials=prepare_materials,
        env=env,
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python` (also `python3`) starts Python 3.12 '
                      'from /opt/python with numpy, scipy and torch and the task library environment (/opt/lib and '
                      'the bundled NVIDIA libraries), the same launcher evaluation uses. The pinned CUDA 12.9.86 '
                      'toolkit is /public/toolchain/cuda (nvcc; host compiler g++ 11.4 from /usr/bin), used by '
                      '/public/sdk/compile_plugin.py. One H100 GPU is available. `ffmpeg` and `ffprobe` are on PATH.'),
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': 256},
                                container_env=dict(GPU_ENV)),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        submission_check=SUBMISSION_CHECK,        # the gate's compile command at submit time
        notes=('development = shared-cpu runtime /opt/python, /opt/lib, /opt/share, /public with text '
               'overrides (CUDA toolkit inside /public/toolchain), the old guest launchers python/python3/d43-exec '
               f'in {RUNTIME_BIN}. Evaluation: gate (compile+pin+rollout, one Pod, host verdict) then per case '
               'execution (H100) and CPU judge; --submission is the plain submission directory.'),
    )


TASKS = {'D5.2': d52}
