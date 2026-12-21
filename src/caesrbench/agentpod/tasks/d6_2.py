"""D6.2: development TaskSpec and evaluation on the shared C2 chain.

Sources (read-only): the prepared run ``LOOP/r25/D6/d62/prepared``
(``provider.json`` holds the binding and profile; ``run/accepted`` the old accepted
artifact; the recorded ``invocations.json`` is the evaluation plan template), the publication
package ``LOOP/r5/D6/D6.2-inputs/package`` and the sealed runtime
``.cache/harbor/round9-d62-runtime-v2``.

Runtime (what is special about D6.2): not the shared ``/opt/python``. Only the venv
``rootfs/opt/d62`` (Python 3.10.12, numpy 1.23.5, scipy 1.15.3, torch 2.5.1+cpu) is delivered,
at ``/opt/d62`` (kind ``tree``: its ``bin/python`` is a symlink to ``/usr/bin/python3.10``,
which the Pod image provides). The sealed ``manifest.json`` (schema
``harbor-d62-cpu-diagnostic-round9-v1``: ``files`` with bytes/mode/sha256 plus ``symlinks``)
is checked in full: every regular file (bytes, mode, sha256), every symlink target, nothing
else (:func:`verify_runtime`). ``rootfs/usr`` and ``rootfs/lib`` are not delivered.

Launchers (``/opt/caesrbench/runtime/bin``): ``python3``/``python`` export the guest
environment recorded in the post-runtime ``manifest.json`` (``guest.environment``; HOME and
TMPDIR excepted, which belong to the harness in development and are set to the old guest's
values by the evaluation command) and exec ``/opt/d62/bin/python``; the judge's launcher puts
the frozen controller tree first on PYTHONPATH (``/opt/vendor:/public``, as
``c2_cpu_transport``). ``c2-public-test X`` = ``python3 /public/c2_tools.py run-demo X``
(``c2_cpu_worker.command_arguments``). The agent's shell never gets the runtime environment.

Evaluation (:class:`D62Evaluation`): ``c2_d6.D6InvocationsEvaluation`` with the D6.2
runtime, launchers and command (``env -i HOME=/work TMPDIR=/tmp <launcher> ...``, the old
guest rlimits as ``evaluate_c2.command_line``), and a judge Pod running two steps in its
one 600 s budget: the judge row's argv, then the old same-capture comparison
(``d62_native_compare.py``, ``d62_native_worker.py:246-268``); the host requires its
``passed == true`` (otherwise an infrastructure error, not a score). The comparison script
is hard-wired to ``test_H1_a`` (context identity check, truth file name, expected report case;
``d62_native_compare.py:24,47,53``) and its arguments cannot select another case, so other
cases run the judge step only and record ``same_capture_comparison: {"ran": false, ...}``
. ``/opt/vendor`` is a
frozen copy of the repository's ``src/caesrbench`` (without ``__pycache__``) made per run,
with per-file sha256 in ``vendor-inventory.json``.

Case sets: ``v2`` (default) = the private
``c2-core12-v2`` set outside the frozen package and outside the repository (:data:`CASES_V2`:
12 new force histories with opaque ids, their references from the private law run through the
public driver, the v2 provider/binding and evaluation plan, a sha256 manifest). Only the case
list, the per-case controls/reference files and the plan rows differ from ``v1``; package,
public texts, demos, runtime, solver and judge are the same. The execution Pod gets the
controls at the neutral path :data:`V2_CONTROLS`; the judge Pod gets them under the frozen
release layout with the opaque id (the judge forms file names from ``--case``). Plan rows name
the v2 files by absolute host path (``package / absolute`` stays absolute). The old
``test_H1_a``-only comparison step is not run for v2. ``CAESRBENCH_D62_CASES=v1`` selects the
frozen ``c2-core12-v1`` cases (to reproduce old results).
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import (Stage, Step, load_report, package_material, run_stages,
                                             sha256_file, _utc, _write)
from caesrbench.agentpod.tasks.c2_d6 import (D6InvocationsEvaluation, accepted_literals, decode,
                                             submission_receipt_values)
from caesrbench.agentpod.tasks.c2_stages import (PodGauge, accepted_paths, execution_record, holding, inventory,
                                                 resolve_parallel, resolve_template, stage_input, stage_receipts,
                                                 tree_bytes)
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec

TASK = 'D6.2'
LOOP = site_config.C2_LOOP
REPO = Path(__file__).resolve().parents[4]
PREP = 'r25/D6/d62/prepared'
OLD_RUN = f'{PREP}/run'
VERIFIER = f'{OLD_RUN}/trials/development/verifier/artifact'
# Machine-wide data lives in the shared workspace's cache, not next to this file: a run started from a
# source snapshot (git archive) must still find it. Same path on both machines.
WORKSPACE = site_config.WORKSPACE
SEALED = WORKSPACE / '.cache/harbor/round9-d62-runtime-v2'
SEALED_MANIFEST_SHA256 = '57c01f2f021c7b7ddd3a45993546316e138c663517ff9bc9cc2ab863a4e92211'
POST_MANIFEST = f'{PREP}/post-runtime/manifest.json'
POST_MANIFEST_SHA256 = '5d59181f3a5abf43d9aefeb963ffb209490bd413bb6e132b518014c579cf1dbb'
RUNTIME_PREFIX = 'opt/d62'
RUNTIME_TARGET = '/opt/d62'
RUNTIME_BIN = '/opt/caesrbench/runtime/bin'
HARNESS_OWNED = ('HOME', 'TMPDIR')          # set by the harness (development) / the command (evaluation)
JUDGE_PYTHONPATH = '/opt/vendor:/public'    # c2_cpu_transport: '/opt/vendor:' + guest PYTHONPATH
COMPARISON = 'comparison.json'
COMPARISON_CASE = 'test_H1_a'               # the only case d62_native_compare.py supports
COMPARISON_SKIPPED = {'ran': False, 'reason': 'old comparison script supports only test_H1_a'}
RELEASE_ROOT = '/package/releases/c2-release-20261105-r2'
OVERRIDES = Path(__file__).resolve().parent / 'overrides' / TASK
OVERRIDE_FILES = ('TASK.md', 'DEVELOPMENT.md', 'SDK.md', 'TASK_DETAILS.md', 'budget.json',
                  'contract.json', 'task_contract.json')   # old-harness statements replaced
# files that state the metric scale (tasks/c2_scales.py D6 entries; written by
# scripts/update_d6_scale_texts.py). Development /public only; the evaluation execution Pod keeps the frozen files.
SCALE_TEXT_OVERRIDES = ('METRIC.md', 'metric_config.json')
OVERRIDE_FILES = OVERRIDE_FILES + tuple(n for n in SCALE_TEXT_OVERRIDES if n not in OVERRIDE_FILES)
SOURCES = {'package': 'r5/D6/D6.2-inputs/package', 'runtime': str(SEALED),
           'static_input': f'{PREP}/provider.json', 'invocations': f'{VERIFIER}/invocations.json',
           'old_cases': VERIFIER, 'old_accepted': f'{OLD_RUN}/accepted', 'post_manifest': POST_MANIFEST}
# ---- case sets
CASE_SET_ENV = 'CAESRBENCH_D62_CASES'
CASE_SETS = ('v2', 'v1')                    # first = default
CASES_V2 = WORKSPACE / '.cache/harbor/agentpod/c2-d62cases/cases-v2'
CASES_V2_MANIFEST_SHA256 = '2e05c8142345e95656e935f50f837498d2471dc8ce27214d5716cd3dae960f5c'
V2_CONTROLS = '/package/case/controls.json'
SOURCES_V2 = dict(SOURCES, static_input=str(CASES_V2 / 'provider.json'), invocations=str(CASES_V2 / 'invocations.json'))
COMPARISON_DROPPED = {'ran': False, 'reason': 'comparison step not used for the c2-core12-v2 case set'}
_GPU_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}
_DEV_ENV = {'PATH': f'/work/venv/bin:/public:{RUNTIME_BIN}:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
            'HOME': '/work/home', 'TMPDIR': '/work/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PIP_NO_INDEX': '1',
            'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'}


# --------------------------------------------------------------------------- runtime
def sealed_manifest(root: Path = SEALED) -> dict:
    p = Path(root) / 'manifest.json'
    if sha256_file(p) != SEALED_MANIFEST_SHA256:
        raise ValueError('D6.2 sealed runtime manifest identity changed')
    return json.loads(p.read_bytes())


def runtime_entries(manifest: dict) -> tuple[dict, dict]:
    """``({rel: {bytes, mode, sha256}}, {rel: link target})`` of ``opt/d62`` (rel below it)."""
    pre = RUNTIME_PREFIX + '/'
    files = {k[len(pre):]: v for k, v in manifest['files'].items() if k.startswith(pre)}
    links = {k[len(pre):]: v for k, v in manifest['symlinks'].items() if k.startswith(pre)}
    if not files or set(files) & set(links):
        raise ValueError('D6.2 runtime manifest has no opt/d62 files or a path is both file and link')
    return files, links


def verify_runtime(root: Path = SEALED, *, hash_files: bool = True) -> dict:
    """Full check of ``rootfs/opt/d62`` against the sealed manifest: each regular file's
    bytes, permission bits and (``hash_files``) sha256; each symlink's exact target; no other
    entry (extra files, links or special files). Directories are not listed in the manifest."""
    files, links = runtime_entries(sealed_manifest(root))
    base = Path(root) / 'rootfs' / RUNTIME_PREFIX
    seen_files, seen_links, total = set(), set(), 0
    for dirpath, dirs, names in os.walk(base):
        for n in [*dirs, *names]:
            p = Path(dirpath) / n
            rel = p.relative_to(base).as_posix()
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                if links.get(rel) != os.readlink(p):
                    raise ValueError(f'D6.2 runtime link drift: {rel}')
                seen_links.add(rel)
            elif stat.S_ISDIR(st.st_mode):
                if rel in files or rel in links:
                    raise ValueError(f'D6.2 runtime entry kind drift: {rel}')
            elif stat.S_ISREG(st.st_mode):
                row = files.get(rel)
                if (row is None or st.st_size != row['bytes'] or st.st_mode & 0o777 != row['mode']
                        or (hash_files and sha256_file(p) != row['sha256'])):
                    raise ValueError(f'D6.2 runtime file drift: {rel}')
                seen_files.add(rel)
                total += st.st_size
            else:
                raise ValueError(f'D6.2 runtime special file: {rel}')
    if seen_files != set(files) or seen_links != set(links):
        missing = sorted((set(files) - seen_files) | (set(links) - seen_links))
        raise ValueError(f'D6.2 runtime entries missing: {missing[:5]}')
    return {'root': str(base), 'sealed_manifest_sha256': SEALED_MANIFEST_SHA256, 'files': len(seen_files),
            'bytes': total, 'symlinks': {k: links[k] for k in sorted(links)}, 'hashed': hash_files}


def guest_environment(base: Path = LOOP) -> tuple[dict, str]:
    """The post-runtime manifest's ``guest.environment`` and ``guest.python``."""
    p = Path(base) / POST_MANIFEST
    if sha256_file(p) != POST_MANIFEST_SHA256:
        raise ValueError('D6.2 post-runtime manifest identity changed')
    m = json.loads(p.read_bytes())
    if m['sealed']['manifest']['sha256'] != SEALED_MANIFEST_SHA256:
        raise ValueError('post-runtime manifest names another sealed runtime')
    guest = m['guest']
    if guest['python'] != RUNTIME_TARGET + '/bin/python':
        raise ValueError('unexpected guest python')
    return dict(guest['environment']), guest['python']


