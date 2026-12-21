"""D5 specifics of the shared C2 evaluation chain (first task D5.1).

:class:`D5InvocationsEvaluation` is :class:`c2_stages.InvocationsEvaluation` plus:

1. **v2 plan template.** D5 recorded ``harbor-artifact-invocations-v2``. Compared with v1:
   top level adds ``input_order`` (``lexicographic_path``), ``runtime_inputs`` (the runtime
   files bound as package assets ``assets/runtimes/shared-cpu/<rootfs path>`` with sha256)
   and ``runtime_inputs_sha256`` (sha256 of their canonical JSON); every row adds the same
   ``runtime_inputs_sha256``; static input names are numbered after the runtime inputs
   (``static_49004``...). Row layout (argv, data_plan inputs/configs/output_root,
   expected_outputs, inputs with sha256) is unchanged. The runtime inputs are checked against
   the mounted post runtime's manifest (``rootfs/<path>``; only the manifest's
   ``excluded_driver_files`` and ``runtime_manifest.json`` may be absent), then dropped; the
   rows are handed to the chain as v1 rows (``adapted_from`` recorded).
2. **Output alias.** The old D5 guest had ``/output -> /work/output``
   (``d5_native_guest.py:40-44``); uid 1000 cannot create ``/output`` in a plain Pod, so the
   path prefix is rewritten through :data:`OUTPUT_ALIAS` in argv, ``output_root`` and
   expected outputs, and nowhere else. Each rewrite is recorded.
3. **Launcher.** ``ordinary-exec`` is generated from the unchanged D5 environment text
   (``d5_native_install.ENVIRONMENT``, D5.1 branch: nvidia wheel library paths, cache dirs,
   thread counts from the stage profile) with the runtime bin directory first on PATH after
   ``/public``; the guest ``/usr/bin`` shell launchers are regenerated there, plus ``python``
   (the old guest had no ``/usr/bin/python``; ``python`` resolved to
   ``/opt/python/bin/python`` through PATH, an image ``/usr/bin/python`` must not win).
4. **Guest aliases** (``d5_native_guest.py:40-44``, ``d5_native_worker.py:47-51``) as extra
   read-only materials of the same staged host directories: ``/public`` (both stages) from
   ``/package/tasks/D5.1/package/public``; judge ``/opt/vendor/caesrbench`` from
   ``/package/src/caesrbench`` and ``/opt/vendor/scripts`` from ``/package/scripts``.
5. **Submission** read-only at ``/submission`` (the row) and, as an alias of the same
   material, ``/work/submission`` (the accepted command is ``python3 /work/submission/main.py``; SDK.md promises that path).
6. **Setup probe as stage warmup** (untimed, as the old ``D5Transport.setup`` probe): the
   unchanged ``d5_native_install.probe_program('D5.1')`` under ``ordinary-exec``; in the
   execution stage also ``nvidia-smi -L`` and exactly one ``/dev/nvidiaN`` (old D5.1 guest
   exposed one GPU, ``d5_native_worker.py:61-65``).
7. **Decoding** (:func:`decode_d5`): the per-case checks of ``d5_artifact.decode_handoffs``
   and the per-case status of ``tasks/d5.py`` ``convert_report``; tails via
   ``c2_common.reporting.aggregate``. A partial corpus gives ``score`` = mean of the cases
   run and ``aggregate: 'partial'`` (chain); all 12 cases: :func:`aggregate_d5` (the same
   ``reporting.aggregate`` that ``convert_report`` uses, primary ``scores.tail_25.avg``).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.evaluate_common import Stage, load_report, run_stages, sha256_file, _write
from caesrbench.agentpod.tasks.c2_stages import (InvocationsEvaluation, accepted_paths, execution_record, holding,
                                                 inventory, resolve_template, stage_input, stage_receipts,
                                                 tree_bytes)
from caesrbench.agentpod.tasks.spec import Material

V2_SCHEMA = 'harbor-artifact-invocations-v2'
OUTPUT_ALIAS = {'/output': '/work/output'}
RUNTIME_ASSET_PREFIX = 'assets/runtimes/shared-cpu/'
EXTRA_SUBMISSION_PATHS = ('/work/submission',)
WARMUP_SECONDS = 300


def canonical_sha256(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


# --------------------------------------------------------------------------- v2 -> chain rows
def alias_path(value: str, table: dict) -> str:
    for old, new in table.items():
        if value == old or value.startswith(old + '/'):
            return new + value[len(old):]
    return value


def adapt_row(row: dict, table: dict = OUTPUT_ALIAS) -> tuple[dict, list]:
    """A v2 row as the chain needs it: ``runtime_inputs_sha256`` dropped; the output alias
    applied to argv, ``data_plan.output_root`` and expected outputs. Returns (row, rewrites)."""
    out = copy.deepcopy(row)
    out.pop('runtime_inputs_sha256', None)
    rewrites = []
    for i, a in enumerate(row['argv']):
        b = alias_path(a, table)
        if b != a:
            out['argv'][i] = b
            rewrites.append({'field': f'argv[{i}]', 'from': a, 'to': b})
    root = row['data_plan']['output_root']
    if alias_path(root, table) != root:
        out['data_plan']['output_root'] = alias_path(root, table)
        rewrites.append({'field': 'data_plan.output_root', 'from': root, 'to': out['data_plan']['output_root']})
    for key in ('expected_outputs', 'failure_outputs'):
        for i, n in enumerate(row.get(key) or ()):
            if alias_path(n, table) != n:
                out[key][i] = alias_path(n, table)
                rewrites.append({'field': f'{key}[{i}]', 'from': n, 'to': out[key][i]})
    return out, rewrites


def check_runtime_inputs(inv: dict, manifest: dict) -> dict:
    """v2 ``runtime_inputs`` against the post runtime manifest (``rootfs/<rel>``)."""
    rows = inv['runtime_inputs']
    if canonical_sha256(rows) != inv['runtime_inputs_sha256']:
        raise ValueError('runtime_inputs differ from runtime_inputs_sha256')
    if any(r.get('runtime_inputs_sha256') != inv['runtime_inputs_sha256'] for r in inv['rows']):
        raise ValueError('a row binds other runtime inputs')
    files = manifest['files']
    allowed_absent = {p[len('rootfs/'):] for p in manifest['excluded_driver_files']} | {'runtime_manifest.json'}
    matched, absent = 0, []
    for r in rows:
        if not r['path'].startswith(RUNTIME_ASSET_PREFIX):
            raise ValueError(f'runtime input outside {RUNTIME_ASSET_PREFIX}: {r["path"]}')
        rel = r['path'][len(RUNTIME_ASSET_PREFIX):]
        f = files.get('rootfs/' + rel)
        if f is None:
            if rel not in allowed_absent:
                raise ValueError(f'runtime input {rel} missing from the post runtime')
            absent.append(rel)
        elif f['sha256'] != r['sha256']:
            raise ValueError(f'runtime input {rel} differs from the post runtime')
        else:
            matched += 1
    rootfs = sum(1 for k in files if k.startswith('rootfs/'))
    return {'runtime_inputs': len(rows), 'matched_rootfs_files': matched, 'rootfs_files': rootfs,
            'absent_allowed': sorted(absent)}


def adapt_invocations(inv: dict, *, binding_sha256: str, profile_sha256: str, runtime_manifest: dict,
                      table: dict = OUTPUT_ALIAS) -> tuple[dict, dict]:
    """v2 invocations -> the chain's v1 shape, with a record of every difference handled."""
    if inv.get('schema') != V2_SCHEMA:
        raise ValueError('unexpected invocations schema')
    if inv.get('input_order') != 'lexicographic_path':
        raise ValueError('unexpected input order')
    if inv['binding_sha256'] != binding_sha256 or inv['profile_sha256'] != profile_sha256:
        raise ValueError('invocations belong to another binding/profile')
    record = {'from_schema': V2_SCHEMA, 'output_alias': dict(table), 'runtime': check_runtime_inputs(inv, runtime_manifest)}
    rows, rewrites = [], {}
    for row in inv['rows']:
        a, rw = adapt_row(row, table)
        rows.append(a)
        rewrites[f'{row["case_id"]}/{row["stage_id"]}'] = rw
    record['rewrites'] = rewrites
    out = {'schema': ec.INVOCATIONS_SCHEMA, 'adapted_from': V2_SCHEMA, 'rows': rows,
           **{k: inv[k] for k in ('accepted_receipt_sha256', 'backend_id', 'binding_sha256', 'profile_sha256')}}
    return out, record


