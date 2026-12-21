"""D5.4 (quadruped towing a passive cart): development with the in-process component
library, and the execution + judge evaluation chain.

The component is the custom library ``libd54support.so`` (MuJoCo 3.3.7 engine subset, collision
compiled out, model embedded) with its pure-Python wrapper ``d54support.py``, delivered read-only at
:data:`LIB_TARGET` and called in-process, in development and in evaluation. No component service,
socket or extra Pod; no stock MuJoCo in the agent runtime or the execution Pod; no call quota; no
public numerical feedback. The library files embed a private model: they are referenced in place
(:data:`LIB_DIR`, verified against its ``MANIFEST.json``), never copied into the repository and never
loaded on the host.

Sources (read-only): the prepared package ``LOOP/r25/D5/d54-pkg-v7/publication``
(:data:`PUB`): public ``public/public``, learner (agent) runtime ``runtime/learner/rootfs`` (manifest
:data:`LEARNER_MANIFEST`, ``harbor/d54_native_policy.py:20``; CPython 3.12.7, NumPy, SciPy, no
mujoco), trusted judge dependencies ``runtime/support/dependencies`` (manifest
:data:`SUPPORT_MANIFEST`, stock mujoco 3.3.7; judge Pod only), ``package`` (private files). Plan
template: the old run ``d54-pkg-v5/launch-build/run`` (:data:`OLD_RUN`), ``invocations.json`` of
schema ``harbor-d54-native-invocations-v1`` (bound to that run's ``genuine-binding.json``).

Plan adaptation (:func:`adapt_case`; every change recorded in ``inputs.json``):

- the schema differs from ``harbor-artifact-invocations-v1``: rows carry no ``data_plan``; the
  execution row binds the private model and the service sources (``kernel.py``, ``service.py``) for
  the old support container; the judge row has a ``candidate_failure_invocation`` branch;
  ``runtime_inputs`` (``assets/runtimes/D5.4/<rootfs path>`` and ``.../D5.4-host/<deps path>``) are
  checked against the two runtime manifests, then dropped;
- execution: argv ``python <bundle>/runner.py --case <bundle>/demos/<case>/task.json --solution
  /submission/solution.py --socket /rpc/support.sock --output /output/prediction.npz`` becomes
  ``/opt/python/bin/python /public/runner.py --case /public/demos/<case>/task.json --solution
  /submission/solution.py --output /work/output/prediction.npz`` (``python`` resolved by the old
  learner PATH; the evaluation bundle public at ``/public`` as in the old learner spec,
  ``d54_native_policy.learner_spec``; ``--socket`` dropped); its inputs reduce to the bundle's public
  files with only this case's demo (task.json + controls.npz). The private model and the service
  sources are not delivered;
- judge: unchanged argv except ``/output`` -> ``/work/output``; static inputs at ``/package/<path>``
  (the old judge mount), upstream capture at ``/upstream``; files whose bytes changed between the old
  binding and the package (only ``src/caesrbench/harbor/d54_judge_transport.py``, a controller file
  the scorer never imports) are dropped.

Execution Pod (per case): learner runtime ``/opt/python`` + ``/opt/lib``, ``/public`` (evaluation
bundle public, this case's demo only, ``sdk.py``/``runner.py`` overridden as in development),
:data:`LIB_TARGET`, the submission read-only at ``/submission`` (alias ``/work/submission``). The
old learner limits (1 CPU, 2 GiB: ``d54_native_policy.py`` ``identity()`` learner_cpu /
learner_memory_bytes and ``RLIMITS`` RLIMIT_AS; ``budget.json`` inner_limits.learner) become the Pod
CPU and memory limits; no process limit. Untimed warm-up: the library
self-test (``d54support.py --selftest``) and a check that ``mujoco`` is not importable; a failure is
an infrastructure failure of the case. Then the learner command under the old learner environment
(``d54_native_policy.ENVIRONMENT``) and the old 1200 s per-case limit.

Judge Pod (CPU, profile ``algorithm_device: CPU``): learner rootfs Python, stock MuJoCo dependencies at
``/dependencies``, ``/package``, the host-validated capture at ``/upstream``; the old judge
environment (``d54_judge_worker.validate_config``). The old ``/opt/vendor`` controller tree is not
delivered: ``caesrbench`` has no ``__init__`` in ``/package/src`` and the scorer modules
(``tasks/d5_4_towing``, ``tasks/d5_common``) are byte-identical there. Nothing of the old support
audit (``rpc.json``: call counts, quota) existed in the judge's inputs; the execution status comes
from the host-built execution record (``c2_stages.execution_record``); the call-count limit is
dropped.
"""
from __future__ import annotations

import sys as _sys

# C2 task code imports checker modules from read-only package trees (old C2 loop, REC). Never let this
# process write __pycache__ there, whoever runs it and with whatever flags.
_sys.dont_write_bytecode = True

import copy
import json
import os
import shlex
import shutil
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.evaluate_common import Stage, load_report, run_stages, sha256_file, _utc, _write
from caesrbench.agentpod.tasks.c2_d5 import D5InvocationsEvaluation, aggregate_d5, canonical_sha256, decode_d5
from caesrbench.agentpod.tasks.c2_stages import (PodGauge, accepted_paths, execution_record, holding, resolve_parallel,
                                                 resolve_template, stage_receipts, tree_bytes)
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

REPO = Path(__file__).resolve().parents[4]
LOOP = site_config.C2_LOOP
PUB = LOOP / 'r25/D5/d54-pkg-v7/publication'
# Old build records (plan template and its binding): below site_config.C2_BUILD_RECORDS (default: LOOP).
BUILD = site_config.C2_BUILD_RECORDS
OLD_RUN = BUILD / 'r25/D5/d54-pkg-v5/launch-build/run'
OLD_ART = OLD_RUN / 'trials/development/verifier/artifact'
OLD_BINDING = BUILD / 'r25/D5/d54-pkg-v5/launch-build/config/genuine-binding.json'
# Machine-wide data lives in the shared workspace's cache, not next to this file: a run started from a
# source snapshot (git archive) must still find it. Same path on every host.
WORKSPACE = site_config.WORKSPACE
LIB_DIR = WORKSPACE / '.cache/harbor/agentpod/c2-d54f/final-r3'
# r3 layout: the shipped files sit in LIB_DIR/lib; MANIFEST.json stays on the host only.
LIB_SHIP_SUBDIR = 'lib'
LIB_TARGET = '/opt/caesrbench/d54'
LIB_REQUIRED = ('libd54support.so', 'd54support.py', 'selftest.json')
LEARNER_MANIFEST = 'a2048188833afff82091e43f102480162a0b65713c816fba2692f06fd7ebfdbb'
SUPPORT_MANIFEST = 'b0130afab0614a33ac6659b2b953340b92e869a83d9dafadf668cdde3e169a91'
SCHEMA = 'harbor-d54-native-invocations-v1'
PUBLIC_REL = 'tasks/D5.4/public'
BUNDLE_REL = 'tasks/D5.4/private/evaluation_bundle/public'
ENTRYPOINTS = {'contract': f'{PUBLIC_REL}/contract.json', 'package_check': f'{PUBLIC_REL}/c2_submission.py'}
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
RUNTIME_MOUNTS = (('python', '/opt/python', 'opt/python'), ('lib', '/opt/lib', 'opt/lib'))   # rootfs-relative
DEPS_TARGET = '/dependencies'
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / 'D5.4'
# METRIC.md and metric.json (with CORPUS.md below): the per-group metric scales of
# tasks/c2_scales.py; delivered like every text override (development and execution Pod, never the judge).
TEXT_OVERRIDES = ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'budget.json', 'contract.json', 'METRIC.md',
                  'metric.json')
