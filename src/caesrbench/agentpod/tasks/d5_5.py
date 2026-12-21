"""D5.5: development with a general terminal, and the compile + execution + judge
evaluation chain.

Sources (read-only, referenced in place, never copied whole): the prepared installation
``REC/prepared-finalization-9fa70ab7/D5/D5.5-r1`` (package, public, shared-cpu runtime with manifest
``84c051e9...``, ``static-config.json`` with binding and the round2 profile) and the old first-case
run ``harbor-d55-firstcase-judgefix-v1`` (``invocations.json`` of schema
``harbor-d55-native-invocations-v1``, its ``ordinary_left`` receipts and report, the accepted
candidate).

Development: public (text overrides of ``tasks/overrides/D5.5`` incl. a public ``run_demo``
script) + runtime ``/opt/python``, ``/opt/lib``, ``/opt/share``; the old D4.3/D5.5 guest
launchers ``python``/``python3``/``d43-exec`` (``d4_3_cloth/cluster_backend.py:747-757``) in
:data:`RUNTIME_BIN`; g++ 11.4 of the Pod image; one H100.

Evaluation per case (:class:`D55Evaluation`, plan template = the old invocations):

1. one execution Pod (1 H100) with two :class:`Step`\\ s drawing on one shared 1200 s scope
   (``d5_time_policy``): ``compile`` (unchanged ``d5_stage.py compile`` argv; the case's private
   ``controls.json`` is not in the Pod; the plugin's sha256 is printed after it) and
   ``execution`` (``controls.json`` arrives as a late file just before it; unchanged argv except
   the recorded alias table :data:`ALIASES`; plugin sha256 printed again after the candidate
   process). A changed plugin hash makes the case ``infrastructure_suspect`` (not scored). The
   public tree is at ``/package/tasks/D5.5/public`` and at ``/public`` with the development bytes
   (:func:`public_overrides`);
2. a CPU judge Pod (profile ``algorithm_device: CPU``; the scorer is numpy/scipy only) with ONLY
   this case's reference files (the old row carried all 18 reference directories, 10.3 GB),
   the copied-out ``states/`` at ``/upstream`` and the resolved ``/stage/outcome.json``;
3. host decoding with the D5 decoder (``c2_d5.decode_d5``) and comparison with the old report and
   the old execution/compile receipts.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import Stage, Step, load_report, run_stages, sha256_file, _utc, _write
from caesrbench.agentpod.tasks.c2_d5 import (GPU_CHECK, D5InvocationsEvaluation, alias_path, canonical_sha256,
                                             decode_d5)
from caesrbench.agentpod.tasks.c2_stages import (PodGauge, accepted_paths, holding, resolve_parallel, resolve_template,
                                                 tree_bytes)
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

REC = site_config.PUBLICATION_RECOVERY / 'prepared-finalization-9fa70ab7/D5/D5.5-r1'
# Local, sha256-verified copy of the 13 files the evaluation reads from the old judge-fix run
# (list and hashes in ``c2-d55/sources/MANIFEST.json``). The original
# stays in the shared archive store (harbor-d55-firstcase-judgefix-v1) and is no longer read.
JF = site_config.WORKSPACE / '.cache/harbor/agentpod/c2-d55/sources/harbor-d55-firstcase-judgefix-v1'
OLD_ART = JF / 'actual-run/trials/artifact/verifier/artifact'
PACKAGE_REL = 'installation/package'
RUNTIME_REL = 'assets/runtimes/shared-cpu'
PUBLIC_REL = 'tasks/D5.5/public'
REFS_REL = 'assets/references/D5.5'
SCHEMA = 'harbor-d55-native-invocations-v1'
RUNTIME_MANIFEST_SHA256 = 'e80cc804e949fde21a15fc1bcbc68579ca6fdc5b461ce51072af23f9b8c82ece'
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
RUNTIME_MOUNTS = (('python', '/opt/python', 'opt/python'), ('lib', '/opt/lib', 'opt/lib'),
                  ('share', '/opt/share', 'opt/share'))
ENTRYPOINTS = {'contract': f'{PUBLIC_REL}/contract.json', 'package_check': f'{PUBLIC_REL}/c2_submission.py'}
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / 'D5.5'
OVERRIDE_FILES = ('TASK.md', 'PROMPT.md', 'SDK.md', 'TASK_DETAILS.md', 'REFERENCE_CONFIG.md', 'budget.json',
                  'contract.json', 'run_demo', 'LAWS.md', 'GPU_PLUGIN_INTERFACE.md', 'SOURCES.md',
                  'inputs/scene.json', 'inputs/physical_manifest.json', 'sdk/interface.h', 'sdk/component_run.py',
                  'METRIC.md', 'metric.json', 'CORPUS.md', 'EVALUATION.md')
# the files that state the metric scale (per-group scales, tasks/c2_scales.py). The execution
# Pod's /package public tree gets the same bytes as the development /public; the judge Pod keeps the frozen package.
# (The execution Pod gets every development override, see public_overrides().)
METRIC_TEXT_FILES = ('METRIC.md', 'metric.json', 'contract.json', 'PROMPT.md', 'TASK.md', 'CORPUS.md', 'EVALUATION.md')
# Hidden interaction coefficients: per-body friction/restitution and
# contactStiffnessRigidBody are "<withheld>" in the scene files; the public driver sdk/component_run.py
# maps them to per-body numbers so that D55ContactQuery carries the sentinel WB_WITHHELD (-1.0e30;
# restitution -WB_WITHHELD), defined in sdk/interface.h. The execution Pod (compile and run step)
# gets the same four files as the development /public; the judge Pod keeps the frozen package bytes.
PARAM_OVERRIDES = {f'{PUBLIC_REL}/{n}': OVERRIDES / n for n in ('inputs/scene.json', 'inputs/physical_manifest.json',
                                                                 'sdk/interface.h', 'sdk/component_run.py')}
METRIC_TEXT_OVERRIDES = {f'{PUBLIC_REL}/{n}': OVERRIDES / n for n in METRIC_TEXT_FILES}
# The evaluation execution Pod shows the public tree at the
# development path /public as well. The public tree is its own material at PUBLIC_TARGET with the alias /public (one
# tree, two names, as D5.2) and carries ALL development overrides (public_overrides(), the same map as development's
# /public, run_demo included), so /public at execution has the development bytes. The 7 texts that execution used to
# show frozen (GPU_PLUGIN_INTERFACE.md, LAWS.md, REFERENCE_CONFIG.md, SDK.md, SOURCES.md, TASK_DETAILS.md,
# budget.json) and run_demo are read by no trusted code in the execution Pod (d5_stage.py compile reads sdk/ and
# include/, component_run.py reads inputs/); the judge Pod keeps the frozen package unchanged.
PUBLIC_TARGET = '/package/' + PUBLIC_REL
PUBLIC_ALIAS = '/public'
PUBLIC_AT_EXECUTION = 'c2-pubpath-v1'


def public_overrides() -> dict:
    """``{path under /public: host file}``: the development override map, also used in the execution Pod."""
    return {n: OVERRIDES / n for n in OVERRIDE_FILES}


if not {k[len(PUBLIC_REL) + 1:] for k in (*PARAM_OVERRIDES, *METRIC_TEXT_OVERRIDES)} <= set(OVERRIDE_FILES):
    raise ImportError('D5.5 execution overrides must be a subset of the development overrides')
PARAM_PROBE = '; ' + ''.join(f'echo "WB_PARAM_{n.split("/")[-1].replace(".", "_").upper()}_SHA256=$(sha256sum /package/{n} | cut -c1-64)"; '
                      for n in PARAM_OVERRIDES)
SUBMISSION = '/submission'                 # old guest alias /submission -> /stage/submission
# Container-path rewrites, per stage (argv and output root only; every rewrite is recorded):
#  /output -> /work/output: uid 1000 cannot create /output (old guest alias, d55_native_guest.py:31);
#  /upstream -> /work/output (execution): compile and execution share one Pod, the compiler output
#    stays where compile wrote it (old: copied read-only to /stage/upstream, d55_native_transport.py:20-30);
#  /package/assets/references -> /work/references (execution): the case's controls.json is a late
#    file, which must lie below /work/ (evaluate_common.LATE_FILE_ROOTS).
ALIASES = {'compile': {'/output': '/work/output'},
           'execution': {'/output': '/work/output', '/upstream': '/work/output',
                         '/package/assets/references': '/work/references'},
           'judge': {'/output': '/work/output'}}
OUTPUT_ROOT = '/work/output'
PLUGIN = f'{OUTPUT_ROOT}/contact.so'
HASH_MARK = 'WB_PLUGIN_SHA256'
COMPILE_INFRA_EXIT = (125, 127)            # d5_stage.compile_d55: staging failure / no g++
WARMUP_SECONDS = 300
_SHA = re.compile(r'[0-9a-f]{64}')


# --------------------------------------------------------------------------- development launchers
def dev_launchers(runtime: Path) -> dict:
    """``{name: bytes}``: the old D4.3/D5.5 development guest's ``/usr/bin/python``, ``python3``
    and ``d43-exec`` (``cluster_backend.py:747-757``, same text generated from the same runtime),
    with one change: the caller's PYTHONPATH is appended after the guest's (SDK.md runs
    ``PYTHONPATH=/public/deps:/public/sdk python ...``; the old wrapper dropped it)."""
    site = Path(runtime) / 'opt/python/lib/python3.12/site-packages'
    libs = ['/' + str(p.relative_to(runtime)) for p in sorted((site / 'nvidia').glob('*/lib'))]
    libs += ['/opt/lib', '/usr/lib/x86_64-linux-gnu', '/lib/x86_64-linux-gnu']
    script = ('#!/bin/sh\nexport PYTHONHOME=/opt/python\n'
              'export PYTHONPATH=/public/sdk:/work:/work/submission:/submission${PYTHONPATH:+:$PYTHONPATH}\n'
              'export LD_LIBRARY_PATH=' + ':'.join(libs) + '\nexport PATH=/usr/bin:/bin:/opt/python/bin\n'
              'export OPENBLAS_NUM_THREADS=8 OMP_NUM_THREADS=8 MKL_NUM_THREADS=8 NUMBA_NUM_THREADS=8\n'
              'export TORCHINDUCTOR_COMPILE_THREADS=8\nexport TRITON_LIBCUDA_PATH=/usr/lib/x86_64-linux-gnu\n'
              'export NUMBA_CACHE_DIR=/work/.cache/numba TORCHINDUCTOR_CACHE_DIR=/work/.cache/inductor '
              'TRITON_CACHE_DIR=/work/.cache/triton\nexec /opt/python/bin/python "$@"\n')
    return {'python': script.encode(), 'python3': script.encode(),
            'd43-exec': script.replace('exec /opt/python/bin/python "$@"', 'exec "$@"').encode()}


# --------------------------------------------------------------------------- plan adaptation
def guest_command(argv, *, file_kib: int) -> str:
    """``evaluate_c2.command_line`` without ``ordinary-exec``: the old D5.5 native worker ran the
    argv directly with the guest environment (``session_worker`` env = ``GUEST_ENV``)."""
    env = ' '.join(f'{k}={shlex.quote(v)}' for k, v in ec.GUEST_ENV)
    return ('[ -n "${BASH_VERSION:-}" ] || exit 90; '
            f'ulimit -n {ec.GUEST_OPEN_FILES} && ulimit -c 0 && ulimit -f {file_kib} || exit 91; '
            'cd /work || exit 93; '
            f'exec env -i {env} CAESRBENCH_GUEST_PROCESSES={ec.GUEST_PROCESSES} '
            + ' '.join(shlex.quote(a) for a in argv))


def hashed_step(command: str, mark: str) -> str:
    """Run ``command`` (in a subshell), then print the plugin's sha256 as the last line."""
    return (f'( {command} ); rc=$?; h=$(sha256sum {PLUGIN} 2>/dev/null | cut -c1-64); '
            f'echo "{mark}=${{h:-absent}}"; exit $rc')