# --------------------------------------------------------------------------- launcher and probe
def d5_launcher_script(task_id: str, rootfs: Path, cpu_cores: int, *, runtime_bin: str = ec.RUNTIME_BIN) -> str:
    """The old D5 ``/usr/bin/ordinary-exec`` from the unchanged ``d5_native_install.ENVIRONMENT``
    (its launcher block), with ``runtime_bin`` after ``/public`` on PATH."""
    from caesrbench.harbor.d5_native_install import ENVIRONMENT
    if task_id != 'D5.1':
        raise ValueError('only the D5.1 environment branch is wired')
    start = ENVIRONMENT.index("if task=='D5.3':\n if sha(")
    end = ENVIRONMENT.index("p=root/'usr/bin/ordinary-exec'")
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, 'profile.json').write_text(json.dumps({'cpu_cores': cpu_cores}))
        ns = {'json': json, 'root': Path(rootfs), 'base': Path(tmp), 'task': task_id}
        exec(compile(ENVIRONMENT[start:end], 'd5_native_install.ENVIRONMENT', 'exec'), ns)
    script = ns['script']
    old = 'export PATH=/public:/usr/bin:'
    if script.count(old) != 1 or 'export LD_LIBRARY_PATH=' not in script:
        raise ValueError('D5 launcher text changed')
    return script.replace(old, f'export PATH=/public:{runtime_bin}:/usr/bin:')