def python_launcher(environment: dict, python: str, *, pythonpath: str | None = None) -> bytes:
    """``python3``/``python``: export the guest environment (HOME/TMPDIR excepted), exec the venv."""
    lines = ['#!/bin/sh', '# D6.2 runtime launcher: guest.environment of the post-runtime manifest']
    for k in sorted(environment):
        if k in HARNESS_OWNED:
            continue
        v = pythonpath if (k == 'PYTHONPATH' and pythonpath is not None) else environment[k]
        lines.append(f'export {k}={shlex.quote(v)}')
    lines.append(f'exec {python} "$@"')
    return ('\n'.join(lines) + '\n').encode()


PUBLIC_TEST_LAUNCHER = f'#!/bin/sh\nexec {RUNTIME_BIN}/python3 /public/c2_tools.py run-demo "$@"\n'.encode()


def development_launchers(base: Path = LOOP) -> dict:
    environment, python = guest_environment(base)
    py = python_launcher(environment, python)
    return {'python3': py, 'python': py, 'c2-public-test': PUBLIC_TEST_LAUNCHER}


def command_line(argv, environment: dict, *, file_kib: int, stdout: str | None = None) -> str:
    """Pod command: guest rlimits (as ``evaluate_c2.command_line``), clean environment with the
    old guest HOME/TMPDIR, ``python``/``python3`` mapped to the launcher (the old
    ``command_arguments``); any other argv[0] is refused."""
    if not argv or argv[0] not in ('python', 'python3'):
        raise ValueError(f'D6.2 rows run python only, not {argv[:1]}')
    env = ' '.join(f'{k}={shlex.quote(environment[k])}' for k in HARNESS_OWNED)
    redirect = f' > {shlex.quote(stdout)}' if stdout else ''
    return ('[ -n "${BASH_VERSION:-}" ] || exit 90; '
            f'ulimit -n {ec.GUEST_OPEN_FILES} && ulimit -c 0 && ulimit -f {file_kib} || exit 91; '
            'cd /work || exit 93; '
            f'exec env -i {env} {RUNTIME_BIN}/python3 ' + ' '.join(shlex.quote(a) for a in argv[1:]) + redirect)