def last_mark(text: str | None, mark: str):
    vals = [l.split('=', 1)[1].strip() for l in (text or '').splitlines() if l.startswith(mark + '=')]
    return vals[-1] if vals else None


def static_plan(row: dict, *, accepted: tuple = ()) -> dict:
    """The data plan of an old compile/execution row (they carry none): each input at
    ``/package/<path>``, the accepted submission at ``accepted`` paths, output root ``/output``."""
    items = [{'source': 'static', 'path': f['path'], 'guest_path': '/package/' + f['path'], 'name': f'static_{i}',
              'stage_id': None, 'allow_missing_on_candidate_failure': False} for i, f in enumerate(row['inputs'])]
    items += [{'source': 'accepted', 'path': '', 'guest_path': g, 'name': 'submission', 'stage_id': None,
               'allow_missing_on_candidate_failure': False} for g in accepted]
    return {'inputs': items, 'configs': [], 'output_root': '/output'}


def aliased(argv, table: dict) -> tuple[list, list]:
    out, rewrites = [], []
    for i, a in enumerate(argv):
        b = alias_path(a, table)
        out.append(b)
        if b != a:
            rewrites.append({'field': f'argv[{i}]', 'from': a, 'to': b})
    return out, rewrites


def only_case_refs(row: dict, case: str) -> tuple[dict, dict]:
    """A judge row (or its candidate-failure branch) with other cases' reference files removed."""
    keep = lambda p: not p.startswith(REFS_REL + '/') or p.startswith(f'{REFS_REL}/{case}/')
    out = copy.deepcopy(row)
    out['inputs'] = [f for f in row['inputs'] if keep(f['path'])]
    out['data_plan']['inputs'] = [i for i in row['data_plan']['inputs']
                                  if i['source'] != 'static' or keep(i['path'])]
    dropped = [f['path'] for f in row['inputs'] if not keep(f['path'])]
    return out, {'dropped_files': len(dropped),
                 'dropped_cases': sorted({p.split('/')[3] for p in dropped})}