GPU_CHECK = ('echo "WB_NVIDIA_SMI_BEGIN"; nvidia-smi -L || exit 81; echo "WB_NVIDIA_SMI_END"; '
             'n=$(ls /dev | grep -cE "^nvidia[0-9]+$"); echo "WB_GPU_DEVICES=$n"; [ "$n" = 1 ] || exit 82; ')
GPU_REPORT = 'echo "WB_GPU_DEVICES=$(ls /dev | grep -cE "^nvidia[0-9]+$")"; '


def warmup_argv(stage: str, gpu: int, file_kib: int) -> list:
    """The old per-stage D5 setup probe (``d5_native_install.probe_program``) under ordinary-exec;
    the execution stage with a GPU also requires ``nvidia-smi -L`` and exactly one device."""
    from caesrbench.harbor.d5_native_install import probe_program
    probe = ec.command_line(['python3', '-c', probe_program('D5.1')], file_kib=file_kib, output_root=None)
    return ['bash', '-c', (GPU_CHECK if gpu else GPU_REPORT) + probe]


# --------------------------------------------------------------------------- decoder
def decode_d5(corpus: dict):
    """Per-case D5 consumer: the checks of ``d5_artifact.decode_handoffs`` (report identity;
    a candidate failure must stay invalid) and the per-case status of ``tasks/d5.py``
    ``convert_report`` (infrastructure / unscorable / task_failed / evaluated, tails zero when
    task_failed); ``reporting.aggregate`` on the one row (partial corpus)."""
    def decode(task_id: str, report: dict, case: str, record: dict) -> dict:
        from caesrbench.harbor.results import CASE_STATUSES
        from caesrbench.tasks.c2_common.reporting import INFRA, TAILS, aggregate
        if (report.get('case'), report.get('metric_version')) != (case, 'c2-observable-v1:' + task_id):
            raise ValueError('Native report identity mismatch')
        if type(report.get('valid')) is not bool:
            raise ValueError('D5 report must state validity')
        failures = record.get('capture_failures')
        if not isinstance(failures, dict) or not set(failures) <= {case}:
            raise ValueError('D5 requires explicit capture failure evidence')
        if record['status'] == 'candidate_failed' and report.get('valid') is not False:
            raise ValueError('Candidate failure cannot become a successful score')
        converted = aggregate([report], corpus)
        unscorable = CASE_STATUSES - {'evaluated', 'task_failed'}
        category = report.get('failure_category', report.get('error_category'))
        if category in INFRA or report.get('status') in INFRA:
            status = 'infrastructure_error'
        elif report.get('status') in unscorable:
            status = report['status']
        elif report.get('valid') is False or category in ('candidate', 'candidate_error', 'invalid_output'):
            status = 'task_failed'
        else:
            status = 'evaluated'
        scores = {} if status == 'infrastructure_error' else {
            f'tail_{t}': 0.0 if status == 'task_failed' else report.get(f'score_tail_{t}') for t in TAILS}
        primary = converted['primary_metric']             # 'scores.tail_25.avg'
        key = primary.split('.')[1]
        return {'valid': report['valid'] and status == 'evaluated', 'status': status, 'scores': scores,
                'primary_metric': primary, 'score_percent': scores.get(key),
                'report_score_percent': report.get('score_percent'),
                'invalid_reasons': report.get('invalid_reasons'), 'aggregate': 'partial',
                'coverage': converted['coverage']}
    return decode


def aggregate_d5(corpus: dict):
    """Whole-corpus D5 aggregation (``convert_report`` -> ``reporting.aggregate``)."""
    def aggregate(task_id: str, reports: dict) -> dict:
        from caesrbench.tasks.c2_common.reporting import aggregate as agg
        result = agg([r for r, _ in reports.values()], corpus)
        return {'score': result['primary_score'], 'result': result}
    return aggregate