CODE_OVERRIDES = ('sdk.py', 'runner.py')
DEV_ONLY_OVERRIDES = ('run_demo',)
# interaction laws and parameters withheld (placeholder model.json with nulls) plus the files that
# named the engine or the tow law. Served in development and, like every other override present in the
# evaluation bundle, in the execution Pod (:func:`execution_overrides`).
HIDE_OVERRIDES = ('model.json', 'observations.json', 'inputs.json', 'solution_template.py', 'CORPUS.md',
                  *(f'demos/{d}/task.json' for d in ('B0_matched', 'D2_pitch', 'D3_sway', 'D5_twist', 'T1_combo',
                                                     'T2_replant')))
SUBMISSION = '/submission'
OUTPUT_ROOT = '/work/output'
PYTHON = '/opt/python/bin/python'
# Old learner limits -> execution Pod limits (d54_native_policy.identity: learner_cpu=1,
# learner_memory_bytes=2 GiB; RLIMITS RLIMIT_AS 2 GiB; budget.json inner_limits.learner).
EXEC_RESOURCES = dict(cpu='1', memory='2048Mi', workspace='4Gi', ephemeral_storage='4Gi', gpu=0,
                      memory_mounts={'/dev/shm': 64})
# Old judge environment (d54_judge_worker.validate_config, guest.environment).
JUDGE_ENV = (('PATH', '/opt/python/bin:/usr/bin:/bin'), ('HOME', '/work'), ('TMPDIR', '/tmp'),
             ('PYTHONHOME', '/opt/python'), ('PYTHONPATH', '/dependencies:/package/src:/opt/vendor'),
             ('LD_LIBRARY_PATH', '/opt/lib'), ('LANG', 'C.UTF-8'), ('PYTHONDONTWRITEBYTECODE', '1'),
             ('PYTHONNOUSERSITE', '1'), ('OPENBLAS_NUM_THREADS', '1'), ('OMP_NUM_THREADS', '1'),
             ('MKL_NUM_THREADS', '1'))
WARMUP_SECONDS = 300
NEGATIVE_SELFTEST_ENV = 'CAESRBENCH_D54_SELFTEST_OVERRIDE'   # negative check only
DROPPABLE_DRIFT_PREFIX = 'src/caesrbench/harbor/'
# Evaluation cases. Source 'v2' (default) = the private case set
# CASES_V2 (outside the frozen package and the repository; pinned by the sha256 of its MANIFEST.json, which lists
# the sha256 of every file); 'v1' = the frozen package's 12 cases (reproduces old results). Select with
# CAESRBENCH_D54_CASES=v1|v2. The judge, the library, the demos and the frozen package are unchanged: the judge reads
# the same /package paths (tasks/D5.4/{cases,references,corpus}.json) with the v2 files laid over them and only the
# case's own reference; the execution Pod gets the case's task.json/controls.npz under the neutral /public/demos/case/.
CASES_ENV = 'CAESRBENCH_D54_CASES'
CASES_V2 = WORKSPACE / '.cache/harbor/agentpod/c2-d54cases/cases-v2'
# Round 2 (walk phase varied as well); round 1 (91b352c2...) is kept
# privately as cases-v2-round1/ for the record only.
CASES_V2_MANIFEST_SHA = 'c0ad5068af40bdbdf23206183279d2aeede7515d9525ec5ce3193f4294d41d3f'
CASE_DIR_V2 = 'case'              # /public/demos/case/{task.json,controls.npz}
V2_OVERRIDES = OVERRIDES / 'cases-v2'
V2_TEXT_OVERRIDES = ('contract.json', 'CORPUS.md')      # the texts that enumerate case names / the old corpus
V2_PACKAGE_OVERLAY = {'tasks/D5.4/cases.json': 'cases.json', 'tasks/D5.4/references.json': 'references.json',
                      'tasks/D5.4/corpus.json': 'corpus.json'}
OLD_REF_PREFIX = 'assets/references/D5.4/'


def case_source(value: str | None = None) -> str:
    s = value if value is not None else os.environ.get(CASES_ENV, 'v2')
    if s not in ('v1', 'v2'):
        raise ValueError(f'{CASES_ENV} must be v1 or v2, not {s!r}')
    return s


def load_cases_v2(root: Path = CASES_V2, manifest_sha: str | None = None) -> dict:
    """The private case set, verified: MANIFEST.json sha256 (pinned), then every listed file regular, unlinked and
    sha256-equal, and no unlisted file. Returns the parsed case list, corpus and reference index."""
    root = Path(root)
    want = manifest_sha or CASES_V2_MANIFEST_SHA
    m = root / 'MANIFEST.json'
    if m.is_symlink() or not m.is_file():
        raise ValueError(f'D5.4 case set v2 missing: {m}')
    if want is None or sha256_file(m) != want:
        raise ValueError('D5.4 case set v2 MANIFEST.json differs from the pinned sha256')
    man = json.loads(m.read_bytes())
    files = man['files']
    seen = set()
    for p in root.rglob('*'):
        if p.is_symlink():
            raise ValueError(f'link in the case set: {p}')
        if p.is_file() and p != m:
            seen.add(p.relative_to(root).as_posix())
    if seen != set(files):
        raise ValueError(f'case set differs from its manifest: {sorted(seen ^ set(files))[:5]}')
    for rel, sha in files.items():
        if sha256_file(root / rel) != sha:
            raise ValueError(f'case set file {rel} differs from its manifest')
    corpus = json.loads((root / 'corpus.json').read_bytes())
    cases = list(man['cases'])
    refs = json.loads((root / 'references.json').read_bytes())
    if list(corpus['cases']) != cases or set(refs) != set(cases) or \
            list(json.loads((root / 'cases.json').read_bytes())['cases']) != cases:
        raise ValueError('case set lists disagree')
    for c in cases:
        if refs[c]['trajectory'] != f'assets/references/D5.4-v2/{c}/reference.npz' or \
                {f'cases/{c}/task.json', f'cases/{c}/controls.npz', f'references/{c}/reference.npz'} - set(files):
            raise ValueError(f'case set incomplete for {c}')
    return {'root': root, 'manifest': man, 'manifest_sha256': want, 'cases': cases, 'corpus': corpus,
            'references': refs}