def adapt_case(rows: dict, case: str) -> tuple[dict, dict]:
    """``{'execution': merged compile+execution row (key 'compile' = the compile part), 'judge':
    judge row}`` for the shared chain, plus a record of every change."""
    comp, ex, ju = rows['compile'], rows['execution'], rows['judge']
    controls = f'{REFS_REL}/{case}/controls.json'
    ex_files = {f['path']: f['sha256'] for f in ex['inputs']}
    if controls not in ex_files or any(f['path'].startswith(REFS_REL + '/') and f['path'] != controls
                                       for f in ex['inputs']):
        raise ValueError(f'{case}: execution row must take exactly its controls.json')
    if comp['argv'][1:3] != ['/package/src/caesrbench/harbor/tasks/d5_stage.py', 'compile']:
        raise ValueError(f'{case}: unexpected compile argv')
    if comp['expected_outputs'] != ['contact.so', 'sdk'] or ex['expected_outputs'] != ['states']:
        raise ValueError(f'{case}: unexpected expected outputs')
    merged = {f['path']: f['sha256'] for f in comp['inputs']}
    for p, s in ex_files.items():
        if p == controls:
            continue
        if merged.setdefault(p, s) != s:
            raise ValueError(f'{case}: compile and execution bind {p} differently')
    pod_row = {'case_id': case, 'stage_id': 'execution',
               'inputs': [{'path': p, 'sha256': s} for p, s in sorted(merged.items())],
               'expected_outputs': ['states']}
    pod_row['data_plan'] = static_plan(pod_row, accepted=(SUBMISSION,))
    c_argv, c_rw = aliased(comp['argv'], ALIASES['compile'])
    x_argv, x_rw = aliased(ex['argv'], ALIASES['execution'])
    late_target = alias_path('/package/' + controls, ALIASES['execution'])
    if x_argv.count(late_target) != 1:
        raise ValueError(f'{case}: execution argv does not name its controls.json once')
    pod_row['compile'] = {'argv': c_argv, 'expected_outputs': comp['expected_outputs']}
    pod_row['execution'] = {'argv': x_argv, 'late_files': {late_target: (controls, ex_files[controls])}}
    judge, jrec = only_case_refs(ju, case)
    branch = dict(ju['candidate_failure_invocation'], data_plan=ju['candidate_failure_invocation']['data_plan'])
    judge['candidate_failure_invocation'], brec = only_case_refs(branch, case)
    for r in (judge, judge['candidate_failure_invocation']):
        r['argv'], rw = aliased(r['argv'], ALIASES['judge'])
        r.setdefault('rewrites', rw)
        r['data_plan']['output_root'] = alias_path(r['data_plan']['output_root'], ALIASES['judge'])
        r.pop('runtime_inputs_sha256', None)
    judge.update(case_id=case, stage_id='judge')
    record = {'compile_rewrites': c_rw, 'execution_rewrites': x_rw, 'judge_rewrites': judge.get('rewrites'),
              'late_files': {late_target: controls}, 'pod_static_files': len(merged),
              'judge_reference_filter': jrec, 'judge_branch_reference_filter': brec}
    return {'execution': pod_row, 'judge': judge}, record


def binding_substitutes(old: dict, new: dict, old_package: Path) -> dict:
    """Files whose bytes differ between the old run's binding and the package's binding:
    ``{path: old sha256}``. Allowed only for harbor controller sources (not imported by the
    D5.5 scorer) that the old run's package still holds with the old bytes; all other binding
    fields and files must be equal."""
    files = lambda b: {f['path']: f['sha256'] for k in ('public_files', 'private_files', 'runtime_files')
                       for f in b[k]}
    a, b = files(old), files(new)
    if {k: v for k, v in old.items() if not k.endswith('_files')} != \
            {k: v for k, v in new.items() if not k.endswith('_files')} or set(a) != set(b):
        raise ValueError('package binding differs from the old run beyond file bytes')
    out = {}
    for p in sorted(x for x in a if a[x] != b[x]):
        if not p.startswith('src/caesrbench/harbor/') or sha256_file(Path(old_package) / p) != a[p]:
            raise ValueError(f'binding file {p} differs and has no verified old copy')
        out[p] = a[p]
    return out


def seed_blob(store: Path, src: Path, sha: str) -> None:
    """Put ``src`` (verified) into the content-addressed store as ``store/<sha>``."""
    store.mkdir(parents=True, exist_ok=True)
    blob = store / sha
    if blob.exists():
        return
    tmp = store / (sha + '.tmp')
    shutil.copyfile(src, tmp, follow_symlinks=False)
    if sha256_file(tmp) != sha:
        tmp.unlink()
        raise ValueError(f'{src} differs from its recorded sha256')
    os.chmod(tmp, 0o444)
    tmp.rename(blob)