def freeze_vendor(dest: Path, src_root: Path = REPO / 'src') -> tuple[Material, dict]:
    """Copy ``src/caesrbench`` (no ``__pycache__``) to ``dest``; Material at ``/opt/vendor``
    and ``{files: {rel: sha256}, count, bytes, tree_sha256}``."""
    from caesrbench.harbor.schema import digest
    material = package_material(src_root, ['caesrbench'], dest, target='/opt/vendor')
    inv = inventory(dest)
    files = {k: v['sha256'] for k, v in inv.items()}
    return material, {'source': str(Path(src_root) / 'caesrbench'), 'frozen_utc': _utc(), 'count': len(files),
                      'bytes': sum(v['bytes'] for v in inv.values()), 'tree_sha256': digest(files), 'files': files}


# --------------------------------------------------------------------------- evaluation
def case_set(value: str | None = None) -> str:
    """The selected case set: ``value``, else ``$CAESRBENCH_D62_CASES``, else ``v2``."""
    v = value if value is not None else (os.environ.get(CASE_SET_ENV) or CASE_SETS[0])
    if v not in CASE_SETS:
        raise ValueError(f'{CASE_SET_ENV} must be one of {CASE_SETS}, not {v!r}')
    return v


def verify_cases_v2(root: Path = CASES_V2, expected: str | None = None) -> dict:
    """``manifest.json`` identity, then every listed file's sha256 and no unlisted file."""
    root = Path(root)
    if sha256_file(root / 'manifest.json') != (expected or CASES_V2_MANIFEST_SHA256):
        raise ValueError('D6.2 v2 case set manifest identity changed')
    files = json.loads((root / 'manifest.json').read_bytes())['files']
    seen = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() or p.is_symlink()}
    if seen != set(files) | {'manifest.json'}:
        raise ValueError(f'D6.2 v2 case set has unlisted or missing files: {sorted(seen ^ (set(files) | {"manifest.json"}))[:5]}')
    for rel, sha in files.items():
        p = root / rel
        if p.is_symlink() or sha256_file(p) != sha:
            raise ValueError(f'D6.2 v2 case file changed: {rel}')
    return {'root': str(root), 'manifest_sha256': sha256_file(root / 'manifest.json'), 'files': len(files)}