def v2_rows(tmpl: dict, tcase: str, v2: dict) -> tuple[list, dict, dict]:
    """Rows of the v2 cases from one adapted v1 case's rows (``tmpl``: execution/judge/judge_candidate_failed):
    execution = the same bundle public minus the template case's demo plus this case's two files at
    ``demos/case/`` (host sources in ``public_sources``); judge = the same static inputs minus every old reference
    and the overlaid index files, plus the v2 index files at their /package paths and this case's reference."""
    root, files = v2['root'], v2['manifest']['files']
    base_public = {k: v for k, v in tmpl['execution']['public_files'].items() if not k.startswith(f'demos/{tcase}/')}
    rows, extra, rec = [], {}, {}
    for case in v2['cases']:
        pub, srcs = dict(base_public), {}
        for n in ('task.json', 'controls.npz'):
            rel = f'demos/{CASE_DIR_V2}/{n}'
            pub[rel], srcs[rel] = files[f'cases/{case}/{n}'], str(root / f'cases/{case}/{n}')
        x = dict(tmpl['execution'], case_id=case, argv=new_execution_argv(CASE_DIR_V2), public_files=pub,
                 public_sources=srcs)
        overlay = [(str(root / src), files[src], '/package/' + gp) for gp, src in V2_PACKAGE_OVERLAY.items()]
        overlay.append((str(root / f'references/{case}/reference.npz'), files[f'references/{case}/reference.npz'],
                        '/package/' + v2['references'][case]['trajectory']))
        judge = {}
        for name in ('judge', 'judge_candidate_failed'):
            src = tmpl[name]
            keep = [f for f in src['inputs'] if f['path'] not in V2_PACKAGE_OVERLAY
                    and not f['path'].startswith(OLD_REF_PREFIX)]
            inputs = keep + [{'path': p, 'sha256': s} for p, s, _ in overlay]
            guests = {f['path']: '/package/' + f['path'] for f in keep} | {p: g for p, _, g in overlay}
            i = src['argv'].index('--case')
            argv = [*src['argv'][:i + 1], case, *src['argv'][i + 2:]]
            judge[name] = dict(src, case_id=case, argv=argv, inputs=inputs,
                               data_plan=static_plan(inputs, upstream=(name == 'judge'), guests=guests))
        rows += [x, judge['judge']]
        extra[case] = judge['judge_candidate_failed']
        rec[case] = {'template_case': tcase, 'execution_case_dir': f'demos/{CASE_DIR_V2}',
                     'judge_overlay': sorted(g for _, _, g in overlay),
                     'judge_dropped_old_references': sum(f['path'].startswith(OLD_REF_PREFIX)
                                                         for f in tmpl['judge']['inputs'])}
    return rows, extra, rec


def learner_env() -> tuple:
    """The old learner environment (``d54_native_policy.ENVIRONMENT``) as ``(key, value)`` pairs."""
    from caesrbench.harbor.d54_native_policy import ENVIRONMENT
    return tuple(tuple(e.split('=', 1)) for e in ENVIRONMENT)


def env_prefix(pairs) -> str:
    return 'env -i ' + ' '.join(f'{k}={shlex.quote(v)}' for k, v in pairs)


def warmup_command() -> list:
    """Untimed warm-up (trusted): library self-test, then ``mujoco`` must not be importable."""
    env = env_prefix(learner_env())
    return ['bash', '-c',
            f'cd /work || exit 93; sha256sum {LIB_TARGET}/*; '
            '[ -d /public ] && (cd /public && find . -type f | LC_ALL=C sort | xargs -d "\\n" sha256sum '
            '| sed "s/^/WB_PUBLIC_SHA /"); '
            f'{env} {PYTHON} {LIB_TARGET}/d54support.py --selftest || {{ echo WB_SELFTEST=failed; exit 81; }}; '
            'echo WB_SELFTEST=passed; '
            f'{env} {PYTHON} -c "import importlib.util,sys; sys.exit(82 if importlib.util.find_spec(\'mujoco\') '
            f'else 0)" || {{ echo WB_MUJOCO=importable; exit 82; }}; echo WB_MUJOCO=absent']


def public_overrides(names, source: str | None = None) -> dict:
    """``{name: override file}``; with case source v2 the texts that enumerate case names come from
    :data:`V2_OVERRIDES`."""
    v2 = case_source(source) == 'v2'
    return {n: (V2_OVERRIDES / n if v2 and n in V2_TEXT_OVERRIDES else OVERRIDES / n) for n in names}


def execution_overrides(public_files, source: str | None = None) -> dict:
    """The execution Pod's ``/public`` overrides: the code overrides plus every development override whose
    file is in the evaluation bundle, so both phases serve the same public bytes for those files."""
    names = [*CODE_OVERRIDES, *(n for n in (*TEXT_OVERRIDES, *HIDE_OVERRIDES) if n in public_files)]
    return public_overrides(names, source)


# --------------------------------------------------------------------------- library hand-over
def library_manifest(lib_dir: Path = LIB_DIR) -> dict:
    """``{file name: sha256}`` from ``MANIFEST.json`` (``{"files": {...}}``, a list of
    ``{path|name, sha256}`` or a plain mapping). Reads only the manifest."""
    data = json.loads((Path(lib_dir) / 'MANIFEST.json').read_bytes())
    files = data.get('files', data) if isinstance(data, dict) else data
    if isinstance(files, list):
        files = {f.get('path') or f.get('name'): f['sha256'] for f in files}
    out = {k: (v['sha256'] if isinstance(v, dict) else v) for k, v in files.items()
           if isinstance(v, (str, dict))}
    out = {k: v for k, v in out.items() if isinstance(v, str) and len(v) == 64}
    if not set(LIB_REQUIRED) <= set(out) or any('/' in k for k in out):
        raise ValueError(f'library manifest must list {LIB_REQUIRED} as plain file names')
    return out