def check_runtime_inputs(inv: dict, manifest: dict) -> dict:
    """The plan's runtime table against the runtime manifest (``files``: ``{path: sha256}``)."""
    rows = inv['runtime_inputs']
    if canonical_sha256(rows) != inv['runtime_inputs_sha256']:
        raise ValueError('runtime_inputs differ from runtime_inputs_sha256')
    prefix = RUNTIME_REL + '/'
    files, seen, absent = manifest['files'], set(), []
    for r in rows:
        if not r['path'].startswith(prefix):
            raise ValueError(f'runtime input outside {prefix}: {r["path"]}')
        rel = r['path'][len(prefix):]
        if rel not in files:
            if rel != 'runtime_manifest.json':
                raise ValueError(f'runtime input {rel} missing from the runtime manifest')
            absent.append(rel)
        elif files[rel] != r['sha256']:
            raise ValueError(f'runtime input {rel} differs from the runtime')
        seen.add(rel)
    if set(files) - seen:
        raise ValueError('runtime manifest has files the plan does not bind')
    return {'runtime_inputs': len(rows), 'matched': len(rows) - len(absent), 'absent_allowed': absent}


def verify_runtime(root: Path, expected: str, subtrees) -> dict:
    """Manifest identity, then every file under the mounted subtrees (sha256, no links, no extras)."""
    if sha256_file(root / 'runtime_manifest.json') != expected:
        raise ValueError('runtime manifest identity changed')
    files = json.loads((root / 'runtime_manifest.json').read_bytes())['files']
    out = {}
    for rel in subtrees:
        want = {k[len(rel) + 1:]: v for k, v in files.items() if k.startswith(rel + '/')}
        out[rel] = verify_tree(root / rel, want)
    return out


def verify_tree(root: Path, want: dict) -> dict:
    """Regular files under ``root`` == ``want`` (``{rel: sha256}``), sha256 equal, no links."""
    seen, total = set(), 0
    for dirpath, dirs, names in os.walk(root):
        for n in (*dirs, *names):
            if (Path(dirpath) / n).is_symlink():
                raise ValueError(f'link in {dirpath}/{n}')
        for n in names:
            p = Path(dirpath) / n
            r = p.relative_to(root).as_posix()
            if r not in want or not p.is_file() or sha256_file(p) != want[r]:
                raise ValueError(f'file drift: {root}/{r}')
            seen.add(r)
            total += p.stat().st_size
    if seen != set(want):
        raise ValueError(f'files missing under {root}: {sorted(set(want) - seen)[:5]}')
    return {'files': len(seen), 'bytes': total}