_V2_MARK = '/.cache/harbor/agentpod/c2-d62cases/cases-v2/'


def _relocated(value):
    """``value`` with every absolute path into a ``cases-v2`` case set rebased onto :data:`CASES_V2`."""
    if isinstance(value, dict):
        return {k: _relocated(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_relocated(v) for v in value]
    if isinstance(value, str) and value.startswith('/') and _V2_MARK in value:
        return str(CASES_V2) + '/' + value.split(_V2_MARK, 1)[1]
    return value


@dataclass(frozen=True)
class D62Evaluation(D6InvocationsEvaluation):
    vendor_src: Path = REPO / 'src'
    judge_steps_note: str = 'judge argv then d62_native_compare.py in one Pod, one 600 s budget'
    case_set: str = 'v1'
    comparison_case: str | None = COMPARISON_CASE

    def load(self) -> dict:
        """The recorded plan; for the v2 case set, absolute paths into the case set (private inputs named
        by the provider's binding and the invocation rows) are read from :data:`CASES_V2` of this site
        (the records name the case set where it was built; identity checks run on the recorded bytes)."""
        loaded = super().load()
        if self.case_set != 'v2':
            return loaded
        return dict(loaded, static_input=_relocated(loaded['static_input']),
                    invocations=_relocated(loaded['invocations']))

    def guest(self) -> tuple[dict, str]:
        return guest_environment(self.base)

    def runtime_materials(self, stage: str) -> list:
        return [rl.Mount('d62', RUNTIME_TARGET, True, (rl.Source('tree', self.path('runtime') / 'rootfs' / RUNTIME_PREFIX),))]

    def launchers(self, profile: dict, host: Path) -> dict:
        environment, python = self.guest()
        mounts, record = {}, {}
        for stage in ('execution', 'judge'):
            bindir = host / 'runtime-bin' / stage
            bindir.mkdir(parents=True)
            py = python_launcher(environment, python, pythonpath=JUDGE_PYTHONPATH if stage == 'judge' else None)
            for n in ('python3', 'python'):
                (bindir / n).write_bytes(py)
                (bindir / n).chmod(0o755)
            mounts[stage] = [rl.Mount('rtbin', RUNTIME_BIN, True, (rl.Source('dir', bindir),))]
            record[stage] = {n: sha256_file(bindir / n) for n in sorted(os.listdir(bindir))}
        vendor, vinfo = freeze_vendor(host / 'vendor', self.vendor_src)
        _write(host.parent / 'vendor-inventory.json', vinfo)
        mounts['judge'].append(vendor.mount())
        record['vendor'] = {k: vinfo[k] for k in ('source', 'frozen_utc', 'count', 'bytes', 'tree_sha256')}
        return {'mounts': mounts, 'record': record}

    def comparison_argv(self, jroot: str, upstream: str, context: str) -> list:
        return ['python3', '/opt/vendor/caesrbench/harbor/d62_native_compare.py', '--release-root', RELEASE_ROOT,
                '--upstream', upstream, '--native', f'{jroot}/{self.report_name}', '--context', context,
                '--public', '/public']

    # ------------------------------------------------------------------ one case
    async def case(self, case: str, rows: dict, ctx: dict) -> dict:
        values = submission_receipt_values(ctx['submission'])
        rows = dict(rows, judge=accepted_literals(rows['judge'], values))
        environment, _ = self.guest()
        run_dir = ctx['run_dir']
        cdir = run_dir / 'cases' / case
        cdir.mkdir(parents=True)
        t0 = time.monotonic()
        rec: dict = {'case': case, 'ok': False}
        try:
            # ---- execution
            ex = rows['execution']
            acc = accepted_paths(ex)
            if (not acc or stage_input(ex) is not None
                    or not set(acc) <= set(self.submission_paths.get('execution', ()))):
                raise ValueError('execution row must take exactly the accepted submission at declared paths')
            res, rinfo = self.resources(ctx['profile'], 'execution')
            root = ex['data_plan']['output_root']
            parent, cap = root.rsplit('/', 1)
            if not parent or not cap:
                raise ValueError(f'bad output root {root}')
            sdir = cdir / 'execution'
            mats, rec['execution_materials'] = self.stage_materials(
                ex, sdir, ctx['store'], configs={}, nested={acc[0]: (ctx['submission'], acc[1:])})
            expected = list(ex['expected_outputs'])
            cmd = command_line(ex['argv'], environment, file_kib=rinfo['workspace_mib'] * 1024)
            st = Stage('execution', argv=cmd, materials=[*self.runtime_materials('execution'),
                                                        *ctx['bin']['execution'], *mats],
                       resources=res, seconds=rinfo['seconds'], outputs=[f'{cap}/{n}' for n in expected],
                       output_root=parent, allow_failure=True, output_max_bytes=self.output_max_bytes,
                       output_suffixes=self.output_suffixes)
            rec['execution_command'] = cmd
            with holding(ctx, 1, res.gpu):
                xo = await run_stages([st], sdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(xo.get('cleanup_all_gone'))
            erec = execution_record(case, xo, expected, cap)
            out_root = Path(xo['outputs']['execution']) / cap if erec['status'] == 'completed' else None
            rec['execution'] = erec
            _write(sdir / 'execution-record.json', erec)
            if erec['status'] not in ('completed', 'candidate_failed'):
                raise RuntimeError(f'execution infrastructure failure: {erec.get("overview_error")}')
            # ---- judge: the row's argv, then the same-capture comparison, one Pod, one budget
            ju = rows['judge']
            up = stage_input(ju)
            if accepted_paths(ju) or up is None:
                raise ValueError('judge row must take the execution capture and never the submission')
            up_path, up_stage, allow_missing, up_file = up
            if up_stage != 'execution' or up_file or (erec['status'] != 'completed' and not allow_missing):
                raise ValueError('judge upstream contract not met')
            receipts = stage_receipts(erec)
            configs = {c['guest_path']: resolve_template(c['template'], receipts)
                       for c in ju['data_plan']['configs']}
            if len(configs) != 1:
                raise ValueError('D6.2 judge expects exactly one config (the judge context)')
            rec['judge_config'] = configs
            jdir = cdir / 'judge'
            if erec['status'] == 'completed':
                nested = {up_path: out_root}
            else:
                upstream = jdir / 'empty-upstream'
                upstream.mkdir(parents=True)
                nested = {up_path: upstream}
            res, rinfo = self.resources(ctx['profile'], 'judge')
            mats, rec['judge_materials'] = self.stage_materials(ju, jdir, ctx['store'], configs=configs,
                                                                nested=nested)
            jroot = ju['data_plan']['output_root']
            jparent, jname = jroot.rsplit('/', 1)
            if self.report_name not in ju['expected_outputs']:
                raise ValueError('judge row does not produce the report')
            kib = rinfo['workspace_mib'] * 1024
            jcmd = command_line(ju['argv'], environment, file_kib=kib)
            compare = self.comparison_case is not None and case == self.comparison_case
            ccmd = command_line(self.comparison_argv(jroot, up_path, next(iter(configs))), environment,
                                file_kib=kib, stdout=f'{jroot}/{COMPARISON}') if compare else None
            st = Stage('judge', steps=[Step('judge', jcmd, rinfo['seconds']),
                                       *([Step('comparison', ccmd, rinfo['seconds'])] if compare else [])],
                       materials=[*self.runtime_materials('judge'), *ctx['bin']['judge'], *mats],
                       resources=res, outputs=[f'{jname}/{n}' for n in [*ju['expected_outputs'],
                                                                      *([COMPARISON] if compare else [])]],
                       output_root=jparent, output_max_bytes=self.report_max_bytes * 4)
            rec['judge_command'] = jcmd
            rec['comparison_command'] = ccmd
            with holding(ctx, 1, res.gpu):
                jo = await run_stages([st], jdir, shared_seconds=rinfo['seconds'], order_id=ctx['order_id'],
                                      kube=ctx['kube'])
            ctx['cleanups'].append(jo.get('cleanup_all_gone'))
            jrec = jo['stages'].get('judge') or {}
            rec['judge'] = {k: jrec.get(k) for k in ('ok', 'pod', 'uid', 'cleanup', 'reason', 'failed_step', 'outputs')}
            rec['judge']['run'] = {k: (jrec.get('run') or {}).get(k) for k in ('exit_code', 'seconds', 'timed_out')}
            rec['judge']['steps'] = [{k: s.get(k) for k in ('name', 'ran', 'exit_code', 'timed_out', 'seconds', 'reason')}
                                     for s in jrec.get('steps') or []]
            if not jo.get('ok'):
                raise RuntimeError(f'judge failed: {jo.get("error")}')
            # ---- host: the comparison must pass (otherwise infrastructure error), then decode
            if compare:
                comparison = load_report(Path(jo['outputs']['judge']) / jname / COMPARISON, self.report_max_bytes)
                rec['same_capture_comparison'] = comparison
                if not isinstance(comparison, dict) or comparison.get('passed') is not True:
                    raise RuntimeError('same-capture comparison did not pass (infrastructure error, not a score)')
            else:
                rec['same_capture_comparison'] = dict(COMPARISON_SKIPPED if self.case_set == 'v1' else COMPARISON_DROPPED)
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

    # ------------------------------------------------------------------ the TaskSpec contract
    async def evaluate(self, submission_dir, run_dir, *, cases=None, order_id: str = 'agentpod', kube=None,
                       parallel_cases: int | None = None) -> dict:
        """As ``InvocationsEvaluation.evaluate``, with the D6.2 runtime check
        (:func:`verify_runtime`) in place of ``evaluate_c2.verify_runtime``."""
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
            overview['runtime'] = verify_runtime(self.path('runtime'))
            overview['case_set'] = self.case_set
            if self.case_set == 'v2':
                overview['cases_v2'] = verify_cases_v2()
            b = self.launchers(ctx['profile'], run_dir / 'host')
            ctx['bin'] = b['mounts']
            _write(run_dir / 'inputs.json', {
                'task': self.task_id, 'sources': {k: str(self.path(k)) for k in self.sources},
                'invocations_sha256': sha256_file(self.path('invocations')),
                'binding_sha256': loaded['binding_sha256'], 'runtime_manifest_sha256': self.runtime_manifest_sha256,
                'post_manifest_sha256': POST_MANIFEST_SHA256,
                'runtime': overview['runtime'], 'launchers': b['record'], 'prevalidation': overview['prevalidation'],
                'stage_gpu': self.stage_gpu, 'notes': self.notes, 'case_set': self.case_set})
            results, overview['parallel'] = await self.run_cases(cases, rows, ctx, parallel)
            overview['results'] = results
            overview['cases_brief'] = {c: {k: r.get(k) for k in ('ok', 'status', 'valid', 'score_percent',
                                                                 'report_sha256', 'error', 'wall_seconds', 'host_bytes')}
                                       | {'byte_identical_to_old': (r.get('comparison') or {}).get('byte_identical'),
                                          'comparison_passed': (r.get('same_capture_comparison') or {}).get('passed')}
                                       for c, r in results.items()}
            scores = [r.get('score_percent') for r in results.values()]
            overview['ok'] = bool(results) and all(r['ok'] for r in results.values())
            overview['aggregate'] = 'mean'
            overview['score'] = (sum(scores) / len(scores)) if scores and None not in scores else None
        except BaseException as exc:  # noqa: BLE001
            overview['ok'] = False      # an error after the cases (e.g. while combining them) must not leave ok true
            overview['error'] = f'{type(exc).__name__}: {exc}'[:2000]
            overview['traceback'] = traceback.format_exc()[-4000:]
        return self._finish(overview, run_dir, t0, ctx['cleanups'])


def d62_evaluation(base: Path = LOOP, cases: str | None = None) -> D62Evaluation:
    """``cases``: ``'v2'`` (default, see :func:`case_set`) or ``'v1'`` (frozen core12-v1)."""
    chosen = case_set(cases)
    sources = dict(SOURCES_V2 if chosen == 'v2' else SOURCES)
    if chosen == 'v2':
        verify_cases_v2()
    si = json.loads((Path(base) / sources['static_input']).read_bytes())
    entry = si['binding']['entrypoints']
    extra = ({'case_set': 'v2: c2-core12-v2, opaque ids, controls at ' + V2_CONTROLS +
                          ' in the execution Pod; no comparison step'} if chosen == 'v2' else
             {'case_set': 'v1: frozen c2-core12-v1'})
    return D62Evaluation(
        case_set=chosen, comparison_case=COMPARISON_CASE if chosen == 'v1' else None,
        task_id=TASK, base=Path(base), sources=sources, runtime_manifest_sha256=SEALED_MANIFEST_SHA256,
        runtime_mounts={'execution': (), 'judge': ()},          # runtime_materials() is overridden
        submission_paths={'execution': ('/work/submission',)},
        entrypoints={'contract': entry['contract'], 'package_check': entry['package_check']},
        decode=decode, report_name='native.json', stage_gpu={'judge': 0},
        output_suffixes=('.json', '.npz'),
        notes={'judge_gpu': 'profile judge algorithm_device CPU; the old judge Pod held an unused H100 '
                            '(gpu_devices_exposed 0)',
               'runtime': 'only rootfs/opt/d62 (tree, symlinks kept); bin/python -> the image /usr/bin/python3.10',
               'launcher': 'guest.environment of the post-runtime manifest; HOME=/work TMPDIR=/tmp from the command',
               'comparison': 'judge step 2 = d62_native_compare.py, test_H1_a only (the script is hard-wired '
                             'to it); passed must be true; other cases: judge step only, ran false',
               'vendor': 'frozen copy of repo src/caesrbench per run (vendor-inventory.json)',
               'guest_limits': 'old RLIMIT_NPROC 256/128 and user-namespace mapping dropped; '
                               'ulimit -n/-c/-f kept as evaluate_c2.command_line',
               'aggregate': 'per-case decode only; score = mean of the cases run', **extra})


# --------------------------------------------------------------------------- development
def d62() -> TaskSpec:
    ev = d62_evaluation()
    package = ev.path('package')
    si = json.loads(ev.path('static_input').read_bytes())
    dev = next(s for s in si['profile']['stages'] if s['stage_id'] == 'development')
    res = dev['resources']
    prefix = f'harbor_public/{TASK}/'
    public_manifest = {f['path'][len(prefix):]: f['sha256'] for f in si['binding']['public_files']
                       if f['path'].startswith(prefix)}
    files, _ = runtime_entries(sealed_manifest(ev.path('runtime')))
    materials = [
        Material.dir(ev.path('runtime') / 'rootfs' / RUNTIME_PREFIX, RUNTIME_TARGET, kind='tree', name='d62',
                     manifest={k: v['sha256'] for k, v in files.items()}),
        Material.dir(package / prefix, '/public', kind='tree', name='public', manifest=public_manifest,
                     overrides={n: OVERRIDES / n for n in OVERRIDE_FILES})]

    def prepare_materials(host_dir: Path) -> list:
        """Runtime structure check (links, modes, sizes, no extras; check() hashed the files),
        the budget against the profile, and the launchers."""
        verify_runtime(ev.path('runtime'), hash_files=False)
        budget = json.loads((package / prefix / 'budget.json').read_bytes())['harbor_stages']['development']
        if budget['resources'] != res or budget['active_seconds'] != dev['active_seconds']:
            raise ValueError('D6.2 budget.json development stage differs from the profile')
        bindir = Path(host_dir) / 'runtime-bin'
        bindir.mkdir(parents=True, exist_ok=True)
        for n, data in development_launchers(ev.base).items():
            (bindir / n).write_bytes(data)
            (bindir / n).chmod(0o755)
        return [Material.dir(bindir, RUNTIME_BIN, name='rtbin')]

    def validate(path):
        try:
            _, result = ec.package_check(Path(path), package, ev.entrypoints)
        except (ValueError, OSError, RecursionError, UnicodeError) as exc:
            return False, str(exc)
        kind = result.get('kind') if isinstance(result, dict) else None
        return True, f'D6.2 package accepted ({kind or "checked"})'

    return TaskSpec(
        # The old C2 submission check refused links, special files and multi-link files
        # (c2_common/submission.py inventory); the copy-out leaves such entries out, so refuse here.
        reject_skipped=True,
        task_id=TASK,
        materials=materials,
        prepare_materials=prepare_materials,
        env=dict(_DEV_ENV),
        instruction_path=OVERRIDES / 'TASK.md',
        runtime_note=('The task runtime is preinstalled and read-only: `python3` (also `python`) starts Python '
                      '3.10.12 from the /opt/d62 environment (NumPy 1.23.5, SciPy 1.15.3, PyTorch 2.5.1 CPU build) '
                      'with /public on PYTHONPATH and one thread per numerical library; it is the same launcher '
                      'evaluation uses. `c2-public-test DEMO_ID` runs a public demo. One H100 GPU is allocated, but '
                      "the task's PyTorch is a CPU build. `ffmpeg` and `ffprobe` are on PATH."),
        dev_resources=Resources(cpu=str(res['cpu_limit']), memory=f'{res["memory_limit_mib"]}Mi',
                                workspace=f'{res["workspace_mib"]}Mi', ephemeral_storage='4Gi',
                                gpu=int(res['gpu_count']), memory_mounts={'/dev/shm': ec.GUEST_SHM_MIB},
                                container_env=dict(_GPU_ENV)),
        dev_seconds=int(dev['active_seconds']),
        validate=validate,
        evaluation=ev,
        # material.py and the top level must compile with the evaluation's Python 3.10
        # (/opt/d62/bin/python -> image /usr/bin/python3.10); deeper files only warn.
        submission_python={'interpreter': f'{RUNTIME_TARGET}/bin/python', 'files': ['material.py', '*.py'],
                           'warn_files': ['**/*.py']},
        notes=('runtime = sealed round9-d62-runtime-v2 rootfs/opt/d62 only (venv; python -> image '
               '/usr/bin/python3.10); launchers python3/python/c2-public-test in /opt/caesrbench/runtime/bin with '
               'the post-runtime guest environment; /public with text overrides. Evaluation: tasks/d6_2.D62Evaluation '
               '(execution + judge with the same-capture comparison step); --submission is the plain submission '
               'directory.'),
    )


TASKS = {TASK: d62}