def ship_dir(lib_dir: Path = LIB_DIR) -> Path:
    """The directory delivered at :data:`LIB_TARGET`: ``lib_dir/lib`` in the r3 layout (MANIFEST.json not
    shipped), else ``lib_dir`` itself (r2 layout, MANIFEST.json shipped along)."""
    sub = Path(lib_dir) / LIB_SHIP_SUBDIR
    return sub if sub.is_dir() and not sub.is_symlink() else Path(lib_dir)


def _plain_files(d: Path) -> set:
    seen = set()
    for p in Path(d).iterdir():
        if p.is_symlink() or not p.is_file():
            raise ValueError(f'library directory holds a link or non-file: {p.name}')
        seen.add(p.name)
    return seen


def verify_library(lib_dir: Path = LIB_DIR) -> dict:
    """Exactly the manifest's files (plus MANIFEST.json, in the r2 layout), regular, unlinked, sha256 equal.
    r3 layout: ``lib_dir`` holds only MANIFEST.json and ``lib/``, and ``lib/`` exactly the manifest's files."""
    want = library_manifest(lib_dir)
    ship = ship_dir(lib_dir)
    if ship != Path(lib_dir):
        top = {p.name for p in Path(lib_dir).iterdir()}
        if top != {'MANIFEST.json', LIB_SHIP_SUBDIR} or (Path(lib_dir) / 'MANIFEST.json').is_symlink():
            raise ValueError(f'library directory must hold only MANIFEST.json and {LIB_SHIP_SUBDIR}/: {sorted(top)}')
        expect = set(want)
    else:
        expect = set(want) | {'MANIFEST.json'}
    seen = _plain_files(ship)
    if seen != expect:
        raise ValueError(f'library directory differs from its manifest: {sorted(seen ^ expect)}')
    for n, s in want.items():
        if sha256_file(ship / n) != s:
            raise ValueError(f'library file {n} differs from MANIFEST.json')
    return {'files': want, 'manifest_sha256': sha256_file(Path(lib_dir) / 'MANIFEST.json'),
            'bytes': sum((ship / n).stat().st_size for n in want), 'shipped_dir': str(ship),
            'manifest_shipped': ship == Path(lib_dir)}