# --------------------------------------------------------------------------- task data
@dataclass(frozen=True)
class D5InvocationsEvaluation(InvocationsEvaluation):
    """``guest_aliases``: ``{stage: ((container path, path relative to the staged /package), ...)}``.
    ``extra_submission_paths``: further read-only paths of the execution submission material."""
    guest_aliases: dict = field(default_factory=dict)
    output_alias: dict = field(default_factory=lambda: dict(OUTPUT_ALIAS))
    extra_submission_paths: tuple = EXTRA_SUBMISSION_PATHS

    # ------------------------------------------------------------------ v2 plan
    def load(self) -> dict:
        from caesrbench.harbor.schema import digest
        si = json.loads(self.path('static_input').read_bytes())
        inv = json.loads(self.path('invocations').read_bytes())
        binding_sha, profile_sha = digest(si['binding']), digest(si['profile'])
        if canonical_sha256(si['binding']) != binding_sha:
            raise ValueError('binding digest is not canonical JSON sha256')
        manifest = json.loads((self.path('runtime') / 'runtime_manifest.json').read_bytes())
        adapted, record = adapt_invocations(inv, binding_sha256=binding_sha, profile_sha256=profile_sha,
                                            runtime_manifest=manifest, table=self.output_alias)
        return {'static_input': si, 'invocations': adapted, 'binding_sha256': binding_sha, 'v2': record}

    # ------------------------------------------------------------------ launchers
    def launchers(self, profile: dict, host: Path) -> dict:
        rootfs = self.path('runtime') / 'rootfs'
        guest = ec.guest_launchers(rootfs)
        if 'python' in guest or 'python3' not in guest:
            raise ValueError('unexpected guest /usr/bin launchers')
        guest['python'] = guest['python3']          # PATH resolution of the old guest (see module doc)
        mounts, record = {}, {}
        for stage in self.runtime_mounts:
            bindir = host / 'runtime-bin' / stage
            bindir.mkdir(parents=True)
            for n, data in guest.items():
                (bindir / n).write_bytes(data)
                (bindir / n).chmod(0o755)
            cores = ec.stage_resources(profile, stage)['cpu']
            (bindir / 'ordinary-exec').write_text(d5_launcher_script(self.task_id, rootfs, cores))
            (bindir / 'ordinary-exec').chmod(0o755)
            mounts[stage] = [rl.Mount('rtbin', ec.RUNTIME_BIN, True, (rl.Source('dir', bindir),))]
            record[stage] = {n: sha256_file(bindir / n) for n in sorted(os.listdir(bindir))}
        return {'mounts': mounts, 'record': record}

    # ------------------------------------------------------------------ materials
    def stage_materials(self, row: dict, sdir: Path, store: Path, *, configs: dict, nested: dict,
                        files_in: dict | None = None) -> tuple[list, dict]:
        """The chain's materials, the submission also at ``extra_submission_paths`` (aliases of
        its one material) and the guest aliases of staged ``/package`` subtrees."""
        stage = row['stage_id']
        nested = {gp: (v if isinstance(v, tuple) else (v, ())) for gp, v in nested.items()}
        if stage == 'execution':
            acc = accepted_paths(row)
            host, al = nested[acc[0]]
            extra = tuple(p for p in self.extra_submission_paths if p not in (acc[0], *al))
            nested[acc[0]] = (host, (*al, *extra))
        mats, rec = super().stage_materials(row, sdir, store, configs=configs, nested=nested, files_in=files_in)
        staged = sdir / 'static' / 'package'
        rec['aliases'] = {}
        for i, (target, rel) in enumerate(self.guest_aliases.get(stage, ())):
            d = staged / rel
            if d.is_symlink() or not d.is_dir():
                raise ValueError(f'alias {target}: /package/{rel} not staged for {stage}')
            mats.append(Material.dir(d, target, name=f'alias{i}'))
            rec['materials'][target] = inventory(d)
            rec['aliases'][target] = '/package/' + rel
        _write(sdir / 'materials-inventory.json', rec['materials'])
        return mats, rec

    # ------------------------------------------------------------------ one case
    async def case(self, case: str, rows: dict, ctx: dict) -> dict:
        """``InvocationsEvaluation.case`` (a copy from ``c2_stages``) with the D5 setup
        probe as each stage's untimed warmup (lines marked ``D5``); otherwise unchanged."""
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
            cmd = ec.command_line(ex['argv'], file_kib=rinfo['workspace_mib'] * 1024,
                                  output_root=root if 'execution' in self.precreate_output else None)
            warm = warmup_argv('execution', res.gpu, rinfo['workspace_mib'] * 1024)      # D5
            st = Stage('execution', argv=cmd, materials=[*self.runtime_materials('execution'),
                                                        *ctx['bin']['execution'], *mats],
                       resources=res, seconds=rinfo['seconds'], outputs=[f'{cap}/{n}' for n in expected],
                       output_root=parent, allow_failure=True, output_max_bytes=self.output_max_bytes,
                       output_suffixes=self.output_suffixes,
                       warmup_argv=warm, warmup_timeout_sec=WARMUP_SECONDS)                # D5
            rec['execution_command'] = cmd
            rec['execution_warmup'] = warm                                                 # D5
            with holding(ctx, 1, res.gpu):
                xo = await run_stages([st], sdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(xo.get('cleanup_all_gone'))
            erec = execution_record(case, xo, expected, cap)
            erec['warmup'] = ((xo.get('stages') or {}).get('execution') or {}).get('warmup')   # D5
            out_root = Path(xo['outputs']['execution']) / cap if erec['status'] == 'completed' else None
            rec['execution'] = erec
            _write(sdir / 'execution-record.json', erec)
            if erec['status'] not in ('completed', 'candidate_failed'):
                raise RuntimeError(f'execution infrastructure failure: {erec.get("overview_error")}')
            # ---- judge
            ju = rows['judge']
            up = stage_input(ju)
            if accepted_paths(ju) or up is None:
                raise ValueError('judge row must take the execution capture and never the submission')
            up_path, up_stage, allow_missing, up_file = up
            if up_stage != 'execution' or (erec['status'] != 'completed' and not allow_missing):
                raise ValueError('judge upstream contract not met')
            receipts = stage_receipts(erec)
            configs = {c['guest_path']: resolve_template(c['template'], receipts)
                       for c in ju['data_plan']['configs']}
            rec['judge_config'] = configs
            jdir = cdir / 'judge'
            nested, files_in = {}, {}
            if up_file:
                if erec['status'] == 'completed':
                    files_in[up_path] = out_root / up_file
            elif erec['status'] == 'completed':
                nested[up_path] = out_root
            else:
                upstream = jdir / 'empty-upstream'
                upstream.mkdir(parents=True)
                nested[up_path] = upstream
            res, rinfo = self.resources(ctx['profile'], 'judge')
            mats, rec['judge_materials'] = self.stage_materials(ju, jdir, ctx['store'], configs=configs,
                                                                nested=nested, files_in=files_in)
            jroot = ju['data_plan']['output_root']
            jparent, jname = jroot.rsplit('/', 1)
            cmd = ec.command_line(ju['argv'], file_kib=rinfo['workspace_mib'] * 1024,
                                  output_root=jroot if 'judge' in self.precreate_output else None)
            warm = warmup_argv('judge', res.gpu, rinfo['workspace_mib'] * 1024)          # D5
            st = Stage('judge', argv=cmd, materials=[*self.runtime_materials('judge'), *ctx['bin']['judge'], *mats],
                       resources=res, seconds=rinfo['seconds'],
                       outputs=[f'{jname}/{n}' for n in ju['expected_outputs']], output_root=jparent,
                       output_max_bytes=self.report_max_bytes * 4,
                       warmup_argv=warm, warmup_timeout_sec=WARMUP_SECONDS)                # D5
            rec['judge_command'] = cmd
            with holding(ctx, 1, res.gpu):
                jo = await run_stages([st], jdir, order_id=ctx['order_id'], kube=ctx['kube'])
            ctx['cleanups'].append(jo.get('cleanup_all_gone'))
            jrec = jo['stages'].get('judge') or {}
            rec['judge'] = {k: jrec.get(k) for k in ('ok', 'pod', 'uid', 'cleanup', 'reason', 'outputs', 'warmup')}
            rec['judge']['run'] = {k: (jrec.get('run') or {}).get(k) for k in ('exit_code', 'seconds', 'timed_out')}
            if not jo.get('ok'):
                raise RuntimeError(f'judge failed: {jo.get("error")}')
            # ---- host re-check and decoding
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

    # ------------------------------------------------------------------ evidence of the v2 adaptation
    def _finish(self, overview: dict, run_dir: Path, t0: float, cleanups=()) -> dict:
        try:
            overview['v2_adaptation'] = self.load()['v2']
        except Exception as exc:  # noqa: BLE001 - evidence only
            overview['v2_adaptation'] = {'error': str(exc)[:300]}
        return super()._finish(overview, run_dir, t0, cleanups)