# --------------------------------------------------------------------------- evaluation
@dataclass(frozen=True)
class D55Evaluation(D5InvocationsEvaluation):
    """``sources``: ``package``, ``runtime``, ``static_config`` (binding + round2 profile),
    ``invocations``, ``old_cases``, ``old_accepted``, ``corpus`` (relative to ``base`` or absolute).
    ``direct_prefixes``: package subtrees delivered straight from the package (after a full
    sha256 check against the row) instead of through the host store."""
    extra_submission_paths: tuple = ()
    direct_prefixes: tuple = (PUBLIC_REL, REFS_REL + '/{case}')

    # ------------------------------------------------------------------ plan
    def load(self) -> dict:
        from caesrbench.harbor.d5_time_policy import profiles
        from caesrbench.harbor.schema import digest
        sc = json.loads(self.path('static_config').read_bytes())
        inv = json.loads(self.path('invocations').read_bytes())
        if inv.get('schema') != SCHEMA or inv.get('input_order') != 'lexicographic_path':
            raise ValueError('unexpected invocations schema')
        old_binding = json.loads(self.path('old_binding').read_bytes())
        if inv['binding_sha256'] != digest(old_binding) or inv['profile_sha256'] != digest(sc['profile']):
            raise ValueError('invocations belong to another binding/profile')
        substitutes = binding_substitutes(old_binding, sc['binding'], self.path('old_package'))
        manifest = json.loads((self.path('runtime') / 'runtime_manifest.json').read_bytes())
        record = {'from_schema': SCHEMA, 'runtime': check_runtime_inputs(inv, manifest), 'aliases': ALIASES,
                  'binding': {'old_binding_sha256': inv['binding_sha256'], 'package_binding_sha256': digest(sc['binding']),
                              'files_from_old_package': substitutes}}
        by_case: dict = {}
        for row in inv['rows']:
            if row.get('runtime_inputs_sha256') != inv['runtime_inputs_sha256']:
                raise ValueError('a row binds other runtime inputs')
            by_case.setdefault(row['case_id'], {})[row['stage_id']] = row
        rows, rec = [], {}
        for case, r in by_case.items():
            if set(r) != {'compile', 'execution', 'judge'}:
                raise ValueError(f'{case}: compile, execution and judge rows required')
            adapted, rec[case] = adapt_case(r, case)
            rows += [adapted['execution'], adapted['judge']]
        record['cases'] = rec
        current = profiles()['D5.5']
        record['profile'] = {'old_run_profile_sha256': inv['profile_sha256'], 'used_profile_sha256': current.sha256,
                             'used_profile_revision': current.data['profile']}
        out = {'schema': ec.INVOCATIONS_SCHEMA, 'adapted_from': SCHEMA, 'rows': rows,
               **{k: inv[k] for k in ('accepted_receipt_sha256', 'backend_id', 'binding_sha256', 'profile_sha256')}}
        return {'static_input': {'binding': sc['binding'], 'profile': current.data}, 'invocations': out,
                'binding_sha256': inv['binding_sha256'], 'v2': record, 'substitutes': substitutes}

    def launchers(self, profile: dict, host: Path) -> dict:
        """No launchers: the old D5.5 native worker ran argv directly."""
        return {'mounts': {s: [] for s in self.runtime_mounts}, 'record': {}}

    # ------------------------------------------------------------------ materials
    def d55_materials(self, row: dict, sdir: Path, ctx: dict, case: str, *, configs: dict, nested: dict,
                      overrides: dict | None = None, public: dict | None = None):
        """Chain materials; :attr:`direct_prefixes` go straight from the package into ``/package``;
        ``overrides`` (``{package path: host file}``) replace single files after them. ``public``
        (``{path under the public tree: host file}``, execution only): the public tree
        becomes its own material at :data:`PUBLIC_TARGET` with the alias :data:`PUBLIC_ALIAS` and these
        overrides; ``/package`` then holds only a mount-point placeholder there."""
        shas = {f['path']: f['sha256'] for f in row['inputs']}
        direct = {}
        for pre in (p.format(case=case) for p in self.direct_prefixes):
            files = {p[len(pre) + 1:]: s for p, s in shas.items() if p.startswith(pre + '/')}
            if files:
                direct[pre] = files
        is_direct = lambda p: any(p.startswith(pre + '/') for pre in direct)
        for i in row['data_plan']['inputs']:
            if i['source'] == 'static' and is_direct(i['path']) and i['guest_path'] != '/package/' + i['path']:
                raise ValueError(f'direct input {i["path"]} not at /package/<path>')
        cache = ctx.setdefault('direct_verified', {})
        out = {}
        for pre, files in direct.items():
            key = (pre, canonical_sha256(files))
            if key not in cache:
                cache[key] = verify_tree(self.path('package') / pre, files)
            out[pre] = cache[key]
        reduced = copy.deepcopy(row)
        reduced['inputs'] = [f for f in row['inputs'] if not is_direct(f['path'])]
        for f in reduced['inputs']:                  # old-binding bytes (see binding_substitutes)
            if f['path'] in ctx.get('substitutes', {}):
                seed_blob(ctx['store'], self.path('old_package') / f['path'], f['sha256'])
        reduced['data_plan']['inputs'] = [i for i in row['data_plan']['inputs']
                                          if i['source'] != 'static' or not is_direct(i['path'])]
        mats, rec = super().stage_materials(reduced, sdir, ctx['store'], configs=configs, nested=nested)
        idx = [i for i, m in enumerate(mats) if m.target == '/package']
        if len(idx) != 1:
            raise ValueError('expected one /package material')
        base = mats[idx[0]]
        split = public is not None
        if split and (PUBLIC_REL not in direct or any(k.startswith(PUBLIC_REL + '/') for k in overrides or {})):
            raise ValueError('separate public material needs the direct public tree and no /package public overrides')
        sources = [*base.sources, *(rl.Source('dir', self.path('package') / pre, into=pre)
                                    for pre in direct if not (split and pre == PUBLIC_REL))]
        if split:                                    # placeholder: the public material is mounted on top
            from caesrbench.agentpod.tasks.c2_stages import MOUNTPOINT
            mp = Path(sdir) / 'public-mountpoint'
            (mp / PUBLIC_REL).mkdir(parents=True, exist_ok=True)
            (mp / PUBLIC_REL / MOUNTPOINT).write_text('')
            sources.append(rl.Source('dir', mp))
        mats[idx[0]] = Material('/package', tuple(sources), name=base.name,
                              overrides={**base.overrides, **(overrides or {})})
        rec['direct'] = out
        if overrides:
            rec['overrides'] = mats[idx[0]].override_record()
        if split:
            pub = Material.dir(self.path('package') / PUBLIC_REL, PUBLIC_TARGET, name='public',
                               manifest=direct[PUBLIC_REL], overrides=public, aliases=(PUBLIC_ALIAS,))
            mats.insert(idx[0] + 1, pub)
            rec['public'] = {'target': PUBLIC_TARGET, 'aliases': [PUBLIC_ALIAS], 'version': PUBLIC_AT_EXECUTION,
                             'overrides': pub.override_record()}
        return mats, rec

    # ------------------------------------------------------------------ one case
    async def case(self, case: str, rows: dict, ctx: dict) -> dict:
        from caesrbench.harbor.d5_time_policy import profiles
        cdir = ctx['run_dir'] / 'cases' / case
        cdir.mkdir(parents=True)
        t0 = time.monotonic()
        rec: dict = {'case': case, 'ok': False}
        try:
            # ---- execution Pod: compile, then execution
            ex = rows['execution']
            if accepted_paths(ex) != (SUBMISSION,):
                raise ValueError('execution row must take the submission at /submission only')
            res, rinfo = self.resources(ctx['profile'], 'execution')
            stages = {s['stage_id']: s for s in profiles()['D5.5'].data['stages']}
            shared = float(stages['execution']['shared_scope_limit_seconds'])
            sdir = cdir / 'execution'
            mats, rec['execution_materials'] = self.d55_materials(ex, sdir, ctx, case, configs={},
                                                                  nested={SUBMISSION: ctx['submission']},
                                                                  public=public_overrides())   # /public at execution
            kib = rinfo['workspace_mib'] * 1024
            late = {}
            for target, (rel, sha) in ex['execution']['late_files'].items():
                src = self.path('package') / rel
                if sha256_file(src) != sha:
                    raise ValueError(f'{rel} differs from its recorded sha256')
                late[target] = src
            compile_cmd = hashed_step(guest_command(ex['compile']['argv'], file_kib=kib), HASH_MARK)
            exec_cmd = hashed_step(guest_command(ex['execution']['argv'], file_kib=kib), HASH_MARK + '_AFTER')
            steps = [Step('compile', ['bash', '-c', compile_cmd], seconds=float(stages['compile']['active_seconds'])),
                     Step('execution', ['bash', '-c', exec_cmd], seconds=float(stages['execution']['active_seconds']),
                          late_files=late)]
            warm = ['bash', '-c', GPU_CHECK + NODE_PROBE + PARAM_PROBE]
            st = Stage('execution', steps=steps, materials=[*self.runtime_materials('execution'), *mats],
                       resources=res, outputs=['run/states/'], output_root=OUTPUT_ROOT, allow_failure=True,
                       output_max_bytes=self.output_max_bytes, output_suffixes=self.output_suffixes,
                       output_max_entries=1000, warmup_argv=warm, warmup_timeout_sec=WARMUP_SECONDS)
            rec['execution_steps'] = {'compile': compile_cmd, 'execution': exec_cmd,
                                      'late_files': {k: str(v) for k, v in late.items()}, 'shared_seconds': shared}
            with holding(ctx, 1, res.gpu):
                xo = await run_stages([st], sdir, shared_seconds=shared, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(xo.get('cleanup_all_gone'))
            erec = d55_execution_record(case, xo)
            erec['node'] = node_facts(sdir / 'logs' / 'execution.warmup.log')
            rec['execution'] = erec
            _write(sdir / 'execution-record.json', erec)
            if erec['status'] not in ('completed', 'candidate_failed'):
                raise RuntimeError(f'execution {erec["status"]}: {erec.get("overview_error") or erec.get("reason")}')
            # ---- judge Pod
            ju = rows['judge']
            if erec['compile_status'] == 'completed':
                row, receipts = ju, {'execution': {'status': erec['status']}}
            else:
                row = dict(ju['candidate_failure_invocation'], case_id=case, stage_id='judge')
                receipts = {'compile': {'status': erec['compile_status']}}
            rec['judge_branch'] = 'normal' if row is ju else 'candidate_failure_invocation'
            configs = {c['guest_path']: resolve_template(c['template'], receipts) for c in row['data_plan']['configs']}
            rec['judge_config'] = configs
            jdir = cdir / 'judge'
            nested = {}
            ups = [i for i in row['data_plan']['inputs'] if i['source'] == 'stage']
            if ups:
                (up,) = ups
                if up['stage_id'] != 'execution' or up['path'] or up['guest_path'] != '/upstream':
                    raise ValueError('judge upstream contract changed')
                if erec['status'] == 'completed':
                    nested['/upstream'] = Path(xo['outputs']['execution']) / 'run'
                elif up['allow_missing_on_candidate_failure']:
                    (jdir / 'empty-upstream').mkdir(parents=True)
                    nested['/upstream'] = jdir / 'empty-upstream'
                else:
                    raise ValueError('judge upstream contract not met')
            if accepted_paths(row):
                raise ValueError('judge row must never take the submission')
            jres, jinfo = self.resources(ctx['profile'], 'judge')
            mats, rec['judge_materials'] = self.d55_materials(row, jdir, ctx, case, configs=configs, nested=nested)
            jroot = row['data_plan']['output_root']
            jparent, jname = jroot.rsplit('/', 1)
            pre = f'mkdir {shlex.quote(jroot)} || exit 92; '
            cmd = pre + guest_command(row['argv'], file_kib=jinfo['workspace_mib'] * 1024)
            st = Stage('judge', argv=['bash', '-c', cmd],
                       materials=[*self.runtime_materials('judge'), *mats], resources=jres,
                       seconds=float(jinfo['seconds']), outputs=[f'{jname}/{n}' for n in row['expected_outputs']],
                       output_root=jparent, output_max_bytes=self.report_max_bytes * 4,
                       warmup_argv=['bash', '-c', NODE_PROBE], warmup_timeout_sec=WARMUP_SECONDS)
            rec['judge_command'] = cmd
            with holding(ctx, 1, jres.gpu):
                jo = await run_stages([st], jdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(jo.get('cleanup_all_gone'))
            jrec = jo['stages'].get('judge') or {}
            rec['judge'] = {k: jrec.get(k) for k in ('ok', 'pod', 'uid', 'cleanup', 'reason', 'outputs', 'warmup')}
            rec['judge']['run'] = {k: (jrec.get('run') or {}).get(k) for k in ('exit_code', 'seconds', 'timed_out')}
            rec['judge']['node'] = node_facts(jdir / 'logs' / 'judge.warmup.log')
            if not jo.get('ok'):
                raise RuntimeError(f'judge failed: {jo.get("error")}')
            report_path = Path(jo['outputs']['judge']) / jname / self.report_name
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

    def compare(self, case: str, new_report: Path, erec: dict) -> dict:
        out = super().compare(case, new_report, erec)
        same = out.pop('execution_outputs_identical', None)
        if same is not None:
            out['execution_frames'] = {'old': len(same), 'identical': sum(1 for v in same.values() if v),
                                       'different': sorted(k for k, v in same.items() if not v)[:10],
                                       'new': len(erec.get('outputs') or {})}
            out['old_execution'].pop('outputs', None)
        receipt = self.path('old_cases') / case / 'compile/receipt.json'
        if receipt.exists():
            old = (json.loads(receipt.read_bytes()).get('outputs') or {}).get('contact.so')
            out['plugin'] = {'old_compile_sha256': old, 'new_compile_sha256': erec.get('plugin_sha256'),
                             'identical': old == erec.get('plugin_sha256')}
        return out

    # ------------------------------------------------------------------ the TaskSpec contract
    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None,
                       parallel_cases: int | None = None) -> dict:
        """``InvocationsEvaluation.evaluate`` with the D5.5 runtime check (manifest of plain sha256)."""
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
            try:
                overview['prevalidation'] = self.prevalidate(Path(submission_dir), run_dir / 'inputs/submission')
            except (ValueError, OSError, RecursionError, UnicodeError) as exc:
                overview['prevalidation'] = {'ok': False, 'reason': f'{type(exc).__name__}: {exc}'[:2000]}
                overview['error'] = 'submission rejected: ' + overview['prevalidation']['reason']
                return self._finish(overview, run_dir, t0)
            overview['prevalidation']['ok'] = True
            ctx['submission'] = run_dir / 'inputs/submission'
            ctx['profile'] = loaded['static_input']['profile']
            ctx['substitutes'] = loaded['substitutes']
            subtrees = sorted({rel for m in self.runtime_mounts.values() for _, _, rel in m})
            overview['runtime'] = verify_runtime(self.path('runtime'), self.runtime_manifest_sha256, subtrees)
            _write(run_dir / 'inputs.json', {
                'task': self.task_id, 'sources': {k: str(self.path(k)) for k in self.sources},
                'invocations_sha256': sha256_file(self.path('invocations')),
                'binding_sha256': loaded['binding_sha256'], 'runtime_manifest_sha256': self.runtime_manifest_sha256,
                'runtime': overview['runtime'], 'prevalidation': overview['prevalidation'],
                'plan_adaptation': {k: v for k, v in loaded['v2'].items() if k != 'cases'}
                | {'cases': {c: loaded['v2']['cases'][c] for c in cases}},
                'stage_gpu': self.stage_gpu, 'notes': self.notes})
            results, overview['parallel'] = await self.run_cases(cases, rows, ctx, parallel)
            overview['results'] = results
            overview['cases_brief'] = {c: {k: r.get(k) for k in ('ok', 'status', 'valid', 'score_percent',
                                                                 'report_sha256', 'error', 'wall_seconds', 'host_bytes')}
                                       | {'byte_identical_to_old': (r.get('comparison') or {}).get('byte_identical')}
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


NODE_PROBE = ('echo "WB_CPU_MODEL=$(grep -m1 "model name" /proc/cpuinfo | cut -d: -f2- | sed "s/^ *//")"; '
              'echo "WB_CPU_FLAGS_SHA256=$(grep -m1 "^flags" /proc/cpuinfo | sha256sum | cut -c1-64)"; '
              'echo "WB_NPROC=$(nproc)"; echo "WB_GXX=$(g++ --version 2>&1 | head -1)"; '
              'echo "WB_CC1PLUS_SHA256=$(sha256sum "$(g++ -print-prog-name=cc1plus)" 2>&1 | cut -c1-64)"; '
              'echo "WB_MARCH_NATIVE=$(g++ -march=native -Q --help=target 2>/dev/null | grep -m1 -E "^ +-march=" '
              '| tr -s " ")"; true')


def node_facts(log: Path) -> dict:
    """``WB_*`` lines of a warmup log (CPU model, flags hash, g++ identity, GPU devices)."""
    out = {}
    if Path(log).is_file():
        for line in Path(log).read_text(errors='replace').splitlines():
            m = re.match(r'(WB_[A-Z0-9_]+)=(.*)$', line)
            if m and m.group(1) not in ('WB_NVIDIA_SMI_BEGIN', 'WB_NVIDIA_SMI_END'):
                out[m.group(1)[3:].lower()] = m.group(2).strip()[:300]
    return out


def d55_execution_record(case: str, overview: dict) -> dict:
    """Host record of the two-step execution Pod: compile status (old routing: exit 0 completed;
    125/127 infrastructure; any other failure incl. time limit = candidate failure, as
    ``compile_d55`` returns 124 for an exhausted compiler; ``d55_native_backend.py:255-257``),
    execution status (exit 0 and a non-empty ``states/`` = completed, else candidate_failed),
    plugin integrity. Exit 0 with outputs that fail the copy-out/host check: the shared rule
    ``c2_stages.output_failure`` -- candidate side = candidate_failed with its
    capture text, infrastructure side (transport, host I/O) = infrastructure_error."""
    rec = (overview.get('stages') or {}).get('execution') or {}
    steps = {s.get('name'): s for s in rec.get('steps') or []}
    out = {'case': case, 'pod': rec.get('pod'), 'uid': rec.get('uid'), 'cleanup': rec.get('cleanup'),
           'overview_error': overview.get('error'), 'reason': rec.get('reason'),
           'steps': {n: {k: s.get(k) for k in ('ran', 'exit_code', 'timed_out', 'seconds', 'limit', 'reason',
                                               'late_files', 'leftover_processes_after_kill')}
                     for n, s in steps.items()}}
    comp, exe = steps.get('compile') or {}, steps.get('execution') or {}
    out['plugin_sha256'] = last_mark(comp.get('stdout_tail'), HASH_MARK)
    out['plugin_sha256_after_execution'] = last_mark(exe.get('stdout_tail'), HASH_MARK + '_AFTER')
    if rec.get('run') is None or rec.get('cleanup') is not True or not comp.get('ran'):
        out.update(status='infrastructure_error', compile_status=None)
        return out
    if comp.get('exit_code') == 0 and _SHA.fullmatch(out['plugin_sha256'] or ''):
        out['compile_status'] = 'completed'
    elif comp.get('exit_code') in COMPILE_INFRA_EXIT or comp.get('exit_code') == 0:
        out.update(status='infrastructure_error', compile_status='infrastructure_error')
        return out
    else:
        out.update(compile_status='candidate_failed', status='candidate_failed',
                   capture_failures={case: 'Submission compilation failed'}, outputs={})
        return out
    if not exe.get('ran'):
        out.update(status='infrastructure_error')
        return out
    checked = rec.get('outputs') if 'execution' in (overview.get('outputs') or {}) else None
    frames = {k[len('run/'):]: v for k, v in (checked or {}).items() if k.startswith('run/states/')}
    out['outputs'] = frames
    integrity = out['plugin_sha256_after_execution'] == out['plugin_sha256']
    out['plugin_integrity'] = integrity
    if exe.get('exit_code') == 0 and not integrity:
        out['status'] = 'infrastructure_suspect'
        out['reason'] = 'compiled plugin changed or unverified after execution'
        return out
    error = None
    if checked is None:
        from caesrbench.agentpod.tasks.c2_stages import output_failure
        failure = output_failure(overview, 'execution')
        out['output_check'] = failure
        if exe.get('exit_code') == 0 and failure['side'] != 'candidate':
            out['status'] = 'infrastructure_error'
            return out
        error = 'Capture directory missing' if failure['kind'] == 'missing' else failure['text']
    if error is None and not frames:
        error = 'Capture directory missing'
    if exe.get('exit_code') == 0 and error is None:
        out.update(status='completed', capture_failures={})
    else:
        out.update(status='candidate_failed')
        if error is not None:
            out['capture_error'] = error
        out['capture_failures'] = {case: str(error) if exe.get('exit_code') == 0 and error
                                   else 'Submission execution failed'}
    return out


def d55_evaluation(base: Path = REC) -> D55Evaluation:
    corpus = json.loads((base / PACKAGE_REL / 'tasks/D5.5/corpus.json').read_bytes())
    from caesrbench.agentpod.tasks.c2_d5 import aggregate_d5
    return D55Evaluation(
        task_id='D5.5', base=base,
        sources={'package': PACKAGE_REL, 'runtime': f'{PACKAGE_REL}/{RUNTIME_REL}',
                 'static_config': 'static-config.json',
                 'invocations': str(OLD_ART / 'invocations.json'),
                 'old_cases': str(OLD_ART),
                 'old_accepted': str(JF / 'provider/prepared/accepted'),
                 'old_binding': str(JF / 'provider/prepared/binding.json'),
                 'old_package': str(JF / 'provider/prepared/package')},
        runtime_manifest_sha256=RUNTIME_MANIFEST_SHA256,
        runtime_mounts={'execution': RUNTIME_MOUNTS, 'judge': RUNTIME_MOUNTS},
        guest_aliases={'execution': (('/opt/vendor/caesrbench', 'src/caesrbench'),),
                       'judge': (('/opt/vendor/caesrbench', 'src/caesrbench'), ('/opt/vendor/scripts', 'scripts'))},
        submission_paths={'execution': (SUBMISSION,)},
        entrypoints=ENTRYPOINTS,
        decode=decode_d5(corpus),
        aggregate=aggregate_d5(corpus),
        report_name='report.json',
        stage_gpu={'judge': 0},
        stage_container_env={'execution': {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}},
        output_suffixes=('.npz',),
        static_max_bytes=64 << 20,
        notes={'execution_pod': 'compile and execution as two steps of one 1-H100 Pod (shared 1200 s scope, '
                                'd5-time-20261109-v1); -march=native compiles for the CPU that runs it',
               'controls': "case controls.json delivered as a late file before the execution step only",
               'plugin_integrity': 'contact.so sha256 printed after compile and again after the candidate process; '
                                   'replaces the old stopped-guest read-only re-check (d55_native_guest.py:59-87)',
               'judge_gpu': 'profile judge algorithm_device CPU; numpy/scipy scorer; old judge Pod held an unused H100',
               'judge_references': "only the case's own reference directory (old row: all 18)",
               'scoring_dependencies': 'not mounted: the D5.5 scorer imports no trimesh/igl',
               'profile': 'stage times from the current d5-time-20261109-v1 profile (the old run used round2: '
                          'compile 120 s, execution 600 s)',
               'launchers': 'none: the old native worker ran argv directly under GUEST_ENV',
               'public_at_execution': f"{PUBLIC_AT_EXECUTION}: '/public' (same bytes as development): "
                                      f"the public tree is one material at {PUBLIC_TARGET} "
                                      "with the alias /public and all development overrides (incl. run_demo); "
                                      'trusted argv still read /package/tasks/D5.5/public, whose sdk/, include/ and '
                                      'inputs/ bytes are unchanged. Before: /package only, 11 overrides (7 texts '
                                      'frozen, no run_demo, no /public) -- D5.5 evaluations before and after are not '
                                      'comparable. The judge Pod keeps the frozen package.'},
    )


# --------------------------------------------------------------------------- submit-time checks
# Build: the evaluation's compile command (``d5_stage.compile_d55``: identical g++ flags, ``-march=native``
# kept, the public tree at /public) on /work/submission/contact.cpp, output in a fresh directory under /tmp
# that is removed afterwards; /work/submission is only read. Syntax: fluid.py, sdk/*.py (they override the
# public SDK and are executed) and the top level must compile; deeper files only warn.
GXX_FLAGS = ('-std=c++11', '-O3', '-DNDEBUG', '-march=native', '-fopenmp', '-DUSE_DOUBLE', '-fPIC', '-shared',
             '-I/public/sdk', '-I/public/include')
BUILD_CHECK = 'wb-build-check'
BUILD_CHECK_SCRIPT = f"""#!/bin/sh
# D5.5 submit-time build check: the evaluation's g++ command on /work/submission/contact.cpp,
# output in a fresh directory under /tmp (removed afterwards); the submission is only read.
set -u
d=$(mktemp -d /tmp/wb-build-check.XXXXXX) || {{ echo "build check: cannot create a build directory under /tmp"; exit 2; }}
trap 'rm -rf "$d"' EXIT
trap 'exit 143' INT TERM
cd "$d" || exit 2
TMPDIR=$d g++ {' '.join(GXX_FLAGS)} /work/submission/contact.cpp -o "$d/contact.so" 2>&1
rc=$?
if [ "$rc" -eq 0 ]; then
  echo "build check: contact.cpp builds with the evaluation's g++ command"
else
  echo "build check: g++ failed (exit $rc)"
fi
exit "$rc"
"""
SUBMISSION_CHECK = {'argv': ['/bin/sh', f'{RUNTIME_BIN}/{BUILD_CHECK}'], 'name': 'build', 'timeout_sec': 180}
SUBMISSION_PYTHON = {'interpreter': '/opt/python/bin/python', 'files': ['fluid.py', 'sdk/*.py', '*.py'],
                     'warn_files': ['**/*.py']}


# --------------------------------------------------------------------------- development
def d55() -> TaskSpec:
    from caesrbench.harbor.d5_time_policy import profiles
    ev = d55_evaluation()
    runtime, package = ev.path('runtime'), ev.path('package')
    public = package / PUBLIC_REL
    dev = next(s for s in profiles()['D5.5'].data['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    files = json.loads((runtime / 'runtime_manifest.json').read_bytes())['files']
    binding = json.loads(ev.path('static_config').read_bytes())['binding']
    public_files = {f['path'][len(PUBLIC_REL) + 1:]: f['sha256'] for f in binding['public_files']
                    if f['path'].startswith(PUBLIC_REL + '/')}

    def runtime_material(name, target, rel):
        manifest = {k[len(rel) + 1:]: v for k, v in files.items() if k.startswith(rel + '/')}
        return Material.dir(runtime / rel, target, kind='tree', name=name, manifest=manifest)

    materials = [runtime_material(n, t, rel) for n, t, rel in RUNTIME_MOUNTS]
    materials.append(Material.dir(public, '/public', kind='tree', name='public', manifest=public_files,
                                  overrides=public_overrides()))

    def prepare_materials(host_dir: Path) -> list:
        budget = json.loads((OVERRIDES / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError('D5.5 budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        for n, data in dev_launchers(runtime).items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        (bindir / BUILD_CHECK).write_bytes(BUILD_CHECK_SCRIPT.encode())     # submit-time build check
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        try:
            _, result = ec.package_check(Path(path), package, ENTRYPOINTS)
        except (ValueError, OSError, RecursionError, UnicodeError, SyntaxError) as exc:
            return False, str(exc)
        return True, f'D5.5 package accepted ({result.get("kind") if isinstance(result, dict) else "checked"})'

    env = {'PATH': f'/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
           'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
           'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8'}
    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id='D5.5',
        materials=materials,
        prepare_materials=prepare_materials,
        env=env,
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python 3.12 '
                      'from /opt/python with NumPy, SciPy and PyTorch (PYTHONPATH /public/sdk, /work, '
                      '/work/submission, then yours); Taichi 1.7.4 is in /public/deps. g++ 11 is on PATH, and '
                      '`run_demo DEMO_ID [DURATION]` compiles and runs your plugin on a public demo. One H100 GPU '
                      'is available.'),
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': ec.GUEST_SHM_MIB},
                                container_env={'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        submission_python=SUBMISSION_PYTHON,      # submit-time check
        submission_check=SUBMISSION_CHECK,
        notes=('Development: general terminal; public run_demo script added as an override; '
               'old guest python launchers (caller PYTHONPATH appended). Evaluation: compile+execution steps '
               'in one H100 Pod, CPU judge with only the case references. --submission: the plain submission '
               'directory (e.g. the old accepted .../accepted/artifact or <run>/submissions/NN-<mode>).'),
    )