def library_material(lib_dir: Path = LIB_DIR, selftest_override: Path | None = None) -> Material:
    try:
        manifest = library_manifest(lib_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        manifest = {'MANIFEST.json': '0' * 64}          # makes check() report the missing hand-over
        _ = exc
    overrides = {'selftest.json': Path(selftest_override)} if selftest_override else None
    return Material.dir(ship_dir(lib_dir), LIB_TARGET, name='d54lib', manifest=manifest, overrides=overrides)


# --------------------------------------------------------------------------- runtime
def runtime_files(root: Path, expected: str) -> dict:
    if sha256_file(Path(root) / 'runtime_manifest.json') != expected:
        raise ValueError(f'runtime manifest identity changed: {root}')
    return json.loads((Path(root) / 'runtime_manifest.json').read_bytes())['files']


def verify_tree(root: Path, want: dict) -> dict:
    """Regular files under ``root`` == ``want`` (``{rel: sha256}``), no links (d5_5.verify_tree)."""
    from caesrbench.agentpod.tasks.d5_5 import verify_tree as vt
    return vt(root, want)


def sub_manifest(files: dict, rel: str) -> dict:
    return {k[len(rel) + 1:]: v for k, v in files.items() if k.startswith(rel + '/')}


def mujoco_entries(files: dict) -> list:
    """Manifest paths that look like a stock MuJoCo installation (must be empty for the agent runtime)."""
    return sorted(k for k in files if 'mujoco' in k.lower())


def runtime_materials(rootfs: Path, files: dict) -> list:
    return [Material.dir(Path(rootfs) / rel, target, kind='tree', name=name, manifest=sub_manifest(files, rel))
            for name, target, rel in RUNTIME_MOUNTS]


# --------------------------------------------------------------------------- plan adaptation
def old_execution_argv(case: str) -> list:
    b = '/package/' + BUNDLE_REL
    return ['python', f'{b}/runner.py', '--case', f'{b}/demos/{case}/task.json', '--solution',
            '/submission/solution.py', '--socket', '/rpc/support.sock', '--output', '/output/prediction.npz']


def new_execution_argv(case: str) -> list:
    return [PYTHON, '/public/runner.py', '--case', f'/public/demos/{case}/task.json', '--solution',
            '/submission/solution.py', '--output', f'{OUTPUT_ROOT}/prediction.npz']


def old_judge_argv(case: str) -> list:
    return [PYTHON, '/package/src/caesrbench/harbor/tasks/d5_stage.py', 'judge', '--task', 'D5.4', '--case', case,
            '--package', '/package', '--capture', '/upstream', '--output', '/output/report.json']


def binding_drift(old: dict, new: dict) -> list:
    """Files whose bytes differ between the old run's binding and the package's binding. Allowed
    only for harbor controller sources outside ``harbor/tasks`` (not imported by the D5.4 scorer);
    everything else in the bindings must be equal."""
    files = lambda b: {f['path']: f['sha256'] for k in ('public_files', 'private_files', 'runtime_files')
                       for f in b[k]}
    a, b = files(old), files(new)
    if {k: v for k, v in old.items() if not k.endswith('_files')} != \
            {k: v for k, v in new.items() if not k.endswith('_files')} or set(a) != set(b):
        raise ValueError('package binding differs from the old run beyond file bytes')
    out = sorted(p for p in a if a[p] != b[p])
    for p in out:
        if not p.startswith(DROPPABLE_DRIFT_PREFIX) or p.startswith(DROPPABLE_DRIFT_PREFIX + 'tasks/'):
            raise ValueError(f'binding file {p} differs and is not a droppable controller file')
    return out


def check_runtime_inputs(inv: dict, learner: dict, support: dict) -> dict:
    rows = inv['runtime_inputs']
    if canonical_sha256(rows) != inv['runtime_inputs_sha256']:
        raise ValueError('runtime_inputs differ from runtime_inputs_sha256')
    tables = {'assets/runtimes/D5.4/': learner, 'assets/runtimes/D5.4-host/': support}
    counts = {k: 0 for k in tables}
    absent = []
    for r in rows:
        pre = next((p for p in tables if r['path'].startswith(p)), None)
        if pre is None:
            raise ValueError(f'runtime input outside the D5.4 runtimes: {r["path"]}')
        rel = r['path'][len(pre):]
        want = tables[pre].get(rel)
        if want is None:
            if rel != 'runtime_manifest.json':
                raise ValueError(f'runtime input {r["path"]} missing from its manifest')
            absent.append(r['path'])
        elif want != r['sha256']:
            raise ValueError(f'runtime input {r["path"]} differs from its manifest')
        counts[pre] += 1
    return {'runtime_inputs': len(rows), 'per_runtime': counts, 'absent_allowed': absent}


def static_plan(inputs: list, upstream: bool, guests: dict | None = None) -> dict:
    guests = guests or {}
    items = [{'source': 'static', 'path': f['path'], 'guest_path': guests.get(f['path'], '/package/' + f['path']),
              'name': f'static_{i}',
              'stage_id': None, 'allow_missing_on_candidate_failure': False} for i, f in enumerate(inputs)]
    if upstream:
        items.append({'source': 'stage', 'path': '', 'guest_path': '/upstream', 'name': 'upstream',
                      'stage_id': 'execution', 'allow_missing_on_candidate_failure': True})
    return {'inputs': items, 'configs': [], 'output_root': OUTPUT_ROOT}


def adapt_case(rows: dict, case: str, drop: list) -> tuple[dict, dict]:
    """``{'execution': row, 'judge': row}`` for this module's chain, plus a record of every change."""
    ex, ju = rows['execution'], rows['judge']
    if ex['argv'] != old_execution_argv(case) or ex['expected_outputs'] != ['prediction.npz']:
        raise ValueError(f'{case}: unexpected execution row')
    branch = ju['candidate_failure_invocation']
    if ju['argv'] != old_judge_argv(case) or branch['argv'] != old_judge_argv(case) + ['--candidate-failed']:
        raise ValueError(f'{case}: unexpected judge row')
    if ju['expected_outputs'] != ['report.json'] or branch['expected_outputs'] != ['report.json']:
        raise ValueError(f'{case}: unexpected judge outputs')
    keep, dropped = {}, {'private_model': 0, 'service_sources': 0, 'other_case_demos': 0, 'other': 0}
    for f in ex['inputs']:
        p = f['path']
        if p.startswith(BUNDLE_REL + '/demos/'):
            if p.split('/')[6] == case:
                keep[p[len(BUNDLE_REL) + 1:]] = f['sha256']
            else:
                dropped['other_case_demos'] += 1
        elif p.startswith(BUNDLE_REL + '/'):
            keep[p[len(BUNDLE_REL) + 1:]] = f['sha256']
        elif p.startswith('assets/scoring/D5.4-model/'):
            dropped['private_model'] += 1
        elif p.startswith('src/'):
            dropped['service_sources'] += 1
        else:
            dropped['other'] += 1
    if {f'demos/{case}/task.json', f'demos/{case}/controls.npz'} - set(keep) or 'runner.py' not in keep:
        raise ValueError(f'{case}: execution row lacks the case demo or the runner')
    xrow = {'case_id': case, 'stage_id': 'execution', 'argv': new_execution_argv(case),
            'expected_outputs': ['prediction.npz'], 'public_files': keep,
            'data_plan': {'inputs': [{'source': 'accepted', 'path': '', 'guest_path': SUBMISSION,
                                      'name': 'submission', 'stage_id': None,
                                      'allow_missing_on_candidate_failure': False}],
                          'configs': [], 'output_root': OUTPUT_ROOT}}
    judge = {}
    for name, src in (('normal', ju), ('candidate_failed', branch)):
        inputs = [f for f in src['inputs'] if f['path'] not in drop]
        argv = [OUTPUT_ROOT + '/report.json' if a == '/output/report.json' else a for a in src['argv']]
        judge[name] = {'case_id': case, 'stage_id': 'judge', 'argv': argv, 'inputs': inputs,
                       'expected_outputs': ['report.json'],
                       'data_plan': static_plan(inputs, upstream=(name == 'normal'))}
    record = {'execution_argv': {'from': ex['argv'], 'to': xrow['argv']},
              'execution_inputs': {'kept_public_files': len(keep), 'dropped': dropped},
              'judge_argv_rewrite': {'/output/report.json': OUTPUT_ROOT + '/report.json'},
              'judge_dropped_files': [p for p in drop if p in {f['path'] for f in ju['inputs']}],
              'judge_static_files': len(judge['normal']['inputs'])}
    return {'execution': xrow, 'judge': judge['normal'], 'judge_candidate_failed': judge['candidate_failed']}, record


# --------------------------------------------------------------------------- evaluation
@dataclass(frozen=True)
class D54Evaluation(D5InvocationsEvaluation):
    """``sources`` (absolute or relative to ``base``): ``package``, ``rootfs``, ``deps``,
    ``invocations``, ``old_binding``, ``old_cases``, ``old_accepted``, ``library``."""
    extra_submission_paths: tuple = ('/work/submission',)
    cases: str = 'v2'                       # 'v1' frozen package cases, 'v2' private case set
    cases_dir: str = str(CASES_V2)
    cases_manifest_sha256: str | None = None

    def library_dir(self) -> Path:
        return self.path('library')

    def selftest_override(self) -> Path | None:
        p = os.environ.get(NEGATIVE_SELFTEST_ENV)
        return Path(p).resolve() if p else None

    # ------------------------------------------------------------------ plan
    def load(self) -> dict:
        from caesrbench.harbor.d5_time_policy import profiles
        from caesrbench.harbor.schema import digest
        inv = json.loads(self.path('invocations').read_bytes())
        if inv.get('schema') != SCHEMA or inv.get('input_order') != 'lexicographic_path':
            raise ValueError('unexpected invocations schema')
        old_binding = json.loads(self.path('old_binding').read_bytes())
        binding = json.loads((self.path('package').parent / 'binding.json').read_bytes())
        current = profiles()['D5.4']
        if inv['binding_sha256'] != digest(old_binding) or inv['profile_sha256'] != current.sha256:
            raise ValueError('invocations belong to another binding/profile')
        drop = binding_drift(old_binding, binding)
        learner = runtime_files(self.path('rootfs'), LEARNER_MANIFEST)
        support = runtime_files(self.path('deps'), SUPPORT_MANIFEST)
        record = {'from_schema': SCHEMA, 'runtime': check_runtime_inputs(inv, learner, support),
                  'binding': {'old_binding_sha256': inv['binding_sha256'], 'package_binding_sha256': digest(binding),
                              'dropped_drifted_files': drop},
                  'profile_sha256': current.sha256}
        by_case: dict = {}
        for row in inv['rows']:
            if row.get('runtime_inputs_sha256') != inv['runtime_inputs_sha256']:
                raise ValueError('a row binds other runtime inputs')
            by_case.setdefault(row['case_id'], {})[row['stage_id']] = row
        rows, extra, rec = [], {}, {}
        for case, r in by_case.items():
            if set(r) != {'execution', 'judge'}:
                raise ValueError(f'{case}: execution and judge rows required')
            adapted, rec[case] = adapt_case(r, case, drop)
            rows += [adapted['execution'], adapted['judge']]
            extra[case] = adapted['judge_candidate_failed']
        record['cases'] = rec
        record['case_source'] = {'source': self.cases}
        if self.cases == 'v2':
            v2 = load_cases_v2(Path(self.cases_dir), self.cases_manifest_sha256)
            tcase = sorted(by_case)[0]
            tmpl = {'execution': next(r for r in rows if r['case_id'] == tcase and r['stage_id'] == 'execution'),
                    'judge': next(r for r in rows if r['case_id'] == tcase and r['stage_id'] == 'judge'),
                    'judge_candidate_failed': extra[tcase]}
            rows, extra, rec = v2_rows(tmpl, tcase, v2)
            record['cases'] = rec
            binding = dict(binding, case_ids=list(v2['cases']))
            record['case_source'].update(dir=str(v2['root']), manifest_sha256=v2['manifest_sha256'],
                                         corpus_version=v2['corpus'].get('corpus_version'), template_case=tcase,
                                         binding_case_ids='replaced in memory by the v2 case list')
        out = {'schema': ec.INVOCATIONS_SCHEMA, 'adapted_from': SCHEMA, 'rows': rows,
               **{k: inv[k] for k in ('accepted_receipt_sha256', 'backend_id', 'binding_sha256', 'profile_sha256')}}
        return {'static_input': {'binding': binding, 'profile': current.data}, 'invocations': out,
                'binding_sha256': inv['binding_sha256'], 'v2': record, 'judge_candidate_failed': extra}

    def launchers(self, profile: dict, host: Path) -> dict:
        return {'mounts': {s: [] for s in ('execution', 'judge')}, 'record': {}}

    def runtime_materials(self, stage: str) -> list:
        files = runtime_files(self.path('rootfs'), LEARNER_MANIFEST)
        mats = runtime_materials(self.path('rootfs'), files)
        if stage == 'judge':
            deps = runtime_files(self.path('deps'), SUPPORT_MANIFEST)
            mats.append(Material.dir(self.path('deps'), DEPS_TARGET, kind='tree', name='deps', manifest=deps))
        return mats

    # ------------------------------------------------------------------ execution stage
    def execution_stage(self, case: str, row: dict, ctx: dict) -> tuple[Stage, dict]:
        """The execution Pod of one case (no Pod is started here)."""
        if accepted_paths(row) != (SUBMISSION,):
            raise ValueError('execution row must take the submission at /submission only')
        sdir = Path(ctx['run_dir']) / 'cases' / case / 'execution'
        pub = sdir / 'public'
        bundle = self.path('package') / BUNDLE_REL
        sources = row.get('public_sources') or {}
        for rel, sha in sorted(row['public_files'].items()):
            src = Path(sources[rel]) if rel in sources else bundle / rel
            if src.is_symlink() or not src.is_file() or sha256_file(src) != sha:
                raise ValueError(f'evaluation bundle file {rel} differs from the plan')
            (pub / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, pub / rel)
        mats = [*self.runtime_materials('execution'),
                Material.dir(pub, '/public', name='public', manifest=dict(row['public_files']),
                             overrides=execution_overrides(row['public_files'], self.cases)),
                library_material(self.library_dir(), self.selftest_override()),
                Material.dir(ctx['submission'], SUBMISSION, name='submission', aliases=self.extra_submission_paths)]
        cmd = (f'mkdir -p {OUTPUT_ROOT} || exit 92; cd /work || exit 93; exec {env_prefix(learner_env())} '
               + ' '.join(shlex.quote(a) for a in row['argv']))
        seconds = float(ec.stage_resources(ctx['profile'], 'execution')['seconds'])
        st = Stage('execution', argv=['bash', '-c', cmd], materials=mats, resources=Resources(**EXEC_RESOURCES),
                   seconds=seconds, outputs=['output/prediction.npz'], output_root='/work', allow_failure=True,
                   output_suffixes=('.npz',), output_max_bytes=64 << 20, warmup_argv=warmup_command(),
                   warmup_timeout_sec=WARMUP_SECONDS)
        rec = {'command': cmd, 'warmup': st.warmup_argv, 'seconds': seconds, 'resources': EXEC_RESOURCES,
               'materials': {m.target: m.name for m in mats},
               'selftest_override': (str(self.selftest_override()) if self.selftest_override() else None)}
        return st, rec

    # ------------------------------------------------------------------ one case
    async def case(self, case: str, rows: dict, ctx: dict) -> dict:
        cdir = ctx['run_dir'] / 'cases' / case
        cdir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        rec: dict = {'case': case, 'ok': False}
        try:
            st, rec['execution_plan'] = self.execution_stage(case, rows['execution'], ctx)
            sdir = cdir / 'execution'
            with holding(ctx, 1, st.resources.gpu):
                xo = await run_stages([st], sdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(xo.get('cleanup_all_gone'))
            erec = execution_record(case, xo, ['prediction.npz'], 'output')
            erec['warmup'] = ((xo.get('stages') or {}).get('execution') or {}).get('warmup')
            erec['warmup_reason'] = ((xo.get('stages') or {}).get('execution') or {}).get('reason')
            rec['execution'] = erec
            _write(sdir / 'execution-record.json', erec)
            if erec['status'] not in ('completed', 'candidate_failed'):
                rec['status'] = 'infrastructure_error'
                raise RuntimeError(f'execution infrastructure failure: {erec.get("overview_error")}')
            # ---- judge
            row = rows['judge'] if erec['status'] == 'completed' else ctx['judge_candidate_failed'][case]
            rec['judge_branch'] = 'normal' if row is rows['judge'] else 'candidate_failure_invocation'
            receipts = stage_receipts(erec)
            configs = {c['guest_path']: resolve_template(c['template'], receipts) for c in row['data_plan']['configs']}
            jdir = cdir / 'judge'
            nested = {}
            if rec['judge_branch'] == 'normal':
                nested['/upstream'] = Path(xo['outputs']['execution']) / 'output'
            else:
                (jdir / 'empty-upstream').mkdir(parents=True)
                nested['/upstream'] = jdir / 'empty-upstream'
            jres, jinfo = self.resources(ctx['profile'], 'judge')
            mats, rec['judge_materials'] = self.stage_materials(row, jdir, ctx['store'], configs=configs, nested=nested)
            cmd = f'cd /work || exit 93; exec {env_prefix(JUDGE_ENV)} ' + ' '.join(shlex.quote(a) for a in row['argv'])
            jst = Stage('judge', argv=['bash', '-c', cmd], materials=[*self.runtime_materials('judge'), *mats],
                        resources=jres, seconds=float(jinfo['seconds']), outputs=['report.json'],
                        output_root=OUTPUT_ROOT, output_max_bytes=self.report_max_bytes * 4,
                        output_suffixes=('.json',))
            rec['judge_command'] = cmd
            with holding(ctx, 1, jst.resources.gpu):
                jo = await run_stages([jst], jdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(jo.get('cleanup_all_gone'))
            jrec = jo['stages'].get('judge') or {}
            rec['judge'] = {k: jrec.get(k) for k in ('ok', 'pod', 'uid', 'cleanup', 'reason', 'outputs')}
            rec['judge']['run'] = {k: (jrec.get('run') or {}).get(k) for k in ('exit_code', 'seconds', 'timed_out')}
            if not jo.get('ok'):
                raise RuntimeError(f'judge failed: {jo.get("error")}')
            report_path = Path(jo['outputs']['judge']) / self.report_name
            report = load_report(report_path, self.report_max_bytes)
            decoded = self.decode(self.task_id, report, case, erec)
            ctx.setdefault('reports', {})[case] = (report, decoded)
            shutil.copyfile(report_path, cdir / self.report_name)
            rec.update(report_sha256=sha256_file(report_path), valid=decoded['valid'], status=decoded['status'],
                       score_percent=decoded['score_percent'], decoded=decoded)
            rec['comparison'] = self.compare(case, cdir / self.report_name, erec)
            rec['ok'] = bool(xo.get('cleanup_all_gone')) and bool(jo.get('cleanup_all_gone'))
        except BaseException as exc:  # noqa: BLE001 - recorded, next case continues
            rec['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            rec['traceback'] = traceback.format_exc()[-4000:]
        rec['wall_seconds'] = round(time.monotonic() - t0, 3)
        rec['host_bytes'] = tree_bytes(cdir)
        _write(cdir / 'case.json', rec)
        return rec

    # ------------------------------------------------------------------ the TaskSpec contract
    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None,
                       parallel_cases: int | None = None) -> dict:
        from caesrbench.agentpod.backend import get_backend
        parallel = resolve_parallel(parallel_cases)      # refused before anything is created
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        overview: dict = {'task': self.task_id, 'order_id': order_id, 'start_utc': _utc(), 'ok': False,
                          'cleanup_all_gone': True, 'score': None, 'submission': str(submission_dir)}
        ctx: dict = {'run_dir': run_dir, 'order_id': order_id, 'kube': kube or get_backend(), 'cleanups': [],
                     'store': run_dir / 'host/store', 'gauge': PodGauge()}
        overview['parallel'] = {'parallel_cases': parallel}
        try:
            loaded = self.load()
            cases = self.cases_for(loaded, cases)
            overview['cases'] = cases
            rows = ec.plan_rows(loaded['invocations'], cases)
            ctx['judge_candidate_failed'] = loaded['judge_candidate_failed']
            try:
                overview['prevalidation'] = self.prevalidate(Path(submission_dir), run_dir / 'inputs/submission')
            except (ValueError, OSError, RecursionError, UnicodeError, SyntaxError) as exc:
                overview['prevalidation'] = {'ok': False, 'reason': f'{type(exc).__name__}: {exc}'[:2000]}
                overview['error'] = 'submission rejected: ' + overview['prevalidation']['reason']
                return self._finish(overview, run_dir, t0)
            overview['prevalidation']['ok'] = True
            ctx['submission'] = run_dir / 'inputs/submission'
            ctx['profile'] = loaded['static_input']['profile']
            learner = runtime_files(self.path('rootfs'), LEARNER_MANIFEST)
            if mujoco_entries(learner):
                raise ValueError('the agent runtime holds mujoco files')
            overview['runtime'] = {rel: verify_tree(self.path('rootfs') / rel, sub_manifest(learner, rel))
                                   for _, _, rel in RUNTIME_MOUNTS}
            deps = runtime_files(self.path('deps'), SUPPORT_MANIFEST)
            overview['runtime']['support_dependencies'] = verify_tree(
                self.path('deps'), {**deps, 'runtime_manifest.json': SUPPORT_MANIFEST})
            overview['library'] = verify_library(self.library_dir())
            neg = self.selftest_override()
            if neg is not None:
                overview['negative_selftest'] = {'override': str(neg), 'sha256': sha256_file(neg)}
            _write(run_dir / 'inputs.json', {
                'task': self.task_id, 'sources': {k: str(self.path(k)) for k in self.sources},
                'invocations_sha256': sha256_file(self.path('invocations')),
                'binding_sha256': loaded['binding_sha256'], 'runtime': overview['runtime'],
                'library': overview['library'], 'negative_selftest': overview.get('negative_selftest'),
                'prevalidation': overview['prevalidation'],
                'plan_adaptation': {k: v for k, v in loaded['v2'].items() if k != 'cases'}
                | {'cases': {c: loaded['v2']['cases'][c] for c in cases}},
                'stage_gpu': self.stage_gpu, 'notes': self.notes})
            results, overview['parallel'] = await self.run_cases(cases, rows, ctx, parallel)
            overview['results'] = results
            overview['cases_brief'] = {c: {k: r.get(k) for k in ('ok', 'status', 'valid', 'score_percent',
                                                                 'report_sha256', 'error', 'wall_seconds', 'host_bytes')}
                                       for c, r in results.items()}
            scores = [r.get('score_percent') for r in results.values()]
            overview['ok'] = bool(results) and all(r['ok'] for r in results.values())
            full = cases == ec.corpus_order(loaded['static_input']['binding'], loaded['invocations'])
            if full and self.aggregate is not None and overview['ok']:
                agg = self.aggregate(self.task_id, ctx['reports'])
                overview['aggregate'] = agg
                overview['score'] = agg['score']
            else:
                overview['aggregate'] = 'partial' if not full else 'mean'
                overview['score'] = (sum(scores) / len(scores)) if scores and None not in scores else None
        except BaseException as exc:  # noqa: BLE001
            overview['ok'] = False      # an error after the cases (e.g. while combining them) must not leave ok true
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        return self._finish(overview, run_dir, t0, ctx['cleanups'])

    def _finish(self, overview: dict, run_dir: Path, t0: float, cleanups=()) -> dict:
        from caesrbench.agentpod.tasks.c2_stages import InvocationsEvaluation
        return InvocationsEvaluation._finish(self, overview, run_dir, t0, cleanups)


def d54_evaluation(pub: Path = PUB, lib_dir: Path = LIB_DIR, cases: str | None = None,
                   cases_dir: Path = CASES_V2) -> D54Evaluation:
    cases = case_source(cases)
    if cases == 'v2':
        corpus = load_cases_v2(cases_dir)['corpus']
    else:
        corpus = json.loads((pub / 'package/tasks/D5.4/corpus.json').read_bytes())
    return D54Evaluation(
        cases=cases, cases_dir=str(cases_dir),
        task_id='D5.4', base=pub,
        sources={'package': 'package', 'rootfs': 'runtime/learner/rootfs', 'deps': 'runtime/support/dependencies',
                 'runtime': 'runtime/learner/rootfs',
                 'invocations': str(OLD_ART / 'invocations.json'), 'old_binding': str(OLD_BINDING),
                 'old_cases': str(OLD_ART), 'old_accepted': str(OLD_RUN / 'accepted'), 'library': str(lib_dir)},
        runtime_manifest_sha256=LEARNER_MANIFEST,
        runtime_mounts={'execution': RUNTIME_MOUNTS, 'judge': RUNTIME_MOUNTS},
        submission_paths={'execution': (SUBMISSION,)},
        entrypoints=ENTRYPOINTS,
        decode=decode_d5(corpus),
        aggregate=aggregate_d5(corpus),
        report_name='report.json',
        stage_gpu={'judge': 0, 'execution': 0},
        output_suffixes=('.npz',),
        static_max_bytes=128 << 20,
        notes={'component': 'in-process library libd54support.so + d54support.py at /opt/caesrbench/d54 '
                            '(referenced in place); no service, socket or quota',
               'execution_pod': 'old learner limits as Pod limits: 1 CPU, 2 GiB (d54_native_policy identity/RLIMITS); '
                                'no process limit; old rlimits/seccomp/scratch sampling dropped',
               'warmup': 'library self-test + mujoco-not-importable check, untimed; failure = infrastructure',
               'execution_inputs': 'evaluation bundle public with only this case demo; private model and service '
                                   'sources not delivered',
               'judge_gpu': 'profile judge algorithm_device CPU; old judge Pod held an unused H100',
               'judge_vendor': 'old /opt/vendor controller tree not delivered (scorer modules identical in /package/src)',
               'support_audit': 'old rpc.json audit (call counts, 500000 quota) dropped; status from the '
                                'host-built execution record',
               'binding_drift': 'src/caesrbench/harbor/d54_judge_transport.py changed after the old run; dropped from '
                                'the judge inputs (not imported by the scorer)'},
    )


# --------------------------------------------------------------------------- development
def dev_launcher() -> bytes:
    """``python3``/``python``: the learner runtime with the old development shell's environment
    (``d54_shell_guest.py:79-81``: PYTHONHOME, LD_LIBRARY_PATH=/opt/lib, 8 BLAS threads), PYTHONPATH
    /public and /work/submission, then the caller's."""
    return ('#!/bin/sh\nexport PYTHONHOME=/opt/python LD_LIBRARY_PATH=/opt/lib PYTHONNOUSERSITE=1\n'
            'export PYTHONPATH=/public:/work/submission${PYTHONPATH:+:$PYTHONPATH}\n'
            'export OPENBLAS_NUM_THREADS=${OPENBLAS_NUM_THREADS:-8} OMP_NUM_THREADS=${OMP_NUM_THREADS:-8}\n'
            f'exec {PYTHON} "$@"\n').encode()


def d54(pub: Path = PUB, lib_dir: Path = LIB_DIR, cases: str | None = None, cases_dir: Path = CASES_V2) -> TaskSpec:
    from caesrbench.harbor.d5_time_policy import profiles
    ev = d54_evaluation(pub, lib_dir, cases, cases_dir)
    package, rootfs = ev.path('package'), ev.path('rootfs')
    public = pub / 'public/public'
    dev = next(s for s in profiles()['D5.4'].data['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    files = runtime_files(rootfs, LEARNER_MANIFEST)
    public_files = json.loads((pub / 'public/public_binding.json').read_bytes())['public_files']
    materials = runtime_materials(rootfs, files)
    materials.append(Material.dir(public, '/public', kind='tree', name='public', manifest=public_files,
                                  overrides=public_overrides((*TEXT_OVERRIDES, *CODE_OVERRIDES,
                                                              *DEV_ONLY_OVERRIDES, *HIDE_OVERRIDES), ev.cases)))
    materials.append(library_material(lib_dir))

    def prepare_materials(host_dir: Path) -> list:
        budget = json.loads((OVERRIDES / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError('D5.4 budget.json development stage differs from the profile')
        if mujoco_entries(files):
            raise ValueError('the agent runtime holds mujoco files')
        verify_library(lib_dir)
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        for n in ('python3', 'python'):
            (bindir / n).write_bytes(dev_launcher())
            (bindir / n).chmod(0o755)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        try:
            _, result = ec.package_check(Path(path), package, ENTRYPOINTS)
        except (ValueError, OSError, RecursionError, UnicodeError, SyntaxError) as exc:
            return False, str(exc)
        return True, f'D5.4 package accepted ({result.get("kind") if isinstance(result, dict) else "checked"})'

    env = {'PATH': f'/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8'}
    return TaskSpec(
        task_id='D5.4',
        materials=materials,
        prepare_materials=prepare_materials,
        env=env,
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 '
                      'from /opt/python with NumPy 1.26.4 and SciPy 1.13.1 (PYTHONPATH /public and /work/submission, '
                      'then yours; 8 BLAS threads unless you set otherwise). The D5.4 component is a library in '
                      '/opt/caesrbench/d54 that `sdk.SupportClient()` loads into your process; `run_demo DEMO_ID '
                      '[SOLUTION]` runs a solution on a public demo. `gcc`, `make` and `ffmpeg` are on PATH. There '
                      'is no GPU.'),
        warmup_argv=warmup_command(),
        warmup_timeout_sec=WARMUP_SECONDS,
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi', gpu=0,
                                memory_mounts={'/dev/shm': ec.GUEST_SHM_MIB}),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        # The old C2 submission check refused links and special files: never silently drop them.
        reject_skipped=True,
        # solution.py (loaded by the runner) and the top level must compile; deeper files warn.
        submission_python={'interpreter': PYTHON, 'files': ['solution.py', '*.py'], 'warn_files': ['**/*.py']},
        evaluation=ev,
        notes=('Development: learner runtime (/opt/python, /opt/lib), /public with text and code '
               'overrides (sdk.py loads the in-process library, runner.py without the socket, public run_demo), '
               'library at /opt/caesrbench/d54, python launchers; no GPU (profile has one, but the runtime is '
               'NumPy/SciPy only); untimed warm-up = library self-test + no-mujoco check. Evaluation: execution Pod '
               '(1 CPU, 2 GiB, library in-process) + CPU judge Pod with stock MuJoCo; --submission is the plain '
               'submission directory (e.g. the old accepted .../accepted/artifact).'),
    )


TASKS = {'D5.4': d54}
